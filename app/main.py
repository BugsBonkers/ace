"""
Main server entry point.
Run with: python serve.py   (NOT `uvicorn --host 0.0.0.0`)

serve.py binds ONLY to the Tailscale interface, so the dashboard is reachable
over the tailnet (your phone, your other devices) but not from the local
network. 0.0.0.0 would expose it to anyone on the same wifi/LAN — real money
lives behind this, so we don't do that.
"""
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import alpaca_client, analyst, chat, config, heartbeat, strategy, trader

app = FastAPI(title="ACE")

# Semantic version, shown on the dashboard so you can confirm the running
# server is the latest code (and how big the last change was):
#   MAJOR = a milestone you're proud of   (1 = real, deployed, champion-confirmed)
#   MINOR = a new feature or UI update
#   PATCH = a fix / embarrassing bug
BUILD_ID = "1.12.0"


# ---------------------------------------------------------------------------
# Feature detection.
#
# This is ONE codebase that ships in two shapes:
#   * the full build     — research engines (evolver + gp) included
#   * the consumer build — engines stripped out, everything else identical
#
# Nothing is hand-forked. The dashboard asks /api/features on load and hides
# whatever this particular install can't do, so the two builds physically
# cannot drift apart: there is only one main.py, one app.js, one index.html.
# ---------------------------------------------------------------------------
def _has_research() -> bool:
    """True only if the research engine modules are actually on disk."""
    import importlib.util
    try:
        return all(importlib.util.find_spec(f"app.{m}") is not None
                   for m in ("evolver", "gp"))
    except Exception:
        return False


def _has_ai() -> bool:
    """True once an Anthropic API key is configured in .env — this is what
    unlocks the Analyst and Chat tabs."""
    return bool(getattr(config, "ANTHROPIC_API_KEY", ""))


AI_DISABLED_MSG = (
    "This feature needs a Claude API key. Add ANTHROPIC_API_KEY=sk-ant-... to "
    "the .env file in your TradingServer folder, then restart the server."
)


@app.get("/api/features")
def features():
    """What this install can do. The dashboard uses this to show/hide tabs.

    Capabilities only — no branding. The product name and the signature are
    fixed in the templates and are deliberately not settable from .env, from
    this endpoint, or from anywhere else."""
    return {"research": _has_research(), "ai": _has_ai(), "build": BUILD_ID}


# ---------------------------------------------------------------------------
# New-device watch: push the phone the FIRST time a given device opens the
# dashboard. The server binds to the tailnet only (see serve.py), so every
# client IP here is a device on your Tailscale network — a *new* one means
# something you haven't seen before is on the dashboard. Known IPs are
# remembered in memory/known_devices.json (delete that file to reset). Ships
# with the code, so it works on any copy with an ntfy topic set — no extra setup.
# ---------------------------------------------------------------------------
import json as _json
import threading as _threading
import time as _time
from pathlib import Path as _Path

_KNOWN_DEVICES = _Path(__file__).resolve().parent.parent / "memory" / "known_devices.json"
_known_lock = _threading.Lock()
# Devices that first appear in the first couple minutes after startup are treated
# as YOUR OWN reconnecting after a restart — recorded silently, never alerted.
# Only a new device that shows up well after startup pings the phone.
_server_start = _time.monotonic()
_BASELINE_GRACE_SEC = 120


def _load_known_devices() -> set:
    try:
        return set(_json.loads(_KNOWN_DEVICES.read_text()))
    except Exception:
        return set()


_known_devices = _load_known_devices()


def _save_known_devices():
    try:
        _KNOWN_DEVICES.parent.mkdir(exist_ok=True)
        _KNOWN_DEVICES.write_text(_json.dumps(sorted(_known_devices)))
    except Exception:
        pass


def _alert_new_device(ip: str):
    try:
        from app import notify
        notify.send_alert(
            f"A new device just opened the ACE dashboard.\n"
            f"Tailscale address: {ip}\n"
            "If this was you (new phone or browser), ignore it. If not, someone "
            "you don't recognize is on your tailnet.",
            title="ACE — new device", tags=["eyes"], priority=4)
    except Exception:
        pass


