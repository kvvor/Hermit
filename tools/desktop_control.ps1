<#
.SYNOPSIS
    Controls the built Hermit.exe through the accessibility interface of Windows.
.DESCRIPTION
    Used by packaged_test.ps1 and packaged_tor_test.ps1. The including script defines $root,
    $python, $Executable, $data and $Patience. Every instance has a name, which is also its folder in $data.
#>
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type -Namespace Hermit -Name User32 -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
[DllImport("user32.dll")] public static extern bool PostMessage(IntPtr w, uint m, IntPtr a, IntPtr b);
[DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr w, IntPtr after, int x, int y, int cx, int cy, uint flags);
public struct Point { public int X; public int Y; }
[DllImport("user32.dll")] public static extern bool ScreenToClient(IntPtr w, ref Point p);
[DllImport("user32.dll")] public static extern void keybd_event(byte key, byte scan, uint flags, UIntPtr extra);
public static void Hover(IntPtr window, int x, int y, int milliseconds) {
    System.Threading.Thread thread = new System.Threading.Thread(delegate() {
        for (int passed = 0; passed < milliseconds; passed += 50) {
            int side = (passed / 50) % 2;
            PostMessage(window, 0x0200, IntPtr.Zero, (IntPtr)((y << 16) | ((x + side) & 0xFFFF)));
            System.Threading.Thread.Sleep(50);
        }
    });
    thread.IsBackground = true;
    thread.Start();
}
'@
$Element = [System.Windows.Automation.AutomationElement]
$Scope = [System.Windows.Automation.TreeScope]
$Everything = [System.Windows.Automation.Condition]::TrueCondition
$script:started = @{}

function Wait-For([string]$What, [scriptblock]$Condition, [int]$Seconds = 15) {
    $end = (Get-Date).AddSeconds($Seconds * $Patience)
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

function Open-Tab([string]$Name, [string]$Tab) {
    $control = Wait-Control $Name $Tab "CheckBox"
    $pattern = $control.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
    if ($pattern.Current.ToggleState -ne "On") { $pattern.Toggle() }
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

function Wait-Address([string]$Name) {
    # The proof of work of a new identity takes a random time, from seconds to some minutes.
    [void](Wait-For "the address of $Name is not ready" {
        (Find-Control $Name "Active network*" "Group") -and
        -not (Find-Control $Name "Preparing your address*")
    } 400)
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

function Start-Reply([string]$Name, [string]$Message) {
    # The button appears beside a message while the pointer is above it, and disappears soon after.
    # To find it takes longer on a busy computer, so the movement goes on in the meantime. Only the
    # window of Hermit gets it, and the pointer of the user stays where it is.
    [void](Wait-For "$Name cannot answer '$Message'" {
        $handle = [IntPtr](Get-Window $Name).Current.NativeWindowHandle
        $place = (Wait-Control $Name $Message).Current.BoundingRectangle
        $point = New-Object Hermit.User32+Point
        $point.X = [int]($place.X + $place.Width / 2)
        $point.Y = [int]($place.Y + $place.Height / 2)
        [void][Hermit.User32]::ScreenToClient($handle, [ref]$point)
        [Hermit.User32]::Hover($handle, $point.X, $point.Y, 2000)
        Start-Sleep -Milliseconds 200
        $button = Find-Control $Name "Reply" "Button"
        if ($button) {
            $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        }
        Find-Control $Name "Replying to*"
    })
}

function Get-Value([string]$Name, [string]$Field, [string]$In = "Hermit") {
    $control = Wait-Control $Name $Field "Edit" $In
    $control.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value
}

function Set-Active([string]$Name, [string]$Title = "Hermit") {
    $handle = [IntPtr](Get-Window $Name $Title).Current.NativeWindowHandle
    Wait-For "the window of $Name does not get the focus" {
        # Windows only lets a program change the active window after some input.
        [Hermit.User32]::keybd_event(0x87, 0, 0, [UIntPtr]::Zero)  # F24, which has no meaning.
        [Hermit.User32]::keybd_event(0x87, 0, 2, [UIntPtr]::Zero)
        [void][Hermit.User32]::SetForegroundWindow($handle)
        [Hermit.User32]::GetForegroundWindow() -eq $handle
    } 10
}

function Move-Window([string]$Name, [string]$Title, [int]$X, [int]$Y) {
    $handle = [IntPtr](Get-Window $Name $Title).Current.NativeWindowHandle
    [void][Hermit.User32]::SetWindowPos($handle, [IntPtr]::Zero, $X, $Y, 0, 0, 0x15)  # Only the position.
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

function Show-Windows {
    # What was visible when a check has failed.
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
}

function Stop-Everything {
    # Only the programs that this test has started.
    foreach ($process in $script:started.Values) {
        if (-not $process.HasExited) { $process.Kill(); $process.WaitForExit() }
    }
}
