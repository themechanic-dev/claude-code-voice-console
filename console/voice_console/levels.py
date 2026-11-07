"""How loud the two voices are, for the console's graphs: Claude's voice as the mouth plays it, and the person's
voice while Spokenly records. Levels only (0-1, twenty a second): no sound is kept, sent or written anywhere.

PipeWire (Linux) does the listening. A few times a second the list of streams is read (pw-cli ls Node):
- each sentence the mouth plays is a stream named "Claude voice"; a recorder is pointed at that one stream by name
  and ends by itself with the sentence;
- Spokenly records in one of two ways. Set to the system's microphone, it has a PipeWire recording stream while it
  records, and the default microphone is measured as well, for as long as that stream exists and not a moment longer.
  Set to a microphone by name, it opens that microphone straight from ALSA and keeps it to itself (measured
  2026-10-30: no PipeWire stream at all). The console then never opens a microphone: a recorder there could take it
  before Spokenly and spoil a dictation. Only the fact that Spokenly records is shown, read from the sound device
  files Spokenly has open.
Every recorder is told never to fall back to another source when its target is missing (measured 2026-10-30: it
then ends at once and records nothing), and the sound server keeps no setting for it."""

from __future__ import annotations

import array
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

RATE = 24000
WINDOW = RATE // 20  # samples per level: 50 ms
POLL_SECONDS = 0.25
FLOOR_DB = -60.0  # this quiet and below draws as nothing

CLAUDE = "claude"
PERSON = "you"
CLAUDE_STREAM = "Claude voice"
# The dictation app the voice bridge reads (its process and its streams' name, in lower case); a setting before release.
DICTATION_APP = "spokenly"
# The console's own dictation (dictation.py) records as this stream: measured and ducked for as Spokenly is.
OWN_DICTATION = "Voice Console dictation"

# What the graph of the person's voice can show now.
IDLE = "idle"  # Spokenly is not recording
MEASURED = "measured"  # recording through PipeWire: the loudness is measured
RECORDING = "recording"  # recording straight from ALSA: only that it records

CAPTURE_FILE = re.compile(r"^/dev/snd/pcmC\d+D\d+c$")
log = logging.getLogger(__name__)
PID_REFRESH_SECONDS = 5.0


def level(samples: array.array) -> float:
    """The loudness of some samples (floats, -1..1) as 0-1: their RMS on a decibel scale from -60 dB to 0 dB."""
    if not samples:
        return 0.0
    rms = math.sqrt(sum(s * s for s in samples) / len(samples))
    if rms <= 0:
        return 0.0
    return max(0.0, min(1.0, (20 * math.log10(rms) - FLOOR_DB) / -FLOOR_DB))


@dataclass(frozen=True)
class Node:
    node_id: str
    props: dict

    @property
    def name(self) -> str:
        return self.props.get("node.name", "")

    @property
    def kind(self) -> str:
        return self.props.get("media.class", "")

    @property
    def app(self) -> str:
        return self.props.get("application.name", "")


_NODE_LINE = re.compile(r"^\s*id (\d+), type ")
_PROP_LINE = re.compile(r'^\s*([\w.\-]+) = "(.*)"\s*$')


def parse_nodes(text: str) -> list[Node]:
    """The nodes in what `pw-cli ls Node` prints."""
    nodes: list[Node] = []
    current: tuple[str, dict] | None = None
    for line in text.splitlines():
        start = _NODE_LINE.match(line)
        if start:
            if current:
                nodes.append(Node(*current))
            current = (start.group(1), {})
            continue
        prop = _PROP_LINE.match(line)
        if prop and current:
            current[1][prop.group(1)] = prop.group(2)
    if current:
        nodes.append(Node(*current))
    return nodes


@dataclass(frozen=True)
class Microphone:
    name: str  # PipeWire's name for it, which stays the same from one start to the next: what a setting keeps
    description: str  # what the person reads


def microphones(nodes: list[Node] | None = None) -> list[Microphone]:
    """The computer's microphones, as PipeWire lists them (its own list of nodes when none are given), in its order.
    On Windows, as Windows names them (capture.py): the name a setting keeps is the one the person reads."""
    if nodes is None and sys.platform.startswith("win"):
        from voice_console import capture
        return [Microphone(name, name) for name in capture.microphones()]
    if nodes is None:
        try:
            nodes = list_nodes()
        except (OSError, subprocess.SubprocessError):
            return []
    return [Microphone(node.name, node.props.get("node.description") or node.props.get("node.nick") or node.name)
            for node in nodes if node.kind == "Audio/Source" and node.name]


