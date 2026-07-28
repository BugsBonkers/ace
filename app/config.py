"""
Loads settings from the .env file so we never hard-code secrets in the code.
"""
import os
import sys

from dotenv import load_dotenv

# Force UTF-8 console output so emoji/arrows in messages never crash a scheduled
# run whose output is piped to a cp1252 log file (Windows default). Imported by
# every app module, so this fixes printing everywhere.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

load_dotenv()  # reads the .env file in the project root

ALPACA_API_KEY = os.getenv("ALPACA_API_KEY", "")
ALPACA_SECRET_KEY = os.getenv("ALPACA_SECRET_KEY", "")
ALPACA_PAPER = os.getenv("ALPACA_PAPER", "true").lower() == "true"

# --- AI analyst (Claude API) ---
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-5")

# --- Phone alerts (ntfy.sh push) ---
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "")

# --- External dead-man's-switch (healthchecks.io) ---
# The server pings this URL every few minutes while alive; if the pings stop,
# healthchecks.io alerts your phone from OUTSIDE (catches power loss / reboot /
# network loss that the PC could never report itself). Outbound only.
HEALTHCHECK_URL = os.getenv("HEALTHCHECK_URL", "")

# Legacy Textbelt settings (unused since the switch to ntfy).
TEXTBELT_KEY = os.getenv("TEXTBELT_KEY", "")
ALERT_PHONE = os.getenv("ALERT_PHONE", "")

# Chatbot personality — override in .env with CHAT_PERSONALITY="..." (one line).
CHAT_PERSONALITY = os.getenv(
    "CHAT_PERSONALITY",
    "Mission-focused operator on a terse team chat. Plain short sentences. "
    "Casual but all business. Disagree openly when warranted.",
)

if not ALPACA_API_KEY or not ALPACA_SECRET_KEY:
    print(
        "\n[WARNING] Alpaca API keys are missing.\n"
        "Copy .env.example to .env and fill in your paper trading keys "
        "from https://app.alpaca.markets\n"
    )

# Real money is the exception, not the default, so say so out loud every single
# time the process starts. A silent switch is how you find out in a month that
# you've been trading live since a config edit you forgot about.
if not ALPACA_PAPER:
    print(
        "\n" + "=" * 72 +
        "\n  ALPACA_PAPER=false  ->  THE PRIMARY ACCOUNT IS TRADING REAL MONEY."
        "\n  Every scheduled run places real orders with real dollars."
        "\n  Set ALPACA_PAPER=true in .env to go back to simulated trading."
        "\n" + "=" * 72 + "\n"
    )
