# Run ActionDesk — the Night Desk.
# Usage:
#   .\scripts\run.ps1                     # auto engine (Ollama if reachable, else the House Editor)
#   .\scripts\run.ps1 -Engine house       # deterministic in-house editor, no model needed
#   .\scripts\run.ps1 -Engine ollama -Model qwen3:4b-instruct
param(
    [ValidateSet("auto", "house", "ollama")]
    [string]$Engine = "auto",
    [string]$Model = "qwen3:4b-instruct",
    [int]$Port = 8030,
    [switch]$DemoMode
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$env:ACTIONDESK_ENGINE = $Engine
$env:ACTIONDESK_MODEL = $Model
$env:ACTIONDESK_DB = if ($env:ACTIONDESK_DB) { $env:ACTIONDESK_DB } else { "data/actiondesk.db" }
if (-not $env:ACTIONDESK_DEMO_MODE) { $env:ACTIONDESK_DEMO_MODE = if ($DemoMode) { "true" } else { "false" } }

Write-Host "ActionDesk — the Night Desk"
Write-Host "  engine : $Engine ($Model)"
Write-Host "  db     : $env:ACTIONDESK_DB"
Write-Host "  open   : http://127.0.0.1:$Port"
python -m actiondesk --host 127.0.0.1 --port $Port
