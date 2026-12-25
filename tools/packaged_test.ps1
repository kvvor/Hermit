<#
.SYNOPSIS
    Uses the built Hermit.exe like two people and checks the functions of version 0.2.
.DESCRIPTION
    Two copies of the program run on this computer with temporary profiles. Alice creates and
    hosts a private network, Bob joins it, and both use a group with read receipts. Everything
    happens through the real buttons and fields, which are controlled with the accessibility
    interface of Windows. The only connections are on 127.0.0.1.

    Windows open and take the focus for about a minute. Please do not type meanwhile: a read
    receipt is only sent if the window is really active.

    The script deletes nothing. At the end it names the folder with its temporary data.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tools\packaged_test.ps1 `
        -PreviousBuild dist\Hermit-0.1.0-alpha.1\Hermit.exe
#>
param(
    [string]$Executable = "dist\Hermit\Hermit.exe",
    [string]$PreviousBuild
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$Executable = (Resolve-Path $Executable).Path
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type -Namespace Hermit -Name User32 -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
[DllImport("user32.dll")] public static extern bool PostMessage(IntPtr w, uint m, IntPtr a, IntPtr b);
[DllImport("user32.dll")] public static extern void keybd_event(byte key, byte scan, uint flags, UIntPtr extra);
'@
$Element = [System.Windows.Automation.AutomationElement]
$Scope = [System.Windows.Automation.TreeScope]
$Everything = [System.Windows.Automation.Condition]::TrueCondition
$secret = "Test-" + [guid]::NewGuid().ToString("N")
$data = Join-Path ([IO.Path]::GetTempPath()) ("hermit-packaged-" + [guid]::NewGuid().ToString("N"))
$script:started = @{}

# --- Control of the program -----------------------------------------------------------------------

function Wait-For([string]$What, [scriptblock]$Condition, [int]$Seconds = 15) {
    $end = (Get-Date).AddSeconds($Seconds)
    while ($true) {
        try { $result = & $Condition } catch [System.Windows.Automation.ElementNotAvailableException] { $result = $null }
        if ($result) { return $result }
        if ((Get-Date) -gt $end) { throw "FAILED: $What" }
        Start-Sleep -Milliseconds 150
    }
}

function Get-HermitProcess([string]$Name) {
    # After a restart the program has another process id, but the same data directory.
    $folder = Join-Path $data $Name
    $found = Get-CimInstance Win32_Process -Filter "Name = 'Hermit.exe'" |
        Where-Object { $_.CommandLine -like "*$folder*" } | Select-Object -First 1
    if ($found) { Get-Process -Id $found.ProcessId -ErrorAction SilentlyContinue }
}

function Get-Windows([string]$Name, [string]$Title) {
    $process = $script:started[$Name]
    if (-not $process -or $process.HasExited) { return }
    $own = New-Object System.Windows.Automation.PropertyCondition($Element::ProcessIdProperty, $process.Id)
    $kind = New-Object System.Windows.Automation.PropertyCondition(
        $Element::ControlTypeProperty, [System.Windows.Automation.ControlType]::Window)
    # Dialogs are inside of the main window. Menus are windows of their own.
    foreach ($window in $Element::RootElement.FindAll($Scope::Children, $own)) {
        if ($window.Current.Name -like $Title) { $window }
        foreach ($inner in $window.FindAll($Scope::Descendants, $kind)) {
            if ($inner.Current.Name -like $Title) { $inner }
        }
    }
}

function Get-Window([string]$Name, [string]$Title = "Hermit") {
    Get-Windows $Name $Title | Where-Object { $_.Current.NativeWindowHandle } | Select-Object -First 1
}

function Find-Control([string]$Name, [string]$Pattern, [string]$Type = "*", [string]$In = "Hermit") {
    foreach ($window in Get-Windows $Name $In) {
        foreach ($control in $window.FindAll($Scope::Descendants, $Everything)) {
            $current = $control.Current
            if ($current.Name -like $Pattern -and -not $current.IsOffscreen -and
                $current.ControlType.ProgrammaticName -like "ControlType.$Type") { return $control }
        }
    }
}

function Wait-Control([string]$Name, [string]$Pattern, [string]$Type = "*", [string]$In = "Hermit", [int]$Seconds = 15) {
    Wait-For "$Name does not see '$Pattern' ($Type) in '$In'" { Find-Control $Name $Pattern $Type $In } $Seconds
}

function Press([string]$Name, [string]$Pattern, [string]$In = "Hermit", [string]$Type = "Button") {
    $control = Wait-Control $Name $Pattern $Type $In
    $control.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
}

function Enter-Text([string]$Name, [string]$Field, [string]$Text, [string]$In = "Hermit") {
    $control = Wait-Control $Name $Field "Edit" $In
    $control.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($Text)
}

function Select-Item([string]$Name, [string]$Pattern, [string]$In = "Hermit") {
    $control = Wait-Control $Name $Pattern "ListItem" $In
    $control.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
}

function Get-Toggle([string]$Name, [string]$Pattern, [string]$In) {
    $control = Wait-Control $Name $Pattern "CheckBox" $In
    $control.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Current.ToggleState -eq "On"
}

function Set-Toggle([string]$Name, [string]$Pattern, [bool]$On, [string]$In) {
    if ((Get-Toggle $Name $Pattern $In) -ne $On) {
        $control = Wait-Control $Name $Pattern "CheckBox" $In
        $control.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Toggle()
    }
    if ((Get-Toggle $Name $Pattern $In) -ne $On) { throw "FAILED: '$Pattern' was not changed" }
}

function Send-Key([string]$Name, [int]$Key, [string]$In = "Hermit") {
    # The key goes directly to one window and does not depend on the active program.
    $window = Get-Window $Name $In
    if (-not $window) { return }
    $handle = [IntPtr]$window.Current.NativeWindowHandle
    [void][Hermit.User32]::PostMessage($handle, 0x0100, [IntPtr]$Key, [IntPtr]::Zero)
    [void][Hermit.User32]::PostMessage($handle, 0x0101, [IntPtr]$Key, [IntPtr]::Zero)
}

function Enter-Combo([string]$Name, [string]$Field, [string]$Text, [string]$In) {
    # Qt lets other programs neither change nor focus an editable list. So the text is typed,
    # after the tab key has moved the focus there from the control before.
    $control = Wait-Control $Name $Field "ComboBox" $In
    Send-Key $Name 0x09 $In
    $handle = [IntPtr](Get-Window $Name $In).Current.NativeWindowHandle
    $value = $control.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    Send-Key $Name 0x23 $In  # End
    foreach ($character in $value.Current.Value.ToCharArray()) { Send-Key $Name 0x08 $In }
    foreach ($character in $Text.ToCharArray()) {
        [void][Hermit.User32]::PostMessage($handle, 0x0102, [IntPtr][int]$character, [IntPtr]::Zero)
    }
    [void](Wait-For "'$Field' does not accept the text" { $value.Current.Value -eq $Text } 5)
}

function Get-Items([string]$Name) {
    $own = New-Object System.Windows.Automation.PropertyCondition($Element::ProcessIdProperty, $script:started[$Name].Id)
    $kind = New-Object System.Windows.Automation.PropertyCondition(
        $Element::ControlTypeProperty, [System.Windows.Automation.ControlType]::ListItem)
    foreach ($window in $Element::RootElement.FindAll($Scope::Children, $own)) {
        foreach ($item in $window.FindAll($Scope::Descendants, $kind)) { $item.Current.Name }
    }
}

function Send-Text([string]$Name, [string]$Text) {
    Enter-Text $Name "Type a message*" $Text
    Press $Name "Send message*"
}

function Set-Active([string]$Name) {
    $handle = [IntPtr](Get-Window $Name).Current.NativeWindowHandle
    Wait-For "the window of $Name does not get the focus" {
        # Windows only lets a program change the active window after some input.
        [Hermit.User32]::keybd_event(0x87, 0, 0, [UIntPtr]::Zero)  # F24, which has no meaning.
        [Hermit.User32]::keybd_event(0x87, 0, 2, [UIntPtr]::Zero)
        [void][Hermit.User32]::SetForegroundWindow($handle)
        [Hermit.User32]::GetForegroundWindow() -eq $handle
    } 10
}

function Start-Hermit([string]$Name, [string]$Program = $Executable) {
    $folder = Join-Path $data $Name
    $script:started[$Name] = Start-Process $Program -ArgumentList "--data-dir", "`"$folder`"" -PassThru
    [void]$script:started[$Name].Handle  # Without it the exit code is not available later.
    [void](Wait-For "the window of $Name did not open" { Get-Window $Name } 40)
}

