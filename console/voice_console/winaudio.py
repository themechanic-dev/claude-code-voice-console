"""Windows' own sound, for what PipeWire gives the console on Linux: the programs playing now (Windows' audio
sessions) with how loud each plays and its volume, and the microphones' volumes. Through Windows' Core Audio, by the
pycaw package (over comtypes), imported only on Windows. No Qt here.

- The meters (levels.WindowsMeters): Claude's voice is the session of the voice's player (voice/player.ps1, a
  PowerShell); how loud it plays is the session's own peak meter, which Windows keeps for every session.
- The other sounds (ducking.py): every other session that plays, its volume read and set as Windows' volume mixer
  shows it (one level for the program, and its mute).
- The microphones' volumes (mic_volume.py): each microphone's own level, as Windows' sound settings show it; a
  microphone is named as Windows names it, the name the console's recorder (capture.py) and its settings use.

Windows' audio objects are used on the thread that made them: each thread sets COM up for itself first (_com)."""

from __future__ import annotations

import logging
import math
import os
import sys
import threading
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

PLAYER = "player.ps1"  # the voice's player: its sessions are Claude's voice
ACTIVE = 1  # AudioSessionStateActive: the session plays now
PEAK_TO_LEVEL_DB = -9.0  # a peak meter reads about this much above the RMS the Linux meters measure (speech)
FLOOR_DB = -60.0  # as levels.FLOOR_DB

_local = threading.local()


def available() -> bool:
    if not sys.platform.startswith("win"):
        return False
    try:
        import pycaw.pycaw  # noqa: F401, PLC0415
    except (ImportError, OSError):
        return False
    return True


def _com() -> None:
    """COM, once on each thread that uses Windows' audio objects."""
    if getattr(_local, "ready", False):
        return
    import comtypes  # noqa: PLC0415
    try:
        comtypes.CoInitialize()
    except OSError:
        pass  # already set up on this thread, in another way (Qt's main thread): usable as it is
    _local.ready = True


def peak_level(peak: float) -> float:
    """A session's peak (0-1, linear) as the graphs' level (0-1, -60 dB to 0 dB, as levels.level reckons RMS)."""
    if peak <= 0:
        return 0.0
    decibels = 20 * math.log10(peak) + PEAK_TO_LEVEL_DB
    return max(0.0, min(1.0, (decibels - FLOOR_DB) / -FLOOR_DB))


@dataclass
class Session:
    """A program's audio session now: what the meters, the ducking and the tests see of it."""
    pid: int
    instance: str  # Windows' id for this one session: never the same for two
    app: str  # the program's file name, "chrome.exe"
    active: bool
    claude: bool  # the voice's player
    handle: object = field(default=None, repr=False, compare=False)  # Windows' own session (pycaw's AudioSession)

    def peak(self) -> float:
        try:
            from pycaw.pycaw import IAudioMeterInformation  # noqa: PLC0415
            return float(self.handle._ctl.QueryInterface(IAudioMeterInformation).GetPeakValue())
        except Exception:  # noqa: BLE001 — a session that ended meanwhile reads as silence
            return 0.0


class Sessions:
    """Windows' audio sessions, looked at again on each call. Which processes are the voice's player is found from
    their command lines, read once per process."""

    def __init__(self):
        self._players: dict[tuple[int, float], bool] = {}  # (pid, start time) → is the voice's player

    def __call__(self) -> list[Session]:
        _com()
        from pycaw.pycaw import AudioUtilities  # noqa: PLC0415
        found = []
        for handle in AudioUtilities.GetAllSessions():
            try:
                pid = handle.ProcessId
                process = handle.Process
                app = process.name() if process is not None else ""
                found.append(Session(pid, str(handle.InstanceIdentifier), app, handle.State == ACTIVE,
                                     self._is_player(process), handle))
            except Exception:  # noqa: BLE001 — a session that ended while being read is left out
                continue
        return found

    def _is_player(self, process) -> bool:
        if process is None or process.name().lower() != "powershell.exe":
            return False
        key = (process.pid, process.create_time())
        if key not in self._players:
            try:
                self._players[key] = any(part.lower().endswith(PLAYER) for part in process.cmdline())
            except Exception:  # noqa: BLE001 — one it may not read is no player of ours
                self._players[key] = False
            if len(self._players) > 200:
                self._players = dict(list(self._players.items())[-100:])
        return self._players[key]


def playing_streams(sessions: list[Session]) -> list:
    """The programs playing sound, as the ducking knows them (ducking.Stream): every active session but Claude's
    voice, Windows' own sounds (pid 0) and the console's own (its beep)."""
    from voice_console.ducking import Stream  # noqa: PLC0415 — ducking imports levels, which imports this lazily
    own = os.getpid()
    return [Stream(s.pid, s.instance, s.app or str(s.pid)) for s in sessions
            if s.active and not s.claude and s.pid not in (0, own)]


class Volumes:
    """The ducking's backend on Windows: a program's volume as Windows' volume mixer has it (one level and its mute),
    found by the session's own id. A session that went away answers None."""

    def __init__(self, sessions: Sessions | None = None):
        self.sessions = sessions or Sessions()

    def _find(self, stream):
        return next((s.handle for s in self.sessions() if s.instance == stream.serial), None)

    def read(self, stream):
        from voice_console.ducking import Volume  # noqa: PLC0415
        handle = self._find(stream)
        if handle is None:
            return None
        try:
            simple = handle.SimpleAudioVolume
            return Volume((float(simple.GetMasterVolume()),), bool(simple.GetMute()))
        except Exception:  # noqa: BLE001
            return None

    def write(self, stream, volume) -> bool:
        handle = self._find(stream)
        if handle is None:
            return False
        try:
            simple = handle.SimpleAudioVolume
            simple.SetMasterVolume(max(0.0, min(1.0, volume.volumes[0])), None)
            simple.SetMute(bool(volume.mute), None)
            return True
        except Exception:  # noqa: BLE001
            return False


# The microphones' own volumes

def _microphones():
    """Windows' microphones that are there now, as pycaw's devices."""
    _com()
    from pycaw.pycaw import AudioUtilities  # noqa: PLC0415
    from pycaw.constants import DEVICE_STATE, EDataFlow  # noqa: PLC0415
    return AudioUtilities.GetAllDevices(EDataFlow.eCapture.value, DEVICE_STATE.ACTIVE.value)


def default_microphone() -> str | None:
    """Windows' name for its default microphone now; None when there is none."""
    try:
        _com()
        from pycaw.pycaw import AudioUtilities  # noqa: PLC0415
        default = AudioUtilities.GetMicrophone()
        if default is None:
            return None
        wanted = default.GetId()
        return next((d.FriendlyName for d in _microphones() if d.id == wanted), None)
    except Exception:  # noqa: BLE001
        return None


def microphone_volume(name: str) -> tuple[int, bool] | None:
    """(0-100, muted) of the microphone of that name; None when it is not there."""
    try:
        device = next((d for d in _microphones() if d.FriendlyName == name), None)
        if device is None:
            return None
        volume = device.EndpointVolume
        return round(volume.GetMasterVolumeLevelScalar() * 100), bool(volume.GetMute())
    except Exception:  # noqa: BLE001
        return None


def set_microphone_volume(name: str, percent: int) -> bool:
    try:
        device = next((d for d in _microphones() if d.FriendlyName == name), None)
        if device is None:
            return False
        device.EndpointVolume.SetMasterVolumeLevelScalar(max(0, min(100, percent)) / 100, None)
        return True
    except Exception:  # noqa: BLE001
        return False
