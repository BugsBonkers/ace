"""
Stage 3: The paper-trading loop.

Runs the 6-month momentum strategy once per invocation (scheduled daily on
weekdays shortly after market open):

    long signal  + no position  -> buy (market order, notional sizing)
    flat signal  + position     -> sell everything

Test without ordering:   python -m app.trader --dry-run
Live paper run:          python -m app.trader

HARD SAFETY RAILS (do not remove):
- Paper-vs-live is decided PER ACCOUNT (see run()): the primary account follows
  ALPACA_PAPER in .env, and a live account can only exist if it was added through
  the typed 'GO LIVE' confirmation. Nothing goes live by config accident.
- Deploys at most ALLOCATION of account equity.
- Every decision is appended to reports/trade_log.jsonl for audit + the AI
  analyst to study.
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from alpaca.trading.requests import MarketOrderRequest
from alpaca.trading.enums import OrderSide, TimeInForce

from app import alpaca_client, config
from app.backtest import fetch_daily_bars

# ---- settings ----
# WHICH strategy runs comes from app.strategy (dashboard / ACE selectable).
ALLOCATION = 0.95            # max fraction of equity deployed, total
FETCH_CALENDAR_DAYS = 600    # history to fetch (enough for 250d SMA)

TRADE_LOG = Path(__file__).resolve().parent.parent / "reports" / "trade_log.jsonl"
PAUSE_FLAG = Path(__file__).resolve().parent.parent / "reports" / "trading_paused.json"
EQUITY_STATE = Path(__file__).resolve().parent.parent / "reports" / "equity_state.json"
ROTATION_STATE = Path(__file__).resolve().parent.parent / "reports" / "rotation_state.json"

# ---- circuit breaker limits ----
DAILY_LOSS_LIMIT = 0.03      # auto-pause if down >3% vs prior close
MAX_DRAWDOWN_LIMIT = 0.15    # auto-pause if down >15% from all-time high-water


# ---- kill switch (indefinite or timed) ----

def pause_info() -> dict | None:
    """Current pause state, or None. Auto-expires timed pauses."""
    if not PAUSE_FLAG.exists():
        return None
    try:
        info = json.loads(PAUSE_FLAG.read_text(encoding="utf-8"))
    except Exception:
        info = {}
    resume_at = info.get("resume_at")
    if resume_at:
        try:
            when = datetime.fromisoformat(resume_at.replace("Z", "+00:00"))
            if datetime.now(timezone.utc) >= when:
                PAUSE_FLAG.unlink(missing_ok=True)  # timed pause elapsed
                return None
        except (ValueError, TypeError):
            pass  # malformed/naive timestamp -> treat as indefinite (never crash)
    return info


def is_paused() -> bool:
    return pause_info() is not None


def pause(reason: str = "", until: str | None = None) -> None:
    """Pause trading. `until` = ISO-8601 UTC time to auto-resume; None = until
    the owner resumes manually. Circuit-breaker pauses are always indefinite."""
    payload = {"at": datetime.now(timezone.utc).isoformat(), "reason": reason}
    if until:
        payload["resume_at"] = until
    PAUSE_FLAG.parent.mkdir(exist_ok=True)
    PAUSE_FLAG.write_text(json.dumps(payload), encoding="utf-8")


def resume() -> None:
    PAUSE_FLAG.unlink(missing_ok=True)


def _equity_state_path(acct_id: str) -> Path:
    """Per-account high-water state. Primary keeps the original filename so
    its existing drawdown history carries over."""
    if acct_id == "primary":
        return EQUITY_STATE
    return EQUITY_STATE.with_name(f"equity_state_{acct_id}.json")


def _rotation_state_path(acct_id: str) -> Path:
    if acct_id == "primary":
        return ROTATION_STATE
    return ROTATION_STATE.with_name(f"rotation_state_{acct_id}.json")


def _check_circuit_breaker(equity: float, last_equity: float,
                           acct_id: str = "primary") -> str | None:
    """Returns a reason string if trading should auto-pause, else None."""
    if last_equity > 0:
        daily = (equity - last_equity) / last_equity
        if daily <= -DAILY_LOSS_LIMIT:
            return (f"daily loss {daily * 100:.1f}% breached "
                    f"-{DAILY_LOSS_LIMIT * 100:.0f}% limit")

    path = _equity_state_path(acct_id)
    state = {"high_water": equity}
    if path.exists():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            state = {"high_water": equity}  # corrupt/truncated -> reset, don't crash
    high_water = max(state.get("high_water", equity), equity)
    if high_water > 0 and equity < high_water * (1 - MAX_DRAWDOWN_LIMIT):
        dd = (equity / high_water - 1) * 100
        return (f"drawdown {dd:.1f}% from high-water ${high_water:,.0f} "
                f"breached -{MAX_DRAWDOWN_LIMIT * 100:.0f}% limit")

    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"high_water": high_water}), encoding="utf-8")
    return None


def _try_sms(message: str, title: str = "ACE", tags=None, priority=None) -> None:
    try:
        from app import notify
        notify.send_alert(message, title=title, tags=tags, priority=priority)
    except Exception:
        pass  # alerts must never break the trading loop


def log_decision(entry: dict) -> None:
    TRADE_LOG.parent.mkdir(exist_ok=True)
    entry["at"] = datetime.now(timezone.utc).isoformat()
    with TRADE_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, default=str) + "\n")


def signal_for(symbol: str, cfg: dict) -> tuple[bool, dict]:
    """Compute the active strategy's long/flat signal for one symbol.

    Also captures the market context at decision time — this rides along in
    the trade log so nightly post-mortems know what regime the trade was
    made in, instead of guessing after the fact.
    """
    from datetime import timedelta
    from app import strategy as strat
    start = (datetime.now(timezone.utc)
             - timedelta(days=FETCH_CALENDAR_DAYS)).date().isoformat()
    bars = fetch_daily_bars(symbol, start)
    is_long = strat.compute_signal(bars, cfg["strategy"], cfg["params"])

    close = bars["close"]
    latest = float(close.iloc[-1])
    context = {"latest_close": latest,
               "strategy": cfg["strategy"], "params": cfg["params"]}
    if len(close) >= 21:
        context["ret_20d_pct"] = round((latest / float(close.iloc[-21]) - 1) * 100, 2)
        daily = close.pct_change().dropna().tail(20)
        context["vol_20d_ann_pct"] = round(float(daily.std()) * (252 ** 0.5) * 100, 1)
    high = float(close.tail(252).max())
    context["from_52w_high_pct"] = round((latest / high - 1) * 100, 2)
    return is_long, context


# ---- rotation (multi-position, monthly rebalance) ----

def _et_month() -> str:
    """Current calendar month in US market time, e.g. '2026-07'. Used to gate
    the monthly rebalance so the live picks match the backtest's cadence."""
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m")


