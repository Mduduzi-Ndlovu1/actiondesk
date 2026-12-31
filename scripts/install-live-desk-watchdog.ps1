# Install (or remove) the ActionDesk live-desk watchdog as per-user scheduled tasks.
#   .\scripts\install-live-desk-watchdog.ps1             # register tasks + start watchdog now
#   .\scripts\install-live-desk-watchdog.ps1 -Uninstall  # remove tasks + disable automation
param(
    [switch]$Uninstall,
    [switch]$NoStart,
    [int]$IntervalSeconds = 45,
    [double]$RenewHours = 6
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dataDir = Join-Path $root "data\live-desk"
$disabledFile = Join-Path $dataDir "watchdog.disabled"
$watchdogPidFile = Join-Path $dataDir "watchdog.pid"
$watchdog = Join-Path $PSScriptRoot "live-desk-watchdog.ps1"
$taskName = "ActionDeskLiveDeskWatchdog"
$checkTask = "ActionDeskLiveDeskWatchdog-Check"
$psExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null

if ($Uninstall) {
    foreach ($name in @($taskName, $checkTask)) {
        try { Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction Stop; Write-Host "Removed scheduled task: $name" }
        catch { Write-Host "Scheduled task not present: $name" }
    }
    Set-Content -Path $disabledFile -Value ("disabled " + (Get-Date).ToString("o")) -Encoding ascii
    if (Test-Path $watchdogPidFile) {
        $wdPid = (Get-Content $watchdogPidFile -Raw).Trim()
        if ($wdPid) { Stop-Process -Id ([int]$wdPid) -Force -ErrorAction SilentlyContinue; Write-Host "Stopped watchdog $wdPid" }
    }
    Remove-Item $watchdogPidFile -ErrorAction SilentlyContinue
    Write-Host "Watchdog uninstalled. Backend/tunnel (if running) were left untouched; use stop-live-desk.ps1 to stop them." -ForegroundColor Yellow
    exit 0
}

Remove-Item $disabledFile -ErrorAction SilentlyContinue
$argumentLine = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $watchdog + '" -IntervalSeconds ' + $IntervalSeconds + ' -RenewHours ' + $RenewHours
$action = New-ScheduledTaskAction -Execute $psExe -Argument $argumentLine -WorkingDirectory $root
$user = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew

$logonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $user
try { $logonTrigger.Delay = "PT25S" } catch { }
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $logonTrigger -Principal $principal -Settings $settings `
    -Description "Keeps the ActionDesk (Night Desk) PC-hosted live demo connected (auto-reconnect/renew tunnel, republish URL)." -Force | Out-Null
Write-Host "Registered scheduled task: $taskName (at logon, +25s delay, user $user)" -ForegroundColor Green

$checkTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
try { $checkTrigger.Repetition.Duration = "" } catch { }
Register-ScheduledTask -TaskName $checkTask -Action $action -Trigger $checkTrigger -Principal $principal -Settings $settings `
    -Description "Safety net: ensures the ActionDesk live-desk watchdog is running (5-minute check)." -Force | Out-Null
Write-Host "Registered scheduled task: $checkTask (repeats every 5 minutes)" -ForegroundColor Green

if (-not $NoStart) {
    try { Start-ScheduledTask -TaskName $taskName; Write-Host "Started watchdog task now." -ForegroundColor Green }
    catch { Write-Host "Could not start the scheduled task directly ($($_.Exception.Message)); the 5-minute safety task or next logon will start it." -ForegroundColor Yellow }
    Start-Sleep -Seconds 5
    if (Test-Path $watchdogPidFile) { Write-Host "Watchdog running (PID $((Get-Content $watchdogPidFile -Raw).Trim())). Log: data\live-desk\watchdog.log" -ForegroundColor Green }
    else { Write-Host "Watchdog has not written its PID yet; check data\live-desk\watchdog.log in a few seconds." -ForegroundColor Yellow }
}
Write-Host "Manage: .\scripts\stop-live-desk.ps1 | .\scripts\install-live-desk-watchdog.ps1 -Uninstall | Get-Content data\live-desk\watchdog.log -Tail 20"
