# =============================================================================
# Puts three shortcuts on your Desktop:
#
#   ACE - Start Server    ->  run_server.bat
#   ACE - Dashboard       ->  http://127.0.0.1:8000
#   ACE - Update          ->  update.bat
#
# HOW TO RUN: right-click this file -> "Run with PowerShell".
# Safe to run more than once; it just overwrites the shortcuts.
# =============================================================================

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$desktop = [Environment]::GetFolderPath("Desktop")
$root    = $PSScriptRoot
$shell   = New-Object -ComObject WScript.Shell

function Make-Shortcut($name, $target, $args, $workdir, $iconIndexPath) {
    $lnk = $shell.CreateShortcut((Join-Path $desktop "$name.lnk"))
    $lnk.TargetPath = $target
    if ($args)    { $lnk.Arguments = $args }
    if ($workdir) { $lnk.WorkingDirectory = $workdir }
    if ($iconIndexPath) { $lnk.IconLocation = $iconIndexPath }
    $lnk.Save()
    Write-Host "  [OK] $name" -ForegroundColor Green
}

Write-Host ""
Write-Host "Creating desktop shortcuts..." -ForegroundColor Cyan

Make-Shortcut "ACE - Start Server" (Join-Path $root "run_server.bat") "" $root `
    "$env:SystemRoot\System32\shell32.dll,137"

Make-Shortcut "ACE - Dashboard" "http://127.0.0.1:8000" "" $null $null

Make-Shortcut "ACE - Update" (Join-Path $root "update.bat") "" $root `
    "$env:SystemRoot\System32\shell32.dll,146"

Write-Host ""
Write-Host "Done. Check your Desktop." -ForegroundColor Cyan
Write-Host ""
Write-Host "Order of operations: Start Server first, wait for the window to say" -ForegroundColor Yellow
Write-Host "it is listening, THEN open Dashboard." -ForegroundColor Yellow
Write-Host ""
Read-Host "Press Enter to close"
