[CmdletBinding()]
param([Parameter(Mandatory = $true)][string]$ProjectRoot)

$ErrorActionPreference = "Stop"
$required = (Get-Content -LiteralPath (Join-Path $ProjectRoot ".python-version") -Raw).Trim()
if ($required -notmatch '^(\d+\.\d+)\.\d+$') {
    throw "Version invalida en .python-version: $required"
}
$selector = "-$($Matches[1])"
$python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

# Detached release worktrees share Git metadata with the checkout that owns .venv.
if (-not (Test-Path -LiteralPath $python -PathType Leaf) -and (Test-Path -LiteralPath (Join-Path $ProjectRoot ".git") -PathType Leaf)) {
    $common = & git -C $ProjectRoot rev-parse --path-format=absolute --git-common-dir
    if ($LASTEXITCODE -ne 0) { throw "No se pudo localizar el checkout principal." }
    $python = Join-Path (Split-Path -Parent $common) ".venv\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    $python = & py $selector -c "import sys; print(sys.executable)"
    if ($LASTEXITCODE -ne 0 -or -not $python) { throw "Se requiere Python $required en .venv o en el launcher." }
}
$actual = & $python -c "import platform; print(platform.python_version())"
if ($LASTEXITCODE -ne 0 -or $actual -ne $required) {
    throw "Python requerido: $required; detectado: $actual"
}
return $python
