# Claude's voice on Windows, where there is no pw-play: plays the sentences the mouth (mouth.cjs) hands it through
# Windows' own media player (MP3, as edge-tts makes them).
#
# Each sentence is one line of JSON on the standard input, {"file", "gain"} (the volume, 0-1); "done" goes to the
# standard output when it has played, "ready <its pid>" once at the start, and a line for the mouth's log whenever
# the volume had to be put back. While a sentence plays, the mixer file named on
# the command line is looked at for a new volume, which the sentence takes at once (the percent as the ear hears it:
# its cube, as the mouth reckons it). Each file is removed once played: the mouth cannot remove one Windows still has
# open. When the input ends (the mouth went) the sentence playing is said to its end, and then this ends too.
#
# The player's events come through the dispatcher of this thread, which is let run between looks (Pump).
#
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File player.ps1 -Mixer <mixer.json>
# (or the mixer file in VOICE_MIXER, as the mouth gives it: no path through cmd's command line)

param([string]$Mixer = $env:VOICE_MIXER)

Add-Type -AssemblyName PresentationCore, WindowsBase

$LOOK_MS = 50          # how often to look whether the sentence ended, and at the mixer
$LONGEST_S = 120       # no sentence plays this long: one that seems to is given up

$dispatcher = [System.Windows.Threading.Dispatcher]::CurrentDispatcher
$script:ended = $false

# A player of its own for each sentence, its volume set once its file has opened, and set twice (another volume
# first): one player for all played the first sentence at the volume asked and the others much quieter, and a new
# player each time played them all quieter (heard 2026-11-03, the volume it reported right each time). Opening a file
# sets the sound to the player's own volume, and asking for the volume it already holds changes nothing.
function New-Player {
    $made = New-Object System.Windows.Media.MediaPlayer
    $made.add_MediaOpened({ $script:opened = $true })
    $made.add_MediaEnded({ $script:ended = $true })
    $made.add_MediaFailed({ $script:ended = $true; $script:opened = $true })
    return $made
}

function Set-Volume($target, $volume) {
    $target.Volume = if ($volume -ge 0.5) { $volume - 0.25 } else { $volume + 0.25 }
    $target.Volume = $volume
}

function Pump {
    $script:frame = New-Object System.Windows.Threading.DispatcherFrame
    [void]$dispatcher.BeginInvoke([System.Windows.Threading.DispatcherPriority]::Background,
        [Action]{ $script:frame.Continue = $false })
    [System.Windows.Threading.Dispatcher]::PushFrame($script:frame)
}

# The volume the mixer says, when it changed since the last look; $null otherwise.
$script:mixerStamp = $null
function Read-Gain {
    try {
        $stamp = (Get-Item -LiteralPath $Mixer -ErrorAction Stop).LastWriteTimeUtc
        if ($stamp -eq $script:mixerStamp) { return $null }
        $script:mixerStamp = $stamp
        $percent = (Get-Content -LiteralPath $Mixer -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json).claudeVoice
        if ($percent -is [ValueType]) {
            $percent = [Math]::Max(0.0, [Math]::Min(100.0, [double]$percent))
            return [Math]::Pow($percent / 100.0, 3)
        }
    } catch {
        $script:mixerStamp = $null  # being rewritten: looked at again next time
    }
    return $null
}

$out = [Console]::Out
$out.WriteLine("ready $PID")
$out.Flush()
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    try { $ask = $line | ConvertFrom-Json } catch { continue }
    $null = Read-Gain  # the mixer as it is now: the mouth's gain already says it
    $wanted = [double]$ask.gain
    $script:ended = $false
    $script:opened = $false
    $player = New-Player
    $player.Open([Uri]::new([string]$ask.file))
    $opening = [DateTime]::UtcNow
    while (-not $script:opened -and ([DateTime]::UtcNow - $opening).TotalSeconds -lt 3) {
        Pump
        Start-Sleep -Milliseconds 10
    }
    Set-Volume $player $wanted
    $player.Play()
    $started = [DateTime]::UtcNow
    while (-not $script:ended -and ([DateTime]::UtcNow - $started).TotalSeconds -lt $LONGEST_S) {
        Pump
        Start-Sleep -Milliseconds $LOOK_MS
        $gain = Read-Gain
        if ($null -ne $gain) {
            $wanted = $gain
            Set-Volume $player $wanted
        }
        # The volume is put back whenever the player says it is not the one wanted. Said on the output, for the
        # mouth's log.
        if ([Math]::Abs($player.Volume - $wanted) -gt 0.001) {
            $out.WriteLine(('volume {0:N3} put back to {1:N3}' -f $player.Volume, $wanted))
            $out.Flush()
            Set-Volume $player $wanted
        }
    }
    $player.Stop()
    $player.Close()
    Pump
    Remove-Item -LiteralPath ([string]$ask.file) -Force -ErrorAction SilentlyContinue
    $out.WriteLine('done')
    $out.Flush()
}
