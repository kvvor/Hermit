<#
.SYNOPSIS
    Lets the built Hermit.exe look for updates at the real GitHub, and watches its connections.
.DESCRIPTION
    Needs an Internet connection. It only reads the public release "update-metadata" of Hermit, like every
    copy of the program does. Nothing is sent, signed or changed, and no key is needed. The profiles
    are temporary.

    Direct      Nothing is asked before the user presses the button. Then the signed list arrives, is
                verified, and is the same as the published one
    Automatic   After the answer to the first question, Hermit looks for a version by itself
    Tor         The same through Tor. Then the Tor program is ended again and again: Hermit has to wait,
                and must never connect directly. At the end it has to recover
    WithoutTor  A copy of the program without tor.exe never gets a connection
    Private     A private network asks GitHub only with the permission of the user, and then through Tor
    Local       A local network never asks

    The tables of Windows are read about 100 times per second, see tests\socket_watch.py. That shows which
    connections Hermit itself has opened. It is no proof about other programs.

    Everything happens through the real buttons, see packaged_test.ps1. Nothing is deleted. An answer "no
    newer version" does not prove that an update can be installed from GitHub.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\packaged_github_test.ps1 Direct
#>
param(
    [Parameter(Mandatory)]
    [ValidateSet("Direct", "Automatic", "Tor", "WithoutTor", "Private", "Local")][string]$Scenario,
    [string]$Executable = "dist\Hermit\Hermit.exe",
    [double]$Patience = 1
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$Executable = (Resolve-Path $Executable).Path
$data = Join-Path ([IO.Path]::GetTempPath()) ("hermit-github-" + [guid]::NewGuid().ToString("N"))
. (Join-Path $PSScriptRoot "desktop_control.ps1")

$newest = "Your version is the newest one in the channel*"
$waiting = "Waiting for Tor. Hermit does not use a direct connection instead."
$failed = "Hermit could not look for updates.*"

function Send-Watch([string]$Command) {
    $script:watcher.StandardInput.WriteLine($Command)
    $answer = $script:watcher.StandardOutput.ReadLine()
    if (-not $answer) { throw "FAILED: the connections are not watched" }
    $answer
}

function Start-Watched {
    Start-Hermit "me"
    [void](Send-Watch "watch hermit $($script:started['me'].Id)")
}

function Get-Outside([string]$Who = "hermit") {
    # Everything that this program has shown to other computers since it was started.
    $report = Send-Watch "report" | ConvertFrom-Json
    if ($report.problem) { throw "FAILED: the connections were not watched: $($report.problem)" }
    $script:looks = $report.looks
    @($report.seen.$Who | Where-Object { $_ } | ForEach-Object { $_ -join " " })
}

function Confirm-NoLeak {
    $outside = Get-Outside
    if ($outside) { throw "FAILED: Hermit itself has a connection: $($outside -join '; ')" }
}

function Get-Tor {
    Get-CimInstance Win32_Process -Filter "Name = 'tor.exe' AND ParentProcessId = $($script:started['me'].Id)"
}

function Open-Updates {
    Open-Settings "me" "Updates"
    [void](Wait-Control "me" "Hermit 0.*" "Text" "Settings")
    if (Find-Control "me" "This build cannot update itself*" -In "Settings") {
        throw "FAILED: this build contains no trusted key"
    }
}

function Test-CanCheck { (Wait-Control "me" "Check for updates" "Button" "Settings").Current.IsEnabled }

function Wait-Newest([int]$Seconds = 60) {
    # A failure is shown at once, and not only after the time has passed.
    $script:texts = @()
    $state = Wait-For "there is no result of the check: $($script:texts -join ' / ')" {
        foreach ($pattern in $newest, $waiting, $failed) {
            $found = Find-Control "me" $pattern "Text" "Settings"
            if ($found) {
                $text = $found.Current.Name
                if ($script:texts -notcontains $text) { $script:texts += $text }
                if ($pattern -ne $waiting) { return $text }
            }
        }
    } $Seconds
    if ($state -notlike $newest) { throw "FAILED: $state" }
}

function Test-Metadata {
    # What Hermit has stored is exactly what is published now.
    Invoke-Python @'
import json, os, urllib.request
from pathlib import Path
data = Path(os.environ["HERMIT_TEST_DATA"])
address = "https://github.com/kvvor/Hermit/releases/download/update-metadata/"
def published(name):
    with urllib.request.urlopen(address + name, timeout=30) as answer:
        return answer.read()
stored = data / "me" / "updates" / "metadata"
numbers = []
name = "timestamp.json"
for role, following in (("timestamp", "snapshot"), ("snapshot", "targets"), ("targets", None)):
    content = published(name)
    assert (stored / f"{role}.json").read_bytes() == content, f"{role}.json differs from the published one"
    signed = json.loads(content)["signed"]
    numbers.append(f"{role} {signed['version']} until {signed['expires'][:10]}")
    if following:
        name = f"{signed['meta'][following + '.json']['version']}.{following}.json"
versions = [entry["custom"]["version"] for entry in signed["targets"].values()]
(data / "versions.txt").write_text(" ".join(versions))
print("         the same as on GitHub:", ", ".join(numbers) + ", versions:", ", ".join(versions) or "none")
'@
}

New-Item -ItemType Directory $data | Out-Null
$watch = [Diagnostics.Stopwatch]::StartNew()
$passed = $false
$script:looks = 0
$watcher = $null
try {
    $env:HERMIT_SCENARIO = $Scenario
    $env:PYTHONUTF8 = "1"
    Invoke-Python @'
import os
from pathlib import Path
from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
from hermit.models.network_profile import AccessMode, ConnectionType, Transport
scenario = os.environ["HERMIT_SCENARIO"]
app = HermitApplication(AppPaths(Path(os.environ["HERMIT_TEST_DATA"]) / "me"))
app.open()
app.create_profile("Me")
app.update_settings(lan_enabled=False, announce_notice=False)
app.update_preferences(startup_animation=False)
if scenario in ("Tor", "WithoutTor"):
    # A name that does not exist: only GitHub is asked for anything.
    app.update_public_connection(
        transport=Transport.TOR, lan_enabled=False, tcp_enabled=True, host="node.hermit-test.invalid", port=4242)
elif scenario == "Private":
    app.update_preferences(update_notice_seen=True)  # Only the missing permission stops the checks.
    profile = app.profiles.create_private(
        name="Friends", network_id="friends", password="correct-horse-battery",
        connection=ConnectionType.ONION_HOST, user_name="Me", access=AccessMode.MEMBERS, hosting_enabled=True)
    app.profiles.select(profile.id)
elif scenario == "Local":
    app.update_preferences(update_notice_seen=True)
    app.profiles.select(app.profiles.create_local_only("Me").id)
app.close()
'@
    $start = New-Object Diagnostics.ProcessStartInfo $python, "`"$(Join-Path $root 'tests\socket_watch.py')`""
    $start.UseShellExecute = $false
    $start.RedirectStandardInput = $start.RedirectStandardOutput = $true
    $watcher = [Diagnostics.Process]::Start($start)
    if ($watcher.StandardOutput.ReadLine() -ne "ready") { throw "FAILED: the connections are not watched" }

    if ($Scenario -eq "Direct") {
        Start-Watched
        [void](Wait-Control "me" "Hermit looks for new versions on GitHub*IP address of this computer*")
        Open-Updates
        [void](Wait-Control "me" "Hermit has not looked for updates yet." "Text" "Settings")
        if (-not (Test-CanCheck)) { throw "FAILED: updates are not enabled" }
        Start-Sleep 25  # An automatic check would begin after 20 seconds.
        Confirm-NoLeak
        Step "automatic updates are enabled, and nobody was asked before the answer of the user"
        Press "me" "Check for updates" "Settings"
        Wait-Newest
        $outside = Get-Outside
        if (-not $outside -or ($outside | Where-Object { $_ -notlike "TCP *|443" })) {
            throw "FAILED: other connections than to GitHub: $($outside -join '; ')"
        }
        Step "the signed list was verified, with $($outside.Count) connections to port 443"
        Test-Metadata
        # The button is at the lower end of the page, and may have to be scrolled to.
        $button = Wait-For "the history is missing" {
            (Get-Window "me" "Settings").FindAll($Scope::Descendants, $Everything) |
                Where-Object { $_.Current.Name -eq "View release history" } | Select-Object -First 1
        }
        $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        $versions = Get-Content (Join-Path $data "versions.txt") -Raw
        $text = if ($versions) { "All versions that the developer has signed*" } else { "The signed list was received and verified. It does not contain any version yet." }
        [void](Wait-Control "me" $text "Text" "Release history")
        Press "me" "Close" "Release history"
        Step "the history says: $text"
        Close-Settings "me"
        Stop-Hermit "me"
        Start-Watched
        Open-Updates
        [void](Wait-Control "me" $newest "Text" "Settings")
        Close-Settings "me"
        Step "the result is still there after a restart"
    }
    elseif ($Scenario -eq "Automatic") {
        Start-Watched
        [void](Wait-Control "me" "Hermit looks for new versions on GitHub*")
        Press "me" "OK"
        Open-Updates
        Wait-Newest 90
        Test-Metadata
        Close-Settings "me"
        Step "Hermit has looked for a new version by itself"
    }
    elseif ($Scenario -eq "Tor") {
        Start-Watched
        [void](Wait-Control "me" "Hermit looks for new versions on GitHub*goes through Tor*")
        Open-Updates
        Press "me" "Check for updates" "Settings"
        Wait-Newest 300
        Confirm-NoLeak
        Test-Metadata
        $tor = Get-Tor
        if (@($tor).Count -ne 1) { throw "FAILED: there are $(@($tor).Count) Tor programs" }
        [void](Send-Watch "watch tor $($tor.ProcessId)")
        Start-Sleep 1
        if (-not (Get-Outside "tor")) { throw "FAILED: the watcher does not see the connections of Tor" }
        Step "the signed list was verified through Tor. Hermit itself has no connection, its Tor program has"

        $ended, $seen, $end = 0, @{}, (Get-Date).AddSeconds(40)
        Stop-Process -Id $tor.ProcessId -Force
        $ended++
        Press "me" "Check for updates" "Settings"
        while ((Get-Date) -lt $end) {
            foreach ($next in Get-Tor) { Stop-Process -Id $next.ProcessId -Force -ErrorAction SilentlyContinue; $ended++ }
            foreach ($pattern in $waiting, $failed) {
                $found = Find-Control "me" $pattern "Text" "Settings"
                if ($found) { $seen[$found.Current.Name] = $true }
            }
            Confirm-NoLeak
            Start-Sleep -Milliseconds 100
        }
        if (-not $seen.Count) { throw "FAILED: Hermit does not say that it waits for Tor" }
        Step "Tor was ended $ended times in 40 seconds. Hermit did not connect directly, and said: $($seen.Keys -join ' / ')"
        [void](Wait-For "Hermit has not recovered" {
            $button = Find-Control "me" "Check for updates" "Button" "Settings"
            if ($button -and $button.Current.IsEnabled) {
                if (Find-Control "me" $newest "Text" "Settings") { return $true }
                $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            }
            Start-Sleep 1
        } 300)
        Confirm-NoLeak
        Close-Settings "me"
        Step "Tor is back, and the check has worked through it"
    }
    elseif ($Scenario -eq "WithoutTor") {
        $version = (Get-Item $Executable).VersionInfo.ProductVersion
        $copy = Join-Path $data "Hermit"
        Copy-Item (Split-Path -Parent $Executable) $copy -Recurse
        Rename-Item (Join-Path $copy "app-$version\tor\tor.exe") "tor.exe.missing"
        $Executable = Join-Path $copy "Hermit.exe"
        Start-Watched
        Open-Updates
        Press "me" "Check for updates" "Settings"
        $seen, $end = @{}, (Get-Date).AddSeconds(40)
        while ((Get-Date) -lt $end) {
            foreach ($pattern in $waiting, $failed, $newest) {
                $found = Find-Control "me" $pattern "Text" "Settings"
                if ($found) { $seen[$found.Current.Name] = $true }
            }
            Start-Sleep -Milliseconds 200
        }
        Confirm-NoLeak
        if ($seen.Keys -like $newest) { throw "FAILED: there was a result without Tor" }
        if (-not $seen.Count) { throw "FAILED: Hermit does not say what is missing" }
        if (Test-Path (Join-Path $data "me\updates\metadata\timestamp.json")) { throw "FAILED: something was received" }
        Close-Settings "me"
        Step "without tor.exe there was no connection in 40 seconds, and Hermit says: $($seen.Keys -join ' / ')"
    }
    elseif ($Scenario -eq "Private") {
        Start-Watched
        Open-Updates
        [void](Wait-Control "me" "Hermit does not connect to GitHub from a private network*" "Text" "Settings")
        if (Test-CanCheck) { throw "FAILED: the check is possible without a permission" }
        Start-Sleep 25
        if (Test-Path (Join-Path $data "me\updates\metadata\timestamp.json")) { throw "FAILED: GitHub was asked" }
        Confirm-NoLeak
        Step "without the permission, the private network has not asked GitHub"
        $allow = Wait-For "the permission is missing" {
            (Get-Window "me" "Settings").FindAll($Scope::Descendants, $Everything) |
                Where-Object { $_.Current.Name -like "Allow connections to GitHub*" } | Select-Object -First 1
        }
        $allow.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Toggle()
        # An automatic check is due, so Hermit begins at once.
        Wait-Newest 300
        if (-not (Test-CanCheck)) { throw "FAILED: the check is not possible with the permission" }
        Test-Metadata
        Confirm-NoLeak
        Close-Settings "me"
        Step "with the permission, the signed list has arrived through Tor"
    }
    else {
        Start-Watched
        Open-Updates
        [void](Wait-Control "me" "This network never connects to the Internet*" "Text" "Settings")
        if (Test-CanCheck) { throw "FAILED: a local network offers the check" }
        Start-Sleep 25
        if (Test-Path (Join-Path $data "me\updates\metadata\timestamp.json")) { throw "FAILED: GitHub was asked" }
        if (Get-Outside | Where-Object { $_ -like "TCP *|443" }) { throw "FAILED: there was a connection to the Internet" }
        Close-Settings "me"
        Step "a local network has not asked GitHub"
    }
    Stop-Hermit "me"
    $log = Get-ChildItem (Join-Path $data "me\logs") -Filter "hermit.log*" | Get-Content -Raw -Encoding UTF8
    if ("$log" -match "Traceback|CRITICAL|was refused") { throw "FAILED: there is an error in the log" }
    [void](Get-Outside)
    $passed = $true
}
catch {
    Show-Windows
    throw
}
finally {
    Stop-Everything
    if ($watcher -and -not $watcher.HasExited) {
        $watcher.StandardInput.WriteLine("quit")
        if (-not $watcher.WaitForExit(5000)) { $watcher.Kill() }
    }
    "The data of this test are in $data" | Out-Host
}
if ($passed) { "OK: $Scenario. The connections were looked at $script:looks times" }
