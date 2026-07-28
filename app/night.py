"""
The nightly brain: post-mortems, research, and honest skill tracking.

Run nightly (after the analyst) via run_analyst.bat:  python -m app.night

What it does, in order:
1. TRADE POST-MORTEMS — every new trade decision gets reviewed against a
   fixed rubric (below). No strategy-flipping on gut feel; each trade gets
   asked WHY it worked or failed. Reviews append to memory/trade_reviews.jsonl,
   distilled lessons to memory/lessons.md.
2. RESEARCH SESSION — picks the next topic off memory/research_queue.json,
   studies it (with web search when available), writes a note to
   memory/research/, and proposes up to 3 TESTABLE strategy variants.
3. PROPOSAL TESTING — every proposal is immediately backtested (with costs)
   on the full period AND a holdout window (2024+) it wasn't designed on.
4. SKILL REGISTRY — memory/skills.json. A skill is only "validated_backtest"
   if it beat buy-and-hold's Sharpe on the HOLDOUT with a positive return.
   Failures are recorded too — a failed test is real knowledge.

HONESTY RULES baked in:
- The model has no memory between runs; these files ARE the memory.
- "Mastered" == validated by out-of-sample backtest, nothing less.
- validated_backtest still isn't proof it works live; that's what the paper
  track record is for.
"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import anthropic
import pandas as pd
from anthropic import Anthropic

from app import config
from app import backtest as bt
from app.data import get_long_history

ROOT = Path(__file__).resolve().parent.parent
MEMORY = ROOT / "memory"
RESEARCH_DIR = MEMORY / "research"
NIGHTLY_DIR = MEMORY / "nightly"
TRADE_LOG = ROOT / "reports" / "trade_log.jsonl"

STATE_F = MEMORY / "state.json"
REVIEWS_F = MEMORY / "trade_reviews.jsonl"
LESSONS_F = MEMORY / "lessons.md"
SKILLS_F = MEMORY / "skills.json"
QUEUE_F = MEMORY / "research_queue.json"
RECS_F = MEMORY / "latest_recommendations.json"

HOLDOUT_START = "2024-01-01"
LONG_START = "2005-01-01"   # ~20 years: includes 2008, 2020, 2022
COST_BPS = 5.0
GRADING_VERSION = 2         # v2: graded on 20y history, not just 2024+ holdout

RUBRIC = """For EACH trade decision, answer these exact questions:
1. signal_correct: Was the signal computed as designed? (yes/no/unclear)
2. timing_quality: In hindsight, was entry/exit timing good relative to the
   following days' prices? (good/poor/neutral)
3. skill_or_luck: Did the outcome reflect what the strategy is DESIGNED to
   capture, or external chance (news, earnings, regime shift)? (skill/luck/mixed)
4. regime: What market regime was active? (trending/choppy/volatile)
5. test_idea: Does this suggest a parameter or filter change worth TESTING?
   (one sentence, or "none")
6. lesson: One-sentence lesson.
Be harsh. 'Luck' is a fine answer. Never invent price data you weren't given."""

SEED_TOPICS = [
    "volatility-based regime filters for momentum strategies",
    "momentum lookback sensitivity (1-12 months) on index ETFs",
    "position sizing: fixed fraction vs volatility targeting",
    "moving average crossover parameter robustness",
    "drawdown control: trailing stops vs signal exits, costs included",
    "mean reversion on ETFs vs single stocks: where does it actually work",
    "combining trend and mean-reversion signals without overfitting",
    "walk-forward testing methodology and common self-deception traps",
]


# ---------------------------------------------------------------- helpers

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _client() -> Anthropic:
    if not config.ANTHROPIC_API_KEY:
        raise SystemExit("ANTHROPIC_API_KEY missing from .env")
    return Anthropic(api_key=config.ANTHROPIC_API_KEY)


