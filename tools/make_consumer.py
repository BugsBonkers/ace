"""
Regenerate the consumer release folder from this (full) build.

WHY THIS EXISTS
---------------
The consumer build is NOT a fork. It is the same codebase with the research
engines left out. Everything that differs between the two builds is decided at
RUNTIME by app/main.py's /api/features endpoint, which reports what this install
can actually do, and the dashboard hides the rest.

That means keeping them in sync costs nothing: you edit one file, you run this
script, you push. There is no second copy of main.py to remember to patch.

USAGE (from the TradingServer root, with the venv active)
---------------------------------------------------------
    python tools\\make_consumer.py                 # -> ..\\ace-consumer
    python tools\\make_consumer.py --out C:\\path   # somewhere else
    python tools\\make_consumer.py --check         # dry run, prints the plan

Then, in the release folder:
    git add -A && git commit -m "sync from main build" && git push

SAFETY
------
The copy is an ALLOWLIST, not a blocklist. Nothing gets into the release unless
it is named below. A new file you add to the full build will be *excluded* until
you add it here on purpose — which is the correct failure direction, because the
opposite mistake publishes your API keys.

After copying, the script re-scans the output for anything that looks like a
secret and refuses to finish if it finds one.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# --- The allowlist -----------------------------------------------------------
# Engine modules deliberately absent: evolver.py, gp.py, strategy_lab.py,
# walkforward.py. Their absence is what /api/features detects.
APP_MODULES = [
    "accounts.py", "alpaca_client.py", "analyst.py", "backtest.py", "chat.py",
    "config.py", "data.py", "fetch_history.py", "heartbeat.py", "macro.py",
    "main.py", "montecarlo.py", "morning.py", "night.py", "notify.py",
    "premarket.py", "rotation.py", "strategy.py", "trader.py",
]

STATIC_FILES = [
    "app.js", "index.html", "style.css", "signature.woff", "chart.umd.min.js",
]

ROOT_FILES = [
    "serve.py", "requirements.txt",
    "run_server.bat", "run_trader.bat", "run_morning.bat",
    "run_premarket.bat", "run_analyst.bat", "run_backup.bat",
]

# Consumer-only files. These live in the release folder and are NOT copied from
# the full build — they're maintained in the release repo itself.
CONSUMER_ONLY = [
    "SETUP.md", "README.md", ".gitignore", ".env.example",
    "setup.ps1", "update.bat", "make_shortcuts.ps1", "schedule_tasks.ps1",
    "tools/make_consumer.py",
]

# Never copied, under any circumstances. Belt and braces on top of the allowlist.
FORBIDDEN_NAMES = {".env", "accounts.json", "memory", "reports", "venv",
                   "__pycache__", "data", ".git"}

# --- Secret scanner ----------------------------------------------------------
SECRET_PATTERNS = [
    (r"\bPK[A-Z0-9]{16,}\b",        "Alpaca paper key ID"),
    (r"\bAK[A-Z0-9]{16,}\b",        "Alpaca LIVE key ID"),
    (r"sk-ant-[A-Za-z0-9_\-]{10,}", "Anthropic API key"),
    (r"hc-ping\.com/[0-9a-f\-]{8,}", "healthchecks.io ping URL"),
    (r"ntfy\.sh/[A-Za-z0-9_\-]{4,}", "ntfy topic"),
    (r"\b100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b",
     "Tailscale IP address"),
    (r"C:\\Users\\[A-Za-z0-9._-]+", "a personal Windows user path"),
]
# Lines that legitimately contain a pattern-shaped string (docs, placeholders).
SCAN_ALLOW = [
    "100.64.0.0/10",          # the CGNAT range constant in serve.py
    "PKXXXXXXXXXXXXXXXXXX",   # the .env.example placeholder
    "sk-ant-...",
    "C:\\Users\\<you>",
]
SCAN_EXT = {".py", ".js", ".html", ".css", ".bat", ".ps1", ".md", ".txt", ".json"}


def scan_for_secrets(root: Path) -> list[str]:
    hits = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in SCAN_EXT:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if any(a in line for a in SCAN_ALLOW):
                continue
            for pat, label in SECRET_PATTERNS:
                if re.search(pat, line):
                    rel = p.relative_to(root)
                    hits.append(f"{rel}:{i}  looks like {label}\n    {line.strip()[:120]}")
    return hits


# --- Integrity checks --------------------------------------------------------
# Things that must be true of every published release. Each one is here because
# the opposite would ship silently and go unnoticed for weeks: branding quietly
# stripped by an edit, or a template that defaults a stranger's install to real
# money.
BRANDING_REQUIRED = {
    "static/index.html": ['<p class="house">MARRICK CAPITAL</p>',
                          '<span class="signature">S. Marrick</span>'],
}
# If these ever reappear, branding has been turned back into a user setting.
BRANDING_FORBIDDEN = ["HOUSE_NAME", "OWNER_SIGNATURE"]


def check_integrity(root: Path) -> list[str]:
    problems: list[str] = []

    # 1. Fixed branding is present.
    for rel, needles in BRANDING_REQUIRED.items():
        p = root / rel
        text = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        for n in needles:
            if n not in text:
                problems.append(f"{rel}: fixed branding missing -> {n}")

    # 2. Branding is not configurable anywhere.
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in SCAN_EXT:
            continue
        if p.name == "make_consumer.py":
            continue          # this file names the tokens on purpose
        text = p.read_text(encoding="utf-8", errors="replace")
        for token in BRANDING_FORBIDDEN:
            if token in text:
                problems.append(
                    f"{p.relative_to(root)}: '{token}' is back — branding must "
                    f"not be user-configurable.")

    # 3. The shipped template defaults to paper. Live is supported, but a fresh
    #    install must never start out pointed at real money.
    env = root / ".env.example"
    if not env.exists():
        problems.append(".env.example is missing.")
    elif "ALPACA_PAPER=true" not in env.read_text(encoding="utf-8",
                                                  errors="replace"):
        problems.append(".env.example does not default to ALPACA_PAPER=true.")

    # 4. .gitignore still blocks what must never be published.
    gi = root / ".gitignore"
    if not gi.exists():
        problems.append(".gitignore is missing — do not push without it.")
    else:
        gtext = gi.read_text(encoding="utf-8", errors="replace")
        for must in (".env", "accounts.json", "memory/", "reports/"):
            if must not in gtext:
                problems.append(f".gitignore no longer blocks '{must}'.")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description="Regenerate the consumer release.")
    ap.add_argument("--out", default=str(ROOT.parent / "ace-consumer"),
                    help="release folder (default: ..\\ace-consumer)")
    ap.add_argument("--check", action="store_true",
                    help="print what would happen; copy nothing")
    args = ap.parse_args()

    out = Path(args.out).resolve()
    if out == ROOT:
        print("[STOP] output folder is the source folder.")
        return 1
    if out.name in FORBIDDEN_NAMES:
        print(f"[STOP] refusing to write to '{out.name}'.")
        return 1

    plan: list[tuple[Path, Path]] = []
    missing: list[str] = []

    for name in APP_MODULES:
        src = ROOT / "app" / name
        (plan.append((src, out / "app" / name)) if src.exists()
         else missing.append(f"app/{name}"))
    for name in STATIC_FILES:
        src = ROOT / "static" / name
        (plan.append((src, out / "static" / name)) if src.exists()
         else missing.append(f"static/{name}"))
    for name in ROOT_FILES:
        src = ROOT / name
        (plan.append((src, out / name)) if src.exists() else missing.append(name))

    if missing:
        print("[STOP] these allowlisted files are missing from the source build:")
        for m in missing:
            print(f"    {m}")
        return 1

    print(f"Source : {ROOT}")
    print(f"Release: {out}")
    print(f"Copying {len(plan)} files.")
    print("Excluded on purpose: evolver.py, gp.py, strategy_lab.py, "
          "walkforward.py, .env, memory/, reports/, accounts.json, venv/, data/")

    if args.check:
        for s, d in plan:
            print(f"    {s.relative_to(ROOT)}")
        print("\n[dry run] nothing written.")
        return 0

    if not out.exists():
        print(f"\n[STOP] {out} does not exist.\n"
              f"       Clone the release repo there first, so this script only\n"
              f"       ever overwrites tracked files inside a git checkout:\n"
              f"           git clone <release-repo-url> \"{out}\"")
        return 1

    for s, d in plan:
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(s, d)

    # Consumer-only files must already be present in the release checkout.
    absent = [f for f in CONSUMER_ONLY if not (out / f).exists()]
    if absent:
        print("\n[!] These consumer-only files are missing from the release "
              "folder (the brother's install needs them):")
        for f in absent:
            print(f"      {f}")

    print("\nScanning the release for anything that looks like a secret...")
    hits = scan_for_secrets(out)
    if hits:
        print("\n[STOP] DO NOT PUSH. Found:")
        for h in hits:
            print(f"    {h}")
        return 1

    print("Checking release integrity (branding, paper default, .gitignore)...")
    problems = check_integrity(out)
    if problems:
        print("\n[STOP] DO NOT PUSH. Problems:")
        for p in problems:
            print(f"    {p}")
        return 1

    # Hard stop on the files that must never exist in a public release.
    leaked = [n for n in (".env", "accounts.json") if (out / n).exists()]
    leaked += [n for n in ("memory", "reports") if (out / n).is_dir()
               and any((out / n).iterdir())]
    if leaked:
        print(f"\n[STOP] private artifacts present in the release: {leaked}")
        return 1

    print("Clean. No secrets found.")
    print(f"\nDone. Now:\n    cd \"{out}\"\n    git add -A\n"
          f"    git commit -m \"sync from main build\"\n    git push")
    return 0


if __name__ == "__main__":
    sys.exit(main())