@app.middleware("http")
async def _track_devices(request, call_next):
    client = request.client
    ip = client.host if client else None
    # Skip the machine itself (local-only fallback mode / internal calls).
    if ip and ip not in ("127.0.0.1", "::1", "localhost"):
        is_new = False
        with _known_lock:
            if ip not in _known_devices:
                _known_devices.add(ip)
                _save_known_devices()
                is_new = True
        if is_new and (_time.monotonic() - _server_start) > _BASELINE_GRACE_SEC:
            # Only alert for a device that appears well AFTER startup — your own
            # devices reconnecting right after a restart are baselined silently.
            # Push off-thread so the blocking ntfy POST never stalls the request.
            _threading.Thread(target=_alert_new_device, args=(ip,),
                              daemon=True).start()
    return await call_next(request)


@app.on_event("startup")
def _start_heartbeat():
    """Begin the outbound dead-man's-switch heartbeat if HEALTHCHECK_URL is set.
    While the server runs, it pings healthchecks.io; if the machine dies, the
    pings stop and healthchecks.io alerts the phone from outside."""
    print(f"=== ACE server starting — build {BUILD_ID} ===")
    try:
        if heartbeat.start_background():
            print("Heartbeat started (healthchecks.io dead-man's-switch).")
    except Exception as e:
        print(f"Heartbeat did not start: {e}")


@app.get("/api/status")
def status():
    """Simple health check - lets the dashboard confirm the server is alive."""
    return {"ok": True, "build": BUILD_ID}


@app.get("/api/clock")
def market_clock():
    try:
        return alpaca_client.get_market_clock()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not reach Alpaca: {e}")


def _acct_client(account: str | None):
    """Resolve an ?account= query param to (record, broker client).
    None/'primary' -> (None, None): callers fall through to the default
    .env-keyed client, exactly the pre-multi-account behavior."""
    if not account or account == "primary":
        return None, None
    from app import accounts as accounts_reg
    a = accounts_reg.get_account(account)
    if not a:
        raise HTTPException(status_code=404, detail=f"unknown account '{account}'")
    return a, accounts_reg.client_for(a)


@app.get("/api/account")
def account(account: str | None = None):
    try:
        acct, client = _acct_client(account)
        paper = config.ALPACA_PAPER
        key, secret = ("", "")
        if acct is not None:
            from app import accounts as accounts_reg
            paper = not accounts_reg.is_live(acct)
            key, secret = accounts_reg.credentials(acct)
        summary = alpaca_client.get_account_summary(client=client, is_paper=paper)
        # Alpaca's `last_equity` (prior-day close) is flaky on paper accounts and
        # sometimes comes back as 0, which breaks the day-change ticker. When it
        # does, compute the baseline ourselves from the DAILY history: the most
        # recent daily close dated strictly before today = the real prior close.
        # (Falls back to today's opening equity only if there's no prior day at
        # all, i.e. a brand-new account.)
        if not summary.get("last_equity") or summary["last_equity"] <= 0:
            base = None
            try:
                from zoneinfo import ZoneInfo
                et = ZoneInfo("America/New_York")
                today = datetime.now(et).date()
                hist = alpaca_client.get_portfolio_history(
                    period="1M", timeframe="1D", client=client,
                    api_key=key, secret_key=secret, paper=paper)
                ts = hist.get("timestamp") or []
                eq = hist.get("equity") or []
                for t, e in zip(ts, eq):
                    if not e or e <= 0:
                        continue
                    d = datetime.fromtimestamp(t, timezone.utc).astimezone(et).date()
                    if d < today:
                        base = float(e)   # keep the latest close before today
                if base is None:
                    opens = [e for e in eq if e and e > 0]
                    if opens:
                        base = float(opens[0])
            except Exception:
                pass
            if base and base > 0:
                summary["last_equity"] = base
                summary["day_base"] = "computed-prior-close"
        return summary
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not reach Alpaca: {e}")


