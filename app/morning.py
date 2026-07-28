"""
Morning SMS report. Scheduled weekdays before market open via run_morning.bat.

Composed from local data only — zero API cost. Test with:
    python -m app.morning          (sends the SMS)
    python -m app.morning --print  (prints it, no SMS)
"""
import argparse
import json
from datetime import datetime
from pathlib import Path

from app import alpaca_client, notify, trader

ROOT = Path(__file__).resolve().parent.parent
MEMORY = ROOT / "memory"


def build_message() -> str:
    """Clean, scannable multi-line body for the morning push."""
    lines = []

    try:
        a = alpaca_client.get_account_summary()
        change = a["equity"] - a["last_equity"]
        pct = (change / a["last_equity"] * 100) if a["last_equity"] else 0
        arrow = "▲" if change >= 0 else "▼"
        lines.append(f"Portfolio  ${a['equity']:,.0f}  {arrow} {pct:+.2f}%")
        positions = alpaca_client.get_open_positions()
        if positions:
            for p in positions:
                lines.append(f"  • {p['symbol']}  {p['unrealized_plpc']:+.1f}%")
        else:
            lines.append("  • No open positions")
    except Exception as e:
        lines.append(f"Account unavailable: {e}")

    lines.append("Trading   " + ("⏸ PAUSED (resume on dashboard)"
                                  if trader.is_paused() else "● Active"))

    skills_f = MEMORY / "skills.json"
    if skills_f.exists():
        try:
            s = json.loads(skills_f.read_text(encoding="utf-8"))
            lines.append(f"Strategies {s.get('mastered_count', 0)} beat-market · "
                         f"{s.get('risk_control_count', 0)} risk-control "
                         f"({len(s.get('skills', []))} tested)")
        except Exception:
            pass  # a corrupt/half-written memory file must never kill the push

    recs_f = MEMORY / "latest_recommendations.json"
    if recs_f.exists():
        try:
            recs = json.loads(recs_f.read_text(encoding="utf-8"))
            if recs.get("summary"):
                lines.append("")
                lines.append(f"Overnight: {recs['summary']}")
        except Exception:
            pass  # same — the flagship morning push always goes out

    return "\n".join(lines)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--print", action="store_true", help="print only, don't send")
    args = p.parse_args()

    msg = build_message()
    # SEND FIRST — the phone push must not depend on the Windows console being
    # able to print unicode. (A cp1252 console crashes on chars like ▲/▼; the
    # ntfy body is sent as utf-8 and is unaffected.) Then echo to the log with
    # a guard so a console-encoding error can never fail the job.
    result = None
    if not args.print:
        result = notify.send_alert(msg, title="☀ ACE Morning Brief",
                                   tags=["sunrise"], priority=3)
    try:
        print(msg)
    except Exception:
        print(msg.encode("ascii", "replace").decode("ascii"))
    if result is not None:
        print(f"push result: {result}")