def _trailing_return(symbol: str, lookback: int) -> float | None:
    """Trailing total return over `lookback` trading days, or None if short."""
    from datetime import timedelta
    start = (datetime.now(timezone.utc)
             - timedelta(days=FETCH_CALENDAR_DAYS)).date().isoformat()
    bars = fetch_daily_bars(symbol, start)
    close = bars["close"]
    if len(close) <= lookback:
        return None
    return float(close.iloc[-1]) / float(close.iloc[-1 - lookback]) - 1.0


def rotation_targets(active: dict) -> tuple[dict, dict]:
    """Rank the fixed universe by trailing return, take the top-N, apply the
    absolute-momentum filter (a pick must beat cash), route failed/empty slots
    to the defensive asset. Returns (weights {symbol: weight}, all_returns)."""
    from app import strategy as strat
    rc = strat.rotation_config()
    p = active["params"]
    lb, top_n, absf = p["lookback"], p["top_n"], bool(p["abs_filter"])
    defensive = rc["defensive"]

    rets = {}
    for sym in rc["universe"]:
        try:
            r = _trailing_return(sym, lb)
        except Exception as e:
            print(f"  rotation: {sym} data error ({e}) — skipping")
            r = None
        if r is not None:
            rets[sym] = r

    ranked = sorted(rets.items(), key=lambda kv: kv[1], reverse=True)
    picks = ranked[:top_n]
    slot_w = 1.0 / top_n
    weights: dict[str, float] = {}
    for sym, r in picks:
        dest = defensive if (absf and r <= 0) else sym
        weights[dest] = round(weights.get(dest, 0.0) + slot_w, 6)
    # Any slots with no data at all also fall to the defensive leg.
    missing = top_n - len(picks)
    if missing > 0:
        weights[defensive] = round(weights.get(defensive, 0.0) + slot_w * missing, 6)
    return weights, rets


