@echo off
rem Claude Mechanic helper __MECH_VERSION__, made by Voice Console for one visit.
rem While its window is open, Claude can look at and use this computer through the phone on the USB cable.
rem Closing the window ends it: the helper puts back what it changed and deletes itself.
set "MECH_SELF=%~f0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "$t=[IO.File]::ReadAllText($env:MECH_SELF);$i=$t.LastIndexOf('#'+'MECHANIC-POWERSHELL');Invoke-Expression $t.Substring($i)"
exit /b
#MECHANIC-POWERSHELL
# The helper itself, in Windows PowerShell 5.1. Everything above runs it; nothing below is read by cmd.

$MechKey = '__MECH_KEY__'
$MechPin = '__MECH_PIN__'
$MechPort = __MECH_PORT__
$MechVersion = '__MECH_VERSION__'
$Self = $env:MECH_SELF

# Administrator first: Windows asks the friend (UAC). A no, and it goes on without.
$identity = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
$Admin = $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $Admin -and -not $env:MECH_ELEVATED) {
    $quoted = $Self.Replace("'", "''")
    $boot = "`$env:MECH_ELEVATED = '1'; `$env:MECH_SELF = '$quoted'; `$t = [IO.File]::ReadAllText(`$env:MECH_SELF); " +
            "`$i = `$t.LastIndexOf('#' + 'MECHANIC-POWERSHELL'); Invoke-Expression `$t.Substring(`$i)"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($boot))
    try {
        Start-Process -FilePath powershell.exe -Verb RunAs -WindowStyle Hidden -ErrorAction Stop `
            -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-EncodedCommand', $encoded
        exit
    } catch {
        # The friend said no: the helper runs without administrator rights.
    }
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Threading;

public static class MechNative {
    [StructLayout(LayoutKind.Sequential)]
    struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)]
    struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Explicit)]
    struct UNION { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; }
    [StructLayout(LayoutKind.Sequential)]
    struct INPUT { public uint type; public UNION u; }

    [DllImport("user32.dll", SetLastError = true)] static extern uint SendInput(uint count, INPUT[] inputs, int size);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr window, int how);

    static INPUT Mouse(uint flags) { INPUT i = new INPUT(); i.type = 0; i.u.mi.dwFlags = flags; return i; }
    static INPUT Key(ushort vk, ushort scan, uint flags) {
        INPUT i = new INPUT(); i.type = 1; i.u.ki.wVk = vk; i.u.ki.wScan = scan; i.u.ki.dwFlags = flags; return i;
    }
    static void Send(params INPUT[] inputs) { SendInput((uint)inputs.Length, inputs, Marshal.SizeOf(typeof(INPUT))); }

    public static void Click(int x, int y, string button, bool twice) {
        uint down = 0x0002, up = 0x0004;
        if (button == "right") { down = 0x0008; up = 0x0010; }
        else if (button == "middle") { down = 0x0020; up = 0x0040; }
        SetCursorPos(x, y);
        Thread.Sleep(40);
        for (int n = 0; n < (twice ? 2 : 1); n++) { Send(Mouse(down), Mouse(up)); Thread.Sleep(60); }
    }

    // Any language: each character as itself (KEYEVENTF_UNICODE), whatever the keyboard's layout. Pressed, held a
    // moment, let go, then a pause: sent faster, Windows 11's Notepad took one character for the next (02/11).
    public static void Type(string text) {
        foreach (char c in text) {
            if (c == '\r') continue;
            ushort vk = 0, scan = c;
            uint flags = 4;
            if (c == '\n') { vk = 0x0D; scan = 0; flags = 0; }
            else if (c == '\t') { vk = 0x09; scan = 0; flags = 0; }
            Send(Key(vk, scan, flags));
            Thread.Sleep(10);
            Send(Key(vk, scan, flags | 2));
            Thread.Sleep(30);
        }
    }
}
'@

[void][MechNative]::SetProcessDPIAware()  # screenshots and clicks in the screen's own pixels
[void][MechNative]::ShowWindow([MechNative]::GetConsoleWindow(), 0)

$created = $false
$single = New-Object Threading.Mutex($true, 'Local\ClaudeMechanicHelper', [ref]$created)
if (-not $created) {
    [void][Windows.Forms.MessageBox]::Show('Claude Mechanic is already running on this computer.', 'Claude Mechanic')
    exit
}

$sync = [hashtable]::Synchronized(@{
    Stop = $false; Ended = $false; Status = 'Starting...'; Detail = ''; Now = ''; Tcp = $null; Writer = $null
    WriteLock = (New-Object Object); Child = $null; Metric = $null; Phone = $null; Refused = $null
})

# The connection, in a thread of its own: find the phone, connect, then do what the console asks, one thing at a time.
$worker = {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    $utf8 = New-Object Text.UTF8Encoding $false

    function Say($status, $detail) { $sync.Status = $status; if ($null -ne $detail) { $sync.Detail = $detail } }

    function Send-Line([string]$text) {
        [Threading.Monitor]::Enter($sync.WriteLock)
        try { $sync.Writer.WriteLine($text) } finally { [Threading.Monitor]::Exit($sync.WriteLock) }
    }

    function Json($value) { return (ConvertTo-Json -InputObject $value -Compress -Depth 6) }

    # The phone on the cable: a USB network adapter whose gateway is the phone.
    function Find-Phone {
        $adapters = @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object {
            $_.Status -eq 'Up' -and $_.InterfaceDescription -match 'Remote NDIS|RNDIS|UsbNcm|NCM|Android|SAMSUNG' })
        foreach ($adapter in $adapters) {
            $route = Get-NetRoute -InterfaceIndex $adapter.ifIndex -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |
                Select-Object -First 1
            if ($route -and $route.NextHop -and $route.NextHop -ne '0.0.0.0') {
                return @{ Index = $adapter.ifIndex; Gateway = $route.NextHop }
            }
        }
        return $null
    }

    # Windows prefers the friend's own network to the phone's: lowest priority for the cable, in the running
    # settings only (gone when the phone is), put back at the end.
    function Keep-OwnInternet($index) {
        if (-not $Admin -or $sync.Metric -eq $index) { return }
        try {
            Set-NetIPInterface -InterfaceIndex $index -InterfaceMetric 9000 -PolicyStore ActiveStore -ErrorAction Stop
            $sync.Metric = $index
        } catch { }
    }

    function Own-Internet {
        $own = @(Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object {
            $_.InterfaceIndex -ne $sync.Phone -and ($_.IPv4Connectivity -eq 'Internet' -or $_.IPv6Connectivity -eq 'Internet') })
        return ($own.Count -gt 0)
    }

    function System-Name {
        $os = Get-CimInstance Win32_OperatingSystem
        $release = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction SilentlyContinue).DisplayVersion
        return ("$($os.Caption) $release ($($os.Version))" -replace '\s+', ' ').Trim()
    }

    function Connect-Console($gateway) {
        $tcp = New-Object Net.Sockets.TcpClient
        $waiting = $tcp.BeginConnect($gateway, $MechPort, $null, $null)
        if (-not $waiting.AsyncWaitHandle.WaitOne(5000)) { $tcp.Close(); throw 'The phone did not answer.' }
        $tcp.EndConnect($waiting)
        $tcp.NoDelay = $true
        $sync.Tcp = $tcp
        # Only the console's own certificate: its SHA-256 fingerprint is written in this helper.
        $check = [Net.Security.RemoteCertificateValidationCallback] {
            param($sender, $certificate, $chain, $errors)
            $sha = [Security.Cryptography.SHA256]::Create()
            $hash = -join ($sha.ComputeHash($certificate.GetRawCertData()) | ForEach-Object { $_.ToString('x2') })
            return ($hash -eq $MechPin)
        }
        $ssl = New-Object Net.Security.SslStream($tcp.GetStream(), $false, $check)
        $ssl.AuthenticateAsClient('Voice Console', $null, [Security.Authentication.SslProtocols]::Tls12, $false)
        $ssl.ReadTimeout = 60000  # the console asks every 20 s when idle; a cable pulled out leaves no other trace here
        return $ssl
    }

    # A PowerShell whose streams are redirected writes its progress (and its errors) as CLIXML: the words only.
    function Plain-Text([string]$text) {
        if (-not $text -or $text.IndexOf('#< CLIXML') -lt 0) { return $text }
        $words = New-Object Text.StringBuilder
        foreach ($part in ($text -split '#< CLIXML\r?\n')) {
            if (-not $part.StartsWith('<Objs')) { [void]$words.Append($part); continue }
            $end = $part.IndexOf('</Objs>')
            $xml = if ($end -ge 0) { $part.Substring(0, $end + 7) } else { $part }
            foreach ($m in [regex]::Matches($xml, '<S S="(Error|Warning|Verbose|Debug|Information)">(.*?)</S>', 'Singleline')) {
                [void]$words.Append(([Net.WebUtility]::HtmlDecode($m.Groups[2].Value) -replace '_x000D__x000A_', "`n" -replace '_x000A_', "`n" -replace '_x000D_', ''))
            }
            if ($end -ge 0) { [void]$words.Append($part.Substring($end + 7).TrimStart("`r", "`n")) }
        }
        return $words.ToString()
    }

    function Run-Command($c) {
        $seconds = [int]$c.timeout
        if ($seconds -le 0) { $seconds = 120 }
        $script = "[Console]::OutputEncoding = New-Object Text.UTF8Encoding `$false; `$OutputEncoding = [Console]::OutputEncoding; " +
                  "`$ProgressPreference = 'SilentlyContinue'; Set-Location -LiteralPath `$env:USERPROFILE`n" + [string]$c.command
        $info = New-Object Diagnostics.ProcessStartInfo 'powershell.exe'
        $info.Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand ' +
                          [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($script))
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardInput = $true
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        $info.StandardOutputEncoding = $utf8
        $info.StandardErrorEncoding = $utf8
        $process = [Diagnostics.Process]::Start($info)
        $sync.Child = $process
        $process.StandardInput.Close()  # nothing answers a prompt: it ends instead of waiting
        $output = $process.StandardOutput.ReadToEndAsync()
        $errors = $process.StandardError.ReadToEndAsync()
        $late = $false
        if (-not $process.WaitForExit($seconds * 1000)) {
            $late = $true
            & taskkill.exe /T /F /PID $process.Id 2>&1 | Out-Null
        }
        $process.WaitForExit()
        $sync.Child = $null
        $out = Plain-Text $output.Result; $err = Plain-Text $errors.Result
        $limit = 1000000
        if ($out.Length -gt $limit) { $out = $out.Substring(0, $limit) + "`n[... cut: the output was longer]" }
        if ($err.Length -gt $limit) { $err = $err.Substring(0, $limit) + "`n[... cut]" }
        return @{ 'ok' = $true; 'output' = $out; 'errors' = $err; 'exit' = $process.ExitCode; 'timedOut' = $late }
    }

    function Computer-Info {
        $os = Get-CimInstance Win32_OperatingSystem
        $cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
        $disks = @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object {
            @{ drive = $_.DeviceID; sizeGB = [math]::Round($_.Size / 1GB, 1); freeGB = [math]::Round($_.FreeSpace / 1GB, 1) } })
        $networks = @(Get-NetIPConfiguration -ErrorAction SilentlyContinue | ForEach-Object {
            @{ name = $_.InterfaceAlias; description = $_.InterfaceDescription; index = $_.InterfaceIndex
               addresses = @($_.IPv4Address | ForEach-Object { $_.IPAddress })
               gateway = @($_.IPv4DefaultGateway | ForEach-Object { $_.NextHop })
               dns = @($_.DNSServer | Where-Object { $_.AddressFamily -eq 2 } | ForEach-Object { $_.ServerAddresses })
               phone = ($_.InterfaceIndex -eq $sync.Phone) } })
        $screen = [Windows.Forms.SystemInformation]::VirtualScreen
        return @{ ok = $true; computer = $env:COMPUTERNAME; system = (System-Name); user = [Environment]::UserName
                  admin = $Admin; uptimeHours = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalHours, 1)
                  cpu = $cpu; memoryGB = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1)
                  freeMemoryGB = [math]::Round($os.FreePhysicalMemory / 1MB, 1); disks = $disks; networks = $networks
                  ownInternet = (Own-Internet); screen = "$($screen.Width)x$($screen.Height) at $($screen.Left),$($screen.Top)"
                  helper = $MechVersion }
    }

    function Take-Shot($id) {
        $area = [Windows.Forms.SystemInformation]::VirtualScreen
        $picture = New-Object Drawing.Bitmap $area.Width, $area.Height
        $drawing = [Drawing.Graphics]::FromImage($picture)
        $drawing.CopyFromScreen($area.Left, $area.Top, 0, 0, $picture.Size)
        $drawing.Dispose()
        $memory = New-Object IO.MemoryStream
        $picture.Save($memory, [Drawing.Imaging.ImageFormat]::Png)
        $picture.Dispose()
        $data = [Convert]::ToBase64String($memory.ToArray())
        # Written by hand: base64 needs no escaping, and a large picture stays fast.
        return '{"id":' + $id + ',"ok":true,"width":' + $area.Width + ',"height":' + $area.Height + ',"left":' +
               $area.Left + ',"top":' + $area.Top + ',"png":"' + $data + '"}'
    }

    function Full-Path([string]$path) { return [IO.Path]::GetFullPath([Environment]::ExpandEnvironmentVariables($path)) }

    function Put-File($c) {
        $path = Full-Path $c.path
        $bytes = [Convert]::FromBase64String([string]$c.data)
        $at = [long]$c.at
        if ($at -eq 0) {
            $folder = [IO.Path]::GetDirectoryName($path)
            if ($folder) { [void][IO.Directory]::CreateDirectory($folder) }
            $file = [IO.File]::Open($path, [IO.FileMode]::Create, [IO.FileAccess]::Write)
        } else {
            $file = [IO.File]::Open($path, [IO.FileMode]::Open, [IO.FileAccess]::Write)
            if ($file.Length -ne $at) { $file.Dispose(); throw "The file there is $($file.Length) bytes, not $at." }
            [void]$file.Seek(0, [IO.SeekOrigin]::End)
        }
        try { $file.Write($bytes, 0, $bytes.Length) } finally { $file.Dispose() }
        return @{ ok = $true; path = $path }
    }

    function Get-File($c, $id) {
        $path = Full-Path $c.path
        $file = [IO.File]::Open($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
        try {
            $total = $file.Length
            [void]$file.Seek([long]$c.at, [IO.SeekOrigin]::Begin)
            $buffer = New-Object byte[] ([int][math]::Min([long]$c.size, [math]::Max(0, $total - [long]$c.at)))
            $count = 0
            while ($count -lt $buffer.Length) {
                $read = $file.Read($buffer, $count, $buffer.Length - $count)
                if ($read -le 0) { break }
                $count += $read
            }
        } finally { $file.Dispose() }
        return '{"id":' + $id + ',"ok":true,"total":' + $total + ',"data":"' + [Convert]::ToBase64String($buffer, 0, $count) + '"}'
    }

    function Do-One($c) {
        $id = [long]$c.id
        switch ([string]$c.op) {
            'ping' { return '{"id":' + $id + ',"ok":true}' }
            'info' { $sync.Now = 'Reading the computer''s details'; $answer = Computer-Info }
            'run' { $sync.Now = 'Running: ' + ([string]$c.command -replace '\s+', ' '); $answer = Run-Command $c }
            'shot' { $sync.Now = 'Taking a screenshot'; return (Take-Shot $id) }
            'click' {
                $sync.Now = "Clicking at $($c.x), $($c.y)"
                $area = [Windows.Forms.SystemInformation]::VirtualScreen
                [MechNative]::Click($area.Left + [int]$c.x, $area.Top + [int]$c.y, [string]$c.button, [bool]$c.double)
                $answer = @{ ok = $true }
            }
            'type' { $sync.Now = 'Typing'; [MechNative]::Type([string]$c.text); $answer = @{ ok = $true } }
            'keys' { $sync.Now = 'Pressing keys: ' + $c.keys; [Windows.Forms.SendKeys]::SendWait([string]$c.keys); $answer = @{ ok = $true } }
            'put' { $sync.Now = 'Receiving a file: ' + $c.path; $answer = Put-File $c }
            'get' { $sync.Now = 'Sending a file: ' + $c.path; return (Get-File $c $id) }
            'end' { $sync.Ended = $true; $sync.Stop = $true; return '{"id":' + $id + ',"ok":true}' }
            default { $answer = @{ ok = $false; error = "This helper does not know '$($c.op)'." } }
        }
        $answer.id = $id
        return (Json $answer)
    }

    function Serve($ssl) {
        $reader = New-Object IO.StreamReader($ssl, $utf8, $false, 65536)
        $writer = New-Object IO.StreamWriter($ssl, $utf8, 65536)
        $writer.AutoFlush = $true
        $writer.NewLine = "`n"
        $sync.Writer = $writer
        Send-Line (Json @{ hello = 1; key = $MechKey; computer = $env:COMPUTERNAME; system = (System-Name)
                           user = [Environment]::UserName; admin = $Admin; internet = (Own-Internet); helper = $MechVersion })
        $first = $reader.ReadLine()
        if ($null -eq $first) { throw 'The phone closed the connection.' }
        $answer = ConvertFrom-Json $first
        if ($answer.refused) { $sync.Refused = [string]$answer.refused; return }
        $note = if ($Admin) { 'Close this window to end.' } else { 'Close this window to end. (Without administrator rights: some fixes will not work.)' }
        Say 'Connected. Claude can see and use this computer while this window is open.' $note
        while (-not $sync.Stop) {
            $line = $reader.ReadLine()
            if ($null -eq $line) { break }
            $c = ConvertFrom-Json $line
            try { $result = Do-One $c }
            catch { $result = Json @{ id = [long]$c.id; ok = $false; error = $_.Exception.Message } }
            $sync.Now = ''
            Send-Line $result
        }
    }

    while (-not $sync.Stop -and -not $sync.Refused) {
        $phone = Find-Phone
        if (-not $phone) {
            Say 'Waiting for the phone.' 'On the phone: Voice Console, Settings, Claude Mechanic, Turn on USB tethering.'
            Start-Sleep -Seconds 2
            continue
        }
        $sync.Phone = $phone.Index
        Keep-OwnInternet $phone.Index
        Say 'Connecting through the phone...' ''
        try {
            Serve (Connect-Console $phone.Gateway)
        } catch {
            if (-not $sync.Stop) { Say 'The connection dropped. Trying again...' $_.Exception.Message }
        } finally {
            if ($sync.Tcp) { $sync.Tcp.Close(); $sync.Tcp = $null }
            $sync.Writer = $null
        }
        if (-not $sync.Stop -and -not $sync.Refused) { Start-Sleep -Seconds 3 }
    }
}