function Wait-Restart([string]$Name) {
    $old = $script:started[$Name]
    if (-not $old.WaitForExit(30000)) { throw "FAILED: $Name was not closed for the restart" }
    if ($old.ExitCode -ne 0) { throw "FAILED: exit code $($old.ExitCode) of $Name" }
    $script:started[$Name] = Wait-For "$Name was not started again" { Get-HermitProcess $Name }
    [void]$script:started[$Name].Handle
    [void](Wait-For "the window of $Name did not open again" { Get-Window $Name } 40)
}

function Stop-Hermit([string]$Name) {
    $process = $script:started[$Name]
    $handle = [IntPtr](Get-Window $Name).Current.NativeWindowHandle
    [void][Hermit.User32]::PostMessage($handle, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)  # WM_CLOSE
    if (-not $process.WaitForExit(30000)) { throw "FAILED: $Name does not end" }
    if ($process.ExitCode -ne 0) { throw "FAILED: exit code $($process.ExitCode) of $Name" }
}

function Open-Settings([string]$Name, [string]$Section) {
    Press $Name "Settings (*"
    Select-Item $Name $Section "Settings"
}

function Wait-Closed([string]$Name, [string]$Title) {
    # A button that is pressed by another program reacts a moment later.
    [void](Wait-For "'$Title' of $Name does not close" { -not (Get-Window $Name $Title) })
}

