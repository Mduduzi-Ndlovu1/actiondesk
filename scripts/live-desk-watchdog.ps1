# ActionDesk live-desk watchdog: keeps the PC-hosted "Night Desk" (House Engine) reachable.
#
# Each cycle:
#   1. Checks the local backend (http://127.0.0.1:<Port>/api/health).
#   2. Checks the public HTTPS tunnel URL recorded in data/live-desk/pids.json (/api/health).
#   3. If either is down, restarts backend + tunnel via live-desk.ps1 -Publish -KeepWatchdog
#      (which verifies the new public URL and pushes it to the portfolio site).
#   4. If healthy but portfolio-site/index.html has a different data-live="actiondesk" URL,
#      runs live-desk.ps1 -PublishOnly (commits + pushes).
#   5. Renews ephemeral localhost.run tunnels older than -RenewHours.
#   6. Exits while data/live-desk/watchdog.disabled exists (stop-live-desk.ps1 / -Uninstall).
#
# Single instance: named mutex ActionDeskLiveDeskWatchdog (logon loop + 5-minute safety net).
param(
    [int]$IntervalSeconds = 45,
    [double]$RenewHours = 6,
    [int]$Port = 8030,
    [switch]$Once
)
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$dataDir = Join-Path $root "data\live-desk"
$logDir = Join-Path $dataDir "logs"
$pidFile = Join-Path $dataDir "pids.json"
$disabledFile = Join-Path $dataDir "watchdog.disabled"
$watchdogPidFile = Join-Path $dataDir "watchdog.pid"
$logFile = Join-Path $dataDir "watchdog.log"
$siteIndex = Join-Path (Split-Path -Parent $root) "portfolio-site\index.html"
$liveScript = Join-Path $PSScriptRoot "live-desk.ps1"
New-Item -ItemType Directory -Force -Path $dataDir, $logDir | Out-Null
$script:lastOkLog = [datetime]::MinValue

function Write-WatchdogLog([string]$Message) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $Message"
    try {
        if ((Test-Path $logFile) -and ((Get-Item $logFile).Length -gt 524288)) { Move-Item $logFile "$logFile.old" -Force -ErrorAction SilentlyContinue }
        Add-Content -Path $logFile -Value $line -Encoding utf8
    } catch { }
    Write-Host $line
}

function Test-Url([string]$Url, [int]$TimeoutSec = 8) {
    try {
        $code = & curl.exe -s -m $TimeoutSec -o NUL -w "%{http_code}" $Url 2>$null
        return ($code -eq "200")
    } catch { return $false }
}

function Get-LiveState {
    if (-not (Test-Path $pidFile)) { return $null }
    try { return (Get-Content $pidFile -Raw | ConvertFrom-Json) } catch { return $null }
}

function Test-SiteInSync([string]$Url) {
    if (-not $Url -or -not (Test-Path $siteIndex)) { return $false }
    $html = [System.IO.File]::ReadAllText($siteIndex, [System.Text.Encoding]::UTF8)
    # Refuse to vouch for a double-encoded site file (pure-ASCII markers built from char codes).
    $mojiMarkers = @([string][char]0x00C3, ([string][char]0x00C2 + [char]0x00B7), ([string][char]0x00E2 + [char]0x20AC))
    foreach ($marker in $mojiMarkers) { if ($html.Contains($marker)) { throw 'portfolio-site/index.html looks double-encoded (mojibake) - fix the encoding first.' } }
    $hrefs = [regex]::Matches($html, 'href="([^"]+)"\s[^>]*data-live="actiondesk"') | ForEach-Object { $_.Groups[1].Value }
    if ($hrefs.Count -eq 0) { return $false }
    $want = $Url.TrimEnd('/') + '/'
    return (@($hrefs | Where-Object { $_.TrimEnd('/') + '/' -ne $want }).Count -eq 0)
}