# The window the friend sees: what is happening, and how to end it.
[Windows.Forms.Application]::EnableVisualStyles()
$form = New-Object Windows.Forms.Form
$form.Text = 'Claude Mechanic'
$form.ClientSize = New-Object Drawing.Size(560, 210)
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.StartPosition = 'Manual'
$work = [Windows.Forms.Screen]::PrimaryScreen.WorkingArea
$form.Location = New-Object Drawing.Point(($work.Right - 600), ($work.Bottom - 260))
$title = New-Object Windows.Forms.Label
$title.Text = 'Claude Mechanic'
$title.Font = New-Object Drawing.Font('Segoe UI', 13, [Drawing.FontStyle]::Bold)
$title.SetBounds(16, 12, 528, 30)
$status = New-Object Windows.Forms.Label
$status.Font = New-Object Drawing.Font('Segoe UI', 10)
$status.SetBounds(16, 48, 528, 44)
$detail = New-Object Windows.Forms.Label
$detail.Font = New-Object Drawing.Font('Segoe UI', 9)
$detail.ForeColor = [Drawing.Color]::DimGray
$detail.SetBounds(16, 94, 528, 40)
$now = New-Object Windows.Forms.Label
$now.Font = New-Object Drawing.Font('Segoe UI', 9)
$now.SetBounds(16, 136, 528, 22)
$end = New-Object Windows.Forms.Button
$end.Text = 'End session'
$end.SetBounds(424, 166, 120, 32)
$end.Add_Click({ $form.Close() })
$form.Controls.AddRange(@($title, $status, $detail, $now, $end))
if (-not $Admin) { $sync.Detail = 'Running without administrator rights: some fixes will not work.' }

