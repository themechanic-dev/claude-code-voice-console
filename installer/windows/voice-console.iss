; Voice Console's installer for Windows (Inno Setup 6), built by build.ps1 from its stage folder: the app laid out as the
; repository is (console\, voice\, probe\spokenly-bridge: the bridge finds the voice two folders up), with Python 3.12
; of its own (python\, the embeddable one, its packages inside), Node.js for Claude's voice (node\, put on the PATH, where
; the voice bridge looks for it), the Visual C++ runtime its packages need, a Start menu entry and a firewall rule that
; lets the phone in, on private and public networks alike (Windows 11 often calls a home Wi-Fi public; only a paired phone
; gets in, over TLS). The parts outside it (the voice bridge in the Claude app, GStreamer, the
; windows helper…) are put in place by the console's own setup window, the first time it opens.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Stage
  #define Stage "stage"
#endif

[Setup]
AppId={{1DD7D0DD-5726-4229-BB21-C7ABCB5654E0}
AppName=Voice Console
AppVersion={#AppVersion}
AppVerName=Voice Console {#AppVersion}
AppPublisher=The Mechanic
AppPublisherURL=https://themechanic.store
DefaultDirName={autopf}\Voice Console
DefaultGroupName=Voice Console
DisableProgramGroupPage=yes
PrivilegesRequired=admin
OutputDir=..\out
OutputBaseFilename=VoiceConsole-Setup-{#AppVersion}
SetupIconFile={#Stage}\console\voice_console\icons\voice-console.ico
UninstallDisplayIcon={app}\console\voice_console\icons\voice-console.ico
UninstallDisplayName=Voice Console
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesEnvironment=yes
WizardStyle=modern
; A running console is closed for the update, its microphone helper too: that one has no window to be asked through, and
; without force Windows closed neither and Setup stopped with an error (measured 2026-11-04, 0.41.0 → 0.41.1).
CloseApplications=force

[Messages]
BeveledLabel=HOME LAB · by the mechanic

[Tasks]
Name: "desktopicon"; Description: "Put Voice Console on the desktop"

[Files]
Source: "{#Stage}\*"; Excludes: "vc_redist.x64.exe"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#Stage}\vc_redist.x64.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall

[Icons]
Name: "{autoprograms}\Voice Console"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m voice_console"; \
  WorkingDir: "{app}\console"; IconFilename: "{app}\console\voice_console\icons\voice-console.ico"; \
  Comment: "Talk to Claude by voice, here and from your phone"
Name: "{autodesktop}\Voice Console"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m voice_console"; \
  WorkingDir: "{app}\console"; IconFilename: "{app}\console\voice_console\icons\voice-console.ico"; Tasks: desktopicon

[Registry]
; Node.js for Claude's voice, on everyone's PATH: the voice bridge in the Claude app runs the node it finds there.
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; ValueType: expandsz; \
  ValueName: "Path"; ValueData: "{olddata};{app}\node"; Check: NeedsAddPath(ExpandConstant('{app}\node'))

[Run]
Filename: "{tmp}\vc_redist.x64.exe"; Parameters: "/install /quiet /norestart"; StatusMsg: "Installing the Visual C++ runtime…"; \
  Flags: waituntilterminated; Check: NeedsVCRuntime
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Voice Console"""; Flags: runhidden
Filename: "{sys}\netsh.exe"; \
  Parameters: "advfirewall firewall add rule name=""Voice Console"" dir=in action=allow program=""{app}\python\pythonw.exe"" enable=yes profile=private,public"; \
  StatusMsg: "Letting your phone in…"; Flags: runhidden
Filename: "{app}\python\pythonw.exe"; Parameters: "-m voice_console"; WorkingDir: "{app}\console"; \
  Description: "Open Voice Console"; Flags: postinstall nowait skipifsilent runasoriginaluser

[UninstallRun]
; The console (and its microphone helper) running from this folder is closed first: CloseApplications is Setup's only,
; and an uninstall with the console open left its Python behind, "Some elements could not be removed" (measured
; 2026-11-27, 0.46.1's test). Asked to close first, so that it puts the other sounds' volumes back; then ended.
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; \
  Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""$ours = {{ Get-CimInstance Win32_Process | Where-Object {{ $_.ExecutablePath -like '{app}\python\*' } }; & $ours | ForEach-Object {{ taskkill.exe /PID $_.ProcessId | Out-Null }; Start-Sleep -Seconds 4; & $ours | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force }"""; \
  Flags: runhidden waituntilterminated; RunOnceId: "VoiceConsoleClose"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Voice Console"""; Flags: runhidden; \
  RunOnceId: "VoiceConsoleFirewall"

[UninstallDelete]
; The commands the console put on the person's PATH (`vcdesk`, Claude Mechanic's `mechanic`): they would point at the
; Python just removed.
Type: files; Name: "{localappdata}\Microsoft\WindowsApps\vcdesk.cmd"
Type: files; Name: "{localappdata}\Microsoft\WindowsApps\mechanic"
Type: files; Name: "{localappdata}\Microsoft\WindowsApps\mechanic.cmd"
; What Python wrote beside the app while it ran.
Type: filesandordirs; Name: "{app}\console"
Type: filesandordirs; Name: "{app}\python"

[Code]
function NeedsAddPath(Folder: string): Boolean;
var
  Paths: string;
begin
  if not RegQueryStringValue(HKEY_LOCAL_MACHINE, 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment',
    'Path', Paths) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Uppercase(Folder) + ';', ';' + Uppercase(Paths) + ';') = 0;
end;

function NeedsVCRuntime: Boolean;
var
  Installed: Cardinal;
begin
  Result := not (RegQueryDWordValue(HKEY_LOCAL_MACHINE, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64',
    'Installed', Installed) and (Installed = 1));
end;
