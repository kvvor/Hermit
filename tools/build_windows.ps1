<#
.SYNOPSIS
    Builds dist\Hermit\Hermit.exe and tests it.
.DESCRIPTION
    Needs the development environment described in README.md. The result is a folder that has
    to be copied as a whole. It is not signed, and nothing is uploaded.

    Nothing is deleted: an existing build is renamed to dist\Hermit-<version>-<time>, and
    every build uses a new folder below build.

    The Tor program is taken from vendor. If it is not there, tools\fetch_tor.py downloads it
    from the Tor Project and verifies its signature. See docs\BUILDING.md.
.PARAMETER Release
    Also creates releases\Hermit-v<version>-Windows-x64.zip with its SHA-256.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\build_windows.ps1 -Release
#>
param(
    [switch]$SkipSmokeTest,
    [switch]$Release,
    [string]$Screenshots
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$result = Join-Path $root "dist\Hermit"
if (-not (Test-Path $python)) {
    throw "The virtual environment is missing. Create it first, see README.md."
}

& $python (Join-Path $PSScriptRoot "fetch_tor.py")
if ($LASTEXITCODE -ne 0) { throw "The Tor program is missing or was changed." }
$torVersion = (Get-Content (Join-Path $root "src\hermit\resources\tor_bundle.json") -Raw | ConvertFrom-Json).version

$time = Get-Date -Format "yyyyMMdd-HHmmss"
if (Test-Path $result) {
    if (Get-Process -Name Hermit -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$result\*" }) {
        throw "Hermit is running from $result. Close it first."
    }
    $version = (Get-Item (Join-Path $result "Hermit.exe")).VersionInfo.ProductVersion
    $kept = "Hermit-$version-$time"
    Rename-Item $result $kept
    "The previous build is now dist\$kept"
}
& $python -m PyInstaller --log-level WARN `
    --distpath (Join-Path $root "dist") --workpath (Join-Path $root "build\$time") `
    (Join-Path $PSScriptRoot "hermit.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }

Copy-Item (Join-Path $root "vendor\tor-$torVersion") (Join-Path $result "tor") -Recurse
foreach ($file in "tools\distribution\README.txt", "tools\distribution\THIRD_PARTY_NOTICES.txt",
    "CHANGELOG.md", "SECURITY.md", "Hermit_0.3.0_Test_Guide_RU.txt") {
    Copy-Item (Join-Path $root $file) $result
}

# A build must never contain keys, messages or logs of the developer, or anything unexpected.
$releaseTool = Join-Path $PSScriptRoot "release.py"
& $python $releaseTool check $result
if ($LASTEXITCODE -ne 0) { throw "The build contains something that does not belong there." }

if (-not $SkipSmokeTest) {
    $arguments = @((Join-Path $PSScriptRoot "smoke_test.py"), (Join-Path $result "Hermit.exe"))
    if ($Screenshots) { $arguments += @("--screenshots", $Screenshots) }
    & $python @arguments
    if ($LASTEXITCODE -ne 0) { throw "The smoke test failed." }
}
$size = (Get-ChildItem $result -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
"Built {0} ({1:N0} MB)" -f (Join-Path $result "Hermit.exe"), $size
if ($Release) {
    & $python $releaseTool pack $result
    if ($LASTEXITCODE -ne 0) { throw "The release archive was not created." }
}