@app.get("/api/accounts")
def accounts_list():
    """All trading accounts (keys masked) for the dashboard switcher."""
    from app import accounts as accounts_reg
    from app import strategy as strat
    out = []
    for m in accounts_reg.masked_list():
        cfg = (accounts_reg.strategy_for(accounts_reg.get_account(m["id"]))
               if m["id"] else None)
        m["strategy_effective"] = cfg["strategy"] if cfg else None
        m["strategy_label"] = (strat.AVAILABLE.get(cfg["strategy"], {}).get("label")
                               if cfg else None)
        m["params_effective"] = cfg["params"] if cfg else None
        out.append(m)
    return out


class NewAccount(BaseModel):
    name: str = ""
    api_key: str
    secret_key: str
    strategy: str
    params: dict | None = None
    mode: str = "paper"          # 'paper' or 'live'
    live_confirm: str = ""       # must equal 'GO LIVE' when mode == 'live'


@app.post("/api/accounts")
def accounts_add(body: NewAccount):
    """Add a trading account. Paper by default; a live (real-money) account
    requires mode='live' AND live_confirm='GO LIVE'."""
    from app import accounts as accounts_reg
    try:
        return accounts_reg.add_account(body.name, body.api_key,
                                        body.secret_key, body.strategy,
                                        body.params, mode=body.mode,
                                        live_confirm=body.live_confirm)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/accounts/{acct_id}")
def accounts_remove(acct_id: str):
    from app import accounts as accounts_reg
    try:
        accounts_reg.remove_account(acct_id)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class AccountStrategy(BaseModel):
    strategy: str
    params: dict | None = None


@app.post("/api/accounts/{acct_id}/strategy")
def accounts_set_strategy(acct_id: str, body: AccountStrategy):
    from app import accounts as accounts_reg
    try:
        return accounts_reg.set_strategy(acct_id, body.strategy, body.params)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class RenameAccount(BaseModel):
    name: str


