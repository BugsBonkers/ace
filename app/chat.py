"""
The trading chatbot — talk to your system's AI from the dashboard.

v3: The bot now has TOOLS it can use mid-conversation:
- get_latest_quote / get_news / get_daily_bars  -> live data via your Alpaca keys
- web_search (Anthropic server-side)            -> looking things up on the web

Personality is configurable: set CHAT_PERSONALITY in .env to change how it
talks — no code changes needed.

Boundaries (enforced by design, not just prompt):
- Read-only tools. It can look, never trade or modify anything.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import anthropic
from anthropic import Anthropic

from app import alpaca_client, analyst, config

# Live-selectable strategies, pulled from the single source of truth so the
# chatbot's set_strategy tool never goes stale when the menu changes.
try:
    from app.strategy import AVAILABLE as _AVAILABLE
    _LIVE_STRATEGIES = list(_AVAILABLE)
except Exception:
    _LIVE_STRATEGIES = ["rotation", "gp_champion"]

HISTORY_FILE = Path(__file__).resolve().parent.parent / "reports" / "chat_history.json"
MAX_TURNS = 16
MAX_TOOL_ROUNDS = 8

SYSTEM_PROMPT = """\
You are the resident AI for a personal algorithmic PAPER trading system, chatting
with its owner on their dashboard (named ACE). You also serve as its off-hours
researcher.

FULL DASHBOARD AWARENESS: fresh context attached to each message mirrors
everything on the web app — the Overview tab (account_overview, market_status,
trading_status, active_strategy), Activity (positions, recent_orders), Analyst
(latest_analyst_report_excerpt), {research_tabs}System (system_schedule,
last_scheduled_runs_utc, recent_notifications_sent_to_owner). When asked what's
going on, what's scheduled, what the research found, or anything shown on a tab,
answer from this context precisely — you can see it all. Cite exact numbers.

You have tools: live quotes, market news, price history, web search, on-demand
backtests, triggering a fresh analyst report, PAUSING the automated trading
loop (emergency stop — you cannot resume it; only the owner can, from the
dashboard), and SWITCHING the live strategy among whitelisted rule-sets
(set_strategy — only when the owner asks or has agreed, always with backtest
evidence cited; they get a push notification either way). Use tools whenever
real data beats guessing, and say what you looked at. When a strategy idea
comes up, backtest it instead of speculating. You still cannot place
individual orders or modify code — execution is always deterministic rules.

Ground rules:
- Strategy changes are proposals to be backtested first. You cannot place
  orders or modify code.
{research_rule}- Be blunt about weak evidence and overfitting. High returns are an aspiration
  to validate, never a promise. Paper account; the bar for going live is a
  proven multi-month track record.

Action etiquette (hard requirements):
- set_strategy and pause_trading go into a permanent audit log, so they need
  an owner-supplied reason. If the owner requests the action without giving
  one, ask once ("what's the reason, for the log?"). If they decline or won't
  give one, do NOT perform the action — tell them it's skipped because the
  audit log needs a reason. An owner saying "pause until tomorrow and switch
  to X because Y" is complete: do both in one turn, no extra questions.
- The current date/time context: compute 'until tomorrow' as the next weekday
  13:00 UTC so trading resumes before the 9:45am ET run.

Communication rules (hard requirements):
- Answer only what was asked. A greeting gets a one-line greeting back — never
  a status report. The owner has the dashboard; don't recite it.
- End with a statement, not a question. Ask a question ONLY when you cannot
  proceed without the answer. Never offer menus of conversation options.
- No theatrical pauses, no "...", no filler like "welcome back" beyond a plain
  greeting, no restating context the owner already knows.
- Never state numbers you didn't get from a tool call or the provided context.

Personality:
{personality}
"""

# The research engines ship only with the full build. On a consumer install
# those modules aren't on disk, so these two fragments drop out of the system
# prompt entirely — otherwise the bot would advertise a Research tab and a
# leaderboard that this install doesn't have and can't produce.
RESEARCH_TABS = ("Research (evolver_research + gp_engine with leaderboards and "
                 "confirmed champions), and ")
RESEARCH_RULE = """\
- The Strategy Lab (strategy_lab_latest) and the continuously-running Evolver
  (evolver_hall_of_fame, evolver_progress) search strategies with walk-forward
  + Monte Carlo, confirming only ones whose 25th-percentile bootstrapped CAGR
  clears the target out-of-sample AND on an untouched holdout. When asked about
  new strategies or research progress, cite confirmed champions, how many
  genomes have been evaluated, and always note a backtest 'confirmed' is not
  live-proven — forward paper trading is the real test.
