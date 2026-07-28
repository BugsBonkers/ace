@echo off
set PYTHONUTF8=1
rem Weekly backup of ACE to a separate folder outside the project.
rem Copies code + research (memory) + keys (.env); skips the rebuildable venv.
robocopy "%~dp0." "%~dp0..\TradingServer-backup" /MIR /XD venv __pycache__ /XF *.pyc > "%USERPROFILE%\ace_backup.log" 2>&1
