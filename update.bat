@echo off
REM ============================================================================
REM ACE - one-click update.
REM
REM Pulls the newest version of the code from GitHub, reinstalls any new
REM libraries, and tells you to restart the server.
REM
REM Your private stuff is NEVER touched by this: .env, memory\, reports\, and
REM accounts.json are all listed in .gitignore, so git leaves them alone.
REM
REM Just double-click this file.
REM ============================================================================
setlocal
set PYTHONUTF8=1
cd /d "%~dp0"

echo.
echo  ===============================================
echo   ACE - checking for updates
echo  ===============================================
echo.

where git >nul 2>&1
if errorlevel 1 (
  echo  [STOP] Git is not installed.
  echo.
  echo   Install it from https://git-scm.com/download/win
  echo   Click Next through every screen - the defaults are fine.
  echo   Then restart your computer and run this again.
  echo.
  pause
  exit /b 1
)

if not exist ".git" (
  echo  [STOP] This folder is not a git checkout, so it cannot self-update.
  echo.
  echo   You most likely downloaded the ZIP instead of cloning. See SETUP.md,
  echo   Step 2, for the one-line git clone command that enables updates.
  echo.
  pause
  exit /b 1
)

REM Refuse to clobber local edits rather than silently throwing them away.
git diff --quiet
if errorlevel 1 (
  echo  [!] You have local changes to tracked files. Update stopped so nothing
  echo      of yours gets overwritten. Run "git stash" to shelve them, or
  echo      "git checkout -- ." to discard them, then run this again.
  echo.
  pause
  exit /b 1
)

echo  Fetching...
git pull --ff-only
if errorlevel 1 (
  echo.
  echo  [!] Update failed. Check your internet connection, then try again.
  pause
  exit /b 1
)

echo.
echo  Updating libraries...
call venv\Scripts\activate.bat
python -m pip install -r requirements.txt --quiet --disable-pip-version-check

REM A new version may introduce new .env settings. Your .env is never touched by
REM git (it is ignored), so those settings would otherwise sit there missing and
REM silently default. Compare the two files and name anything new.
python -c "import pathlib,re;g=lambda p:{m.group(1) for m in re.finditer(r'^([A-Z][A-Z0-9_]*)=',pathlib.Path(p).read_text(encoding='utf-8',errors='replace'),re.M)} if pathlib.Path(p).exists() else set();n=sorted(g('.env.example')-g('.env'));print('  [!] New settings available in .env.example: '+', '.join(n)+'\n      Open .env and add them (each has a comment explaining it).') if n else print('  Your .env has every setting this version knows about.')" 2>nul

echo.
echo  ===============================================
echo   Up to date.
echo.
echo   If the server is running, close that window and
echo   double-click run_server.bat again to load the
echo   new version. Then hard-refresh the dashboard in
echo   your browser: Ctrl+Shift+R
echo  ===============================================
echo.
pause
