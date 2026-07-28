# =============================================================================
# ACE — one-shot installer.
#
# Run this ONCE, right after you download the folder. It checks that Python is
# installed, builds an isolated Python environment inside this folder, installs
# the libraries, and creates your .env config file from the template.
#
# HOW TO RUN:
#   1. Open the TradingServer folder in File Explorer.
#   2. Right-click setup.ps1  ->  "Run with PowerShell".
#
#   If Windows blocks it, open PowerShell in this folder and run:
#     powershell -ExecutionPolicy Bypass -File .\setup.ps1
#
# This script never touches anything outside this folder.
# =============================================================================

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Say($msg, $color = "White") { Write-Host $msg -ForegroundColor $color }
function Ok($msg)   { Say "  [OK]   $msg" "Green" }
function Warn($msg) { Say "  [!]    $msg" "Yellow" }
function Die($msg)  { Say ""; Say "  [STOP] $msg" "Red"; Say ""
                      Read-Host "Press Enter to close"; exit 1 }

Say ""
Say "======================================================" "Cyan"
Say "  ACE - Autonomous Capital Engine : first-time setup"  "Cyan"
Say "======================================================" "Cyan"
Say ""

# --- 1. Python ---------------------------------------------------------------
Say "[1/5] Looking for Python..."
$py = $null
foreach ($cand in @("py -3", "python", "python3")) {
    $exe, $arg = $cand.Split(" ", 2)
    if (Get-Command $exe -ErrorAction SilentlyContinue) {
        try {
            $v = if ($arg) { & $exe $arg --version 2>&1 } else { & $exe --version 2>&1 }
            if ($v -match "Python (\d+)\.(\d+)") {
                $maj = [int]$Matches[1]; $min = [int]$Matches[2]
                if ($maj -eq 3 -and $min -ge 10) { $py = $cand; Ok "Found $v"; break }
                else { Warn "$v is too old (need 3.10 or newer)" }
            }
        } catch { }
    }
}
if (-not $py) {
    Die @"
Python 3.10 or newer is not installed (or not on your PATH).

  1. Go to  https://www.python.org/downloads/
  2. Download the latest Python 3 for Windows.
  3. IMPORTANT: on the very first install screen, TICK the box that says
     "Add python.exe to PATH" before clicking Install Now. This is the single
     most common thing people miss.
  4. Restart your computer, then run setup.ps1 again.
"@
}

# --- 2. Virtual environment --------------------------------------------------
Say ""
Say "[2/5] Building the isolated Python environment (venv)..."
if (Test-Path ".\venv\Scripts\python.exe") {
    Ok "venv already exists - reusing it"
} else {
    $exe, $arg = $py.Split(" ", 2)
    if ($arg) { & $exe $arg -m venv venv } else { & $exe -m venv venv }
    if (-not (Test-Path ".\venv\Scripts\python.exe")) { Die "Could not create the venv." }
    Ok "venv created"
}

# --- 3. Libraries ------------------------------------------------------------
Say ""
Say "[3/5] Installing libraries (this takes 1-3 minutes on a first run)..."
& ".\venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
& ".\venv\Scripts\python.exe" -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) {
    Die "Library install failed. Usually this is no internet, or a corporate
proxy/firewall blocking pypi.org. Check your connection and re-run setup.ps1."
}
Ok "Libraries installed"

# --- 4. Folders --------------------------------------------------------------
Say ""
Say "[4/5] Creating working folders..."
foreach ($d in @("memory", "reports", "data")) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d | Out-Null }
}
Ok "memory\  reports\  data\  ready"

# --- 5. Config ---------------------------------------------------------------
Say ""
Say "[5/5] Setting up your config file (.env)..."
if (Test-Path ".env") {
    Ok ".env already exists - leaving your settings alone"
} else {
    Copy-Item ".env.example" ".env"
    Ok "Created .env from the template"
    Say ""
    Say "  Notepad is about to open your .env file." "Yellow"
    Say "  Fill in ALPACA_API_KEY and ALPACA_SECRET_KEY, then SAVE and close it." "Yellow"
    Say "  (Everything else is optional - you can add it later.)" "Yellow"
    Say ""
    Read-Host "  Press Enter to open .env"
    Start-Process notepad.exe -ArgumentList ".env" -Wait
}

# --- Verify ------------------------------------------------------------------
Say ""
Say "Checking your Alpaca keys..." "Cyan"
$check = & ".\venv\Scripts\python.exe" -c @"
import sys
sys.path.insert(0, '.')
try:
    from app import config, alpaca_client
    if not config.ALPACA_API_KEY or config.ALPACA_API_KEY.startswith('PKXXXX'):
        print('NOKEY'); sys.exit(0)
    c = alpaca_client.get_client()
    a = alpaca_client.get_account_summary(c, config.ALPACA_PAPER)
    print('CONNECTED', a.get('portfolio_value', '?'),
          'PAPER' if config.ALPACA_PAPER else 'LIVE')
except Exception as e:
    print('ERROR', e)
"@ 2>&1

if ($check -match "^CONNECTED") {
    $parts = $check -split " "
    $val = $parts[1]
    $mode = $parts[2]
    Ok "Connected to Alpaca. Account value: `$$val"
    if ($mode -eq "LIVE") {
        Say ""
        Say "  ############################################################" "Red"
        Say "  #  ALPACA_PAPER=false - THIS ACCOUNT TRADES REAL MONEY.    #" "Red"
        Say "  #  Every scheduled run will place real orders.             #" "Red"
        Say "  #  Set ALPACA_PAPER=true in .env for simulated trading.    #" "Red"
        Say "  ############################################################" "Red"
        Say ""
    } else {
        Ok "Mode: PAPER (simulated money) - this is the recommended setting"
    }
} elseif ($check -match "^NOKEY") {
    Warn "No Alpaca keys in .env yet. Open .env, paste them in, then re-run setup.ps1."
} else {
    Warn "Could not reach Alpaca:"
    Warn "  $check"
    Warn "Most likely a typo in the key, or your keys and your ALPACA_PAPER"
    Warn "setting disagree: paper keys (PK...) need ALPACA_PAPER=true, live"
    Warn "keys (AK...) need ALPACA_PAPER=false. Fix .env and re-run setup.ps1."
}

Say ""
Say "======================================================" "Cyan"
Say "  Setup complete."                                      "Cyan"
Say "======================================================" "Cyan"
Say ""
Say "  Next steps, in order:" "White"
Say "    1. Double-click  run_server.bat  to start the dashboard."
Say "       Then open  http://127.0.0.1:8000  in your browser."
Say "    2. Read SETUP.md for phone access (Tailscale), phone alerts"
Say "       (ntfy), and turning on the scheduled automatic trading."
Say "    3. Optional: right-click make_shortcuts.ps1 -> Run with PowerShell"
Say "       to put Start/Stop icons on your desktop."
Say ""
Read-Host "Press Enter to close"
