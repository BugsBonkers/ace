@echo off
set PYTHONUTF8=1
rem ACE dashboard server. Runs at logon via Task Scheduler.
cd /d "%~dp0"
call venv\Scripts\activate.bat
rem serve.py binds ONLY to the Tailscale interface (tailnet-only access), waits
rem for Tailscale at boot, and fails safe to local-only + a phone alert if it
rem never comes up. See serve.py for the full rationale.
rem Online/offline phone alerts are handled by the healthchecks.io heartbeat
rem (app.heartbeat, started inside the server). It catches BOTH a server crash
rem and a full PC/network death.
python serve.py
rem serve.py runs forever - reaching this line means it stopped or crashed.
rem (No alert here on purpose: the heartbeat's missed pings trigger the
rem healthchecks.io "down" push instead.)
