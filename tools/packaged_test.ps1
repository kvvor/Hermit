<#
.SYNOPSIS
    Uses the built Hermit.exe like two people and checks everything that works without the Internet.
.DESCRIPTION
    Two copies of the program run on this computer with temporary profiles. Alice creates and
    hosts a private network, Bob joins it with the password, and both use a group with read
    receipts. packaged_tor_test.ps1 does the same with invitations and Tor. Everything
    happens through the real buttons and fields, which are controlled with the accessibility
    interface of Windows. The only connections are on 127.0.0.1.

    Windows open and take the focus for about a minute. Please do not type meanwhile: a read
    receipt is only sent if the window is really active.

    The script deletes nothing. At the end it names the folder with its temporary data.
.PARAMETER Patience
    Waits this many times longer for everything. For slow computers.
.PARAMETER WithoutFocus
    Leaves out the check that a message is Read only after the recipient has looked at it. For
    desktops that nobody sees: there every window believes to be active.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\packaged_test.ps1 `
        -PreviousBuild dist\Hermit-0.2.0-alpha.1-<time>\Hermit.exe
#>
param(
    [string]$Executable = "dist\Hermit\Hermit.exe",
    [string]$PreviousBuild,
    [switch]$WithoutFocus,
    [double]$Patience = 1
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$Executable = (Resolve-Path $Executable).Path
$secret = "Test-" + [guid]::NewGuid().ToString("N")
$data = Join-Path ([IO.Path]::GetTempPath()) ("hermit-packaged-" + [guid]::NewGuid().ToString("N"))
. (Join-Path $PSScriptRoot "desktop_control.ps1")

# --- Scenario -------------------------------------------------------------------------------------

New-Item -ItemType Directory $data | Out-Null
$watch = [Diagnostics.Stopwatch]::StartNew()
$passed = $false
try {
    # Profiles without any connection. Port 9 of this computer refuses connections.
    Invoke-Python @'
import os
from pathlib import Path
import legacy
from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
data = Path(os.environ["HERMIT_TEST_DATA"])
for name in ("alice", "bob"):
    app = HermitApplication(AppPaths(data / name))
    app.open()
    app.create_profile(name.capitalize())
    app.update_settings(lan_enabled=False)
    app.close()
legacy.SETTINGS |= {"tcp_host": "127.0.0.1", "tcp_port": "9"}
(data / "old.txt").write_text(legacy.create_profile(AppPaths(data / "old")))
'@
    $listener = New-Object Net.Sockets.TcpListener([Net.IPAddress]::Loopback, 0)
    $listener.Start(); $port = $listener.LocalEndpoint.Port; $listener.Stop()

    $wasAsked = $false
    if ($PreviousBuild) {
        Start-Hermit "old" (Resolve-Path $PreviousBuild).Path
        # Version 0.2 asks once about announcements. Version 0.1 did not know the question.
        for ($i = 0; $i -lt 10 -and -not $wasAsked; $i++) {
            Start-Sleep -Milliseconds 300
            $wasAsked = [bool](Find-Control "old" "Keep on" "Button")
        }
        if ($wasAsked) { Press "old" "Keep on"; Wait-Closed "old" "Automatic announcements" }
        Stop-Hermit "old"
        Step "the previous build has used the profile of version 0.1"
    }
    Start-Hermit "old"
    if ($wasAsked) {
        Start-Sleep 2
        if (Find-Control "old" "Keep on" "Button") { throw "FAILED: the question was asked twice" }
    }
    else { Press "old" "Keep on" }
    Select-Item "old" "Алиса*"
    [void](Wait-Control "old" "*вторая строка*")
    Open-Settings "old" "Network"
    $edits = (Get-Window "old" "Settings").FindAll($Scope::Descendants, $Everything) |
        Where-Object { $_.Current.ControlType.ProgrammaticName -eq "ControlType.Edit" } |
        ForEach-Object { $_.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value }
    if ($edits -notcontains "127.0.0.1" -or $edits -notcontains "9") {
        throw "FAILED: the saved connection is not shown: $($edits -join ', ')"
    }
    Close-Settings "old"
    Stop-Hermit "old"
    Step "the profile of version 0.1 was converted, with its history and connection"

    Start-Hermit "alice"
    Start-Hermit "bob"
    Open-Settings "alice" "Network"
    Press "alice" "Create Network" "Settings"
    $dialog = "Create Private Network"
    Enter-Text "alice" "Network display name" "Friends" $dialog
    Enter-Text "alice" "Network identifier" "packaged-test" $dialog
    Press "alice" "Host Private TCP Network" $dialog "RadioButton"
    Enter-Combo "alice" "Listen address" "127.0.0.1" $dialog
    Press "alice" "Everybody who knows the password" $dialog "RadioButton"
    Enter-Text "alice" "Network password" $secret $dialog
    Enter-Text "alice" "Confirm password" $secret $dialog
    Enter-Text "alice" "Port" "$port" $dialog
    Set-Toggle "alice" "Enable hosting" $true $dialog
    Press "alice" "Create network" $dialog
    Press "alice" "Restart and switch" "*Friends*"
    Wait-Restart "alice"
    [void](Wait-Control "alice" "Active network: Friends, Private")
    Step "Alice has created a private network and switched to it"

    Open-Settings "bob" "Network"
    Press "bob" "Join Network" "Settings"
    $dialog = "Join Private Network"
    Press "bob" "Enter network details manually" $dialog
    Enter-Text "bob" "Network display name" "Friends" $dialog
    Enter-Text "bob" "Network identifier" "packaged-test" $dialog
    Enter-Text "bob" "Hostname or IP address" "127.0.0.1" $dialog
    Enter-Text "bob" "Port" "$port" $dialog
    Enter-Text "bob" "Network password" $secret $dialog
    Press "bob" "Connect" $dialog
    Wait-Restart "bob"
    [void](Wait-Control "bob" "Active network: Friends, Private")
    [void](Wait-Control "bob" "Private TCP Network*" -Seconds 45)
    Step "Bob has joined, and the network is verified"

    $bobsAddress = Get-Address "bob"
    Press "alice" "New conversation"
    Press "alice" "New contact*" "*" "MenuItem"
    Enter-Text "alice" "LXMF address" $bobsAddress "Add contact"
    Enter-Text "alice" "Name" "Bob" "Add contact"
    Press "alice" "Add*" "Add contact"
    Wait-Closed "alice" "Add contact"

    Press "alice" "New conversation"
    Press "alice" "New group*" "*" "MenuItem"
    Enter-Text "alice" "Group name" "Climbing" "New group"
    Select-Item "alice" "Bob*" "New group"
    # Two tabs lead from the name to the list, where the space bar selects a contact.
    foreach ($key in 0x09, 0x09, 0x20) { Send-Key "alice" $key "New group" }
    [void](Wait-Control "alice" "1 of up to 31 selected" "Text" "New group")
    Press "alice" "Create group" "New group"
    Wait-Closed "alice" "New group"
    Wait-Address "bob"
    [void](Wait-Control "bob" "Climbing*" "ListItem" -Seconds 60)
    Select-Item "bob" "Climbing*"
    Press "bob" "Accept"
    [void](Wait-Control "alice" "2 members*" "Text")
    [void](Wait-Control "bob" "2 members*" "Text")
    Step "Alice has created a group, and Bob has accepted the invitation"

    Wait-Address "alice"
    Open-Settings "bob" "Privacy"
    Set-Toggle "bob" "Send read receipts" $true "Settings"
    Close-Settings "bob"
    if (-not $WithoutFocus) { [void](Set-Active "alice") }
    Send-Text "alice" "Who comes to the rocks?"
    [void](Wait-Control "bob" "*Who comes to the rocks?" -Seconds 45)
    [void](Wait-Control "alice" "*Delivered 1/1*" -Seconds 45)
    if ($WithoutFocus) { Step "the message was delivered" }
    else {
        Start-Sleep 3
        if (Find-Control "alice" "*Read 1/1*") { throw "FAILED: a window in the background has sent a receipt" }
        [void](Set-Active "bob")
        [void](Wait-Control "alice" "*Delivered 1/1*Read 1/1*" -Seconds 45)
        Step "the message was delivered, and it is Read only since Bob looks at it"
    }
    Send-Text "bob" "Me!"
    [void](Wait-Control "alice" "*Me!" -Seconds 45)
    [void](Wait-Control "bob" "*Delivered 1/1*" -Seconds 45)
    Step "Bob has answered"

    Start-Reply "alice" "Bob*Me!"
    # Another message arrives in the meantime, and is so long that the reply and its original are
    # never visible together.
    Send-Text "bob" ("My list:" + (-join (1..60 | ForEach-Object { "`nThing $_" })))
    [void](Wait-Control "alice" "Bob*My list:*Thing 60" -Seconds 45)
    Send-Text "alice" "Then bring the rope"
    [void](Wait-Control "bob" "*Then bring the rope" -Seconds 45)
    [void](Wait-Control "bob" "You Me!")
    [void](Wait-Control "alice" "Bob Me!")
    if (Find-Control "alice" "Replying to*") { throw "FAILED: the reply was not finished" }
    Step "Alice has replied to this message, and Bob sees his own text in the quotation"

    Open-Settings "alice" "Appearance"
    if (Find-Control "alice" "*motion*" -In "Settings") { throw "FAILED: Reduce motion is still there" }
    Set-Toggle "alice" "Film grain*" $false "Settings"
    Set-Toggle "alice" "*animation*" $false "Settings"
    Close-Settings "alice"
    Stop-Hermit "alice"
    Start-Hermit "alice"
    [void](Wait-Control "alice" "Active network: Friends, Private")
    Open-Settings "alice" "Appearance"
    if ((Get-Toggle "alice" "Film grain*" "Settings") -or (Get-Toggle "alice" "*animation*" "Settings")) {
        throw "FAILED: the appearance was not saved"
    }
    Close-Settings "alice"
    Select-Item "alice" "Climbing*"
    [void](Wait-Control "alice" "Bob Me!")
    Press "alice" "Bob Me!"
    [void](Wait-Control "alice" "Return to reply" "Button")
    Press "alice" "Return to reply"
    [void](Wait-For "alice is not back at the reply" { -not (Find-Control "alice" "Return to reply" "Button") })
    [void](Wait-Control "alice" $(if ($WithoutFocus) { "*Delivered 1/1*" } else { "*Read 1/1*" }))
    [void](Wait-Control "bob" "Private TCP Network*" -Seconds 60)
    Step "group, messages, replies, states and appearance are there after a restart, and Bob is connected again"

    Open-Settings "bob" "Network"
    Press "bob" "Public Network" "Settings" "RadioButton"
    Press "bob" "Restart and switch" "Settings"
    Wait-Restart "bob"
    [void](Wait-Control "bob" "Active network: Public Reticulum, Public")
    if (Find-Control "bob" "Climbing*" "ListItem") { throw "FAILED: the group is visible in another profile" }
    Step "the public profile of Bob knows nothing about the private one"

    Open-Settings "bob" "Network"
    Set-Toggle "bob" "Connect to a public node" $true "Settings"
    $nodes = Wait-For "the list of public nodes is missing" {
        Press "bob" "Hostname or IP address" "Settings" "ComboBox"
        Start-Sleep -Milliseconds 300
        $items = @(Get-Items "bob" | Where-Object { $_ -match "rmap|nepamesh|reticulum" } | Select-Object -Unique)
        if ($items.Count -ge 5) { $items }
    }
    Step "the packaged list of public nodes has $(@($nodes).Count) entries, and none was contacted"
    Close-Settings "bob"
    Stop-Hermit "bob"
    Stop-Hermit "alice"

    # The secret and the messages must be in no log, and the data must be complete.
    $env:HERMIT_TEST_SECRET = $secret
    Invoke-Python @'
import os
from pathlib import Path
from hermit.config.paths import AppPaths
from hermit.core.identity_service import IdentityStore, delivery_address
data = Path(os.environ["HERMIT_TEST_DATA"])
address = delivery_address(IdentityStore(AppPaths(data / "old").identity_file).load())
assert address == (data / "old.txt").read_text(), "the identity of version 0.1 has changed"
logs = list(data.rglob("*.log*"))
assert len(logs) >= 3, logs
for log in logs:
    text = log.read_text("utf-8")
    for value in (os.environ["HERMIT_TEST_SECRET"], "Who comes to the rocks", "Traceback", "CRITICAL"):
        assert value not in text, f"{log} contains {value[:4]}..."
'@
    Step "no log contains the password, a message or an error"
    $passed = $true
    "OK: conversion, private network, group, appearance and profiles work in the packaged program" | Out-Host
    if ($WithoutFocus) { "NOT RUN: a message is Read only after the recipient has looked at it" | Out-Host }
}
catch {
    Show-Windows
    throw
}
finally {
    Stop-Everything
    # Nothing is deleted here. The data only belong to invented users.
    "The temporary data of this test are in $data" | Out-Host
}
