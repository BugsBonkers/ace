@echo off
set PYTHONUTF8=1
rem Morning push report. Scheduled weekdays 8:30 AM.
cd /d "%~dp0"
call venv\Scripts\activate.bat
python -m app.morning >> reports\morning_runs.log 2>&1
if errorlevel 1 python -m app.notify "The morning brief failed to send. Check reports\morning_runs.log" "Morning Brief Failed" warning 4
