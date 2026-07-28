# ACE — Autonomous Capital Engine

A self-hosted algorithmic trading system. It runs on your own Windows PC, trades
an Alpaca account on a fixed schedule using rules that never change based on how
anyone feels that morning, pushes what it did to your phone, and gives you a
dashboard you can open from anywhere over a private network.

It ships pointed at a **paper** (simulated) account, and that's where you should
stay for a long time. Real-money trading is fully supported and switches on from
your own `.env` — see [Going live](SETUP.md#16-going-live-with-real-money).

Nothing here is a cloud service. There is no subscription, no account with us, and
no server that holds your data. Your keys live in one file on your own machine.

---

## Start here

**→ [SETUP.md](SETUP.md)** — the full walkthrough, from installing Python to
getting the dashboard on your phone. About 45 minutes, mostly downloads.

Short version, once the prerequisites are in place:

```
git clone <repo-url> TradingServer
cd TradingServer
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

then double-click `run_server.bat` and open <http://127.0.0.1:8000>.

---

## What it does

Every weekday it sends you a pre-market news brief at 7:30 ET and an account
summary at 8:30. At 9:45 it runs the active strategy and places whatever trades
that strategy calls for. At 6:00 PM, if you've configured the AI features, it
writes you a plain-English review of the day.

The dashboard shows your account value against what the same money would have done
sitting in the S&P 500 — including correct handling of deposits and withdrawals,
so adding cash never gets misread as the strategy winning. It shows today's signal
with the actual reasoning behind it, your open positions and realized P&L, and a
system page telling you when each scheduled job last ran and whether it worked.

Two strategies ship with it. **Dual-momentum rotation** holds the top-ranked ETFs
by trailing return, rebalances monthly, and moves anything with negative momentum
into Treasuries. **GP Champion** is a machine-invented long-or-cash rule on the
S&P, frozen deliberately — it was validated on data it had never seen, and
re-tuning a validated rule is exactly how you overfit it back into noise.

---

## Files you'll actually touch

| File | What it's for |
|---|---|
| `setup.ps1` | Run once. Installs everything. |
| `run_server.bat` | Starts the dashboard. Leave the window open. |
| `update.bat` | Pulls the newest version. One double-click. |
| `schedule_tasks.ps1` | Turns on automatic scheduled trading. |
| `make_shortcuts.ps1` | Optional desktop icons. |
| `.env` | Your keys and settings. **Never share this file.** |

---

## Requirements

Windows 10 or 11, Python 3.10+, and a free Alpaca paper trading account.

Git is strongly recommended (it's what makes `update.bat` work). Tailscale and the
ntfy phone app are optional but are what make this useful away from your desk. A
Claude API key is optional and unlocks the Analyst and Chat tabs — everything else
works without it.

---

## Security

The server binds only to `127.0.0.1` and your Tailscale address. It never binds to
`0.0.0.0`, so it is not reachable from your wifi network or from the internet.
There is no login page, by design: reaching the dashboard at all requires already
being on your private tailnet, and a password does not help against someone who
has already achieved that.

Your API keys live in `.env` on your machine and are sent to nobody except the
services they belong to. `.env`, your account data, your history, and your logs are
all excluded from version control and cannot be committed by accident.

---

## The honest part

Every strategy in here looks good on historical data. That is the only reason it
survived long enough to be included, which means it is the *minimum* bar rather
than evidence of anything. None of it has been proven with real money.

Watch the drawdown more closely than the return — the number that matters is the
one you'd actually have to sit through. Give it months on paper before you form
an opinion, and treat going live as a decision you earn rather than a line you
edit.
