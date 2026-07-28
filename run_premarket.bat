@echo off
set PYTHONUTF8=1
rem Pre-market news brief. Scheduled weekdays 7:30 AM, before the 8:30 push.
cd /d "%~dp0"
call venv\Scripts\activate.bat
python -m app.premarket >> reports\premarket_runs.log 2>&1
if errorlevel 1 python -m app.notify "The pre-market news brief failed. Check reports\premarket_runs.log" "Pre-market Brief Failed" warning 3