def wanted(nodes: list[Node]) -> dict[str, str | None]:
    """What to measure now, by voice: Claude's voice stream (its node name) while one plays, and the default
    microphone (None: no target) while Spokenly or the console's own dictation records."""
    targets: dict[str, str | None] = {}
    for node in nodes:
        if node.app == CLAUDE_STREAM and node.kind.startswith("Stream/Output") and node.name:
            targets[CLAUDE] = node.name
        if (DICTATION_APP in node.app.lower() or node.app == OWN_DICTATION) and node.kind.startswith("Stream/Input"):
            targets[PERSON] = None
    return targets


def _comm(process_folder: str) -> str:
    try:
        with open(os.path.join(process_folder, "comm"), encoding="utf-8") as file:
            return file.read().strip()
    except OSError:
        return ""


class SpokenlyWatch:
    """Whether Spokenly holds a microphone straight from ALSA: one of its processes has a capture device file open
    (/dev/snd/pcmC<card>D<device>c). Looking costs a few file reads; its process ids are looked up again every few
    seconds."""

    def __init__(self, proc: Path = Path("/proc"), clock=time.monotonic):
        self.proc = proc
        self.clock = clock
        self._pids: list[str] = []
        self._read_at: float | None = None

    def holds_mic(self) -> bool:
        now = self.clock()
        if self._read_at is None or now - self._read_at >= PID_REFRESH_SECONDS:
            self._read_at = now
            try:
                entries = list(os.scandir(self.proc))
            except OSError:
                entries = []
            self._pids = [e.name for e in entries if e.name.isdigit() and _comm(e.path) == DICTATION_APP]
        for pid in self._pids:
            fd_folder = self.proc / pid / "fd"
            try:
                names = os.listdir(fd_folder)
            except OSError:
                continue
            for name in names:
                try:
                    if CAPTURE_FILE.match(os.readlink(fd_folder / name)):
                        return True
                except OSError:
                    continue
        return False


def recorder_command(voice: str, target: str | None, serial: int) -> list[str]:
    props = (f'{{ application.name = "Voice Console meter" node.name = "voice-console-meter-{voice}-{serial}" '
             f'state.restore-props = false node.dont-fallback = true node.dont-reconnect = true }}')
    command = ["pw-record"]
    if target:
        command += ["--target", target]
    return command + ["--raw", "--format", "f32", "--rate", str(RATE), "--channels", "1", "-P", props, "-"]


def list_nodes() -> list[Node]:
    result = subprocess.run(["pw-cli", "ls", "Node"], capture_output=True, text=True, timeout=3)
    return parse_nodes(result.stdout)


