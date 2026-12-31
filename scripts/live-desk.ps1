# Host ActionDesk — the Night Desk — live from this PC through an HTTPS tunnel.
#
#   1. Starts the House-Engine server on 127.0.0.1:<Port> (deterministic, no model needed)
#      with its own SQLite database data/live-desk.db.
#   2. Opens an HTTPS tunnel (localhost.run SSH by default; -Provider cloudflared uses the
#      cloudflared binary from PATH or ../askmydocs/tools/cloudflared.exe).
#   3. Verifies the public URL answers /api/health BEFORE using it.
#   4. With -Publish, writes the working URL into ../portfolio-site/index.html links marked
#      data-live="actiondesk" and commits + pushes (GitHub Pages redeploys in ~30-60 s).
#
# Usage:
#   .\scripts\live-desk.ps1                  # start server + tunnel, print URL
#   .\scripts\live-desk.ps1 -Publish         # also publish the URL to the portfolio site
#   .\scripts\live-desk.ps1 -Publish -Fresh  # start from a fresh seeded database
#   .\scripts\live-desk.ps1 -PublishOnly     # republish the recorded working URL
#   .\scripts\live-desk.ps1 -NoTunnel        # local backend only (http://127.0.0.1:8030)
param(
    [int]$Port = 8030,
    [ValidateSet("auto", "ssh", "cloudflared")]
    [string]$Provider = "auto",
    [switch]$Publish,
    [switch]$PublishOnly,
    [switch]$NoTunnel,
    [switch]$Fresh,
    [switch]$KeepWatchdog
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$site = Join-Path (Split-Path -Parent $root) "portfolio-site"
$siteIndex = Join-Path $site "index.html"
$dataDir = Join-Path $root "data\live-desk"
$logDir = Join-Path $dataDir "logs"
$pidFile = Join-Path $dataDir "pids.json"
$urlFile = Join-Path $dataDir "tunnel-url.txt"
New-Item -ItemType Directory -Force -Path $dataDir, $logDir | Out-Null
Set-Location $root
$env:PYTHONIOENCODING = "utf-8"

function Test-Url([string]$Url, [int]$TimeoutSec = 3) {
    try {
        $code = & curl.exe -s -m $TimeoutSec -o NUL -w "%{http_code}" $Url 2>$null
        return ($code -eq "200")
    } catch { return $false }
}

function Stop-Previous {
    if (-not (Test-Path $pidFile)) { return }
    try {
        $old = Get-Content $pidFile -Raw | ConvertFrom-Json
        foreach ($id in @($old.tunnelPid, $old.serverPid)) {
            if ($id) { Stop-Process -Id ([int]$id) -Force -ErrorAction SilentlyContinue }
        }
    } catch { }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
}

function Publish-DeskUrl([string]$PublicUrl) {
    if (-not $PublicUrl) { return $false }
    if (-not (Test-Path $siteIndex)) { Write-Host "portfolio-site/index.html not found at $siteIndex" -ForegroundColor Yellow; return $false }
    # IMPORTANT: read/write index.html as UTF-8 via .NET. Windows PowerShell's Get-Content/Set-Content
    # default to ANSI and double-encode every non-ASCII character (breaking em dashes, quotes, etc.).
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $html = [System.IO.File]::ReadAllText($siteIndex, [System.Text.Encoding]::UTF8)
    # Mojibake guard: markers built from char codes (pure-ASCII source, encoding-independent).
    # U+00C3, U+00C2 U+00B7, U+00E2 U+20AC are the leading chars of double-encoded sequences.
    $mojiMarkers = @([string][char]0x00C3, ([string][char]0x00C2 + [char]0x00B7), ([string][char]0x00E2 + [char]0x20AC))
    foreach ($marker in $mojiMarkers) { if ($html.Contains($marker)) { Write-Host 'index.html looks double-encoded (mojibake) - refusing to publish.' -ForegroundColor Red; return $false } }
    $updated = [regex]::Replace($html, 'href="https?://[^"]+"(\s[^>]*data-live="actiondesk")', 'href="' + $PublicUrl + '/"$1')
    if ($updated -eq $html) { return $true }  # already pointing at this URL
    [System.IO.File]::WriteAllText($siteIndex, $updated, $utf8NoBom)
    Push-Location $site
    try {
        $previous = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $env:GIT_TERMINAL_PROMPT = "0"
        git add index.html 2>$null | Out-Null
        git commit -q -m "chore: live ActionDesk demo via PC tunnel ($PublicUrl)" 2>$null | Out-Null
        git push origin main 2>$null | Out-Null
        $pushExit = $LASTEXITCODE
        $ErrorActionPreference = $previous
        if ($pushExit -eq 0) {
            Write-Host "Published ActionDesk live URL to portfolio-site and pushed (GitHub Pages redeploys in ~30-60 s)." -ForegroundColor Green
            return $true
        }
        Write-Host "Updated index.html locally but git push failed (exit $pushExit)." -ForegroundColor Yellow
        return $false
    } finally { Pop-Location }
}

if ($PublishOnly) {
    $u = ""
    if (Test-Path $pidFile) { try { $u = (Get-Content $pidFile -Raw | ConvertFrom-Json).publicUrl } catch { } }
    if (-not $u -and (Test-Path $urlFile)) { $u = (Get-Content $urlFile -Raw).Trim() }
    if (-not $u) { Write-Host "No live URL recorded (pids.json / tunnel-url.txt)."; exit 1 }
    if (-not (Test-Url "$u/api/health" 10)) { Write-Host "Recorded URL is not reachable: $u"; exit 1 }
    if (Publish-DeskUrl $u) { exit 0 } else { exit 1 }
}

# ---------------------------------------------------------------- stop previous run
if ($KeepWatchdog) {
    Stop-Previous
} else {
    $stopScript = Join-Path $PSScriptRoot "stop-live-desk.ps1"
    if (Test-Path $pidFile) {
        Write-Host "Stopping previous ActionDesk live processes..." -ForegroundColor DarkGray
        & $stopScript -KeepWatchdog | Out-Null
    }
}

if ($Fresh) {
    $dbFile = Join-Path $root "data\live-desk.db"
    foreach ($f in @($dbFile, "$dbFile-wal", "$dbFile-shm")) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
}

# ---------------------------------------------------------------- House-Engine server
$env:ACTIONDESK_ENGINE = "house"
$env:ACTIONDESK_DB = "data/live-desk.db"
$env:ACTIONDESK_DEMO_MODE = "false"
$serverOut = Join-Path $logDir "server.out.log"
$serverErr = Join-Path $logDir "server.err.log"
Remove-Item $serverOut, $serverErr -ErrorAction SilentlyContinue
$server = Start-Process -FilePath "python" -ArgumentList "-m", "actiondesk", "--host", "127.0.0.1", "--port", "$Port" -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput $serverOut -RedirectStandardError $serverErr
$localOk = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    if (Test-Url "http://127.0.0.1:$Port/api/health" 3) { $localOk = $true; break }
}
if (-not $localOk) {
    Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
    if (Test-Path $serverErr) { Get-Content $serverErr -Tail 12 -ErrorAction SilentlyContinue }
    throw "ActionDesk server did not start on 127.0.0.1:$Port."
}
Write-Host "ActionDesk House-Engine server is up on http://127.0.0.1:$Port (PID $($server.Id))." -ForegroundColor Green

