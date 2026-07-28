@echo off
set PYTHONUTF8=1
rem Daily paper-trading run. Scheduled via Task Scheduler (weekdays 9:45 AM).
cd /d "%~dp0"
call venv\Scripts\activate.bat
python -m app.trader >> reports\trader_runs.log 2>&1
if errorlevel 1 python -m app.notify "The 9:45 AM trading run failed - no trade was placed today. Check reports\trader_runs.log" "Trade Run Failed" warning 5