class Meters:
    """Keeps a recorder running for each voice that can be heard now, and collects their levels. take() hands the
    levels gathered since the last call; the window calls it twenty times a second. `on_look`, if given, hears at every
    look what was seen: on_look(nodes, dictating, claude_speaking) (the other sounds are ducked from there)."""

    def __init__(self, nodes=list_nodes, spawn=None, spokenly: SpokenlyWatch | None = None, on_look=None):
        self._nodes = nodes
        self._on_look = on_look
        self._spokenly = spokenly or SpokenlyWatch()
        self._person = IDLE
        self._spawn = spawn or (lambda command: subprocess.Popen(command, stdout=subprocess.PIPE,
                                                                 stderr=subprocess.DEVNULL))
        self._lock = threading.Lock()
        self._levels: dict[str, list[float]] = {CLAUDE: [], PERSON: []}
        self._running: dict[str, tuple[str | None, subprocess.Popen]] = {}
        self._serial = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @staticmethod
    def available() -> bool:
        return shutil.which("pw-cli") is not None and shutil.which("pw-record") is not None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._watch, name="meters", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            running, self._running = self._running, {}
        for _, process in running.values():
            _end(process)
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def person_state(self) -> str:
        with self._lock:
            return self._person

    def take(self, voice: str) -> list[float]:
        with self._lock:
            values, self._levels[voice] = self._levels[voice], []
        return values

    def update(self, targets: dict[str, str | None]) -> None:
        """Starts and ends recorders so that exactly the voices in `targets` are measured."""
        with self._lock:
            for voice, (target, process) in list(self._running.items()):
                if process.poll() is not None or voice not in targets or targets[voice] != target:
                    del self._running[voice]
                    _end(process)
            starting = [(voice, target) for voice, target in targets.items() if voice not in self._running]
            for voice, target in starting:
                self._serial += 1
                try:
                    process = self._spawn(recorder_command(voice, target, self._serial))
                except OSError:
                    continue
                self._running[voice] = (target, process)
                threading.Thread(target=self._read, args=(voice, process), name=f"meter-{voice}",
                                 daemon=True).start()

    def tick(self) -> None:
        """One look: what Spokenly does, which streams play, and the recorders to match."""
        holds = self._spokenly.holds_mic()
        nodes = self._nodes()
        targets = wanted(nodes)
        dictating, claude_speaking = holds or PERSON in targets, CLAUDE in targets
        if holds:
            targets.pop(PERSON, None)  # never open a microphone Spokenly keeps to itself
        with self._lock:
            self._person = RECORDING if holds else (MEASURED if PERSON in targets else IDLE)
        self.update(targets)
        if self._on_look is not None:
            try:
                self._on_look(nodes, dictating, claude_speaking)
            except Exception:  # noqa: BLE001 — the graphs go on whatever happens to the other sounds
                log.warning("the other sounds could not be looked after", exc_info=True)

    def _watch(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except (OSError, subprocess.SubprocessError):
                pass
            self._stop.wait(POLL_SECONDS)

    def _read(self, voice: str, process) -> None:
        size = WINDOW * 4
        while True:
            data = process.stdout.read(size)
            if not data or len(data) < 4:
                break
            samples = array.array("f")
            samples.frombytes(data[: len(data) // 4 * 4])
            with self._lock:
                values = self._levels[voice]
                values.append(level(samples))
                del values[:-100]  # nobody took them for five seconds: keep the newest
        process.stdout.close()
        _end(process)


class WindowsMeters:
    """The meters on Windows, with Meters' ways (start, stop, take, person_state, on_look). Claude's voice: the peak
    meter Windows keeps for the voice player's session (winaudio.py), twenty times a second. The person's voice: what
    the console's own dictation hears, handed over with hear() (Windows has no dictation app the console could watch).
    `dictating()` says whether the console's dictation records; the window sets it. `sessions()` stands in for
    Windows' own in tests."""

    STEP_SECONDS = 0.05  # twenty levels a second, as the graphs take them

    def __init__(self, sessions=None, on_look=None, clock=time.monotonic):
        if sessions is None:
            from voice_console import winaudio
            sessions = winaudio.Sessions()
        self._sessions = sessions
        self._on_look = on_look
        self.clock = clock
        self.dictating = lambda: False
        self._lock = threading.Lock()
        self._levels: dict[str, list[float]] = {CLAUDE: [], PERSON: []}
        self._claude: list = []  # the voice player's sessions, as last looked at
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @staticmethod
    def available() -> bool:
        from voice_console import winaudio
        return winaudio.available()

    def start(self) -> None:
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._watch, name="meters", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def person_state(self) -> str:
        return MEASURED if self.dictating() else IDLE

    def take(self, voice: str) -> list[float]:
        with self._lock:
            values, self._levels[voice] = self._levels[voice], []
        return values

    def hear(self, voice: str, value: float) -> None:
        """A level measured elsewhere (the console's dictation, on its own thread)."""
        with self._lock:
            values = self._levels[voice]
            values.append(value)
            del values[:-100]

    def tick(self) -> None:
        """One look: the sessions playing, Claude's among them, and the other sounds looked after from there."""
        sessions = self._sessions()
        claude = [s for s in sessions if s.claude]
        with self._lock:
            self._claude = claude
        speaking = any(s.active for s in claude)
        if self._on_look is not None:
            try:
                self._on_look(sessions, self.dictating(), speaking)
            except Exception:  # noqa: BLE001 — the graphs go on whatever happens to the other sounds
                log.warning("the other sounds could not be looked after", exc_info=True)

    def step(self) -> None:
        """One level of Claude's voice: the loudest of its player's sessions now."""
        from voice_console.winaudio import peak_level
        with self._lock:
            claude = list(self._claude)
        if claude:
            self.hear(CLAUDE, peak_level(max(s.peak() for s in claude)))

    def _watch(self) -> None:
        looked = None
        while not self._stop.is_set():
            now = self.clock()
            try:
                if looked is None or now - looked >= POLL_SECONDS:
                    looked = now
                    self.tick()
                self.step()
            except Exception:  # noqa: BLE001 — Windows' audio said no once: the next look tries again
                log.debug("a look at the sounds failed", exc_info=True)
            self._stop.wait(self.STEP_SECONDS)


def _end(process) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