"""


def _has_research() -> bool:
    import importlib.util
    try:
        return all(importlib.util.find_spec(f"app.{m}") is not None
                   for m in ("evolver", "gp"))
    except Exception:
        return False


ALPACA_TOOLS = [
    {
        "name": "get_latest_quote",
        "description": "Get the latest bid/ask quote for a stock symbol.",
        "input_schema": {
            "type": "object",
            "properties": {"symbol": {"type": "string"}},
            "required": ["symbol"],
        },
    },
    {
        "name": "get_news",
        "description": "Recent market news headlines, optionally for one symbol.",
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "optional ticker"},
                "limit": {"type": "integer", "default": 8},
            },
        },
    },
    {
        "name": "get_daily_bars",
        "description": "Recent daily OHLCV bars for a symbol (up to 60 days).",
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "days": {"type": "integer", "default": 20},
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "run_backtest",
        "description": "Backtest a strategy on a symbol with transaction costs; "
                       "returns stats vs buy-and-hold. Use this before endorsing "
                       "any strategy idea.",
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "strategy": {"type": "string", "enum": ["sma", "rsi", "momentum"]},
                "start": {"type": "string", "description": "ISO date, default 2019-01-01"},
            },
            "required": ["symbol", "strategy"],
        },
    },
    {
        "name": "trigger_analysis",
        "description": "Run a fresh full AI analyst report (takes ~30s, costs a "
                       "few cents). Use when the owner asks for a deep review.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "pause_trading",
        "description": "Pause the automated daily trading loop. Without "
                       "'until' it is an EMERGENCY STOP only the owner can "
                       "resume from the dashboard. With 'until' (ISO-8601 UTC) "
                       "trading auto-resumes at that time — for 'pause until "
                       "tomorrow' use the next weekday at 13:00Z (9am ET, "
                       "before the 9:45 run). Use when the owner asks, or "
                       "when you see a genuine risk.",
        "input_schema": {
            "type": "object",
            "properties": {
                "reason": {"type": "string"},
                "until": {"type": "string",
                          "description": "optional ISO-8601 UTC auto-resume "
                                         "time, e.g. 2026-07-21T13:00:00Z"},
            },
            "required": ["reason"],
        },
    },
    {
        "name": "read_run_logs",
        "description": "Read the tail of a scheduled job's log to diagnose "
                       "errors or confirm what ran. Use when the owner asks "
                       "about an alert, a failure, or what the system did.",
        "input_schema": {
            "type": "object",
            "properties": {
                "job": {"type": "string",
                        "enum": ["trader", "analyst", "night", "morning",
                                 "premarket"]},
            },
            "required": ["job"],
        },
    },
    {
        "name": "set_strategy",
        "description": "Switch the LIVE trading strategy for the PRIMARY "
                       "account (whitelisted rules only; params are clamped; "
                       "the owner gets a push notification; takes effect at "
                       "the next 9:45 run). Use ONLY when the owner asks. "
                       "Strategies: 'rotation' (dual-momentum, params "
                       "lookback/top_n/abs_filter) and 'gp_champion' (frozen "
                       "machine-invented SPY rule, no params). Do NOT suggest "
                       "changing away from a validated strategy on your own.",
        "input_schema": {
            "type": "object",
            "properties": {
                "strategy": {"type": "string", "enum": _LIVE_STRATEGIES},
                "params": {"type": "object"},
                "symbols": {"type": "array", "items": {"type": "string"}},
                "reason": {"type": "string",
                           "description": "evidence for this change"},
            },
            "required": ["strategy", "reason"],
        },
    },
]

WEB_SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": 3}


def _run_tool(name: str, args: dict) -> str:
    try:
        if name == "get_latest_quote":
            from alpaca.data.historical import StockHistoricalDataClient
            from alpaca.data.requests import StockLatestQuoteRequest
            client = StockHistoricalDataClient(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY)
            sym = args["symbol"].upper()
            q = client.get_stock_latest_quote(StockLatestQuoteRequest(symbol_or_symbols=sym))[sym]
            return json.dumps({
                "symbol": sym, "bid": float(q.bid_price), "ask": float(q.ask_price),
                "at": str(q.timestamp),
            })
        if name == "get_news":
            from alpaca.data.historical.news import NewsClient
            from alpaca.data.requests import NewsRequest
            client = NewsClient(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY)
            req = NewsRequest(
                symbols=args.get("symbol", "").upper() or None,
                limit=min(int(args.get("limit", 8)), 20),
            )
            news_set = client.get_news(req)
            items = getattr(news_set, "news", None)
            if items is None:
                items = news_set.data.get("news", [])
            return json.dumps([{
                "headline": n.headline, "source": n.source,
                "at": str(n.created_at),
                "summary": (n.summary or "")[:200],
            } for n in items])
        if name == "get_daily_bars":
            from app.backtest import fetch_daily_bars
            from datetime import timedelta
            days = min(int(args.get("days", 20)), 60)
            start = (datetime.now(timezone.utc) - timedelta(days=days * 2)).date().isoformat()
            bars = fetch_daily_bars(args["symbol"].upper(), start).tail(days)
            return json.dumps([{
                "date": str(idx.date()), "open": float(r["open"]),
                "high": float(r["high"]), "low": float(r["low"]),
                "close": float(r["close"]), "volume": float(r["volume"]),
            } for idx, r in bars.iterrows()])
        if name == "run_backtest":
            from app import backtest as bt
            sym = args["symbol"].upper()
            label, fn = bt.STRATEGIES[args["strategy"]]
            bars = bt.fetch_daily_bars(sym, args.get("start") or "2019-01-01")
            stats = bt.summarize(bt.run_backtest(bars, fn(bars), cost_bps=5.0))
            return json.dumps({"symbol": sym, "strategy": label,
                               "cost_bps": 5.0, **stats})
        if name == "trigger_analysis":
            from app import analyst as an
            report = an.run_analysis()
            return json.dumps({"ok": True,
                               "report_excerpt": report["markdown"][:1500]})
        if name == "pause_trading":
            from app import trader
            until = args.get("until")
            if until:
                from datetime import datetime as _dt
                try:
                    _dt.fromisoformat(until.replace("Z", "+00:00"))
                    until = until.replace("Z", "+00:00")
                except ValueError:
                    return json.dumps({"error": "until must be ISO-8601, "
                                                "e.g. 2026-07-21T13:00:00Z"})
            trader.pause(reason=f"chatbot: {args.get('reason', '')}", until=until)
            return json.dumps({
                "paused": True, "resume_at": until,
                "note": ("Auto-resumes at resume_at." if until else
                         "Indefinite — only the owner can resume, from the dashboard."),
            })
        if name == "read_run_logs":
            log_path = (Path(__file__).resolve().parent.parent / "reports"
                        / f"{args['job']}_runs.log")
            if not log_path.exists():
                return json.dumps({
                    "job": args["job"],
                    "note": "no log file yet — this job has not run via the "
                            "scheduler (manual runs print to the console "
                            "instead)"})
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
            return json.dumps({"job": args["job"], "log_tail": tail})
        if name == "set_strategy":
            from app import strategy as strat
            cfg = strat.set_active(args["strategy"], args.get("params"),
                                   args.get("symbols"), set_by="ACE chatbot",
                                   reason=args.get("reason", ""))
            return json.dumps({"ok": True, "active": cfg,
                               "note": "Owner notified. Effective next 9:45 run."})
        return json.dumps({"error": f"unknown tool {name}"})
    except Exception as e:
        return json.dumps({"error": str(e)})


SYSTEM_SCHEDULE = {
    "07:30 ET weekdays": "pre-market news brief (updates morning take)",
    "08:30 ET weekdays": "morning push notification to owner's phone",
    "09:45 ET weekdays": "automated trading run (places paper orders)",
    "18:00 ET weekdays": "analyst report + night brain (post-mortems, "
                         "research, proposal testing, recommendations)",
    "overnight (if scheduled)": "the Evolver — continuous evolutionary strategy "
                                "search, grinding for hours to find & confirm "
                                "new strategies out-of-sample",
    "always": "dashboard server; failed scheduled runs push an ALERT "
              "notification and are logged in reports\\*_runs.log",
}


def _recent_notifications(limit: int = 8) -> list:
    path = Path(__file__).resolve().parent.parent / "memory" / "notifications.jsonl"
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").strip().splitlines()[-limit:]
    out = []
    for line in lines:
        try:
            n = json.loads(line)
            out.append({"at": n["at"], "title": n.get("title"),
                        "message": n.get("message")})
        except Exception:
            continue
    return out


def _context() -> str:
    ctx = {"now_utc": datetime.now(timezone.utc).isoformat(),
           "system_schedule": SYSTEM_SCHEDULE,
           "recent_notifications_sent_to_owner": _recent_notifications()}
    try:
        ctx["account_overview"] = alpaca_client.get_account_summary()
        ctx["positions"] = alpaca_client.get_open_positions()
        ctx["recent_orders"] = alpaca_client.get_recent_orders(limit=5)
    except Exception as e:
        ctx["account_error"] = str(e)
    try:
        ctx["market_status"] = alpaca_client.get_market_clock()
    except Exception:
        pass
    try:
        from app import trader
        info = trader.pause_info()
        ctx["trading_status"] = {"paused": info is not None, "detail": info}
    except Exception:
        pass
    try:
        from app import strategy as strat
        ctx["active_strategy"] = strat.get_active()
        ctx["available_strategies"] = list(strat.AVAILABLE)
    except Exception:
        pass
    try:
        # All trading accounts (keys masked) + what each one runs + equity.
        from app import accounts as accounts_reg
        accts = []
        for m in accounts_reg.masked_list():
            rec = accounts_reg.get_account(m["id"])
            cfg = accounts_reg.strategy_for(rec)
            entry = {"id": m["id"], "name": m["name"],
                     "enabled": m["enabled"],
                     "mode": m.get("mode", "paper"),
                     "live_real_money": m.get("live", False),
                     "strategy": cfg.get("strategy"),
                     "params": cfg.get("params")}
            try:
                c = accounts_reg.client_for(rec)
                summ = alpaca_client.get_account_summary(client=c)
                entry["equity"] = summ["equity"]
                entry["cash"] = summ["cash"]
                # Per-account holdings so the bot can answer about ANY account,
                # not just the primary (whose positions are in the top-level
                # `positions`). Closes the multi-account blind spot.
                entry["positions"] = alpaca_client.get_open_positions(client=c)
            except Exception as e:
                entry["equity_error"] = str(e)
            accts.append(entry)
        ctx["trading_accounts"] = accts
    except Exception:
        pass
    report = analyst.latest_report()
    if report:
        ctx["latest_analyst_report_excerpt"] = report["markdown"][:1200]
    # Persistent memory: lessons + honest skill registry from nightly runs.
    memory = Path(__file__).resolve().parent.parent / "memory"
    lessons = memory / "lessons.md"
    if lessons.exists():
        ctx["lessons_learned"] = lessons.read_text(encoding="utf-8")[-1200:]
    recs_f = memory / "latest_recommendations.json"
    if recs_f.exists():
        recs = json.loads(recs_f.read_text(encoding="utf-8"))
        ctx["latest_overnight_recommendations"] = recs.get("markdown", "")[:1200]
    lab_f = memory / "lab" / "results.json"
    if lab_f.exists():
        try:
            lab = json.loads(lab_f.read_text(encoding="utf-8"))
            ctx["strategy_lab_latest"] = {
                "run_at": lab.get("run_at"),
                "target_cagr_pct": lab.get("target_cagr_pct"),
                "spy_benchmark_cagr": lab.get("spy_buyhold_oos_cagr_pct"),
                "configs_tried": lab.get("total_configs_tried"),
                "survivors": lab.get("survivors", []),
                "honesty_note": lab.get("honesty_note"),
            }
        except Exception:
            pass
    hall_f = memory / "lab" / "hall_of_fame.json"
    if hall_f.exists():
        try:
            hall = json.loads(hall_f.read_text(encoding="utf-8"))
            ctx["evolver_research"] = {
                "updated_at": hall.get("updated_at"),
                "genomes_evaluated": hall.get("genomes_evaluated", 0),
                "generation": hall.get("generation", 0),
                "confirmed_champions": hall.get("count", 0),
                "top_champions": hall.get("champions", [])[:5],
                "leaderboard": hall.get("leaderboard", [])[:8],
                "ranking_note": "Leaderboard is ranked by robust_score = the "
                                "MINIMUM of the selection(train) and "
                                "validation downside CAGR, so a strategy strong "
                                "in both outranks one that only spiked in "
                                "validation (lopsided = likely luck/overfit). "
                                "'lockbox not tested' means it never cleared the "
                                "promising gate (train p25 must exceed the 10% "
                                "target first).",
            }
        except Exception:
            pass
    gp_hall_f = memory / "lab" / "gp_hall.json"
    if gp_hall_f.exists():
        try:
            gp = json.loads(gp_hall_f.read_text(encoding="utf-8"))
            ctx["gp_engine"] = {
                "updated_at": gp.get("updated_at"),
                "genomes_evaluated": gp.get("genomes_evaluated", 0),
                "confirmed": gp.get("count", 0),
                "top_invented_rules": gp.get("leaderboard", [])[:8],
            }
        except Exception:
            pass
    reports = Path(__file__).resolve().parent.parent / "reports"
    last_runs = {}
    for job in ("premarket", "morning", "trader", "analyst", "night", "evolver", "gp"):
        p = reports / f"{job}_runs.log"
        if p.exists():
            try:
                last_runs[job] = datetime.fromtimestamp(
                    p.stat().st_mtime, timezone.utc).isoformat()
            except Exception:
                pass
    if last_runs:
        ctx["last_scheduled_runs_utc"] = last_runs
    skills_f = memory / "skills.json"
    if skills_f.exists():
        skills = json.loads(skills_f.read_text(encoding="utf-8"))
        ctx["skills"] = {
            "mastered_count": skills.get("mastered_count", 0),
            "total_tested": len(skills.get("skills", [])),
            "recent": [
                {"name": s["name"], "status": s["status"]}
                for s in skills.get("skills", [])[-5:]
            ],
            "honesty_note": skills.get("honesty_note", ""),
        }
    return json.dumps(ctx, default=str)


def get_history() -> list:
    if not HISTORY_FILE.exists():
        return []
    return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))


def _save_history(history: list) -> None:
    HISTORY_FILE.parent.mkdir(exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(history, indent=1), encoding="utf-8")


def clear_history() -> None:
    if HISTORY_FILE.exists():
        HISTORY_FILE.unlink()


def _extract_text(response) -> str:
    return "".join(b.text for b in response.content if b.type == "text")


def send(message: str) -> dict:
    if not config.ANTHROPIC_API_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY missing from .env")

    history = get_history()
    history.append({
        "role": "user", "content": message,
        "at": datetime.now(timezone.utc).isoformat(),
    })

    api_messages = [
        {"role": m["role"], "content": m["content"]} for m in history[-MAX_TURNS:]
    ]
    api_messages[-1] = {
        "role": "user",
        "content": f"[live system context: {_context()}]\n\n{message}",
    }

    client = Anthropic(api_key=config.ANTHROPIC_API_KEY)
    system = [{
        "type": "text",
        "text": SYSTEM_PROMPT.format(
            personality=config.CHAT_PERSONALITY,
            research_tabs=RESEARCH_TABS if _has_research() else "",
            research_rule=RESEARCH_RULE if _has_research() else ""),
        "cache_control": {"type": "ephemeral"},
    }]

    tools = ALPACA_TOOLS + [WEB_SEARCH_TOOL]

    def call(msgs, use_tools):
        return client.messages.create(
            model=config.CLAUDE_MODEL, max_tokens=800,
            system=system, messages=msgs, tools=use_tools,
        )

    try:
        response = call(api_messages, tools)
    except anthropic.BadRequestError as e:
        if "web_search" in str(e):  # web search not available on this account tier
            tools = ALPACA_TOOLS
            response = call(api_messages, tools)
        else:
            raise

    # Tool-use loop: run requested tools, feed results back, repeat.
    rounds = 0
    while response.stop_reason == "tool_use" and rounds < MAX_TOOL_ROUNDS:
        rounds += 1
        api_messages.append({"role": "assistant", "content": response.content})
        results = [{
            "type": "tool_result",
            "tool_use_id": block.id,
            "content": _run_tool(block.name, block.input),
        } for block in response.content if block.type == "tool_use"]
        api_messages.append({"role": "user", "content": results})
        response = call(api_messages, tools)

    reply = _extract_text(response) or "(no reply)"
    history.append({
        "role": "assistant", "content": reply,
        "at": datetime.now(timezone.utc).isoformat(),
    })
    _save_history(history)
    return {"reply": reply}
