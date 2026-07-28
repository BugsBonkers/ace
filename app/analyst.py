"""
The AI briefer — "the Claude brain on the server."

REFRAMED: this is NOT a strategy critic. The strategies running here have
already passed a rigorous 3-way (train / validation / untouched-lockbox) split
with multiple-testing deflation and Monte Carlo — grading them or second-
guessing them is not this component's job and just produces blind, repetitive
noise. Instead this writes a short, aware, plain-English BRIEFING on what the
money is actually doing right now and whether anything needs the owner's eyes.

It is fed: each account's live state + strategy + current signal, a market
read, recent notifications, the deployed strategies' known validated facts,
and the PREVIOUS briefing (so it reports what CHANGED, not the same thing daily).

Never places trades. Reads, interprets, briefs.

Run manually:   python -m app.analyst
Via API:        POST /api/analysis/run   (then GET /api/analysis)
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from anthropic import Anthropic

from app import alpaca_client, config

REPORTS_DIR = Path(__file__).resolve().parent.parent / "reports"
MEMORY = Path(__file__).resolve().parent.parent / "memory"

SYSTEM_PROMPT = """\
You are the resident portfolio briefer for the owner's automated trading
system, "ACE". You are NOT a strategy critic or grader.

CONTEXT YOU MUST ASSUME AS SETTLED: every strategy running here has already
passed a rigorous, multi-stage OUT-OF-SAMPLE validation — a three-way
train/validation/untouched-lockbox split, multiple-testing deflation, and
Monte Carlo stress. That vetting is done by a separate research pipeline and
is NOT your job. So do NOT re-argue whether a strategy is good, do NOT warn
about overfitting or "small sample," do NOT suggest "more research" or
backtests, and do NOT grade or rank the strategies. Treat the strategy
selection as final and correct. Your value is telling the owner what is
happening, not whether the plan is wise.

YOUR JOB: a short, specific, plain-English briefing on what the money is doing
right now and whether anything needs attention. Reference the real numbers you
are given. Write exactly these sections:

## What changed since the last briefing
If a previous briefing is provided, report only genuinely NEW events since it:
a rebalance, a strategy signal flipping long/flat, new orders, a notable
drawdown move, a circuit-breaker or pause, an account going quiet or erroring.
If nothing material changed, say so in one line — never invent or pad activity.

## Where things stand
Per account: equity, today's move, current holdings, and the strategy it runs
with its current stance in one plain sentence.

## Market read
A brief, factual read of the current regime from the signals provided (trend,
volatility, breadth) and what stance that implies for the deployed strategies.
No predictions, no hot takes.

## Needs your attention
ONLY real operational items: a tripped breaker, stale/failed data, an account
erroring, an unusual drawdown, or a LIVE (real-money) account you might have
forgotten is running. If none, write exactly: "Nothing — system nominal."

RULES:
- Never recommend real-money actions or position changes; execution is
  automated and deterministic.
- Do NOT repeat unchanged observations from the previous briefing. Brevity
  beats completeness. Under ~400 words total.
- No hype, no filler, no re-explaining strategy theory. If a number isn't in
  the data, don't guess it.
"""

# Static facts so the briefer is never "blind" about what's deployed. These
# describe the validation pedigree so it doesn't reflexively question strategies.
DEPLOYED_STRATEGY_FACTS = {
    "gp_champion": (
        "Machine-invented rule, FROZEN. Long SPY when any of: uptrend+calm "
        "vol, breadth rising, near 52-wk high, RSI<28 dip, or tech>utilities; "
        "else cash. Confirmed on the untouched 18-month lockbox (CAGR ~27%, "
        "Sharpe ~1.69 vs SPY ~0.97) AND held up on the unseen 2000-04 crash "
        "and on other assets it was never fitted to. Validation is DONE."),
    "rotation": (
        "Dual-momentum rotation across 9 ETFs, monthly rebalance, defensive "
        "Treasuries leg. Based on the momentum factor — one of the most "
        "independently replicated findings in finance (a century of data, "
        "many countries/assets). Not a mined rule; a pedigreed factor."),
    "momentum": "Time-series momentum on price. Well-established trend factor.",
    "sma": "Moving-average trend filter. Classic, well-understood.",
    "rsi": "RSI mean-reversion. Standard oversold-dip rule.",
}


def _market_read() -> dict:
    """A compact, factual regime snapshot from cached SPY data — no API cost."""
    try:
        from app.data import get_long_history
        import numpy as np
        spy = get_long_history("SPY", "2023-01-01")["close"]
        last = float(spy.iloc[-1])
        out = {"spy_close": round(last, 2)}
        if len(spy) > 21:
            out["spy_1mo_pct"] = round((last / float(spy.iloc[-21]) - 1) * 100, 2)
        if len(spy) > 200:
            out["above_200d_avg"] = bool(last > float(spy.rolling(200).mean().iloc[-1]))
        if len(spy) > 20:
            vol = float(spy.pct_change().rolling(20).std().iloc[-1]) * (252 ** 0.5) * 100
            out["spy_vol20_ann_pct"] = round(vol, 1)
        return out
    except Exception as e:
        return {"unavailable": str(e)}


def _account_signal(cfg: dict, acct_id: str) -> str:
    """One-line current stance for an account's strategy."""
    try:
        from app import strategy as strat, trader
        if cfg["strategy"] == "rotation":
            stored = trader._load_rotation_state(acct_id)
            if stored and stored.get("month") == trader._et_month():
                w = stored.get("weights", {})
                return "holding " + ", ".join(f"{s} {round(v*100)}%" for s, v in w.items())
            return "targets recompute at next monthly rebalance"
        d = strat.signal_explain(cfg)
        if d.get("branches"):
            on = [k for k, v in d["branches"].items() if v]
            return f"{d['signal']} (" + ("; ".join(on) if on else "no branch active") + ")"
        return d.get("signal", "?")
    except Exception as e:
        return f"signal unavailable: {e}"