@app.post("/api/accounts/{acct_id}/rename")
def accounts_rename(acct_id: str, body: RenameAccount):
    from app import accounts as accounts_reg
    try:
        return accounts_reg.rename_account(acct_id, body.name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class DeleteAccount(BaseModel):
    confirm_name: str


@app.post("/api/accounts/{acct_id}/delete")
def accounts_delete(acct_id: str, body: DeleteAccount):
    """Delete requires re-typing the exact account name (body.confirm_name).
    POST (not DELETE) so the confirmation text rides in the body."""
    from app import accounts as accounts_reg
    try:
        accounts_reg.remove_account(acct_id, body.confirm_name)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class Liquidate(BaseModel):
    confirm: str = ""


@app.post("/api/accounts/{acct_id}/liquidate")
def accounts_liquidate(acct_id: str, body: Liquidate):
    """PANIC BUTTON: sell ALL positions in this account right now AND pause
    trading so the strategy can't re-buy at the next run. Requires the caller
    to have typed the confirmation ('SELL ALL'). Deliberate manual action
    only — this is never automatic."""
    if body.confirm.strip().upper() not in ("SELL ALL", "LIQUIDATE"):
        raise HTTPException(status_code=400,
                            detail="confirmation required (type 'SELL ALL')")
    try:
        acct, client = _acct_client(acct_id)
        name = acct["name"] if acct else "Main"
        # 1) Pause first, so even if the sell is slow nothing re-buys.
        trader.pause(reason=f"manual liquidate of {name}")
        # 2) Close everything.
        result = alpaca_client.liquidate_all(client=client)
        trader.log_decision({"action": "MANUAL_LIQUIDATE", "account": acct_id,
                             "name": name, "result": result})
        try:
            from app import notify
            n = len(result.get("closed", []))
            errs = result.get("errors", [])
            notify.send_alert(
                f"Manual liquidation of '{name}': {n} position(s) sold. "
                f"Trading is now PAUSED — resume from the dashboard when ready."
                + (f"\nIssues: {'; '.join(errs)}" if errs else ""),
                title="Positions Liquidated", tags=["rotating_light"], priority=5)
        except Exception:
            pass
        return {"paused": True, **result}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Liquidation failed: {e}")


@app.get("/api/positions")
def positions(account: str | None = None):
    try:
        _, client = _acct_client(account)
        return alpaca_client.get_open_positions(client=client)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not reach Alpaca: {e}")


@app.get("/api/orders")
def orders(account: str | None = None):
    try:
        _, client = _acct_client(account)
        return alpaca_client.get_recent_orders(limit=500, client=client)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not reach Alpaca: {e}")


@app.get("/api/portfolio/history")
def portfolio_history(period: str = "3M", timeframe: str = "1D",
                      account: str | None = None):
    """Equity curve for the progress chart. period: 1M/3M/1A/all. timeframe: 1D/1H."""
    try:
        acct, client = _acct_client(account)
        key, secret = ("", "")
        paper = config.ALPACA_PAPER  # primary follows .env
        if acct is not None:
            from app import accounts as accounts_reg
            key, secret = accounts_reg.credentials(acct)
            paper = not accounts_reg.is_live(acct)
        res = alpaca_client.get_portfolio_history(
            period=period, timeframe=timeframe, client=client,
            api_key=key, secret_key=secret, paper=paper)

        ts, eq = res.get("timestamp") or [], res.get("equity") or []
        n = min(len(ts), len(eq))   # Alpaca can return uneven arrays at session
        ts, eq = ts[:n], eq[:n]     # edges; keep them aligned for the overlay

        # SPY overlay, ANCHORED to the account's first real money: the gray
        # line is None (absent) before the first point where equity > 0, then
        # starts at exactly that equity value on that date and tracks SPY
        # from there. The equity data itself is passed through UNTOUCHED —
        # the window renders exactly as Alpaca reports it.
        #
        # RE-ANCHORS on real deposits/withdrawals (via alpaca_client.get_cash_
        # flows): without this, a deposit just makes your real equity jump
        # while the gray line keeps compounding off the old, smaller base —
        # silently crediting the strategy for money you added yourself (and
        # symmetrically blaming it for money you withdrew). Each time a flow
        # is detected, that day's SPY-equivalent value gets bumped by the same
        # dollar amount and becomes the new anchor going forward, so market
        # moves and cash moves never get conflated.
        try:
            start_i, base = None, None
            for i, e in enumerate(eq):
                if e is not None and e > 1e-9:
                    start_i, base = i, float(e)
                    break
            if ts and start_i is not None:
                import pandas as pd
                from app.data import get_long_history
                spy = get_long_history("SPY", "2015-01-01")["close"]
                dates = [pd.Timestamp(datetime.fromtimestamp(t, timezone.utc).date())
                         for t in ts]
                spy_ff = spy.reindex(spy.index.union(dates)).ffill()

                flow_by_date = {}
                try:
                    for f in alpaca_client.get_cash_flows(
                            client=client, api_key=key, secret_key=secret,
                            paper=paper, after=dates[start_i].isoformat()):
                        flow_by_date[f["date"]] = flow_by_date.get(f["date"], 0.0) + f["amount"]
                except Exception:
                    pass   # a broken activities call must never break the chart

                seg_base, seg_first, spy_eq = None, None, []
                for i, d in enumerate(dates):
                    if i < start_i:
                        spy_eq.append(None)   # before the money existed
                        continue
                    v = spy_ff.get(d)
                    v = float(v) if v is not None and v == v else None
                    if v is None:
                        spy_eq.append(None)
                        continue
                    if seg_base is None:
                        seg_base, seg_first, value = base, v, base   # the anchor day itself
                    else:
                        value = seg_base * v / seg_first
                        flow = flow_by_date.get(d.date().isoformat(), 0.0)
                        if flow:
                            value += flow                # fold in today's deposit/withdrawal
                            seg_base, seg_first = value, v  # re-anchor from here forward
                    spy_eq.append(round(value, 2))
                res["spy_equity"] = spy_eq
                # Live SPY-equivalent for the chart's current "now" dot, using the
                # MOST RECENT anchor (base funding, or the last re-anchor from a
                # detected deposit/withdrawal) — so it stays correct after a flow.
                if seg_base and seg_first:
                    live_spy = alpaca_client.get_latest_price(
                        "SPY", api_key=key, secret_key=secret)
                    if live_spy:
                        res["spy_now"] = round(seg_base * live_spy / seg_first, 2)
        except Exception as e:
            res["spy_error"] = str(e)  # surfaced for debugging; never fatal
        return res
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not reach Alpaca: {e}")


@app.get("/api/analysis")
def analysis():
    """Latest AI analyst report (or a placeholder if none has run yet)."""
    if not _has_ai():
        return {"available": False, "status": AI_DISABLED_MSG}
    report = analyst.latest_report()
    return report or {"status": "no analysis yet — POST /api/analysis/run"}


@app.post("/api/analysis/run")
def analysis_run():
    """Trigger a fresh AI analyst run. Takes ~15-30s; costs a few cents."""
    if not _has_ai():
        raise HTTPException(status_code=503, detail=AI_DISABLED_MSG)
    try:
        return analyst.run_analysis()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Analyst run failed: {e}")


@app.get("/api/signal")
def todays_signal(account: str | None = None):
    """What the selected account's strategy says RIGHT NOW, with the why —
    which branch/condition triggered. Read-only; places no orders."""
    from app import accounts as accounts_reg
    acct = accounts_reg.get_account(account or "primary")
    if not acct:
        raise HTTPException(status_code=404, detail=f"unknown account '{account}'")
    cfg = accounts_reg.strategy_for(acct)
    try:
        if cfg["strategy"] == "rotation":
            stored = trader._load_rotation_state(acct["id"])
            month = trader._et_month()
            if stored and stored.get("month") == month:
                weights = stored.get("weights", {})
                rets = stored.get("rets", {})
                fresh = False
            else:
                weights, rets = trader.rotation_targets(cfg)
                fresh = True
            ranked = sorted(rets.items(), key=lambda kv: kv[1], reverse=True)
            return {"strategy": "rotation", "signal": "TARGETS", "month": month,
                    "computed_now": fresh, "targets": weights,
                    "ranking": [{"symbol": s, "trailing_pct": round(r * 100, 2)}
                                for s, r in ranked]}
        return strategy.signal_explain(cfg)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"signal computation failed: {e}")


