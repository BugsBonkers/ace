"""
A thin wrapper around Alpaca's trading client.
Keeping this separate means if we ever swap brokers, only this file changes.
"""
from datetime import datetime

from alpaca.trading.client import TradingClient
from alpaca.trading.requests import GetOrdersRequest
from alpaca.trading.enums import QueryOrderStatus
from app import config

_client = None


def get_client() -> TradingClient:
    """Returns a single shared TradingClient instance (created on first use)."""
    global _client
    if _client is None:
        _client = TradingClient(
            api_key=config.ALPACA_API_KEY,
            secret_key=config.ALPACA_SECRET_KEY,
            paper=config.ALPACA_PAPER,
        )
    return _client


def get_account_summary(client=None, is_paper: bool | None = None) -> dict:
    """Basic account info: cash, buying power, portfolio value, etc.
    Pass a client to read a non-primary account (see app.accounts). Pass
    is_paper to report that account's real mode; defaults to the primary
    (.env) setting when not given, so a live account is never mislabeled."""
    account = (client or get_client()).get_account()
    return {
        "status": account.status,
        "is_paper": config.ALPACA_PAPER if is_paper is None else is_paper,
        "cash": float(account.cash),
        "portfolio_value": float(account.portfolio_value),
        "buying_power": float(account.buying_power),
        "equity": float(account.equity),
        "last_equity": float(account.last_equity),
        "daytrade_count": account.daytrade_count,
    }


def liquidate_all(client=None) -> dict:
    """Immediately close ALL open positions for an account (cancels resting
    orders first, then market-sells everything). Manual panic action — the
    owner presses it deliberately; nothing here is automatic. Returns a
    summary; individual position errors (e.g. market closed) are captured,
    not raised, so a partial success still reports."""
    c = client or get_client()
    out = {"closed": [], "errors": []}
    try:
        resp = c.close_all_positions(cancel_orders=True)
        for r in (resp or []):
            sym = getattr(r, "symbol", None) or getattr(r, "order_id", None)
            status = getattr(r, "status", None)
            # A per-position failure comes back with a non-2xx status.
            if status is not None and int(status) >= 300:
                out["errors"].append(f"{sym}: broker status {status}")
            else:
                out["closed"].append(str(sym))
    except Exception as e:
        out["errors"].append(str(e))
    return out


def get_market_clock() -> dict:
    """Is the market open, when it next opens/closes, and which SESSION we're
    in: open / pre-market / after-hours / closed. Session is always computed
    in Eastern time because the market runs on ET regardless of the viewer's
    location. Pre-market detection is holiday-safe (it keys off Alpaca's
    next_open date, so a holiday morning reads 'closed', not 'pre-market')."""
    clock = get_client().get_clock()
    session = "open" if clock.is_open else "closed"
    if not clock.is_open:
        try:
            from datetime import time as dtime
            from zoneinfo import ZoneInfo
            et = ZoneInfo("America/New_York")
            now_et = datetime.now(et)
            next_open_et = clock.next_open.astimezone(et)
            t, weekday = now_et.time(), now_et.weekday() < 5
            opens_today = next_open_et.date() == now_et.date()
            if weekday and opens_today and dtime(4, 0) <= t < dtime(9, 30):
                session = "pre-market"
            elif weekday and not opens_today and dtime(16, 0) <= t < dtime(20, 0):
                session = "after-hours"
            else:
                session = "closed"
        except Exception:
            pass
    return {
        "is_open": clock.is_open,
        "session": session,
        "next_open": str(clock.next_open),
        "next_close": str(clock.next_close),
    }


def get_open_positions(client=None) -> list:
    """List of everything currently held in the account."""
    positions = (client or get_client()).get_all_positions()
    return [
        {
            "symbol": p.symbol,
            "qty": float(p.qty),
            "avg_entry_price": float(p.avg_entry_price),
            "current_price": float(p.current_price),
            "market_value": float(p.market_value),
            "unrealized_pl": float(p.unrealized_pl),
            "unrealized_plpc": float(p.unrealized_plpc) * 100,  # as a percent
        }
        for p in positions
    ]


def _ev(x):
    """Plain readable string from an Alpaca enum — 'buy', not 'OrderSide.BUY'."""
    if x is None:
        return None
    return str(getattr(x, "value", x)).lower()


