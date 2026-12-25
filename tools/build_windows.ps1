<#
.SYNOPSIS
    Builds dist\Hermit\Hermit.exe and tests it.
.DESCRIPTION
    Needs the development environment described in README.md. The result is a folder that has
    to be copied as a whole. It is not signed, and nothing is uploaded.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\build_windows.ps1
#>
param(
    [switch]$SkipSmokeTest,
    [string]$Screenshots
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$result = Join-Path $root "dist\Hermit"
if (-not (Test-Path $python)) {
    throw "The virtual environment is missing. Create it first, see README.md."
}

& $python -m PyInstaller --noconfirm --clean --log-level WARN `
    --distpath (Join-Path $root "dist") --workpath (Join-Path $root "build") `
    (Join-Path $PSScriptRoot "hermit.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }

# A build must never contain keys, messages or logs of the developer.
$private = Get-ChildItem $result -Recurse -File | Where-Object {
    $_.Extension -in ".db", ".log", ".sqlite", ".ratchets" -or
    $_.Name -in "identity", "profile.lock", "known_destinations"
}
if ($private) { throw "The build contains private files: $($private.FullName -join ', ')" }

if (-not $SkipSmokeTest) {
    $arguments = @((Join-Path $PSScriptRoot "smoke_test.py"), (Join-Path $result "Hermit.exe"))
    if ($Screenshots) { $arguments += @("--screenshots", $Screenshots) }
    & $python @arguments
    if ($LASTEXITCODE -ne 0) { throw "The smoke test failed." }
}
$size = (Get-ChildItem $result -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
"Built {0} ({1:N0} MB)" -f (Join-Path $result "Hermit.exe"), $size
