<#
.SYNOPSIS
    Lets the built Hermit.exe update itself, and checks what happens if something goes wrong.
.DESCRIPTION
    Works with the versions of "tests\packaged_update.py build", which are real programs with
    another number, a key for tests and a server on this computer. Nothing is downloaded from the
    Internet, and dist, releases and the profile of the user are not touched.

    1. The first version finds, downloads, verifies and installs the second one. The download is
       interrupted once.
    2. An archive that was changed on the server is refused.
    3. The next version converts the database and then does not start. The second one comes back
       with its data.

    Everything happens through the real buttons, see packaged_test.ps1. Nothing is deleted.
.EXAMPLE
    $env:PYTHONPATH = "tests;tools"
    .venv\Scripts\python.exe tests\packaged_update.py build D:\Temp\hermit-update-builds
    powershell -ExecutionPolicy Bypass -File tools\packaged_update_test.ps1 D:\Temp\hermit-update-builds
#>
param(
    [Parameter(Mandatory)][string]$Builds,
    [double]$Patience = 1
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$Builds = (Resolve-Path $Builds).Path
$data = Join-Path $Builds ("run-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
# The folder of a user may contain anything that Windows allows.
$app = Join-Path $data "Мой Hermit (test)"
$Executable = Join-Path $app "Hermit.exe"
. (Join-Path $PSScriptRoot "desktop_control.ps1")

function Send-Server([string]$Command) {
    $script:server.StandardInput.WriteLine($Command)
    $answer = $script:server.StandardOutput.ReadLine()
    if (-not $answer) { throw "FAILED: the server has not answered to '$Command'" }
    $answer
}

function Get-Version { (Get-Item $Executable).VersionInfo.ProductVersion }

function Get-Journal {
    Get-Content (Join-Path $app ".hermit-update\journal.json") -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Get-Sums {
    # All files of the program, without the folder of the update itself.
    Get-ChildItem $app -Recurse -File | Where-Object { $_.FullName -notlike "*\.hermit-update\*" } |
        Get-FileHash | ForEach-Object { "$($_.Hash) $($_.Path)" }
}

function Wait-Successor([string]$What, [int]$Seconds = 90) {
    # The program ends, and a program with the same data directory starts.
    $old = $script:started["me"]
    if (-not $old.WaitForExit(60000 * $Patience)) { throw "FAILED: Hermit was not closed for the update" }
    if ($old.ExitCode -ne 0) { throw "FAILED: exit code $($old.ExitCode)" }
    $script:started["me"] = Wait-For $What {
        $next = Get-HermitProcess "me"
        if ($next -and (Get-Journal).state -in "completed", "failed") { $next }
    } $Seconds
    [void]$script:started["me"].Handle
    [void](Wait-For "the window did not open after the update" { Get-Window "me" } 40)
}

function Test-Data([string]$Expected) {
    # The program is closed, so the check can open the profile.
    $env:HERMIT_EXPECTED = $Expected
    Invoke-Python @'
import json, os, sqlite3
from pathlib import Path
from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
data = Path(os.environ["HERMIT_TEST_DATA"])
known = json.loads((data / "known.json").read_text("utf-8"))
paths = AppPaths(data / "me")
app = HermitApplication(paths)
app.open()
found = {
    "address": app.profile.lxmf_address,
    "networks": sorted([profile.id, profile.display_name] for profile in app.profiles.all()),
}
app.close()
raw = sqlite3.connect(f"file:{paths.database_file.as_posix()}?mode=ro", uri=True)
found["messages"] = [list(row) for row in raw.execute(
    "SELECT protocol_message_id, content, delivery_status FROM messages ORDER BY id")]
found["contacts"] = [list(row) for row in raw.execute(
    "SELECT lxmf_address, display_name, contact_state FROM contacts ORDER BY lxmf_address")]
found["replies"] = raw.execute("SELECT COUNT(*) FROM message_replies").fetchone()[0]
found["schema"] = raw.execute("PRAGMA user_version").fetchone()[0]
raw.close()
if os.environ["HERMIT_EXPECTED"] == "write":
    # Nobody receives the reply, so the first real start says truthfully that it was not sent.
    assert [row[2] for row in found["messages"]] == [None, "PENDING"], found["messages"]
    found["messages"][1][2] = "FAILED"
    (data / "known.json").write_text(json.dumps(found), "utf-8")
elif found != known:
    raise SystemExit(f"the data have changed:\n{known}\n{found}")
'@
}

New-Item -ItemType Directory $data | Out-Null
$watch = [Diagnostics.Stopwatch]::StartNew()
$passed = $false
$server = $null
try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = Get-ChildItem $Builds -Filter "Hermit-v*.zip" | Where-Object Name -notlike "*0.99*"
    [IO.Compression.ZipFile]::ExtractToDirectory($archive.FullName, $data)
    Move-Item (Join-Path $data "Hermit") $app
    [IO.File]::WriteAllText((Join-Path $app "my notes.txt"), "belongs to the user")
    # A profile as it was used for some time, without any connection to other people.
    [IO.File]::WriteAllText((Join-Path $data "known.json"), "{}")
    Invoke-Python @'
import os
from pathlib import Path
from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
from hermit.core.network_policy import NetworkPolicy
from hermit.models.network_profile import ConnectionType
from fakes import ALICE, incoming
app = HermitApplication(AppPaths(Path(os.environ["HERMIT_TEST_DATA"]) / "me"))
app.open()
app.create_profile("Me")
app.update_settings(lan_enabled=False, announce_notice=False)
app.update_preferences(startup_animation=False)
app.profiles.create_private(name="Friends", network_id="friends", password="correct-horse-battery",
                            connection=ConnectionType.LAN, user_name="Me")
app._start_services(NetworkPolicy.for_profile(app.network_profile))
app.contacts.add("Алиса", ALICE)
app.messaging.handle_incoming(incoming(ALICE, "Привет 🌲", message_id="ab" * 32))
(first,) = app.messaging.history(ALICE, 1)
app.messaging.send(ALICE, "Ответ", reply_to=first.id)
app.close()
'@
    Test-Data "write"

    $start = New-Object Diagnostics.ProcessStartInfo $python, "`"$(Join-Path $root 'tests\packaged_update.py')`" serve `"$Builds`""
    $start.UseShellExecute = $false
    $start.RedirectStandardInput = $start.RedirectStandardOutput = $true
    $start.EnvironmentVariables["PYTHONPATH"] = "$(Join-Path $root 'tests');$(Join-Path $root 'tools')"
    $server = [Diagnostics.Process]::Start($start)
    if ($server.StandardOutput.ReadLine() -ne "ready") { throw "FAILED: the server did not start" }
    $first = Get-Version
    [void](Send-Server "publish second")

    Start-Hermit "me"
    [void](Wait-Control "me" "Hermit looks for new versions on GitHub*")
    Start-Sleep 3
    if ((Send-Server "requests" | ConvertFrom-Json).paths.Count) { throw "FAILED: Hermit has asked before the answer" }
    Step "Hermit $first explains the connection to GitHub, and has not opened one yet"

    Open-Settings "me" "Updates"
    Press "me" "Check for updates" "Settings"
    # Every connection to localhost takes two seconds: Windows first tries ::1, and nobody listens there.
    [void](Wait-Control "me" "Update available: Version 0.99.0-alpha.1" -In "Settings" -Seconds 60)
    Press "me" "Show update" "Settings"
    $dialog = "Update available"
    [void](Wait-Control "me" "0.99.0-alpha.1" -In $dialog)
    [void](Wait-Control "me" "Alpha" -In $dialog)
    Step "the new version is shown with its details"

    [void](Send-Server "cut 9000000")
    Press "me" "Update now" $dialog
    [void](Wait-Control "me" "Restart and update" "Button" "Ready to install" 120)
    foreach ($check in "Download completed", "File size verified", "Digital signature verified",
        "Integrity verified", "Platform compatibility verified") {
        [void](Wait-Control "me" $check -In "Ready to install")
    }
    if ((Get-Version) -ne $first) { throw "FAILED: something was installed without a confirmation" }
    Step "the interrupted download was continued and verified"

    Press "me" "Restart and update" "Ready to install"
    Wait-Successor "the second version was not started"
    if ((Get-Version) -ne "0.99.0-alpha.1") { throw "FAILED: Hermit.exe is version $(Get-Version)" }
    if ((Get-Journal).state -ne "completed") { throw "FAILED: the update has ended as $((Get-Journal).state)" }
    [void](Wait-Control "me" "Hermit was updated to version 0.99.0-alpha.1*")
    [void](Wait-Control "me" "*Алиса*" "ListItem")
    if (-not (Test-Path (Join-Path $app "NEW_DOCUMENT.txt"))) { throw "FAILED: a new file is missing" }
    if (-not (Test-Path (Join-Path $app "app-$first"))) { throw "FAILED: the previous version was not kept" }
    if ((Get-Content (Join-Path $app "my notes.txt")) -ne "belongs to the user") { throw "FAILED: a file of the user" }
    Step "the second version was installed and has started by itself"
    Stop-Hermit "me"
    Test-Data "same"
    Step "identity, contacts, networks, messages and replies are the same"

    Start-Hermit "me"
    if (Find-Control "me" "Hermit was updated*") { throw "FAILED: the update is reported twice" }
    $sums = Get-Sums
    [void](Send-Server "publish broken")
    [void](Send-Server "change broken")
    Open-Settings "me" "Updates"
    Press "me" "Check for updates" "Settings"
    # Every connection to localhost takes two seconds: Windows first tries ::1, and nobody listens there.
    [void](Wait-Control "me" "Update available: Version 0.99.0-alpha.2" -In "Settings" -Seconds 60)
    Close-Settings "me"
    Press "me" "Update available. Version 0.99.0-alpha.2"
    Press "me" "Update now" $dialog
    [void](Wait-Control "me" "*could not verify the authenticity*" -In "Update not installed" -Seconds 120)
    if (Compare-Object $sums (Get-Sums)) { throw "FAILED: the refused update has changed something" }
    Step "an archive that was changed on the server was refused"

    [void](Send-Server "restore broken")
    Press "me" "Try again" "Update not installed"
    [void](Wait-Control "me" "Restart and update" "Button" "Ready to install" 120)
    Press "me" "Restart and update" "Ready to install"
    Wait-Successor "the previous version did not come back"
    if ((Get-Version) -ne "0.99.0-alpha.1") { throw "FAILED: Hermit.exe is version $(Get-Version)" }
    $journal = Get-Journal
    if ($journal.state -ne "failed" -or -not $journal.was_started) { throw "FAILED: the journal says $journal" }
    [void](Wait-Control "me" "*did not start properly*" -In "*was not installed")
    [void](Wait-Control "me" "*hermit.db.newer-*" -In "*was not installed")
    Press "me" "Close" "*was not installed"
    [void](Wait-Control "me" "*Алиса*" "ListItem")
    if (Compare-Object $sums (Get-Sums)) { throw "FAILED: not all files are the ones from before" }
    Stop-Hermit "me"
    Test-Data "same"
    Step "a version that does not start was undone, and its converted database was set aside"

    Start-Hermit "me"
    Start-Sleep 2
    if (Get-Window "me" "*was not installed") { throw "FAILED: the problem is shown twice" }
    Stop-Hermit "me"
    $requests = Send-Server "requests" | ConvertFrom-Json
    $unexpected = $requests.fields | Where-Object { $_ -notin "host", "user-agent", "accept", "accept-encoding", "range", "if-none-match", "x-github-api-version", "connection" }
    if ($unexpected) { throw "FAILED: Hermit has sent $($unexpected -join ', ')" }
    $log = Get-ChildItem (Join-Path $data "me") -Recurse -Filter "hermit.log*" | Get-Content -Raw -Encoding UTF8
    if ("$log" -match "signature=secret") { throw "FAILED: an address with a signature is in the log" }
    Step "$($requests.paths.Count) requests, without anything about the user"
    $passed = $true
}
catch {
    Show-Windows
    Get-ChildItem (Join-Path $app ".hermit-update") -Filter "updater.log" -ErrorAction SilentlyContinue |
        ForEach-Object { "--- $($_.Name)"; Get-Content $_.FullName -Tail 25 -Encoding UTF8 } | Out-Host
    throw
}
finally {
    Stop-Everything
    if ($server -and -not $server.HasExited) {
        $server.StandardInput.WriteLine("quit")
        if (-not $server.WaitForExit(5000)) { $server.Kill() }
    }
    "The data of this test are in $data" | Out-Host
}
if ($passed) { "OK: the packaged program updates itself, refuses changed files and goes back" }
