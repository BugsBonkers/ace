@echo off
set PYTHONUTF8=1
rem Nightly off-hours AI run: analyst report, then the night brain.
cd /d "%~dp0"
call venv\Scripts\activate.bat

rem Both jobs below need a Claude API key. Without one they'd exit non-zero
rem every single night and fire a "failed" push, training you to ignore your
rem own alerts. So check first and skip quietly instead.
python -c "import sys; from app import config; sys.exit(0 if config.ANTHROPIC_API_KEY else 1)" >nul 2>&1
if errorlevel 1 (
  echo [skipped] No ANTHROPIC_API_KEY in .env - the AI analyst is turned off. >> reports\analyst_runs.log
  exit /b 0
)

python -m app.analyst >> reports\analyst_runs.log 2>&1
if errorlevel 1 python -m app.notify "The nightly analyst report failed. Check reports\analyst_runs.log" "Analyst Failed" warning 4
python -m app.night >> reports\night_runs.log 2>&1
if errorlevel 1 python -m app.notify "The nightly research brain failed - no post-mortems or research tonight. Check reports\night_runs.log" "Night Brain Failed" warning 4
