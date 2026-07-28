"""
Phone alerts via ntfy.sh push notifications (free, no signup).

Human-friendly: every alert has a clear Title, an emoji icon (Tags), and a
Priority so urgent things stand out. Bodies are short and plain.

Setup:
1. Install the "ntfy" app on your phone.
2. Subscribe to your private topic (NTFY_TOPIC in .env).
3. Pick an unguessable topic name — it's effectively the password.

Test:  python -m app.notify "hello"  |  python -m app.notify "hi" "Title" tada 4
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import requests

from app import config

NOTIF_LOG = Path(__file__).resolve().parent.parent / "memory" / "notifications.jsonl"


def _log(message, title, tags, result):
    try:
        NOTIF_LOG.parent.mkdir(exist_ok=True)
        with NOTIF_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "at": datetime.now(timezone.utc).isoformat(),
                "title": title, "tags": tags,
                "message": message[:500], "result": result,
            }) + "\n")
    except Exception:
        pass


def send_alert(message, title="ACE", tags=None, priority=None):
    """message: body text. title: bold header. tags: list of ntfy emoji
    shortcodes (e.g. ['chart_with_upwards_trend']). priority: 1(min)-5(max)."""
    if not config.NTFY_TOPIC:
        result = {"success": False, "error": "NTFY_TOPIC missing in .env"}
        _log(message, title, tags, result)
        return result
    # HTTP headers must be latin-1: strip any emoji from the title (the visual
    # emoji still comes through via the Tags header, which uses ascii shortcodes).
    def _hdr(s):
        return str(s).encode("ascii", "ignore").decode("ascii").strip() or "ACE"
    headers = {"Title": _hdr(title)}
    if tags:
        headers["Tags"] = _hdr(",".join(tags))
    if priority:
        headers["Priority"] = str(priority)
    try:
        r = requests.post(
            f"https://ntfy.sh/{config.NTFY_TOPIC}",
            data=message[:3800].encode("utf-8"),
            headers=headers, timeout=15,
        )
        result = {"success": r.status_code == 200, "status": r.status_code}
    except Exception as e:
        result = {"success": False, "error": str(e)}
    _log(message, title, tags, result)
    return result


# Back-compat alias.
send_sms = send_alert


if __name__ == "__main__":
    import sys
    msg = sys.argv[1] if len(sys.argv) > 1 else "Test notification from ACE"
    title = sys.argv[2] if len(sys.argv) > 2 else "ACE"
    tags = [sys.argv[3]] if len(sys.argv) > 3 else ["bell"]
    prio = int(sys.argv[4]) if len(sys.argv) > 4 else 3
    print(send_alert(msg, title, tags, prio))