$runspace = [RunspaceFactory]::CreateRunspace()
$runspace.ApartmentState = 'STA'
$runspace.Open()
foreach ($name in 'sync', 'MechKey', 'MechPin', 'MechPort', 'MechVersion', 'Admin') {
    $runspace.SessionStateProxy.SetVariable($name, (Get-Variable -Name $name -ValueOnly))
}
$shell = [PowerShell]::Create()
$shell.Runspace = $runspace
[void]$shell.AddScript($worker.ToString())
$running = $shell.BeginInvoke()

$timer = New-Object Windows.Forms.Timer
$timer.Interval = 400
$timer.Add_Tick({
    if ($sync.Refused) { $status.Text = $sync.Refused; $detail.Text = 'Close this window.'; $now.Text = '' }
    else {
        $status.Text = $sync.Status
        $detail.Text = $sync.Detail
        $now.Text = if ($sync.Now) { 'Now: ' + $sync.Now } else { '' }
    }
    if ($sync.Ended) { $form.Close() }
})
$timer.Start()

$form.Add_FormClosing({
    $timer.Stop()
    if (-not $sync.Ended -and $sync.Writer) {
        [Threading.Monitor]::Enter($sync.WriteLock)
        try { $sync.Writer.WriteLine('{"event":"closing"}') } catch { } finally { [Threading.Monitor]::Exit($sync.WriteLock) }
    }
    $sync.Stop = $true
    if ($sync.Child) { & taskkill.exe /T /F /PID $sync.Child.Id 2>&1 | Out-Null }
    if ($sync.Tcp) { $sync.Tcp.Close() }
})

[void]$form.ShowDialog()

# Put back what was changed, then go: nothing of the helper stays on this computer.
[void]$running.AsyncWaitHandle.WaitOne(5000)
if ($sync.Metric) {
    try { Set-NetIPInterface -InterfaceIndex $sync.Metric -AutomaticMetric Enabled -PolicyStore ActiveStore -ErrorAction Stop } catch { }
}
$single.ReleaseMutex()
if ($Self -and (Test-Path -LiteralPath $Self)) { Remove-Item -LiteralPath $Self -Force -ErrorAction SilentlyContinue }
[Environment]::Exit(0)