def _json_from_text(text: str):
    """Extract the first JSON object/array from a model reply."""
    cleaned = re.sub(r"```(json)?", "", text).strip()
    start = min((i for i in (cleaned.find("["), cleaned.find("{")) if i >= 0),
                default=-1)
    if start < 0:
        raise ValueError("no JSON found in model reply")
    return json.loads(cleaned[start:])


def _load(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def _save(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")


def _ask(client, prompt: str, want_search: bool = False, max_tokens: int = 2000) -> str:
    kwargs = dict(model=config.CLAUDE_MODEL, max_tokens=max_tokens,
                  messages=[{"role": "user", "content": prompt}])
    if want_search:
        try:
            r = client.messages.create(
                tools=[{"type": "web_search_20250305", "name": "web_search",
                        "max_uses": 12}], **kwargs)
            return "".join(b.text for b in r.content if b.type == "text")
        except anthropic.BadRequestError:
            pass  # web search unavailable on this tier — research from knowledge
    r = client.messages.create(**kwargs)
    return "".join(b.text for b in r.content if b.type == "text")


# ---------------------------------------------------------------- 1. post-mortems

def review_trades(client) -> dict:
    if not TRADE_LOG.exists():
        return {"reviewed": 0, "note": "no trade log yet"}
    lines = TRADE_LOG.read_text(encoding="utf-8").strip().splitlines()
    state = _load(STATE_F, {"reviewed_lines": 0})
    new = []
    for l in lines[state["reviewed_lines"]:]:
        try:
            new.append(json.loads(l))
        except Exception:
            continue  # one corrupt/half-written line must not poison every review
    trades = [d for d in new if d.get("action") in ("BUY", "SELL_ALL")
              and not d.get("dry_run")]
    if not trades:
        state["reviewed_lines"] = len(lines)
        _save(STATE_F, state)
        return {"reviewed": 0, "note": "no new real trades to review"}

    # Give the reviewer actual price context per symbol.
    price_ctx = {}
    for sym in {t["symbol"] for t in trades}:
        try:
            bars = bt.fetch_daily_bars(sym, "2026-01-01").tail(30)
            price_ctx[sym] = [
                {"date": str(i.date()), "close": float(r["close"])}
                for i, r in bars.iterrows()
            ]
        except Exception as e:
            price_ctx[sym] = f"unavailable: {e}"

    prompt = (
        f"{RUBRIC}\n\nTrade decisions to review (JSON):\n"
        f"{json.dumps(trades, default=str)}\n\n"
        f"Recent daily closes for context:\n{json.dumps(price_ctx, default=str)}\n\n"
        'Reply with ONLY a JSON array, one object per trade: '
        '{"trade": <copy of action+symbol+at>, "signal_correct": ..., '
        '"timing_quality": ..., "skill_or_luck": ..., "regime": ..., '
        '"test_idea": ..., "lesson": ...}'
    )
    reviews = _json_from_text(_ask(client, prompt))

    REVIEWS_F.parent.mkdir(parents=True, exist_ok=True)
    with REVIEWS_F.open("a", encoding="utf-8") as f:
        for r in reviews:
            r["reviewed_at"] = _now()
            f.write(json.dumps(r, default=str) + "\n")

    with LESSONS_F.open("a", encoding="utf-8") as f:
        f.write(f"\n## {datetime.now(timezone.utc).date()}\n")
        for r in reviews:
            f.write(f"- [{r.get('skill_or_luck', '?')}] {r.get('lesson', '')}\n")

    state["reviewed_lines"] = len(lines)
    _save(STATE_F, state)
    return {"reviewed": len(reviews)}


# ---------------------------------------------------------------- 2. research

def research_session(client) -> dict:
    q = _load(QUEUE_F, {"queue": list(SEED_TOPICS), "done": []})
    if not q["queue"]:
        q["queue"] = ["propose 3 new research topics based on past lessons, then study the first"]
    topic = q["queue"].pop(0)

    lessons_tail = LESSONS_F.read_text(encoding="utf-8")[-1500:] if LESSONS_F.exists() else "none yet"
    try:
        from app.fetch_history import UNIVERSE
        universe = ", ".join(UNIVERSE)
    except Exception:
        universe = "SPY, QQQ, IWM, TLT, GLD"
    prompt = (
        f"You are the overnight researcher for a personal algo paper-trading "
        f"system (strategies available to test: sma crossover with fast/slow "
        f"params, rsi mean-reversion with buy_below/exit_above params, momentum "
        f"with lookback param — daily bars, long/flat only).\n"
        f"Symbols with 20y local history you may propose tests on: {universe}\n\n"
        f"Tonight's topic: {topic}\n\nPast lessons learned:\n{lessons_tail}\n\n"
        f"Research this topic seriously (search the web if you can). Then write:\n"
        f"1. A structured research note (markdown, ~400 words, cite sources if "
        f"searched).\n"
        f"2. Up to 3 testable proposals as a JSON array at the very end:\n"
        f'[{{"name": "momentum-63d", "strategy": "momentum", '
        f'"params": {{"lookback": 63}}, "symbol": "SPY", "rationale": "..."}}]\n'
        f'strategy must be one of: sma, rsi, momentum. Params must fit the '
        f'strategy. If the topic yields no testable proposal, return [].'
    )
    text = _ask(client, prompt, want_search=True, max_tokens=3000)

    slug = re.sub(r"[^a-z0-9]+", "-", topic.lower())[:50].strip("-")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    RESEARCH_DIR.mkdir(parents=True, exist_ok=True)
    (RESEARCH_DIR / f"{stamp}-{slug}.md").write_text(text, encoding="utf-8")

    try:
        proposals = _json_from_text(text[text.rfind("["):])
        if not isinstance(proposals, list):
            proposals = []
    except Exception:
        proposals = []

    q["done"].append({"topic": topic, "at": _now(), "proposals": len(proposals)})
    _save(QUEUE_F, q)
    return {"topic": topic, "proposals": proposals}


# ---------------------------------------------------------------- 3+4. testing & skills

def _apply_strategy(bars, strategy: str, params: dict):
    p = {k: int(v) for k, v in params.items() if isinstance(v, (int, float))}
    if strategy == "sma":
        fast = max(2, min(p.get("fast", 20), 100))
        slow = max(fast + 5, min(p.get("slow", 50), 250))
        return bt.strat_sma(bars, fast=fast, slow=slow)
    if strategy == "rsi":
        buy = max(5, min(p.get("buy_below", 30), 45))
        ex = max(buy + 5, min(p.get("exit_above", 50), 90))
        return bt.strat_rsi(bars, buy_below=buy, exit_above=ex)
    if strategy == "momentum":
        lb = max(10, min(p.get("lookback", 126), 252))
        return bt.strat_momentum(bars, lookback=lb)
    raise ValueError(f"unknown strategy {strategy}")


def _grade(prop: dict) -> dict:
    """Grade one proposal on ~20 years of history (v2 bar).

    validated_backtest    = beat buy-and-hold Sharpe over 20y, positive return
    validated_risk_control = Sharpe >= 80% of B&H with max drawdown at most
                             60% as deep — the honest 'timing controls risk'
                             category our own walk-forward data revealed
    failed_backtest       = everything else
    """
    sym = str(prop.get("symbol", "SPY")).upper()
    bars = get_long_history(sym, LONG_START)
    signals = _apply_strategy(bars, prop["strategy"], prop.get("params", {}))

    full = bt.summarize(bt.run_backtest(bars, signals, COST_BPS))
    bh = bt.summarize(bt.run_backtest(
        bars, pd.Series(1.0, index=bars.index), 0.0))
    hold_bars = bars[bars.index >= HOLDOUT_START]
    hold = bt.summarize(bt.run_backtest(
        hold_bars, signals[signals.index >= HOLDOUT_START], COST_BPS))

    strong = (full["sharpe"] > bh["sharpe"]) and (full["total_pct"] > 0)
    defensive = (not strong
                 and full["sharpe"] >= 0.8 * bh["sharpe"]
                 and abs(full["max_dd_pct"]) <= 0.6 * abs(bh["max_dd_pct"])
                 and full["total_pct"] > 0)
    status = ("validated_backtest" if strong
              else "validated_risk_control" if defensive
              else "failed_backtest")
    return {
        "status": status,
        "grading_version": GRADING_VERSION,
        "evidence": {"period": f"{bars.index[0].date()} -> {bars.index[-1].date()}",
                     "full_20y": full, "buyhold_20y": bh,
                     "holdout_2024plus": hold},
    }


def test_proposals(proposals: list) -> list:
    skills = _load(SKILLS_F, {"skills": []})

    # Re-grade anything tested under the old, easier bar.
    for s in skills["skills"]:
        if s.get("grading_version") == GRADING_VERSION or "proposal" not in s:
            continue
        try:
            s.update(_grade(s["proposal"]))
            s["regraded_at"] = _now()
        except Exception as e:
            s["status"], s["error"] = "test_error", str(e)

    results = []
    for prop in proposals[:3]:
        entry = {"name": prop.get("name", "unnamed"),
                 "proposal": prop, "tested_at": _now()}
        try:
            entry.update(_grade(prop))
        except Exception as e:
            entry["status"], entry["error"] = "test_error", str(e)
        skills["skills"].append(entry)
        results.append(entry)

    skills["mastered_count"] = sum(
        1 for s in skills["skills"] if s["status"] == "validated_backtest")
    skills["risk_control_count"] = sum(
        1 for s in skills["skills"] if s["status"] == "validated_risk_control")
    skills["honesty_note"] = (
        "mastered = beat 20-year buy-and-hold Sharpe (2005+, incl. 2008/2020/"
        "2022), costs included. risk_control = kept >=80% of Sharpe with <=60% "
        "of the drawdown. Backtest-validated only — live paper confirmation is "
        "a separate, later bar."
    )
    skills["updated_at"] = _now()
    _save(SKILLS_F, skills)
    return results


# ---------------------------------------------------------------- 5. synthesis

def synthesize_recommendations(client, digest_so_far: str) -> dict:
    """The final thinking pass: given everything learned, what should change?

    Output is PROPOSALS with evidence and confidence — adopted only after
    backtest validation and the owner's sign-off. Feeds the morning report.
    """
    lessons = LESSONS_F.read_text(encoding="utf-8")[-2000:] if LESSONS_F.exists() else "none yet"
    skills = _load(SKILLS_F, {"skills": []})
    skills_brief = [
        {"name": s["name"], "status": s["status"]}
        for s in skills.get("skills", [])[-15:]
    ]
    reviews_tail = ""
    if REVIEWS_F.exists():
        reviews_tail = "\n".join(
            REVIEWS_F.read_text(encoding="utf-8").strip().splitlines()[-10:])

    try:
        from app.strategy import get_active
        live_rules = json.dumps(get_active())
    except Exception:
        live_rules = "unknown"
    prompt = (
        "You are the overnight strategist for a personal algo PAPER trading "
        f"system. Current live rules: {live_rules} (long/flat, 95% "
        "allocation, daily). Given everything below, produce your morning "
        "recommendations.\n\n"
        f"Tonight's run digest:\n{digest_so_far}\n\n"
        f"Accumulated lessons:\n{lessons}\n\n"
        f"Recent trade reviews:\n{reviews_tail or 'none yet'}\n\n"
        f"Skill registry (recent): {json.dumps(skills_brief)}\n"
        f"Registry totals: {skills.get('mastered_count', 0)} beat 20y market, "
        f"{skills.get('risk_control_count', 0)} risk-control validated, "
        f"{len(skills.get('skills', []))} tested.\n\n"
        "Rules for your recommendations:\n"
        "- MICRO = parameter/sizing tweaks worth backtesting next. "
        "MACRO = directional shifts in the research program.\n"
        "- Every recommendation must cite its evidence (a lesson, a test "
        "result, a review). No evidence -> don't recommend it.\n"
        "- Include a 'do NOT change' list where the temptation exists but "
        "evidence doesn't support acting.\n"
        "- Tag each with confidence: low/medium/high. Be stingy with high.\n"
        "- These are proposals for the owner; nothing is auto-adopted.\n"
        "- Small samples stay small: with few trades, say so instead of "
        "over-concluding.\n\n"
        'Reply with ONLY JSON: {"summary": "<=350 chars, the 1-3 things '
        'that matter most, plain language for a phone notification", '
        '"markdown": "full recommendations doc"}'
    )
    result = _json_from_text(_ask(client, prompt, max_tokens=2000))
    out = {
        "generated_at": _now(),
        "summary": str(result.get("summary", ""))[:400],
        "markdown": result.get("markdown", ""),
    }
    _save(RECS_F, out)
    return out


# ---------------------------------------------------------------- digest

def main() -> None:
    client = _client()
    MEMORY.mkdir(exist_ok=True)
    digest = [f"# Nightly run — {datetime.now(timezone.utc).date()}\n"]

    try:
        r = review_trades(client)
        digest.append(f"## Trade post-mortems\nReviewed {r['reviewed']} trade(s). "
                      f"{r.get('note', '')}\n")
        print(f"[1/3] post-mortems: {r}")
    except Exception as e:
        digest.append(f"## Trade post-mortems\nFAILED: {e}\n")
        print(f"[1/3] post-mortems FAILED: {e}")

    proposals = []
    try:
        r = research_session(client)
        proposals = r["proposals"]
        digest.append(f"## Research\nTopic: {r['topic']}\n"
                      f"Proposals to test: {len(proposals)}\n")
        print(f"[2/3] research: {r['topic']} -> {len(proposals)} proposals")
    except Exception as e:
        digest.append(f"## Research\nFAILED: {e}\n")
        print(f"[2/3] research FAILED: {e}")

    try:
        results = test_proposals(proposals)
        for res in results:
            digest.append(f"- {res['name']}: **{res['status']}**")
        skills = _load(SKILLS_F, {})
        digest.append(f"\nHonest counts over {len(skills.get('skills', []))} tested: "
                      f"{skills.get('mastered_count', 0)} beat the market (20y), "
                      f"{skills.get('risk_control_count', 0)} validated as "
                      f"risk-control\n")
        print(f"[3/3] tested {len(results)} proposals; "
              f"mastered={skills.get('mastered_count', 0)} "
              f"risk_control={skills.get('risk_control_count', 0)}")
    except Exception as e:
        digest.append(f"## Testing\nFAILED: {e}\n")
        print(f"[3/3] testing FAILED: {e}")

    try:
        recs = synthesize_recommendations(client, "\n".join(digest))
        digest.append(f"\n## Morning recommendations\n{recs['markdown']}\n")
        print(f"[4/4] recommendations ready: {recs['summary'][:80]}...")
    except Exception as e:
        digest.append(f"\n## Morning recommendations\nFAILED: {e}\n")
        print(f"[4/4] recommendations FAILED: {e}")

    NIGHTLY_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    (NIGHTLY_DIR / f"{stamp}.md").write_text("\n".join(digest), encoding="utf-8")
    print("Nightly digest saved to memory/nightly/")

    try:
        from app import notify
        recs_summary = _load(RECS_F, {}).get("summary", "")
        skills = _load(SKILLS_F, {})
        body = (f"Reviewed today's trades, researched, and tested strategies.\n\n"
                f"Strategies: {skills.get('mastered_count', 0)} beat-market · "
                f"{skills.get('risk_control_count', 0)} risk-control "
                f"({len(skills.get('skills', []))} tested)\n\n"
                f"Take: {recs_summary}")
        notify.send_alert(body[:600], title="🌙 Nightly Research Done",
                          tags=["crescent_moon"], priority=3)
    except Exception:
        pass  # a failed push must not fail the run


if __name__ == "__main__":
    main()
