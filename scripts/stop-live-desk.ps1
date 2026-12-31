# Stop the ActionDesk live demo (backend + tunnel) and disable the watchdog.
#   .\scripts\stop-live-desk.ps1              # stop backend + tunnel + watchdog, disable auto-restart
#   .\scripts\stop-live-desk.ps1 -KeepWatchdog  # stop backend + tunnel only (used by live-desk.ps1)
param([switch]$KeepWatchdog)
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$dataDir = Join-Path $root "data\live-desk"
$pidFile = Join-Path $dataDir "pids.json"
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null

if (Test-Path $pidFile) {
    try {
        $state = Get-Content $pidFile -Raw | ConvertFrom-Json
        foreach ($id in @($state.tunnelPid, $state.serverPid)) {
            if ($id) {
                Stop-Process -Id ([int]$id) -Force -ErrorAction SilentlyContinue
                Write-Host "Stopped process $id"
            }
        }
    } catch { }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
}
if (-not $KeepWatchdog) {
    Set-Content -Path (Join-Path $dataDir "watchdog.disabled") -Value ("disabled " + (Get-Date).ToString("o")) -Encoding ascii
    $watchdogPidFile = Join-Path $dataDir "watchdog.pid"
    if (Test-Path $watchdogPidFile) {
        $wdPid = (Get-Content $watchdogPidFile -Raw).Trim()
        if ($wdPid) { Stop-Process -Id ([int]$wdPid) -Force -ErrorAction SilentlyContinue; Write-Host "Stopped watchdog $wdPid" }
        Remove-Item $watchdogPidFile -ErrorAction SilentlyContinue
    }
    Write-Host "Watchdog disabled (data\live-desk\watchdog.disabled). Re-enable with .\scripts\install-live-desk-watchdog.ps1" -ForegroundColor Yellow
}
Write-Host "ActionDesk live demo stopped." -ForegroundColor Green
