<#
.SYNOPSIS
    Uses the built Hermit.exe like two people who meet through the real Tor network.
.DESCRIPTION
    Needs an Internet connection and two to five minutes. Alice hosts a private onion network and
    shows an invitation. Bob reads its QR code from the screen, waits until Alice lets them in,
    announces their address, and both write to each other. Then the Tor program of Alice is ended by
    force, and both programs are started again.

    Everything happens through the real buttons. Bob and Alice are invented, and only talk to each
    other. During the whole test, Hermit itself must not have any connection outside of this
    computer: only its Tor program may.

    Windows open and take the focus. Please do not type meanwhile, and do not show another QR
    code on the screen. The script deletes nothing. At the end it names the folder with its
    temporary data.
.PARAMETER Patience
    Waits this many times longer for everything. For slow computers.
.PARAMETER WithLink
    Bob pastes the link instead of reading the QR code. For computers without a visible screen.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\packaged_tor_test.ps1
#>
param(
    [string]$Executable = "dist\Hermit\Hermit.exe",
    [switch]$WithLink,
    [double]$Patience = 1
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$Executable = (Resolve-Path $Executable).Path
$version = (Get-Item $Executable).VersionInfo.ProductVersion
$torProgram = Join-Path (Split-Path -Parent $Executable) "app-$version\tor\tor.exe"
$data = Join-Path ([IO.Path]::GetTempPath()) ("hermit-packaged-tor-" + [guid]::NewGuid().ToString("N"))
. (Join-Path $PSScriptRoot "desktop_control.ps1")

function Get-Tor([string]$Name) {
    # The Tor program that this instance has started, and no other one.
    $id = $script:started[$Name].Id
    $found = @(Get-CimInstance Win32_Process -Filter "Name = 'tor.exe' AND ParentProcessId = $id")
    if ($found.Count -gt 1) { throw "FAILED: $Name has started Tor $($found.Count) times" }
    if ($found -and $found[0].ExecutablePath -ne $torProgram) {
        throw "FAILED: another Tor program is used: $($found[0].ExecutablePath)"
    }
    $found | Select-Object -First 1
}

function Confirm-NoLeak {
    # Hermit may only talk to this computer. A listener for others would be a leak, too.
    foreach ($process in $script:started.Values) {
        if ($process.HasExited) { continue }
        $tcp = Get-NetTCPConnection -OwningProcess $process.Id -ErrorAction SilentlyContinue |
            Where-Object { $_.State -ne "Bound" -and
                ($_.LocalAddress -ne "127.0.0.1" -or $_.RemoteAddress -notin "127.0.0.1", "0.0.0.0") }
        $udp = Get-NetUDPEndpoint -OwningProcess $process.Id -ErrorAction SilentlyContinue |
            Where-Object { $_.LocalAddress -ne "127.0.0.1" }
        if ($tcp -or $udp) { throw "FAILED: Hermit has a connection without Tor: $tcp $udp" }
    }
    $script:looks++
}

function Wait-Safely([string]$Name, [string]$Pattern, [int]$Seconds = 180) {
    # Wait for something, and look for connections without Tor all the time.
    Wait-For "$Name does not see '$Pattern'" { Confirm-NoLeak; Find-Control $Name $Pattern } $Seconds
}

New-Item -ItemType Directory $data | Out-Null
$watch = [Diagnostics.Stopwatch]::StartNew()
$script:looks = 0
try {
    # Two people who have used Hermit before, without any connection.
    Invoke-Python @'
import os
from pathlib import Path
from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
for name in ("alice", "bob"):
    app = HermitApplication(AppPaths(Path(os.environ["HERMIT_TEST_DATA"]) / name))
    app.open()
    app.create_profile(name.capitalize())
    app.update_settings(lan_enabled=False)
    app.close()
'@
    $others = @(Get-CimInstance Win32_Process -Filter "Name = 'tor.exe'").Count
    Step "$others other Tor programs run on this computer"
    Start-Hermit "alice"
    Start-Hermit "bob"

    Open-Settings "alice" "Network"
    Press "alice" "Create Network" "Settings"
    $dialog = "Create Private Network"
    Enter-Text "alice" "Network display name" "Friends" $dialog
    Press "alice" "Host Private Onion Network" $dialog "RadioButton"
    Press "alice" "Create network" $dialog
    Press "alice" "Restart and switch" "*Friends*"
    Wait-Restart "alice"
    [void](Wait-Safely "alice" "Private Onion Network*")
    $alicesTor = Get-Tor "alice"
    if (-not $alicesTor) { throw "FAILED: the Tor program of Alice does not run" }
    Step "Alice hosts an onion network with the Tor program of the package"

    Open-Settings "alice" "Network"
    Press "alice" "Create invitation" "Settings"
    Press "alice" "Generate invitation" "Create Invitation"
    $link = Get-Value "alice" "Invitation link" "Invitation to*"
    if ($link -notlike "hermit://join/*") { throw "FAILED: this is no invitation" }
    Step "the invitation has $($link.Length) characters"

    Open-Settings "bob" "Network"
    Press "bob" "Join Network" "Settings"
    [void](Wait-Control "bob" "Scan QR code on the screen" "Button" "Join Private Network")
    if ($WithLink) {
        Enter-Text "bob" "Invitation link" $link "Join Private Network"
        Press "bob" "Continue" "Join Private Network"
        $way = "the link"
    }
    else {
        # The code has to be visible beside the windows of Bob.
        Move-Window "alice" "Invitation to*" 10 10
        foreach ($title in "Hermit", "Settings", "Join Private Network") { Move-Window "bob" $title 900 60 }
        [void](Set-Active "alice" "Invitation to*")
        Start-Sleep 1
        Press "bob" "Scan QR code on the screen" "Join Private Network"
        $way = "the QR code on the screen"
    }
    [void](Wait-Control "bob" "Friends" "Text" "Join network?")
    Press "bob" "Join network" "Join network?"
    Wait-Restart "bob"
    Step "Bob has used $way and confirmed the network"
    Press "alice" "Done" "Invitation to*"
    Wait-Closed "alice" "Invitation to*"
    Close-Settings "alice"

    [void](Wait-Safely "bob" "Waiting for approval*")
    [void](Wait-Safely "alice" "Somebody asks to join*")
    Press "alice" "Review"
    Press "alice" "Approve" "Access to*"
    [void](Wait-Safely "bob" "Private Onion Network*")
    Press "alice" "Close" "Access to*"
    $bobsTor = Get-Tor "bob"
    if (-not $bobsTor -or $bobsTor.ProcessId -eq $alicesTor.ProcessId) {
        throw "FAILED: Bob does not use a separate Tor program"
    }
    Step "Alice has let Bob in, and the network is verified through Tor"

    Wait-Address "bob"
    Wait-Address "alice"
    Open-Tab "bob" "Discovery"
    [void](Wait-For "Bob cannot announce the address" {
        $button = Find-Control "bob" "Announce myself" "Button"
        if ($button -and $button.Current.IsEnabled) { $button }
    } 60)
    Press "bob" "Announce myself"
    Open-Tab "alice" "Discovery"
    [void](Wait-Safely "alice" "Bob*" 60)
    Select-Item "alice" "Bob*"
    Press "alice" "Send message"
    Send-Text "alice" "Hello from the other side of Tor"
    Open-Tab "bob" "Messages"
    [void](Wait-Safely "bob" "*Hello from the other side of Tor*" 90)
    Step "Alice has found Bob in Discovery and written to them without typing an address"
    Select-Item "bob" "*Hello from the other side of Tor*"
    Press "bob" "Accept"
    # Hermit does not suggest a name, because a stranger could imitate somebody.
    Enter-Text "bob" "Name" "Alice" "Add to contacts"
    Press "bob" "Add" "Add to contacts"
    Wait-Closed "bob" "Add to contacts"
    Start-Reply "bob" "Received, *: Hello from the other side of Tor"
    Send-Text "bob" "I can hear you"
    [void](Wait-Safely "alice" "*I can hear you" 90)
    [void](Wait-Safely "alice" "You Hello from the other side of Tor")
    [void](Wait-Safely "bob" "*Delivered*" 90)
    Step "Bob has replied to this message"

    # Nothing may be sent directly while Tor is missing, and Hermit has to recover by itself.
    Stop-Process -Id $alicesTor.ProcessId -Force
    [void](Wait-For "the end of Tor was not noticed" {
        Confirm-NoLeak
        -not (Find-Control "alice" "Private Onion Network*")
    } 15)
    Step "the Tor program of Alice was ended by force, and Hermit has noticed it"
    [void](Wait-Safely "alice" "Private Onion Network*")
    if ((Get-Tor "alice").ProcessId -eq $alicesTor.ProcessId) { throw "FAILED: Tor was not replaced" }
    # The Tor program of Bob often does not learn that the old connection is dead. Hermit asks a silent
    # host after a minute, see network\heartbeat.py. A message that is sent before that ends as "Delivery
    # status unknown", and is not sent again by itself.
    [void](Wait-Safely "alice" "*1 member connected*" 240)
    Send-Text "bob" "Still there?"
    [void](Wait-Safely "alice" "*Still there[?]" 240)
    Step "Tor was started again, and a message has arrived over the new connection"

    $tors = @((Get-Tor "alice").ProcessId, (Get-Tor "bob").ProcessId)
    Stop-Hermit "alice"
    Stop-Hermit "bob"
    [void](Wait-For "a Tor program is still running" {
        -not (Get-Process -Id $tors -ErrorAction SilentlyContinue)
    } 15)
    if (@(Get-CimInstance Win32_Process -Filter "Name = 'tor.exe'").Count -ne $others) {
        throw "FAILED: the number of other Tor programs has changed"
    }
    Step "both programs were closed, and their Tor programs have ended with them"

    Start-Hermit "alice"
    Start-Hermit "bob"
    [void](Wait-Safely "alice" "Private Onion Network*")
    [void](Wait-Safely "bob" "Private Onion Network*" 240)
    # Bob is no contact of Alice. Hermit shows the address then, and no name from the network.
    Select-Item "alice" "*Still there[?]*"
    [void](Wait-Control "alice" "*I can hear you")
    [void](Wait-Control "alice" "You Hello from the other side of Tor")
    Step "after a restart the address, the access, the messages and the reply are the same"
    Stop-Hermit "alice"
    Stop-Hermit "bob"

    $env:HERMIT_TEST_SECRET = $link
    Invoke-Python @'
import os
from pathlib import Path
from hermit.core import invitations
data = Path(os.environ["HERMIT_TEST_DATA"])
link = os.environ["HERMIT_TEST_SECRET"]
onion = invitations.decode(link).host.removesuffix(".onion")
logs = [file for file in data.rglob("*.log*") if file.is_file()]
assert len(logs) >= 2, logs  # One of each user. Tor has no log file of its own.
for log in logs:
    text = log.read_text("utf-8")
    for value in (link[20:60], onion, "other side of Tor", "I can hear", "Traceback", "CRITICAL"):
        assert value not in text, f"{log} contains {value[:4]}..."
'@
    Step "no log contains the invitation, the onion address, a message or an error"
    "OK: Tor, onion network, invitation, Discovery, messages and restart work in the packaged program" | Out-Host
    if ($WithLink) { "NOT RUN: reading the QR code from the screen" | Out-Host }
    "In $script:looks checks, Hermit itself never had a connection outside of this computer" | Out-Host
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
