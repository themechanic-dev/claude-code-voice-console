# Builds Voice Console's installer for Windows: a stage folder laid out as the app is installed (see voice-console.iss),
# then Inno Setup's compiler over it. Needs Python 3.12 (its packages are installed for the embeddable 3.12 the
# installer brings), Node.js (its node.exe goes in) and the network (the embeddable Python, the Visual C++ runtime, and
# Inno Setup itself the first time).
#
#   powershell -ExecutionPolicy Bypass -File installer\windows\build.ps1 [-Python <python.exe>] [-Work <folder>]
param(
    [string]$Python = "",
    [string]$Work = "$env:TEMP\voice-console-build"
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # Invoke-WebRequest is many times slower with its progress bar
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$version = (Select-String -Path "$root\console\voice_console\__init__.py" -Pattern '__version__ = "(.*)"').Matches[0].Groups[1].Value
if (-not $Python) { $Python = (Get-Command python -ErrorAction Stop).Source }
$pythonVersion = & $Python -c "import sys; print('%d.%d.%d' % sys.version_info[:3])"
if (-not $pythonVersion.StartsWith("3.12.")) { throw "Python 3.12 is needed to build (found $pythonVersion)." }
Write-Output "Voice Console $version, Python $pythonVersion"

$stage = "$Work\stage"
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force -Path $stage, "$Work\downloads" | Out-Null

function Get-Once([string]$url, [string]$name) {
    $path = "$Work\downloads\$name"
    if (-not (Test-Path $path)) { Invoke-WebRequest -Uri $url -OutFile $path -UseBasicParsing }
    return $path
}

# Python 3.12, the embeddable one, with its packages beside it, and the console's folder on its path.
$embed = Get-Once "https://www.python.org/ftp/python/$pythonVersion/python-$pythonVersion-embed-amd64.zip" "python-$pythonVersion-embed-amd64.zip"
Expand-Archive -Path $embed -DestinationPath "$stage\python"
$pth = Get-ChildItem "$stage\python\python3*._pth" | Select-Object -First 1
$zip = (Get-ChildItem "$stage\python\python3*.zip" | Select-Object -First 1).Name
Set-Content -Path $pth.FullName -Encoding ascii -Value @($zip, ".", "Lib\site-packages", "..\console", "import site")
& $Python -m pip install --quiet --disable-pip-version-check --no-cache-dir --target "$stage\python\Lib\site-packages" -r "$root\console\requirements.txt"
if ($LASTEXITCODE -ne 0) { throw "The packages could not be installed." }

# Node.js, for Claude's voice.
New-Item -ItemType Directory -Force -Path "$stage\node" | Out-Null
Copy-Item (Get-Command node -ErrorAction Stop).Source "$stage\node\node.exe"

# The app, without what a running console or the tests leave behind.
New-Item -ItemType Directory -Force -Path "$stage\console", "$stage\voice", "$stage\probe\spokenly-bridge" | Out-Null
Copy-Item -Recurse "$root\console\voice_console" "$stage\console\"
Copy-Item "$root\console\requirements.txt" "$stage\console\"
Get-ChildItem -Recurse -Directory -Filter __pycache__ "$stage\console", "$stage\python\Lib\site-packages" | Remove-Item -Recurse -Force
# By name, not by pattern: a test script left in this folder on the build computer went into the Setups up to 0.46.0
# (found 2026-11-27).
$voiceFiles = "mouth.cjs", "speech-text.cjs", "sample.cjs", "edge-tts.js", "player.ps1"
Copy-Item ($voiceFiles | ForEach-Object { Join-Path "$root\voice" $_ }) "$stage\voice\"
Copy-Item -Recurse "$root\voice\node_modules" "$stage\voice\"
Copy-Item -Recurse "$root\probe\spokenly-bridge\.claude-plugin", "$root\probe\spokenly-bridge\hooks" "$stage\probe\spokenly-bridge\"
Remove-Item "$stage\probe\spokenly-bridge\hooks\*.test.ts" -ErrorAction SilentlyContinue

# The Visual C++ runtime its packages need, run by the installer only where it is missing.
Copy-Item (Get-Once "https://aka.ms/vs/17/release/vc_redist.x64.exe" "vc_redist.x64.exe") "$stage\vc_redist.x64.exe"

# Inno Setup's compiler: installed the first time, for the user it runs as. Looked for in everyone's programs and every
# user's own: run by the system account (Proxmox's guest agent), it went to the signed-in user's (2026-11-04).
function Find-Iscc {
    $places = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
                "$env:ProgramFiles\Inno Setup 6\ISCC.exe")
    $places += @(Get-ChildItem "C:\Users\*\AppData\Local\Programs\Inno Setup 6\ISCC.exe" -ErrorAction SilentlyContinue |
                 ForEach-Object { $_.FullName })
    return $places | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
}
$iscc = Find-Iscc
if (-not $iscc) {
    # Its own release on GitHub: jrsoftware.org's download link is a page, not the program (measured 2026-11-04).
    $inno = Get-Once "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe" "innosetup-6.7.4.exe"
    Start-Process -FilePath $inno -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/CURRENTUSER" -Wait
    $iscc = Find-Iscc
}
if (-not $iscc) { throw "Inno Setup's compiler was not found." }
& $iscc /Q "/DAppVersion=$version" "/DStage=$stage" "$PSScriptRoot\voice-console.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup could not build the installer." }
Get-Item "$root\installer\out\VoiceConsole-Setup-$version.exe" | Select-Object FullName, Length
