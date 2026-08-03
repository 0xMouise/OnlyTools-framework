$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$sourcePython = Join-Path $root "python3\python.exe"
$runtime = Join-Path $root "mcp_runtime"
$runtimePython = Join-Path $runtime "Scripts\python.exe"

if (-not (Test-Path -LiteralPath $sourcePython -PathType Leaf)) {
    throw "未找到 OnlyTools 随包 Python：$sourcePython"
}

if (-not (Test-Path -LiteralPath $runtimePython -PathType Leaf)) {
    & $sourcePython -m venv $runtime
}

& $runtimePython -m pip install --disable-pip-version-check -r (Join-Path $PSScriptRoot "requirements.txt")
& $runtimePython -c "import mcp; print('OnlyTools MCP runtime ready')"
