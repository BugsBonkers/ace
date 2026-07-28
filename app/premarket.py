"""
Pre-market news brief. Scheduled weekdays ~7:30am, before the 8:30 push.

Scans overnight market news (Alpaca feed + web search), weighs it against
current positions and the overnight recommendations, and updates
memory/latest_recommendations.json so the 8:30 morning push carries a
news-aware take.

Test:  python -m app.premarket
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from app import alpaca_client, config
from app.night import RECS_F, _ask, _client, _json_from_text, _load, _now, _save

MEMORY = Path(__file__).resolve().parent.parent / "memory"
PREMARKET_DIR = MEMORY / "premarket"


def _overnight_news(limit: int = 15) -> list:
    try:
        from alpaca.data.historical.news import NewsClient
        from alpaca.data.requests import NewsRequest
        client = NewsClient(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY)
        news_set = client.get_news(NewsRequest(limit=limit))
        items = getattr(news_set, "news", None)
        if items is None:
            items = news_set.data.get("news", [])
        return [{"headline": n.headline, "source": n.source,
                 "at": str(n.created_at)} for n in items]
    except Exception as e:
        return [{"error": str(e)}]


def main() -> None:
    client = _client()

    try:
        positions = alpaca_client.get_open_positions()
    except Exception:
        positions = []
    recs = _load(RECS_F, {})
    news = _overnight_news()

    try:
        from app.strategy import get_active
        live_rules = json.dumps(get_active())
    except Exception:
        live_rules = "unknown"
    prompt = (
        "Pre-market brief for a personal algo PAPER trading system. Live "
        f"rules: {live_rules}, long/flat, trades ~9:45am ET. The "
        "strategy is rule-based — you cannot and should not urge manual "
        "trades. Your job: does anything overnight change the RESEARCH "
        "picture or warrant extra vigilance today (e.g. conditions near the "
        "-3% daily circuit breaker)?\n\n"
        f"Current positions: {json.dumps(positions, default=str)}\n\n"
        f"Overnight recommendations (from last night's deep session):\n"
        f"{recs.get('markdown', 'none')[:1500]}\n\n"
        f"Overnight news headlines (Alpaca feed):\n"
        f"{json.dumps(news, default=str)}\n\n"
        "Search the web if a headline needs context. Be calm — most "
        "overnight news is noise for a 126-day strategy, and saying so is a "
        "valid brief. Never invent numbers.\n\n"
        'Reply with ONLY JSON: {"summary": "<=250 chars for the morning '
        'push: what matters today, or that nothing does", '
        '"markdown": "short pre-market brief"}'
    )
    result = _json_from_text(_ask(client, prompt, want_search=True,
                                  max_tokens=1200))

    # Merge into the recommendations the 8:30 push reads.
    recs["premarket_at"] = _now()
    night_summary = recs.get("summary", "")
    pm = str(result.get("summary", ""))[:300]
    recs["summary"] = f"{pm} | Overnight: {night_summary}"[:400] if night_summary else pm
    recs["markdown"] = (recs.get("markdown", "")
                        + f"\n\n## Pre-market brief ({datetime.now().strftime('%H:%M')})\n"
                        + result.get("markdown", ""))
    _save(RECS_F, recs)

    PREMARKET_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    (PREMARKET_DIR / f"{stamp}.md").write_text(
        result.get("markdown", ""), encoding="utf-8")
    print(f"Pre-market brief saved. Push summary will read:\n{recs['summary']}")


if __name__ == "__main__":
    main()