@app.get("/api/trading/status")
def trading_status():
    info = trader.pause_info()
    return {"paused": info is not None, "info": info}


@app.post("/api/trading/pause")
def trading_pause():
    trader.pause(reason="dashboard")
    return {"paused": True}


@app.post("/api/trading/resume")
def trading_resume():
    trader.resume()
    return {"paused": False}


@app.get("/api/system")
def system_status():
    """Everything the owner needs to see what's happening, at a glance."""
    import json as _json
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parent.parent
    memory, reports = root / "memory", root / "reports"

    schedule = [
        {"time_et": "07:30", "days": "Mon-Fri", "job": "Pre-market news brief"},
        {"time_et": "08:30", "days": "Mon-Fri", "job": "Morning push to phone"},
        {"time_et": "09:45", "days": "Mon-Fri", "job": "Automated trade"},
        {"time_et": "18:00", "days": "Mon-Fri", "job": "Analyst + night brain"},
    ]

    def last_run(job: str):
        p = reports / f"{job}_runs.log"
        if not p.exists():
            return None
        try:
            tail = p.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-3:]
            return {"mtime": p.stat().st_mtime, "tail": tail}
        except Exception:
            return None

    notifs = []
    nf = memory / "notifications.jsonl"
    if nf.exists():
        for line in nf.read_text(encoding="utf-8").strip().splitlines()[-6:]:
            try:
                notifs.append(_json.loads(line))
            except Exception:
                pass

    skills = {}
    sf = memory / "skills.json"
    if sf.exists():
        try:
            s = _json.loads(sf.read_text(encoding="utf-8"))
            skills = {"mastered": s.get("mastered_count", 0),
                      "risk_control": s.get("risk_control_count", 0),
                      "tested": len(s.get("skills", []))}
        except Exception:
            pass

    research = {}
    hf = memory / "lab" / "hall_of_fame.json"
    ef = memory / "lab" / "evolver_state.json"
    if not _has_research():
        hf = ef = _Path("/nonexistent")   # consumer build: no engines, no block
    if hf.exists():
        try:
            h = _json.loads(hf.read_text(encoding="utf-8"))
            research["confirmed_champions"] = h.get("count", 0)
        except Exception:
            pass
    if ef.exists():
        try:
            e = _json.loads(ef.read_text(encoding="utf-8"))
            research["generation"] = e.get("generation", 0)
            research["genomes_evaluated"] = len(e.get("evaluated", {}))
        except Exception:
            pass

    def _safe(fn, default):
        try:
            return fn()
        except Exception:
            return default

    return {
        "server_time_utc": datetime.now(timezone.utc).isoformat(),
        "build": BUILD_ID,
        "schedule": schedule,
        "active_strategy": _safe(strategy.get_active, {}),
        "trading": {"paused": _safe(trader.is_paused, False),
                    "info": _safe(trader.pause_info, None)},
        "last_runs": {j: last_run(j) for j in
                      (("premarket", "morning", "trader", "analyst", "night")
                       + (("evolver",) if _has_research() else ()))},
        "heartbeat": _safe(heartbeat.status, None),
        "recent_notifications": notifs,
        "skills": skills,
        "research": research,
    }


