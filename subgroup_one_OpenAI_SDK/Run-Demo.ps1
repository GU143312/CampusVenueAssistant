$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonExe = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) { throw 'Run uv sync --locked first. See README.md.' }
$env:PYTHONUTF8 = '1'
$env:GRADIO_ANALYTICS_ENABLED = 'False'
if (-not $env:CAMPUS_NOW) { $env:CAMPUS_NOW = '2026-10-20T09:00:00+08:00' }
$dbArgs = @()
if ($env:CAMPUS_DB) { $dbArgs = @('--db', $env:CAMPUS_DB) }
& $pythonExe ../database/campus_dataset.py @dbArgs
if ($LASTEXITCODE -ne 0) { throw 'Dataset initialization failed' }
Write-Host 'Open the local URL printed below. Ctrl+C stops the demo. See CAMPUS_NOW for the demo clock.'
& $pythonExe -m app.ui