function Invoke-LiveScript([string[]]$Arguments, [string]$Label) {
    # Detached with file redirection; wait for the nested script process ONLY (never -Wait),
    # because the backend and tunnel it spawns are long-lived children.
    $outFile = Join-Path $logDir "watchdog-live-out.log"
    $errFile = Join-Path $logDir "watchdog-live-err.log"
    Remove-Item $outFile, $errFile -ErrorAction SilentlyContinue
    $argString = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $liveScript + '" ' + ($Arguments -join ' ')
    $proc = Start-Process -FilePath "powershell.exe" -ArgumentList $argString -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $outFile -RedirectStandardError $errFile
    if (-not $proc.WaitForExit(300000)) {
        Write-WatchdogLog "  [$Label] nested script timed out after 300s; killing it."
        try { $proc.Kill() } catch { }
        $code = 124
    } else {
        $code = $proc.ExitCode
    }
    if ($code -ne 0) {
        $tail = ""
        foreach ($f in @($outFile, $errFile)) { if (Test-Path $f) { $tail += ((Get-Content $f -Tail 6 -ErrorAction SilentlyContinue) -join " | ") } }
        Write-WatchdogLog "  [$Label] exit=$code $($tail.Substring(0, [Math]::Min(300, $tail.Length)))"
    }
    return $code
}

$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, "ActionDeskLiveDeskWatchdog", [ref]$createdNew)
if (-not $createdNew) { exit 0 }  # another watchdog instance is already running

try {
    Set-Content -Path $watchdogPidFile -Value $PID -Encoding ascii
    Write-WatchdogLog "watchdog started (pid $PID, interval ${IntervalSeconds}s, renew ${RenewHours}h) port=$Port"

    while ($true) {
        if (Test-Path $disabledFile) { Write-WatchdogLog "disabled marker found - exiting"; break }

        $state = Get-LiveState
        $publicUrl = if ($state) { [string]$state.publicUrl } else { "" }
        $localOk = Test-Url "http://127.0.0.1:$Port/api/health" 5
        $publicOk = ($publicUrl -and (Test-Url "$publicUrl/api/health" 8))
        $ageHours = 0.0
        if ($state -and $state.startedAt) { try { $ageHours = ((Get-Date) - [datetime]::Parse($state.startedAt)).TotalHours } catch { } }

        if ($localOk -and $publicOk -and $ageHours -lt $RenewHours) {
            if (-not (Test-SiteInSync $publicUrl)) {
                Write-WatchdogLog "healthy at $publicUrl but portfolio-site is out of sync - publishing"
                [void](Invoke-LiveScript @("-PublishOnly") "publish-only")
            } else {
                $now = Get-Date
                if (($now - $script:lastOkLog).TotalMinutes -ge 30) {
                    Write-WatchdogLog "ok: $publicUrl (local + public healthy, age $([math]::Round($ageHours, 1))h)"
                    $script:lastOkLog = $now
                }
            }
        } else {
            $why = if (-not $localOk) { "local backend down" } elseif (-not $publicOk) { "public tunnel down" } else { "tunnel renewal due (age $([math]::Round($ageHours, 1))h)" }
            Write-WatchdogLog "repairing: $why"
            $code = Invoke-LiveScript @("-Publish", "-KeepWatchdog") "repair"
            $newState = Get-LiveState
            if ($code -eq 0 -and $newState -and $newState.publicUrl) {
                Write-WatchdogLog "REPAIRED: live again at $($newState.publicUrl) (provider: $($newState.provider))"
            } else {
                Write-WatchdogLog "repair failed (exit $code); will retry in ${IntervalSeconds}s"
            }
        }
        if ($Once) { break }
        Start-Sleep -Seconds $IntervalSeconds
    }
} finally {
    if ($createdNew) {
        try { Remove-Item $watchdogPidFile -ErrorAction SilentlyContinue } catch { }
        try { $mutex.ReleaseMutex() } catch { }
    }
    $mutex.Dispose()
}
