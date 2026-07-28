"""
ACE server launcher — binds ONLY to the Tailscale interface.

Why not `uvicorn --host 0.0.0.0`? 0.0.0.0 listens on EVERY network interface,
so anyone on the same wifi/LAN could reach the dashboard directly, bypassing
Tailscale entirely. Real money and API keys live behind this dashboard, so we
bind to just the Tailscale IP — that makes it reachable over the tailnet (your
phone, your other devices) and nowhere else.

Boot-safe: right after a reboot the server may start before Tailscale is up
(both launch around logon). We wait up to 90s for the Tailscale IP to appear.

Fail-safe: if Tailscale still isn't there, we bind to 127.0.0.1 (THIS PC only)
— never to the LAN — and fire a phone alert so you know remote access is off
until Tailscale is running and the server is restarted. We never silently fall
back to 0.0.0.0, because that would re-open the exact hole this file closes.
"""
import ipaddress
import os
import shutil
import subprocess
import time

PORT = 8000
CGNAT = ipaddress.ip_network("100.64.0.0/10")  # Tailscale assigns IPs in here

TAILSCALE_EXES = [
    "tailscale",  # on PATH
    r"C:\Program Files\Tailscale\tailscale.exe",
    r"C:\Program Files (x86)\Tailscale\tailscale.exe",
]


def _find_tailscale():
    """Locate the tailscale CLI: PATH first, then the usual Windows installs."""
    for cand in TAILSCALE_EXES:
        if os.sep in cand or (os.altsep and os.altsep in cand):
            if os.path.exists(cand):
                return cand
        else:
            found = shutil.which(cand)
            if found:
                return found
    return None


def _ip_from_cli():
    """Ask the tailscale CLI for the IPv4, if the CLI can be found."""
    exe = _find_tailscale()
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "ip", "-4"], capture_output=True,
                             text=True, timeout=10)
    except Exception:
        return None
    for line in out.stdout.splitlines():
        try:
            ip = ipaddress.ip_address(line.strip())
        except ValueError:
            continue
        if ip in CGNAT:
            return str(ip)
    return None


def _ip_from_ipconfig():
    """Fallback that does NOT need the tailscale CLI: read the Tailscale
    adapter's IPv4 straight from the OS. This is why a missing or relocated
    tailscale.exe no longer forces local-only mode when Tailscale is up."""
    import re
    try:
        out = subprocess.run(["ipconfig"], capture_output=True,
                             text=True, timeout=10)
    except Exception:
        return None
    for m in re.findall(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}", out.stdout):
        try:
            ip = ipaddress.ip_address(m)
        except ValueError:
            continue
        if ip in CGNAT:
            return str(ip)
    return None


def tailscale_ip():
    """This machine's Tailscale IPv4 (100.64.0.0/10), or None. Tries the
    tailscale CLI first, then reads it from the OS network config — so the
    detection no longer depends on tailscale.exe being on PATH."""
    return _ip_from_cli() or _ip_from_ipconfig()


def wait_for_tailscale(max_wait=150, step=3):
    ip = tailscale_ip()
    deadline = time.time() + max_wait
    while ip is None and time.time() < deadline:
        print("  ...waiting for Tailscale to come up...")
        time.sleep(step)
        ip = tailscale_ip()
    return ip


def _alert_local_only():
    try:
        from app import notify
        notify.send_alert(
            "Tailscale wasn't detected at startup, so ACE is running in "
            "LOCAL-ONLY mode. Phone / remote access is off until Tailscale is "
            "up and the server is restarted.",
            title="ACE — local-only mode", tags=["warning"], priority=4)
    except Exception as e:
        print(f"    (could not send phone alert: {e})")


def main():
    import socket
    import uvicorn

    ip = wait_for_tailscale()

    # Listen on localhost ALWAYS (so the dashboard works on THIS PC at
    # http://localhost:8000), plus the Tailscale IP when it's up (so your phone
    # and other tailnet devices can reach it). We deliberately never bind
    # 0.0.0.0 — that would expose the dashboard to the whole local network.
    # Binding the sockets ourselves also lets us catch a port-in-use error
    # cleanly instead of uvicorn swallowing it and the window looking "stuck".
    def _make_socket(h):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((h, PORT))   # asyncio/uvicorn calls listen() itself
            return s
        except OSError as e:
            print(f"    could not bind {h}:{PORT} ({e})")
            s.close()
            return None

    socks, bound = [], []
    for h in ["127.0.0.1"] + ([ip] if ip else []):
        s = _make_socket(h)
        if s:
            socks.append(s)
            bound.append(h)

    if not socks:
        print("=== ERROR: port 8000 is already in use ===")
        print("    Another ACE server is probably still running. Close that")
        print("    window (or reboot) and start ACE again.")
        return

    if ip and ip in bound:
        print(f"=== ACE listening on http://localhost:{PORT} (this PC) and "
              f"http://{ip}:{PORT} (phone / tailnet) ===")
    else:
        print(f"=== ACE listening on http://localhost:{PORT} (THIS PC ONLY) ===")
        print("    Tailscale wasn't detected, so phone / remote access is off until")
        print("    Tailscale is up and you restart. The LAN still can't reach it.")
        _alert_local_only()

    server = uvicorn.Server(uvicorn.Config("app.main:app", log_level="info"))
    server.run(sockets=socks)


if __name__ == "__main__":
    main()
