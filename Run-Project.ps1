$ErrorActionPreference = 'Stop'
$pythonExe = Join-Path $PSScriptRoot 'subgroup_one_OpenAI_SDK/.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) { throw 'Prepare both environments as described in README.md first.' }
& $pythonExe -X utf8 (Join-Path $PSScriptRoot 'scripts/launch_project.py')
