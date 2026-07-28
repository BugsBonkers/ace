# =============================================================================
# Registers ACE's scheduled jobs in Windows Task Scheduler, so the system runs
# itself without you having to remember anything.
#
# Jobs created:
#   ACE Server        - starts the dashboard automatically when you log in
#   ACE Pre-market    - 7:30 AM ET weekdays : news brief pushed to your phone
#   ACE Morning       - 8:30 AM ET weekdays : account summary pushed to phone
#   ACE Trader        - 9:45 AM ET weekdays : THE ACTUAL TRADE RUN
#   ACE Analyst       - 6:00 PM ET weekdays : nightly AI review (needs Claude key)
#   ACE Backup        - Sunday 3:00 AM local: copies the folder next door
#
# HOW TO RUN: right-click this file -> "Run with PowerShell".
# You do NOT need administrator rights - these are per-user tasks.
#
# TO UNDO: run this with the -Remove switch, or open Task Scheduler and delete
# anything starting with "ACE ".
#     powershell -ExecutionPolicy Bypass -File .\schedule_tasks.ps1 -Remove
# =============================================================================

param([switch]$Remove)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$root = $PSScriptRoot

function Say($m, $c = "White") { Write-Host $m -ForegroundColor $c }

if (-not (Test-Path ".\venv\Scripts\python.exe")) {
    Say ""
    Say "  [STOP] No venv found. Run setup.ps1 first." "Red"
    Say ""
    Read-Host "Press Enter to close"; exit 1
}

# --- Remove mode -------------------------------------------------------------
if ($Remove) {
    Say ""
    Say "Removing ACE scheduled tasks..." "Cyan"
    Get-ScheduledTask -TaskName "ACE *" -ErrorAction SilentlyContinue |
        ForEach-Object {
            Unregister-ScheduledTask -TaskName $_.TaskName -Confirm:$false
            Say "  [OK] removed $($_.TaskName)" "Green"
        }
    Say ""
    Read-Host "Press Enter to close"; exit 0
}

# --- Eastern Time -> your local time ----------------------------------------
# The market runs on Eastern Time. Task Scheduler runs on YOUR clock. If you
# live in Eastern, these are the same and nothing below changes anything.
$etZone = [TimeZoneInfo]::FindSystemTimeZoneById("Eastern Standard Time")
$local  = [TimeZoneInfo]::Local
$sameZone = ($local.Id -eq $etZone.Id)

function ET-ToLocal([int]$h, [int]$m) {
    # Convert an ET wall-clock time today into local wall-clock time.
    $today = (Get-Date).Date
    $etNaive = [DateTime]::new($today.Year, $today.Month, $today.Day, $h, $m, 0,
                               [DateTimeKind]::Unspecified)
    $utc = [TimeZoneInfo]::ConvertTimeToUtc($etNaive, $etZone)
    return [TimeZoneInfo]::ConvertTimeFromUtc($utc, $local)
}

Say ""
Say "======================================================" "Cyan"
Say "  Registering ACE scheduled tasks"                      "Cyan"
Say "======================================================" "Cyan"
Say ""
Say "  Your timezone : $($local.DisplayName)"
if ($sameZone) {
    Say "  You are on Eastern Time - schedule times are used as-is." "Green"
} else {
    Say "  You are NOT on Eastern Time. Market times below have been" "Yellow"
    Say "  converted to your local clock." "Yellow"
    Say "  NOTE: re-run this script after daylight-saving changes, or the" "Yellow"
    Say "  jobs will drift by an hour." "Yellow"
}
Say ""

$weekdays = @("Monday","Tuesday","Wednesday","Thursday","Friday")

function Add-DailyTask($name, $bat, $etHour, $etMin, $desc) {
    $t = ET-ToLocal $etHour $etMin
    $action  = New-ScheduledTaskAction -Execute (Join-Path $root $bat) -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At $t
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
             -DontStopIfGoingOnBatteries -StartWhenAvailable `
             -ExecutionTimeLimit (New-TimeSpan -Hours 1)
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger `
        -Settings $set -Description $desc -Force | Out-Null
    Say ("  [OK] {0,-16} {1}  ({2}:{3:D2} ET)" -f $name, $t.ToString("h:mm tt"), $etHour, $etMin) "Green"
}

Add-DailyTask "ACE Pre-market" "run_premarket.bat" 7  30 "Pre-market news brief to phone"
Add-DailyTask "ACE Morning"    "run_morning.bat"   8  30 "Morning account summary to phone"
Add-DailyTask "ACE Trader"     "run_trader.bat"    9  45 "Daily automated trading run"
Add-DailyTask "ACE Analyst"    "run_analyst.bat"  18   0 "Nightly AI analyst + night brain"

# --- Server at logon ---------------------------------------------------------
$action  = New-ScheduledTaskAction -Execute (Join-Path $root "run_server.bat") -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
         -DontStopIfGoingOnBatteries -StartWhenAvailable `
         -ExecutionTimeLimit ([TimeSpan]::Zero)   # never kill the server
Register-ScheduledTask -TaskName "ACE Server" -Action $action -Trigger $trigger `
    -Settings $set -Description "ACE dashboard server (starts at logon)" -Force | Out-Null
Say "  [OK] ACE Server       at logon" "Green"

# --- Weekly backup -----------------------------------------------------------
$action  = New-ScheduledTaskAction -Execute (Join-Path $root "run_backup.bat") -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At "3:00AM"
Register-ScheduledTask -TaskName "ACE Backup" -Action $action -Trigger $trigger `
    -Settings (New-ScheduledTaskSettingsSet -StartWhenAvailable) `
    -Description "Weekly copy of the whole folder next door" -Force | Out-Null
Say "  [OK] ACE Backup       Sunday 3:00 AM local" "Green"

Say ""
Say "======================================================" "Cyan"
Say "  Done. Open Task Scheduler to see or change these."    "Cyan"
Say "======================================================" "Cyan"
Say ""
Say "  IMPORTANT - these only run while the PC is ON and you are" "Yellow"
Say "  LOGGED IN. A sleeping laptop does not trade. If you want this" "Yellow"
Say "  to run every day, set the PC to never sleep:" "Yellow"
Say "     Settings > System > Power > Screen and sleep > Never" "Yellow"
Say ""
Read-Host "Press Enter to close"