@app.get("/api/research")
def research_view():
    """Merged leaderboard + champions from both engines (Evolver + GP)."""
    import json as _json
    from pathlib import Path as _Path
    if not _has_research():
        return {"available": False,
                "status": "This build doesn't include the research engines."}
    lab = _Path(__file__).resolve().parent.parent / "memory" / "lab"

    def load(name):
        p = lab / name
        if not p.exists():
            return None
        try:
            return _json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    evo, gp = load("hall_of_fame.json"), load("gp_hall.json")
    if not evo and not gp:
        return {"status": "no research yet — run the Evolver or GP"}

    champions, leaderboard = [], []
    evaluated, generation = 0, 0
    for h in (evo, gp):
        if not h:
            continue
        champions += h.get("champions", [])
        leaderboard += h.get("leaderboard", [])
        evaluated += h.get("genomes_evaluated", 0)
        generation = max(generation, h.get("generation", 0))
    champions.sort(key=lambda c: c.get("lockbox_p25", -99), reverse=True)
    leaderboard.sort(key=lambda g: min(g.get("sel_p25", -99), g.get("val_p25", -99)),
                     reverse=True)
    return {
        "updated_at": max((h.get("updated_at", "") for h in (evo, gp) if h), default=""),
        "generation": generation, "genomes_evaluated": evaluated,
        "count": len(champions),
        "champions": champions[:10], "leaderboard": leaderboard[:20],
    }


@app.get("/api/strategy")
def strategy_get():
    return {"active": strategy.get_active(), "available": strategy.AVAILABLE}


class StrategyChange(BaseModel):
    strategy: str
    params: dict = {}
    reason: str = ""


@app.post("/api/strategy")
def strategy_set(body: StrategyChange):
    try:
        return strategy.set_active(body.strategy, body.params,
                                   set_by="owner-dashboard",
                                   reason=body.reason or "dashboard change")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class ChatMessage(BaseModel):
    message: str


@app.get("/api/chat")
def chat_history():
    """Full saved conversation with the trading AI."""
    if not _has_ai():
        return {"available": False, "status": AI_DISABLED_MSG, "messages": []}
    return chat.get_history()


@app.post("/api/chat")
def chat_send(body: ChatMessage):
    """Send a message to the trading AI; returns its reply."""
    if not _has_ai():
        raise HTTPException(status_code=503, detail=AI_DISABLED_MSG)
    try:
        return chat.send(body.message)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Chat failed: {e}")


@app.post("/api/chat/clear")
def chat_clear():
    chat.clear_history()
    return {"ok": True}


# Serve the dashboard (index.html, style.css, app.js) at the root URL.
# This MUST be registered after the /api routes above, or it will swallow them.
#
# no-store: browsers (especially iOS homescreen web-apps) cache these files
# aggressively and can keep showing an old dashboard for a long time after a
# server update, even across restarts. The dashboard is tiny, so there's no
# real cost to always fetching fresh — this stops "why am I still seeing the
# old version" from recurring every time the dashboard changes.
class NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store, must-revalidate"
        return response


app.mount("/", NoCacheStaticFiles(
    directory=str(_Path(__file__).resolve().parent.parent / "static"),
    html=True), name="static")
