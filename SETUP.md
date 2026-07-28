# ACE — Setup Guide

**Autonomous Capital Engine.** A trading system that runs on your own PC, trades a
simulated (paper) account automatically on a schedule, pushes what it did to your
phone, and gives you a dashboard you can open from anywhere.

Everything runs locally. There is no cloud account, no subscription, and nothing
about your account ever leaves your computer except the calls it makes directly
to Alpaca (your broker) and, optionally, Anthropic (for the AI features).

Read this once end to end before starting. Total time: about 45 minutes, most of
it waiting on downloads.

---

## Table of contents

1. [What you're installing and why](#1-what-youre-installing-and-why)
2. [Install the software you need](#2-install-the-software-you-need)
3. [Get the ACE folder onto your PC](#3-get-the-ace-folder-onto-your-pc)
4. [Get your Alpaca keys](#4-get-your-alpaca-keys)
5. [Run the installer](#5-run-the-installer)
6. [First launch](#6-first-launch)
7. [Phone alerts with ntfy](#7-phone-alerts-with-ntfy)
8. [Phone access with Tailscale](#8-phone-access-with-tailscale)
9. [The dead-man's switch](#9-the-dead-mans-switch)
10. [Turning on automatic trading](#10-turning-on-automatic-trading)
11. [Optional: the AI features](#11-optional-the-ai-features)
12. [How to update](#12-how-to-update)
13. [Using the dashboard](#13-using-the-dashboard)
14. [When something breaks](#14-when-something-breaks)
15. [Rules to actually follow](#15-rules-to-actually-follow)
16. [Going live with real money](#16-going-live-with-real-money)

---

## 1. What you're installing and why

Four pieces of software, only two of which are strictly required.

**Python** is the language the system is written in. Required. Free.

**Git** is what lets you pull down new versions with one double-click instead of
re-downloading a zip every time. Strongly recommended — without it the update
button doesn't work.

**Tailscale** is a private network that connects just your own devices. It's what
lets you open the dashboard on your phone from anywhere without exposing anything
to the internet. Optional, but it's the difference between "a thing on my desk"
and "a thing I can check from work." Free for personal use.

**ntfy** is a free phone app that receives the push notifications the system
sends — what it traded, what it saw, what went wrong. Optional but you'll want it.

Two accounts:

**Alpaca** is the broker. Start with a paper (fake money) account: required,
free, no funding, no credit card, no bank connection, just an email. Alpaca also
does real brokerage accounts and ACE supports those too — that's
[section 16](#16-going-live-with-real-money), and it's a decision for later.

**Anthropic** gives you a Claude API key, which unlocks the Analyst and Chat tabs.
Optional and pay-as-you-go — a few cents per report. Everything else works fine
without it, and those two tabs will just show a message telling you how to turn
them on.

---

## 2. Install the software you need

### Python

Go to <https://www.python.org/downloads/> and download the latest Python 3 for
Windows.

**On the very first screen of the installer, tick the checkbox that says "Add
python.exe to PATH" before you click Install Now.** It is at the bottom, it is
easy to miss, and if you miss it nothing else in this guide will work. If you
already installed Python without ticking it, just run the installer again and
choose Modify.

Restart your PC after installing.

To confirm it worked: press `Win + R`, type `cmd`, press Enter, then type:

```
python --version
```

You should see something like `Python 3.12.4`. If you get "not recognized," the
PATH box wasn't ticked.

### Git

Go to <https://git-scm.com/download/win> and run the installer. Click Next through
every screen — every default is fine. Restart your PC.

Confirm the same way, in `cmd`:

```
git --version
```

---

## 3. Get the ACE folder onto your PC

Open Command Prompt (`Win + R`, type `cmd`, Enter) and run these two lines,
one at a time. Replace the URL with the actual repository link you were given.

```
cd %USERPROFILE%
git clone https://github.com/YOUR-BROTHERS-REPO/ace.git TradingServer
```

That creates `C:\Users\<you>\TradingServer` with everything inside.

**Why clone instead of downloading the zip:** cloning is what makes `update.bat`
work. If you download a zip, you'll have to re-download and manually re-copy the
folder every single time there's a new version, and you will eventually
overwrite your own `.env` by accident doing it. Use git.

---

## 4. Get your Alpaca keys

Go to <https://app.alpaca.markets> and sign up. It's an email and a password —
paper trading requires no identity verification and no money.

Once you're in:

1. Look at the top-left of the page. There's a toggle that says **Live** or
   **Paper**. **Make sure it says Paper.** This is the single most important
   click in this entire guide.
2. On the Home dashboard, find the **API Keys** panel on the right.
3. Click **Generate New Key**.
4. A box appears with a **Key ID** and a **Secret Key**. Copy both somewhere
   safe right now.

**The secret is shown exactly once.** Close that box without copying it and you
have to delete the key and generate a new one. That's not a disaster, but don't
make yourself do it twice.

A paper Key ID starts with **PK**; a live one starts with **AK**. For now you
want `PK` — if yours starts with `AK` you were on the Live toggle, so delete that
key, flip to Paper, and generate again.

Real-money trading is supported and you can switch to it whenever you decide
you're ready — [section 16](#16-going-live-with-real-money) walks through it. It
is a different set of keys and a different `.env` line, deliberately, so you
can't end up there by accident.

---

## 5. Run the installer

Open the `TradingServer` folder in File Explorer.

Right-click **`setup.ps1`** → **Run with PowerShell**.

If Windows refuses to run it ("running scripts is disabled on this system"),
that's a default security setting. Open PowerShell in that folder — hold Shift,
right-click empty space in the folder, choose "Open PowerShell window here" — and
run:

```
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

That runs this one script with the restriction lifted, without changing your
system's security settings permanently.

The installer will check Python, build an isolated Python environment inside the
folder (`venv\`), install the libraries, create your folders, and then open
Notepad on a file called `.env`.

In that file, replace the placeholder values:

```
ALPACA_API_KEY=PK...your key id...
ALPACA_SECRET_KEY=...your secret...
ALPACA_PAPER=true
```

Save and close Notepad. The installer then tries to connect to Alpaca and tells
you whether it worked. Leave everything else in `.env` blank for now — we'll come
back to it.

**`.env` is the one file you must never share.** It holds your broker keys. Don't
screenshot it, don't paste it into a chat, don't email it. It's already excluded
from git so it can never be published by accident.

---

## 6. First launch

Double-click **`run_server.bat`**.

A black console window opens and stays open. That window *is* the server — if
you close it, the dashboard goes down. Minimize it, don't close it.

Then open a browser and go to:

```
http://127.0.0.1:8000
```

You should see the dashboard with your paper account balance on it — $100,000 by
default, since that's what Alpaca hands out.

If the browser says it can't connect, look at the console window. It usually says
exactly what's wrong, and section 14 covers the common ones.

There is no login screen, and that's deliberate. The server only listens on this
PC and on your private Tailscale network — it is not reachable from the internet
or even from other devices on your wifi. A password would only protect against
someone who already got onto your private network, at which point a password is
not what saves you.

---

## 7. Phone alerts with ntfy

This is how the system talks to you: what it traded each morning, what the
pre-market news looks like, and — more importantly — when something fails.

1. Install **ntfy** from the App Store or Play Store. It's free, no account.
2. Open it, tap the **+** button.
3. It asks for a topic name. **Invent one that nobody could guess.** A topic name
   is effectively the password — anyone who knows it can read your alerts. Do not
   use `ace` or `trading` or your name. Use something like
   `ace-x7k2mq4-alerts`.
4. Subscribe to it.
5. Open `.env` in Notepad and put that exact same string on the `NTFY_TOPIC` line:

   ```
   NTFY_TOPIC=ace-x7k2mq4-alerts
   ```

6. Save, close the server console window, and double-click `run_server.bat` again.

To test it, wait for the next scheduled run, or just trust it — the first morning
push will tell you.

---

## 8. Phone access with Tailscale

Tailscale builds a private network containing only your own devices. Your phone
can then reach your PC's dashboard from anywhere — coffee shop, work, another
country — without opening a single port on your router and without your PC being
visible to the internet.

1. Sign up at <https://tailscale.com> (free personal plan; sign in with Google or
   GitHub).
2. Install Tailscale on your **PC**, sign in, and let it connect.
3. Install Tailscale on your **phone**, sign in with **the same account**, and
   turn it on.
4. On the PC, open the Tailscale menu (system tray) and find your PC's Tailscale
   IP address. It looks like `100.x.x.x`.
5. On your phone's browser, go to:

   ```
   http://100.x.x.x:8000
   ```

   using your PC's actual Tailscale IP.

6. In iOS Safari or Android Chrome, use "Add to Home Screen" so it behaves like a
   real app.

The server deliberately binds *only* to `127.0.0.1` (this PC) and your Tailscale
address. It never binds to `0.0.0.0`, which would expose it to everyone on your
wifi. If Tailscale isn't running when the server starts, the server waits for it,
and if it never appears the server falls back to this-PC-only and tells you —
it will never silently open itself up to the network.

Your phone must have Tailscale **on** to reach the dashboard. If the page won't
load away from home, that's almost always the reason.

---

## 9. The dead-man's switch

Everything above tells you when the system *fails*. Nothing above tells you when
the system *stops existing* — power cut, Windows update reboot, laptop lid closed,
internet down. A dead PC can't send you an alert saying it's dead.

healthchecks.io solves that from the outside. The server pings a URL every few
minutes while it's alive. If those pings stop, healthchecks.io notices and emails
or pushes you.

1. Sign up free at <https://healthchecks.io>.
2. Create a new check. Name it "ACE".
3. Set **Period** to 15 minutes and **Grace** to 20 minutes.
4. Copy the **Ping URL** it gives you.
5. Put it in `.env`:

   ```
   HEALTHCHECK_URL=https://hc-ping.com/your-unique-id-here
   ```

6. Restart the server.

Five minutes of setup, and it's the single most valuable alert you'll get.

---

## 10. Turning on automatic trading

Up to now nothing trades on its own. This step schedules it.

Right-click **`schedule_tasks.ps1`** → **Run with PowerShell**.

It registers six Windows scheduled jobs:

| Job | When | What it does |
|---|---|---|
| ACE Server | at logon | starts the dashboard automatically |
| ACE Pre-market | 7:30 AM ET, weekdays | news brief to your phone |
| ACE Morning | 8:30 AM ET, weekdays | account summary to your phone |
| **ACE Trader** | **9:45 AM ET, weekdays** | **places the actual trades** |
| ACE Analyst | 6:00 PM ET, weekdays | nightly AI review (needs a Claude key) |
| ACE Backup | Sunday 3:00 AM | copies the folder next door |

If you're not on Eastern Time, the script converts the market times to your local
clock automatically and tells you what it registered. **Re-run it after daylight
saving changes** if you're outside Eastern, or the jobs drift by an hour.

**These only run while the PC is on and you are logged in.** A sleeping laptop
does not trade. Go to Settings → System → Power → Screen and sleep, and set sleep
to Never.

To undo all of this:

```
powershell -ExecutionPolicy Bypass -File .\schedule_tasks.ps1 -Remove
```

You can also stop trading instantly at any time from the dashboard — there's a
pause switch on the Overview tab. Use that rather than deleting tasks if you just
want to sit out for a while.

---

## 11. Optional: the AI features

The **Analyst** tab writes a nightly plain-English review of what your account
did and why. The **Chat** tab lets you ask questions about your own positions,
request backtests in plain English, and switch strategies by asking.

Both are locked until you add a Claude API key. Until then the tabs are still
there, showing a note telling you how to unlock them.

1. Go to <https://console.anthropic.com>, sign up, and go to **Settings → API
   Keys → Create Key**.
2. **This is pay-as-you-go and is not the same as a Claude.ai subscription.** A
   Claude Pro or Max plan does *not* include API credit. You add credit to the API
   console separately.
3. Under **Billing**, set a monthly spend limit. Do this before you use it.
   Something like $5 is plenty.
4. Put the key in `.env`:

   ```
   ANTHROPIC_API_KEY=sk-ant-...
   ```

5. Restart the server and hard-refresh the dashboard (`Ctrl + Shift + R`).

Rough cost: a few cents per analyst report, a fraction of a cent per chat message.
Running the nightly analyst every weekday is on the order of a dollar a month.

---

## 12. How to update

Double-click **`update.bat`**.

It pulls the latest code, reinstalls anything new, and tells you to restart. Then
close the server console window, double-click `run_server.bat` again, and
hard-refresh the dashboard with `Ctrl + Shift + R`.

Your `.env`, your account data, your history, and your logs are never touched —
they're excluded from version control specifically so an update can't clobber
them.

If `update.bat` says you have local changes, that means you edited a tracked file.
Either shelve your edits (`git stash`) or throw them away
(`git checkout -- .`) and run it again. It refuses to overwrite your work
silently.

---

## 13. Using the dashboard

**Overview** — account value, cash, buying power, and the portfolio chart. The
gray line on the chart is what the same money would have done sitting in SPY
(the S&P 500), so you can see whether the strategy is actually adding anything.
It re-anchors on deposits and withdrawals, so adding money doesn't fake a win.
Below the chart: today's signal with the reasoning, the strategy picker, and the
pause switch.

**Activity** — open positions and recent orders, with realized P&L.

**Analyst** — the nightly AI review. Needs a Claude key.

**Chat** — ask ACE about your account. Needs a Claude key.

**System** — the schedule, when each job last ran and whether it succeeded, recent
notifications, and the running build number.

Two strategies are available in the picker:

**Dual-momentum rotation** holds the top few ETFs by trailing return, rebalanced
monthly, and rotates anything with negative momentum into Treasuries. It's the
more diversified and generally the more sensible default.

**GP Champion** is a machine-invented rule that goes long the S&P or sits in cash.
Its rule is frozen on purpose and has no settings — it was validated on data it
had never seen, and re-tuning a validated rule is how you overfit it back into
uselessness.

Neither has been proven with real money. Both have been backtested. Those are
very different things.

---

## 14. When something breaks

**"python is not recognized"** — Python isn't on PATH. Re-run the Python
installer, choose Modify, and make sure "Add python.exe to PATH" is ticked.
Restart.

**"running scripts is disabled on this system"** — Windows blocking PowerShell
scripts. Use the `powershell -ExecutionPolicy Bypass -File .\script.ps1` form
shown in section 5.

**The browser can't connect to 127.0.0.1:8000** — the server isn't running.
Double-click `run_server.bat` and read the console window; it prints the reason.

**"Alpaca API keys are missing"** — either `.env` doesn't exist yet, or it got
saved as `.env.txt`. Notepad does this. Turn on file extensions in File Explorer
(View → Show → File name extensions) and check the real name.

**403 or "forbidden" from Alpaca** — you're using a live key with
`ALPACA_PAPER=true`, or a paper key with `false`. Paper key IDs start with `PK`.

**The dashboard on my phone stopped working** — Tailscale is off on your phone,
or the PC is asleep, or the server window got closed.

**The dashboard looks like an old version after updating** — browser cache.
`Ctrl + Shift + R` on desktop. On an iPhone home-screen app, delete the icon and
re-add it.

**Nothing traded this morning** — check the System tab for the last Trader run.
Common causes: PC was asleep, market holiday, or trading is paused. The strategy
also legitimately decides to hold cash sometimes; that's not a failure.

---

## 15. Rules to actually follow

**Start on paper and stay there for months.** Real money is fully supported —
section 16 covers it — but treat the switch as a separate decision made on
evidence you've actually collected, not a setting you flip because you're bored.

**Never share `.env`, and never share your Alpaca secret.** If you think one
leaked, go to the Alpaca dashboard and delete the key immediately. It takes ten
seconds to make a new one.

**The backtests are not promises.** Every strategy here looks good on historical
data — that's the only reason it survived long enough to ship. Historical
performance is the *minimum* bar, not evidence. Forward paper trading over months
is the real test, and that's what you're starting today.

**Watch the drawdown, not the return.** A strategy that makes 20% a year and loses
40% at some point is not obviously better than one that makes 9% and loses 12%.
The number that matters is the one you'd have to sit through.

**Don't override it manually.** The whole point is that the rules run the same way
every day regardless of how you feel about the market that morning. If you want to
stop, use the pause switch — deliberately, not reactively.

---

## 16. Going live with real money

This is not a paper-only build. When you're ready, the primary account switches
to real money from your own `.env`. Nobody has to unlock anything for you.

### Before you switch

There's no rule that makes you wait, so here's the honest version of why you
should. Paper trading tests two different things and only one of them is the
strategy. The other is the machine: your PC staying awake, Task Scheduler
actually firing at 9:45, your internet not dropping mid-order, the alerts
reaching your phone, and — mostly — you not turning it off during a bad week.
The second one takes months of real calendar time to test and cannot be rushed.

Concretely, before you flip it:

- Run on paper across at least one drawdown you found unpleasant, and confirm
  you left it alone through the whole thing.
- Confirm the scheduled jobs have been firing on time for weeks. Check the
  System tab — every job should show a recent successful run.
- Decide the amount in advance and treat it as spent. If losing all of it would
  change anything about your life, the number is too big.

### Making the switch

1. Go to <https://app.alpaca.markets> and complete the live account application.
   This one *does* need identity verification and funding — it's a real
   brokerage account, unlike the paper one.
2. Flip the toggle in the top-left from **Paper** to **Live**, then generate a
   new API key pair. Live Key IDs start with **`AK`**. The secret is shown once.
3. Open `.env` and change three lines:

   ```
   ALPACA_API_KEY=AK...your live key id...
   ALPACA_SECRET_KEY=...your live secret...
   ALPACA_PAPER=false
   ```

4. Close the server window and double-click `run_server.bat` again. Nothing
   re-reads `.env` while running, so without a restart you're still on paper.

### How you'll know it took

Three things change, all of them deliberately hard to miss:

- The server console prints a boxed `THE PRIMARY ACCOUNT IS TRADING REAL MONEY`
  warning every time it starts.
- The dashboard header reads **LIVE — REAL MONEY** in red instead of the normal
  tagline.
- `setup.ps1`, if you re-run it, prints the same warning in red.

If you don't see all three, you are still on paper — which is a feature, not a
problem to work around.

### Going back

Set `ALPACA_PAPER=true`, put your paper keys back, restart. Any positions you
opened live stay open in your live Alpaca account until *you* close them — the
switch changes which account ACE talks to, it does not liquidate anything.

### A second live account instead

You don't have to convert the primary one. The dashboard's Accounts panel adds
extra accounts, each with its own keys, strategy, and paper/live mode. Adding a
live one there requires typing `GO LIVE` to confirm, and it runs alongside your
paper account rather than replacing it. That's the lower-risk way to start:
paper account keeps its track record, live account starts small next to it.
