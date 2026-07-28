"""
External dead-man's-switch heartbeat.

The problem this solves: the "ACE Server Stopped" alert is sent by the PC
itself, so if the PC loses power, reboots, or drops off the network, the
process dies before it can send anything — you only hear about it once the
machine comes back. A process can't reliably announce its own death.

The fix: while the server is alive, ping healthchecks.io (or any URL in
HEALTHCHECK_URL) every few minutes. If those pings STOP, healthchecks.io
notices from the outside and pushes to your phone. This is purely OUTBOUND —
nothing is exposed to the internet, no port forwarding, Tailscale untouched.

Setup (one time):
1. Make a free check at https://healthchecks.io
2. Set Period = 5 min, Grace = 5 min (alerts if ~10 min of silence).
3. Copy its ping URL into .env as HEALTHCHECK_URL=https://hc-ping.com/xxxx
4. In the check's Integrations, add a Webhook that POSTs to your ntfy topic
   so the down-alert lands on your phone (see notes at the bottom).

The server starts this automatically (app.main). Test a single ping with:
    python -m app.heartbeat
"""
import threading
import time

import requests

from app import config

PING_INTERVAL_SEC = 30  # ping every 30s (set healthchecks grace >= 2 min so a
                        # single dropped ping from a network blip can't false-alarm)


def ping(kind: str = "") -> bool:
    """Send one heartbeat. kind='' = alive, 'start' = boot, 'fail' = failure.
    Returns True on success. Never raises — heartbeat must not break anything."""
    url = config.HEALTHCHECK_URL
    ok = False
    if url:
        u = url.rstrip("/") + "/" + kind if kind else url
        try:
            ok = requests.get(u, timeout=10).status_code == 200
        except Exception:
            ok = False
    _record(ok, kind)
    return ok


def _record(ok: bool, kind: str) -> None:
    """Write the last-ping result to disk so the dashboard's System page can
    show 'heartbeat: Ns ago' — makes 'did it stop?' answerable at a glance."""
    try:
        from datetime import datetime, timezone
        import json
        from pathlib import Path
        p = Path(__file__).resolve().parent.parent / "memory" / "heartbeat.json"
        p.parent.mkdir(exist_ok=True)
        p.write_text(json.dumps({
            "at": datetime.now(timezone.utc).isoformat(),
            "ok": bool(ok), "kind": kind or "beat",
            "interval_sec": PING_INTERVAL_SEC,
        }), encoding="utf-8")
    except Exception:
        pass


def _loop() -> None:
    ping("start")  # tells healthchecks.io we just came up
    while True:
        # Bulletproof: NOTHING inside may kill the loop. A ping already can't
        # raise, but the whole body is guarded so the heartbeat can never
        # silently die and leave you thinking the server is down.
        try:
            time.sleep(PING_INTERVAL_SEC)
            ping()
        except Exception:
            try:
                time.sleep(PING_INTERVAL_SEC)
            except Exception:
                pass


def start_background() -> bool:
    """Launch the heartbeat on a daemon thread. No-op if no URL is configured.
    Returns True if the heartbeat started."""
    if not config.HEALTHCHECK_URL:
        return False
    t = threading.Thread(target=_loop, name="heartbeat", daemon=True)
    t.start()
    return True


def status() -> dict | None:
    """Last-ping record for the dashboard, or None if it has never pinged."""
    try:
        import json
        from pathlib import Path
        p = Path(__file__).resolve().parent.parent / "memory" / "heartbeat.json"
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


if __name__ == "__main__":
    if not config.HEALTHCHECK_URL:
        print("HEALTHCHECK_URL is not set in .env — nothing to ping.\n"
              "Add HEALTHCHECK_URL=https://hc-ping.com/your-uuid to .env.")
    else:
        ok = ping()
        print(f"Ping {'succeeded' if ok else 'FAILED'} -> {config.HEALTHCHECK_URL}")