def get_recent_orders(limit: int = 500, client=None) -> list:
    """Every order placed on the account (up to `limit`), most recent first.
    Alpaca's API caps a single page at 500 — plenty for a system that trades
    this infrequently (monthly rebalance, occasional single-symbol trades).
    If the account ever exceeds that, this would need real after/until-cursor
    pagination, but 500 comfortably covers years of history for now."""
    request = GetOrdersRequest(status=QueryOrderStatus.ALL, limit=min(limit, 500))
    orders = (client or get_client()).get_orders(request)
    out = [
        {
            "symbol": o.symbol,
            "side": _ev(o.side),          # 'buy' / 'sell', not 'OrderSide.BUY'
            "qty": o.qty,
            "filled_qty": float(o.filled_qty) if getattr(o, "filled_qty", None) else None,
            "type": _ev(o.order_type),    # 'market', not 'OrderType.MARKET'
            "status": _ev(o.status),      # 'filled', not 'OrderStatus.FILLED'
            "submitted_at": str(o.submitted_at),
            "filled_at": str(o.filled_at) if o.filled_at else None,
            "filled_avg_price": float(o.filled_avg_price) if o.filled_avg_price else None,
        }
        for o in orders
    ]
    return _attach_realized_pl(out)


def _attach_realized_pl(orders: list) -> list:
    """Compute per-CLOSING-trade realized profit/loss by matching each sell
    back to prior buys FIFO (first-in-first-out — the standard accounting
    method). A sell gets `realized_pl` = $ gained/lost on the shares it closed;
    buys get None (they open a position, they don't realize anything).

    Note: this needs the opening buys to be within the fetched history window
    (500 orders). For a young account that's everything; a sell whose opening
    buy predates the window would show an incomplete cost basis — acceptable
    here, and flagged as `realized_pl_partial` if it happens."""
    def _t(o):
        return o.get("filled_at") or o.get("submitted_at") or ""
    lots = {}  # symbol -> list of [qty_remaining, price]
    for o in sorted(orders, key=_t):  # oldest first, so FIFO is chronological
        o["realized_pl"] = None
        px, qty = o.get("filled_avg_price"), o.get("filled_qty")
        if not px or not qty:
            continue  # unfilled / canceled — nothing realized
        try:
            px, qty = float(px), float(qty)
        except (TypeError, ValueError):
            continue
        sym = o["symbol"]
        side = o.get("side", "").lower()
        q = lots.setdefault(sym, [])
        if "buy" in side:
            q.append([qty, px])
        elif "sell" in side:
            remaining, realized = qty, 0.0
            while remaining > 1e-9 and q:
                lot = q[0]
                take = min(remaining, lot[0])
                realized += (px - lot[1]) * take
                lot[0] -= take
                remaining -= take
                if lot[0] <= 1e-9:
                    q.pop(0)
            o["realized_pl"] = round(realized, 2)
            if remaining > 1e-6:  # sold more than we had opening data for
                o["realized_pl_partial"] = True
    return orders


def get_open_orders(client=None) -> list:
    """Currently OPEN (unfilled / pending) orders. The trader uses this to avoid
    stacking a second order on a symbol that already has one in flight — the
    guard against double-buying when a prior order hasn't filled yet (e.g. a buy
    queued at the open, or held up because sell proceeds haven't settled)."""
    request = GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=500)
    orders = (client or get_client()).get_orders(request)
    return [{"symbol": o.symbol, "side": _ev(o.side), "status": _ev(o.status)}
            for o in orders]


