# Campus Venue Assistant — Gu LanTian, Sun HaoJun, Liu Chang.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonExe = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) { throw 'Run uv sync --locked first.' }
$env:PYTHONUTF8 = '1'
$env:GRADIO_ANALYTICS_ENABLED = 'False'
$env:CAMPUS_NOW = '2026-12-03T09:00:00+08:00'
$env:CAMPUS_DB = Join-Path $PSScriptRoot 'data/booking.sqlite'
& $pythonExe -m scripts.init_booking --base-date 2026-12-03
if ($LASTEXITCODE -ne 0) { throw 'Booking fixture initialization failed.' }
Write-Host 'Local simulated booking chat. Fixed clock: 2026-12-03 09:00 UTC+08. Real model calls use your API configuration.'
& $pythonExe -m app.booking_ui