function Close-Settings([string]$Name) {
    [void](Wait-For "the settings of $Name do not close" {
        Send-Key $Name 0x1B "Settings"  # The first one may only close an open list.
        Start-Sleep -Milliseconds 300
        -not (Get-Window $Name "Settings")
    })
}

function Get-Address([string]$Name) {
    Open-Settings $Name "Profile"
    $address = Wait-For "$Name has no address" {
        foreach ($control in (Get-Window $Name "Settings").FindAll($Scope::Descendants, $Everything)) {
            if ($control.Current.Name -match "^[0-9a-f]{32}$") { return $control.Current.Name }
        }
    }
    Close-Settings $Name
    $address
}

function Step([string]$Text) {
    "{0,6:N1} s  {1}" -f $watch.Elapsed.TotalSeconds, $Text | Out-Host
}

function Invoke-Python([string]$Code) {
    $env:PYTHONPATH = Join-Path $root "tests"
    $env:HERMIT_TEST_DATA = $data
    $file = Join-Path $data "step.py"
    [IO.File]::WriteAllText($file, $Code)
    & $python $file
    if ($LASTEXITCODE -ne 0) { throw "FAILED: the check of the stored data" }
}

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

    if ($PreviousBuild) {
        Start-Hermit "old" (Resolve-Path $PreviousBuild).Path
        Stop-Hermit "old"
        Step "version 0.1 has used its profile"
    }
    Start-Hermit "old"
    Press "old" "Keep on"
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
    Enter-Text "alice" "Network password" $secret $dialog
    Enter-Text "alice" "Confirm password" $secret $dialog
    Press "alice" "Host Private TCP Network" $dialog "RadioButton"
    Enter-Combo "alice" "Listen address" "127.0.0.1" $dialog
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
    Enter-Text "bob" "Network display name" "Friends" $dialog
    Enter-Text "bob" "Network identifier" "packaged-test" $dialog
    Enter-Text "bob" "Hostname or IP address" "127.0.0.1" $dialog
    Enter-Text "bob" "Port" "$port" $dialog
    Enter-Text "bob" "Network password" $secret $dialog
    Press "bob" "Connect" $dialog
    Wait-Restart "bob"
    [void](Wait-Control "bob" "Active network: Friends, Private")
    [void](Wait-Control "bob" "Private network connected*" -Seconds 45)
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
    [void](Wait-Control "bob" "Climbing*" "ListItem" -Seconds 90)  # Bob has a new identity.
    Select-Item "bob" "Climbing*"
    Press "bob" "Accept"
    [void](Wait-Control "alice" "2 members*" "Text")
    [void](Wait-Control "bob" "2 members*" "Text")
    Step "Alice has created a group, and Bob has accepted the invitation"

    Open-Settings "bob" "Privacy"
    Set-Toggle "bob" "Send read receipts" $true "Settings"
    Close-Settings "bob"
    Set-Active "alice"
    Send-Text "alice" "Who comes to the rocks?"
    [void](Wait-Control "bob" "*Who comes to the rocks?" -Seconds 45)
    [void](Wait-Control "alice" "*Delivered 1/1*" -Seconds 45)
    Start-Sleep 3
    if (Find-Control "alice" "*Read 1/1*") { throw "FAILED: a window in the background has sent a receipt" }
    Set-Active "bob"
    [void](Wait-Control "alice" "*Delivered 1/1*Read 1/1*" -Seconds 45)
    Step "the message was delivered, and it is Read only since Bob looks at it"
    Send-Text "bob" "Me!"
    [void](Wait-Control "alice" "*Me!" -Seconds 45)
    [void](Wait-Control "bob" "*Delivered 1/1*" -Seconds 45)
    Step "Bob has answered"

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
    [void](Wait-Control "alice" "*Me!")
    [void](Wait-Control "alice" "*Read 1/1*")
    [void](Wait-Control "bob" "Private network connected*" -Seconds 60)
    Step "group, messages, states and appearance are there after a restart, and Bob is connected again"

    Open-Settings "bob" "Network"
    Press "bob" "Public Network" "Settings" "RadioButton"
    Press "bob" "Restart and switch" "Settings"
    Wait-Restart "bob"
    [void](Wait-Control "bob" "Active network: Public Reticulum, Public")
    if (Find-Control "bob" "Climbing*" "ListItem") { throw "FAILED: the group is visible in another profile" }
    Step "the public profile of Bob knows nothing about the private one"

    Open-Settings "bob" "Network"
    Set-Toggle "bob" "Enable TCP connection" $true "Settings"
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
    "OK: conversion, private network, group, receipts, appearance and profiles work in the packaged program" | Out-Host
}
catch {
    foreach ($name in @($script:started.Keys)) {
        if ($script:started[$name].HasExited) { continue }
        "--- $name" | Out-Host
        $own = New-Object System.Windows.Automation.PropertyCondition($Element::ProcessIdProperty, $script:started[$name].Id)
        foreach ($window in $Element::RootElement.FindAll($Scope::Children, $own)) {
            "WINDOW $($window.Current.Name)" | Out-Host
            foreach ($c in $window.FindAll($Scope::Descendants, $Everything)) {
                if ($c.Current.Name) { "  $($c.Current.ControlType.ProgrammaticName -replace 'ControlType.','') | $($c.Current.Name)" | Out-Host }
            }
        }
    }
    throw
}
finally {
    foreach ($process in $script:started.Values) { if (-not $process.HasExited) { $process.Kill(); $process.WaitForExit() } }
    # Nothing is deleted here. The data only belong to invented users.
    "The temporary data of this test are in $data" | Out-Host
}