def _load_rotation_state(acct_id: str = "primary") -> dict | None:
    path = _rotation_state_path(acct_id)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def _save_rotation_state(state: dict, acct_id: str = "primary") -> None:
    path = _rotation_state_path(acct_id)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(state, indent=1), encoding="utf-8")


def run_rotation(client, active: dict, equity: float, dry_run: bool,
                 acct_id: str = "primary") -> None:
    """Multi-position monthly rotation. Targets are locked per calendar month so
    the live cadence matches the backtest; membership changes drive the trades."""
    month = _et_month()
    stored = _load_rotation_state(acct_id)
    reuse = bool(stored) and stored.get("month") == month

    if reuse:
        weights = {k: float(v) for k, v in stored["weights"].items()}
        rets = stored.get("rets", {})
        print(f"Rotation: monthly targets for {month} already set — holding "
              f"(no rebalance until next month).")
    else:
        weights, rets = rotation_targets(active)
        # Data-quality guard: a broad market-data outage on rebalance day would
        # leave `rets` empty/thin, and rotation_targets routes empty slots into
        # the defensive leg — that would dump the whole portfolio into bonds and
        # LOCK it there for the month. Refuse to rebalance on thin data instead.
        from app import strategy as _strat
        _uni = len(_strat.rotation_config()["universe"])
        _need = max(active["params"]["top_n"], (_uni + 1) // 2)
        _have = len(rets)
        if _have < _need:
            if stored and stored.get("weights"):
                weights = {k: float(v) for k, v in stored["weights"].items()}
                rets = stored.get("rets", {})
                print(f"Rotation: market data too thin ({_have}/{_uni}) for a "
                      f"reliable rebalance — HOLDING last month's targets, will "
                      f"retry next run.")
                _try_sms("Rotation rebalance skipped: market data was too thin to "
                         "trust. Holding last month's targets; will retry on the "
                         "next run.", title="Rotation Held", tags=["warning"],
                         priority=3)
            else:
                print(f"Rotation: market data too thin ({_have}/{_uni}) and no "
                      f"prior targets — skipping this run.")
                log_decision({"action": "SKIPPED", "account": acct_id,
                              "reason": "insufficient rotation data"})
                return
        else:
            print(f"Rotation: new monthly rebalance for {month}.")
            if not dry_run:
                _save_rotation_state({"month": month, "weights": weights,
                                      "rets": rets,
                                      "at": datetime.now(timezone.utc).isoformat()},
                                     acct_id)

    ranked = sorted(rets.items(), key=lambda kv: kv[1], reverse=True)
    print("  ranking (trailing return): "
          + ", ".join(f"{s} {r*100:+.1f}%" for s, r in ranked))
    print("  targets: "
          + ", ".join(f"{s} {w*100:.0f}%" for s, w in weights.items()) + "\n")

    positions = {p.symbol: p for p in client.get_all_positions()}
    try:
        open_syms = {o["symbol"] for o in alpaca_client.get_open_orders(client)}
    except Exception as e:
        print(f"  (could not fetch open orders: {e}) — proceeding without the "
              f"double-buy guard this run")
        open_syms = set()

    # 1) Sell anything held that isn't a current target.
    for held_sym in list(positions):
        if held_sym not in weights:
            action = {"action": "SELL_ALL", "symbol": held_sym,
                      "qty": positions[held_sym].qty,
                      "signal": {"reason": "dropped out of rotation targets"},
                      "strategy": "rotation", "account": acct_id,
                      "dry_run": dry_run}
            if not dry_run:
                client.close_position(held_sym)
            log_decision(action)
            print(f"{held_sym}: out of rotation -> SELL all"
                  + (" (dry run)" if dry_run else ""))

    # 2) Buy each target we don't yet hold, at its equal-weight notional.
    #    Names already held are left in place until they leave the target set
    #    (monthly membership rebalance; intra-hold drift is accepted).
    for sym, w in weights.items():
        notional = round(equity * ALLOCATION * w, 2)
        if sym in positions:
            print(f"{sym}: already held (target {w*100:.0f}%) -> hold")
            log_decision({"action": "HOLD", "symbol": sym, "target_weight": w,
                          "in_position": True, "strategy": "rotation",
                          "account": acct_id, "dry_run": dry_run})
            continue
        if sym in open_syms:
            # A prior order for this name is still in flight — don't stack another.
            print(f"{sym}: order already pending -> skip (avoid double-buy)")
            log_decision({"action": "SKIP_PENDING", "symbol": sym,
                          "strategy": "rotation", "account": acct_id,
                          "dry_run": dry_run})
            continue
        action = {"action": "BUY", "symbol": sym, "notional": notional,
                  "signal": {"target_weight": w,
                             "trailing_return_pct": round(rets.get(sym, 0.0) * 100, 2)},
                  "strategy": "rotation", "account": acct_id,
                  "dry_run": dry_run}
        if not dry_run:
            order = client.submit_order(MarketOrderRequest(
                symbol=sym, notional=notional,
                side=OrderSide.BUY, time_in_force=TimeInForce.DAY))
            action["order_id"] = str(order.id)
        log_decision(action)
        print(f"{sym}: new target {w*100:.0f}% -> BUY ${notional:,.2f}"
              + (" (dry run, no order placed)" if dry_run else ""))

    print("\nDone. Decisions logged to reports/trade_log.jsonl")


def run(dry_run: bool) -> None:
    # ---- safety rails ----
    # Paper-vs-live is now decided PER ACCOUNT (a live account can only exist
    # if it was added through the typed 'GO LIVE' confirmation). The primary
    # (.env) account still follows ALPACA_PAPER, so it stays paper unless the
    # .env file is deliberately changed. The kill switch below halts ALL
    # accounts, live included.
    if is_paused() and not dry_run:
        log_decision({"action": "SKIPPED", "reason": "kill switch engaged"})
        print("Trading is PAUSED (kill switch). Resume from the dashboard.")
        return

    from app import accounts as acct_reg
    for acct in acct_reg.load_accounts():
        # Re-check the pause flag before each account so that if one account
        # trips the circuit breaker mid-run, the remaining accounts halt
        # immediately — not just on the next scheduled run.
        if is_paused() and not dry_run:
            print("Trading paused mid-run (kill switch / circuit breaker) — "
                  "stopping remaining accounts.")
            break
        if not acct.get("enabled", True):
            print(f"{acct.get('name', acct['id'])}: disabled — skipping")
            continue
        live = acct_reg.is_live(acct)
        tag = "  ⚠ LIVE — REAL MONEY" if live else "  (paper)"
        print(f"\n===== {acct.get('name', acct['id'])} [{acct['id']}]{tag} =====")
        if live and not dry_run:
            log_decision({"action": "LIVE_RUN", "account": acct["id"],
                          "name": acct.get("name")})
        try:
            run_account(acct, dry_run)
        except SystemExit:
            raise
        except Exception as e:
            # One account's failure must never block the others' trading.
            log_decision({"action": "ERROR", "account": acct["id"],
                          "reason": str(e)})
            _try_sms(f"Trading run FAILED for account "
                     f"'{acct.get('name', acct['id'])}':\n{e}",
                     title="Trader Error", tags=["warning"], priority=4)
            print(f"FAILED: {e}")


def run_account(acct: dict, dry_run: bool) -> None:
    """One account's full trading pass: its own broker client, its own
    strategy, its own circuit-breaker state. paper=True is enforced inside
    accounts.client_for regardless of anything else."""
    from app import accounts as acct_reg
    client = acct_reg.client_for(acct)
    clock = client.get_clock()
    if not clock.is_open and not dry_run:
        log_decision({"action": "SKIPPED", "account": acct["id"],
                      "reason": "market closed"})
        print("Market is closed (holiday/weekend?). No action.")
        return

    account = client.get_account()
    equity = float(account.equity)

    # ---- automatic circuit breaker (per-account state, global pause) ----
    breaker = _check_circuit_breaker(equity, float(account.last_equity), acct["id"])
    if breaker:
        breaker = f"[{acct.get('name', acct['id'])}] {breaker}"
        if not dry_run:
            pause(reason=f"CIRCUIT BREAKER: {breaker}")  # pauses ALL accounts — safest
            log_decision({"action": "CIRCUIT_BREAKER", "account": acct["id"],
                          "reason": breaker})
            _try_sms(f"Trading auto-paused by the safety circuit breaker.\n\n"
                     f"Reason: {breaker}\n\n"
                     f"No more trades until you review and resume from the "
                     f"dashboard.",
                     title="🛑 Circuit Breaker Tripped",
                     tags=["rotating_light"], priority=5)
        print(f"CIRCUIT BREAKER {'(dry run) ' if dry_run else ''}-> {breaker}")
        if not dry_run:
            return

    # Which strategy THIS account runs: primary follows the dashboard
    # selector; added accounts carry their own stored config.
    active = acct_reg.strategy_for(acct)

    # Multi-position rotation has its own execution path (monthly rebalance,
    # several positions at once). Everything above — safety rails, circuit
    # breaker, kill switch — still applied.
    if active["strategy"] == "rotation":
        print(f"{'DRY RUN — ' if dry_run else ''}strategy: rotation "
              f"{active['params']}  (equity ${equity:,.2f})\n")
        run_rotation(client, active, equity, dry_run, acct["id"])
        return

    symbols = active["symbols"]
    positions = {p.symbol: p for p in client.get_all_positions()}
    try:
        open_syms = {o["symbol"] for o in alpaca_client.get_open_orders(client)}
    except Exception as e:
        print(f"  (could not fetch open orders: {e}) — proceeding without the "
              f"double-buy guard this run")
        open_syms = set()
    per_symbol_budget = round(equity * ALLOCATION / len(symbols), 2)

    print(f"{'DRY RUN — ' if dry_run else ''}strategy: {active['strategy']} "
          f"{active['params']} on {','.join(symbols)}")
    print(f"equity ${equity:,.2f}, budget/symbol ${per_symbol_budget:,.2f}\n")

    # Sell anything held that the active config no longer trades (e.g. after
    # a symbol change) so stale positions don't linger unmanaged.
    for held_sym in list(positions):
        if held_sym not in symbols:
            action = {"action": "SELL_ALL", "symbol": held_sym,
                      "qty": positions[held_sym].qty,
                      "signal": {"reason": "symbol removed from active strategy"},
                      "account": acct["id"], "dry_run": dry_run}
            if not dry_run:
                client.close_position(held_sym)
            log_decision(action)
            print(f"{held_sym}: no longer in strategy -> SELL all"
                  + (" (dry run)" if dry_run else ""))

    for symbol in symbols:
        is_long, detail = signal_for(symbol, active)
        held = symbol in positions
        print(f"{symbol}: signal={'LONG' if is_long else 'FLAT'} "
              f"held={'yes' if held else 'no'} "
              f"(close {detail['latest_close']:.2f})")

        if is_long and not held and symbol in open_syms:
            # A prior buy for this name is still in flight — don't stack another.
            print("  -> order already pending, skip (avoid double-buy)")
            log_decision({"action": "SKIP_PENDING", "symbol": symbol,
                          "account": acct["id"], "dry_run": dry_run})
            continue

        if is_long and not held:
            action = {"action": "BUY", "symbol": symbol,
                      "notional": per_symbol_budget, "signal": detail,
                      "account": acct["id"], "dry_run": dry_run}
            if not dry_run:
                order = client.submit_order(MarketOrderRequest(
                    symbol=symbol,
                    notional=per_symbol_budget,
                    side=OrderSide.BUY,
                    time_in_force=TimeInForce.DAY,
                ))
                action["order_id"] = str(order.id)
            log_decision(action)
            print(f"  -> BUY ${per_symbol_budget:,.2f} of {symbol}"
                  + (" (dry run, no order placed)" if dry_run else ""))

        elif not is_long and held:
            action = {"action": "SELL_ALL", "symbol": symbol,
                      "qty": positions[symbol].qty, "signal": detail,
                      "account": acct["id"], "dry_run": dry_run}
            if not dry_run:
                client.close_position(symbol)
            log_decision(action)
            print(f"  -> SELL all {positions[symbol].qty} {symbol}"
                  + (" (dry run, no order placed)" if dry_run else ""))

        else:
            log_decision({"action": "HOLD", "symbol": symbol,
                          "in_position": held, "signal": detail,
                          "account": acct["id"], "dry_run": dry_run})
            print("  -> no change")

    print("\nDone. Decisions logged to reports/trade_log.jsonl")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true",
                   help="compute signals and print decisions without placing orders")
    args = p.parse_args()
    run(dry_run=args.dry_run)