def get_portfolio_history(period: str = "3M", timeframe: str = "1D",
                          client=None, api_key: str = "",
                          secret_key: str = "", paper: bool | None = None) -> dict:
    """Historical equity curve for the account, for the progress chart.
    period examples: '1M', '3M', '1A'. timeframe: '1D' (daily), '1H'.

    Tries the alpaca-py SDK first; if the installed SDK version's method or
    request-class signature differs, falls back to Alpaca's raw REST endpoint
    (stable across SDK versions) so the chart works either way."""
    if period == "all":
        period = "5A"   # 'all' isn't a documented REST period unit; 5 years
                        # covers any realistic age of this paper account.
    sdk_err = None
    try:
        from alpaca.trading.requests import GetPortfolioHistoryRequest
        req = GetPortfolioHistoryRequest(period=period, timeframe=timeframe,
                                         extended_hours=False)
        hist = (client or get_client()).get_portfolio_history(history_filter=req)
        return {
            "timestamp": list(hist.timestamp or []),
            "equity": [float(e) if e is not None else None for e in (hist.equity or [])],
            "profit_loss": [float(p) if p is not None else None for p in (hist.profit_loss or [])],
            "profit_loss_pct": [float(p) if p is not None else None for p in (hist.profit_loss_pct or [])],
            "base_value": float(hist.base_value) if getattr(hist, "base_value", None) else None,
            "timeframe": str(hist.timeframe) if getattr(hist, "timeframe", None) else timeframe,
        }
    except Exception as e:
        sdk_err = e  # fall through to raw REST
        print(f"portfolio_history: SDK path failed ({e}); using REST fallback")

    import requests
    # Use the account's OWN mode/keys for the fallback — a live account must not
    # be queried against the paper host (or with the primary account's keys).
    use_paper = config.ALPACA_PAPER if paper is None else paper
    base = ("https://paper-api.alpaca.markets" if use_paper
            else "https://api.alpaca.markets")
    r = requests.get(
        f"{base}/v2/account/portfolio/history",
        params={"period": period, "timeframe": timeframe},
        headers={"APCA-API-KEY-ID": api_key or config.ALPACA_API_KEY,
                 "APCA-API-SECRET-KEY": secret_key or config.ALPACA_SECRET_KEY},
        timeout=20)
    r.raise_for_status()
    d = r.json()
    return {
        "timestamp": d.get("timestamp") or [],
        "equity": [float(e) if e is not None else None for e in (d.get("equity") or [])],
        "profit_loss": [float(p) if p is not None else None for p in (d.get("profit_loss") or [])],
        "profit_loss_pct": [float(p) if p is not None else None for p in (d.get("profit_loss_pct") or [])],
        "base_value": d.get("base_value"),
        "timeframe": d.get("timeframe") or timeframe,
    }


def get_cash_flows(client=None, api_key: str = "", secret_key: str = "",
                   paper: bool | None = None, after: str | None = None) -> list:
    """Real cash deposits/withdrawals on the account (NOT trading P&L), so the
    'same $ in SPY' comparison line can re-anchor on new money instead of
    quietly crediting/blaming the strategy for a deposit or withdrawal.

    Returns [{"date": "YYYY-MM-DD", "amount": float}, ...] — amount is signed:
    positive = money added, negative = money removed. Queries Alpaca's
    Activities endpoint for the standard cash-flow activity types (CSD/CSW =
    cash deposit/withdrawal; JNLC = journal cash entry, which is how some
    paper-account "add funds" top-ups and internal transfers show up).

    Best-effort by design: each activity type is fetched independently, and
    ANY failure (unsupported type, network hiccup, rate limit) just skips
    that type rather than raising — a broken activities call must never take
    down the portfolio chart. Returns [] on total failure."""
    import requests
    base = ("https://paper-api.alpaca.markets"
            if (config.ALPACA_PAPER if paper is None else paper)
            else "https://api.alpaca.markets")
    headers = {"APCA-API-KEY-ID": api_key or config.ALPACA_API_KEY,
              "APCA-API-SECRET-KEY": secret_key or config.ALPACA_SECRET_KEY}
    flows = []
    for atype, sign in (("CSD", 1), ("CSW", -1), ("JNLC", 0)):
        try:
            params = {"page_size": 100}
            if after:
                params["after"] = after
            r = requests.get(f"{base}/v2/account/activities/{atype}",
                             headers=headers, params=params, timeout=15)
            r.raise_for_status()
            for a in (r.json() or []):
                amt = a.get("net_amount", a.get("amount"))
                date = a.get("date") or str(a.get("transaction_time") or "")[:10]
                if amt is None or not date:
                    continue
                amt = float(amt)
                # CSD/CSW have a known direction regardless of the sign Alpaca
                # returns; JNLC (sign=0) keeps whatever signed value it reports.
                flows.append({"date": date[:10],
                             "amount": amt if sign == 0 else sign * abs(amt)})
        except Exception:
            continue   # that activity type unsupported/unavailable — move on
    return flows


def get_latest_price(symbol: str = "SPY", api_key: str = "",
                     secret_key: str = "") -> float | None:
    """Latest trade price from Alpaca's market-data API (free IEX feed, works on
    paper accounts). Used to draw a LIVE dot on the SPY comparison line — the
    historical overlay is daily, so its last point is only yesterday's close.
    Returns None on any failure; the chart then just reuses the last close."""
    import requests
    try:
        r = requests.get(
            f"https://data.alpaca.markets/v2/stocks/{symbol}/trades/latest",
            params={"feed": "iex"},
            headers={"APCA-API-KEY-ID": api_key or config.ALPACA_API_KEY,
                     "APCA-API-SECRET-KEY": secret_key or config.ALPACA_SECRET_KEY},
            timeout=8)
        r.raise_for_status()
        return float(r.json()["trade"]["p"])
    except Exception:
        return None
