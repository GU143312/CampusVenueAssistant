$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExecutable = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $PythonExecutable)) {
    throw "未找到 .venv。请先运行 README 中的环境安装命令。"
}

Set-Location -LiteralPath $ProjectRoot
if (-not $env:CAMPUS_NOW) { $env:CAMPUS_NOW = "2026-12-07T07:45:00+08:00" }
& $PythonExecutable -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

