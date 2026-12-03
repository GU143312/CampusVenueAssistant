$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonExe = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) { throw 'Run uv sync --locked first.' }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Write-Host 'Starting a password-protected public link for the offline demo.'
Write-Host 'Keep this terminal open. In another terminal, run Show-ShareAccess.ps1 to see the login details.'
& $pythonExe -m scripts.share_demo
exit $LASTEXITCODE