def _recent_notifications(n: int = 8) -> list:
    log = MEMORY / "notifications.jsonl"
    if not log.exists():
        return []
    try:
        lines = log.read_text(encoding="utf-8").strip().splitlines()[-n:]
        out = []
        for ln in lines:
            try:
                e = json.loads(ln)
                out.append({"at": e.get("at"), "title": e.get("title"),
                            "message": (e.get("message") or "")[:160]})
            except Exception:
                pass
        return out
    except Exception:
        return []


def gather_context() -> dict:
    """Everything the briefer sees — live per-account state, market read,
    what's deployed (with validation facts), recent events, and the previous
    briefing so it can report only what changed."""
    ctx = {"generated_at": datetime.now(timezone.utc).isoformat()}

    try:
        from app import trader
        info = trader.pause_info()
        ctx["trading_status"] = {"paused": info is not None, "detail": info}
    except Exception:
        pass
    try:
        ctx["market_status"] = alpaca_client.get_market_clock()
    except Exception:
        pass
    ctx["market_read"] = _market_read()

    # Per-account live state + strategy + current signal.
    accounts_out = []
    try:
        from app import accounts as accounts_reg, strategy as strat
        for m in accounts_reg.masked_list():
            rec = accounts_reg.get_account(m["id"])
            cfg = accounts_reg.strategy_for(rec)
            entry = {"name": m["name"], "id": m["id"],
                     "mode": m.get("mode", "paper"),
                     "live_real_money": m.get("live", False),
                     "enabled": m.get("enabled", True),
                     "strategy": cfg.get("strategy"),
                     "strategy_facts": DEPLOYED_STRATEGY_FACTS.get(cfg.get("strategy"), ""),
                     "current_signal": _account_signal(cfg, m["id"])}
            try:
                client = accounts_reg.client_for(rec)
                summ = alpaca_client.get_account_summary(client=client)
                entry["equity"] = summ["equity"]
                entry["today_change"] = round(summ["equity"] - summ["last_equity"], 2)
                entry["positions"] = alpaca_client.get_open_positions(client=client)
            except Exception as e:
                entry["state_error"] = str(e)
            accounts_out.append(entry)
    except Exception as e:
        ctx["accounts_error"] = str(e)
    ctx["accounts"] = accounts_out

    ctx["recent_notifications"] = _recent_notifications()

    prev = latest_report()
    if prev and prev.get("markdown"):
        ctx["previous_briefing"] = prev["markdown"][:1800]
        ctx["previous_briefing_at"] = prev.get("generated_at")
    return ctx


def run_analysis() -> dict:
    if not config.ANTHROPIC_API_KEY:
        raise RuntimeError(
            "ANTHROPIC_API_KEY missing from .env — add it and restart.")
    ctx = gather_context()
    client = Anthropic(api_key=config.ANTHROPIC_API_KEY)
    response = client.messages.create(
        model=config.CLAUDE_MODEL,
        max_tokens=1200,
        system=SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": (
                "Current state of the trading system as JSON. Write today's "
                "briefing per your sections. Report what CHANGED vs the "
                "previous briefing; do not repeat unchanged points.\n\n"
                + json.dumps(ctx, default=str, indent=2)
            ),
        }],
    )
    markdown = "".join(b.text for b in response.content if b.type == "text")

    REPORTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    (REPORTS_DIR / f"analysis-{stamp}.md").write_text(markdown, encoding="utf-8")
    latest = {"generated_at": ctx["generated_at"],
              "model": config.CLAUDE_MODEL, "markdown": markdown}
    (REPORTS_DIR / "latest.json").write_text(
        json.dumps(latest, indent=2), encoding="utf-8")
    return latest


def latest_report() -> dict | None:
    path = REPORTS_DIR / "latest.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


if __name__ == "__main__":
    print("Running AI briefing (calls the Claude API, costs a few cents)...")
    report = run_analysis()
    print(f"\nModel: {report['model']}  |  {report['generated_at']}\n")
    print(report["markdown"])
    print(f"\nSaved to {REPORTS_DIR}\\  — also visible at /api/analysis")