$publicUrl = ""
$tunnelPid = $null
$providerUsed = ""
$startedAt = (Get-Date).ToString("o")

if (-not $NoTunnel) {
    # ---------------- Cloudflare quick tunnel (optional)
    if ($Provider -ne "ssh") {
        $cloudflared = (Get-Command cloudflared -ErrorAction SilentlyContinue | Select-Object -First 1).Source
        if (-not $cloudflared) {
            $candidate = Join-Path (Split-Path -Parent $root) "askmydocs\tools\cloudflared.exe"
            if (Test-Path $candidate) { $cloudflared = $candidate }
        }
        if ($cloudflared -and (Test-Path $cloudflared)) {
            for ($try = 1; $try -le 2 -and -not $publicUrl; $try++) {
                Write-Host "Trying Cloudflare quick tunnel (attempt $try)..." -ForegroundColor Yellow
                $cfOut = Join-Path $logDir "cloudflared.out.log"
                $cfErr = Join-Path $logDir "cloudflared.err.log"
                Remove-Item $cfOut, $cfErr -ErrorAction SilentlyContinue
                $cfProc = Start-Process -FilePath $cloudflared -ArgumentList "tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:$Port" -WindowStyle Hidden -PassThru -RedirectStandardOutput $cfOut -RedirectStandardError $cfErr
                $cand = ""
                for ($i = 0; $i -lt 25 -and -not $cand; $i++) {
                    Start-Sleep -Seconds 1
                    $text = ""
                    if (Test-Path $cfErr) { $text += (Get-Content $cfErr -Raw -ErrorAction SilentlyContinue) }
                    if (Test-Path $cfOut) { $text += (Get-Content $cfOut -Raw -ErrorAction SilentlyContinue) }
                    $m = [regex]::Match($text, "https://[a-z0-9-]+\.trycloudflare\.com")
                    if ($m.Success) { $cand = $m.Value }
                }
                if ($cand) {
                    $reachable = $false
                    for ($i = 0; $i -lt 20; $i++) { if (Test-Url "$cand/api/health" 5) { $reachable = $true; break }; Start-Sleep -Seconds 1 }
                    if ($reachable) { $publicUrl = $cand; $tunnelPid = $cfProc.Id; $providerUsed = "cloudflared" }
                }
                if (-not $publicUrl) { Stop-Process -Id $cfProc.Id -Force -ErrorAction SilentlyContinue }
            }
        } elseif ($Provider -eq "cloudflared") { throw "cloudflared.exe not found." }
    }

    # ---------------- localhost.run SSH tunnel
    if (-not $publicUrl -and $Provider -ne "cloudflared") {
        $sshExe = (Get-Command ssh -ErrorAction SilentlyContinue | Select-Object -First 1).Source
        if (-not $sshExe) { throw "ssh.exe not found; cannot open the localhost.run tunnel." }
        Write-Host "Trying SSH tunnel via localhost.run..." -ForegroundColor Yellow
        $sshOut = Join-Path $logDir "ssh-tunnel.out.log"
        $sshErr = Join-Path $logDir "ssh-tunnel.err.log"
        Remove-Item $sshOut, $sshErr -ErrorAction SilentlyContinue
        $sshProc = Start-Process -FilePath $sshExe -ArgumentList "-T", "-R", "80:127.0.0.1:$Port", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=NUL", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3", "-o", "ExitOnForwardFailure=yes", "nokey@localhost.run" -WindowStyle Hidden -PassThru -RedirectStandardOutput $sshOut -RedirectStandardError $sshErr
        $cand = ""
        for ($i = 0; $i -lt 30 -and -not $cand; $i++) {
            Start-Sleep -Seconds 1
            $text = ""
            if (Test-Path $sshOut) { $text += (Get-Content $sshOut -Raw -ErrorAction SilentlyContinue) }
            if (Test-Path $sshErr) { $text += (Get-Content $sshErr -Raw -ErrorAction SilentlyContinue) }
            $m = [regex]::Match($text, "https://[a-z0-9]+\.app\.lhr\.life")
            if ($m.Success) { $cand = $m.Value }
        }
        if ($cand) {
            $reachable = $false
            for ($i = 0; $i -lt 25; $i++) { if (Test-Url "$cand/api/health" 6) { $reachable = $true; break }; Start-Sleep -Seconds 1 }
            if ($reachable) {
                $publicUrl = $cand
                $tunnelPid = $sshProc.Id
                $providerUsed = "localhost.run"
                Write-Host "Public HTTPS tunnel reachable (localhost.run): $publicUrl" -ForegroundColor Green
            }
        }
        if (-not $publicUrl) {
            Stop-Process -Id $sshProc.Id -Force -ErrorAction SilentlyContinue
            throw "SSH tunnel did not become reachable."
        }
    }
}

$state = [ordered]@{
    serverPid = $server.Id
    tunnelPid = $tunnelPid
    publicUrl = $publicUrl
    localUrl  = "http://127.0.0.1:$Port"
    provider  = $providerUsed
    startedAt = $startedAt
}
$state | ConvertTo-Json | Set-Content -Path $pidFile -Encoding utf8
if ($publicUrl) {
    Set-Content -Path $urlFile -Value $publicUrl -Encoding ascii
    Write-Host "ActionDesk live: $publicUrl" -ForegroundColor Green
}
if ($Publish -and $publicUrl) { [void](Publish-DeskUrl $publicUrl) }
