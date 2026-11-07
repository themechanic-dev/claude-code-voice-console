"""The wake word: the console listens on a microphone of the person's choosing for "Hey Jarvis" and, when it hears it,
beeps and starts a dictation on the dictation's own microphone (dictation_ui.py), which goes to the chat on air. The
phrase is openWakeWord's ready model (0.5.1), which needs no training. Everything is heard and recognised on this
computer: the sound is never kept, written or sent anywhere, and only scores between 0 and 1 are looked at.

The listening: pw-record, 16 kHz mono, in steps of 80 ms through three small models (wake_models/): a mel spectrogram
of the newest sound, an embedding of the last 76 mel frames, and the phrase's own model over the last 16 embeddings
(1.28 s). A score at or above the sensitivity's threshold wakes it. It does not wake while the person dictates (with
Spokenly or the console's own dictation), while Claude's voice plays and QUIET_AFTER_VOICE after it, nor in the
REFRACTORY after a wake: measured 2026-11-02, every false wake came while the person was talking to Claude. Measured
too: about 6 % of one core, 100 MB.

The chosen microphone is kept by PipeWire's name for it. Missing (unplugged), the default microphone is listened to
instead, and the chosen one again as soon as it is back.

Settings: wake.json in the console's settings folder, {"on": bool, "microphone": str | null (null: the dictation's
microphone), "sensitivity": "low" | "normal" | "high"}. No Qt here."""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

from voice_console.dictation import microphone_name
from voice_console.levels import microphones

RATE = 16000
CHUNK = 1280  # 80 ms, the step the models were trained on
MEL_WINDOW = 76  # mel frames one embedding reads
MEL_STEP = 8  # mel frames per 80 ms
FEATURES = 16  # embeddings the phrase's model reads
WARM_UP = 5  # steps after the start whose scores mean nothing yet
MODELS = Path(__file__).with_name("wake_models")
PHRASE_MODEL = "hey_jarvis_v0.1.onnx"
PHRASE = "Hey Jarvis"
SETTINGS_FILE = "wake.json"
# Scores the phrase wakes at, by sensitivity. Measured 2026-11-02 (a Greek speaker, the camera's microphone at 2-3 m):
# the person saying it scored 0.32-0.50, an English voice 0.99; with the pauses above, nothing else reached 0.3.
THRESHOLDS = {"low": 0.45, "normal": 0.3, "high": 0.2}
QUIET_AFTER_VOICE = 1.5  # seconds after Claude's voice stops in which the phrase does not wake
REFRACTORY = 2.0  # seconds after a wake in which it does not wake again
LOOK_FOR_MICROPHONE = 5.0  # seconds between looks for a chosen microphone that is missing
RESTART_SECONDS = 2.0  # a recorder that ended is started again after this
STREAM = "Voice Console wake word"

log = logging.getLogger(__name__)


def available() -> bool:
    """Whether this computer can listen for the phrase: PipeWire's recorder, the models and their runtime."""
    if sys.platform.startswith("win"):
        from voice_console import capture
        if not capture.available():
            return False
    elif shutil.which("pw-record") is None:
        return False
    if not (MODELS / PHRASE_MODEL).exists():
        return False
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def read_settings(folder: Path) -> dict:
    """{"on", "microphone", "sensitivity"}: off, the dictation's microphone and normal until set."""
    try:
        data = json.loads((folder / SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    sensitivity = data.get("sensitivity")
    return {"on": data.get("on") is True, "microphone": microphone_name(data.get("microphone")),
            "sensitivity": sensitivity if sensitivity in THRESHOLDS else "normal"}


def write_settings(folder: Path, **changes) -> dict:
    """Changes some settings and keeps the rest, the file written whole or not at all."""
    data = read_settings(folder)
    data.update(changes)
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{SETTINGS_FILE}.{os.getpid()}.tmp"
    temporary.write_text(json.dumps(data), encoding="utf-8")
    os.replace(temporary, folder / SETTINGS_FILE)
    return data


class Detector:
    """openWakeWord's three steps, without its package: 80 ms of sound in, the phrase's score (0..1) out."""

    def __init__(self, models: Path = MODELS):
        import numpy
        import onnxruntime
        self.np = numpy
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1

        def load(name: str):
            return onnxruntime.InferenceSession(str(models / name), sess_options=options,
                                                providers=["CPUExecutionProvider"])

        self.mel = load("melspectrogram.onnx")
        self.embedding = load("embedding_model.onnx")
        self.phrase = load(PHRASE_MODEL)
        self.phrase_input = self.phrase.get_inputs()[0].name
        self.reset()

    def reset(self) -> None:
        """As at the start: no sound yet, a few seconds of quiet noise for the embeddings to begin from."""
        np = self.np
        self.raw = np.zeros(0, dtype=np.int16)
        self.mels = np.ones((MEL_WINDOW, 32), dtype=np.float32)
        noise = np.random.default_rng(0).integers(-1000, 1000, RATE * 4).astype(np.int16)
        mels = self._mel(noise)
        windows = [mels[i:i + MEL_WINDOW] for i in range(0, mels.shape[0] - MEL_WINDOW + 1, MEL_STEP)]
        self.features = self.embedding.run(None, {"input_1": np.array(windows, dtype=np.float32)[:, :, :, None]}
                                           )[0].reshape(-1, 96)
        self.steps = 0

    def _mel(self, samples):
        np = self.np
        out = self.mel.run(None, {"input": samples.astype(np.float32)[None, :]})[0]
        return (np.squeeze(out) / 10 + 2).reshape(-1, 32).astype(np.float32)

    def step(self, data: bytes) -> float:
        """One 80 ms piece (16-bit samples) in; the phrase's score now out."""
        np = self.np
        chunk = np.frombuffer(data, dtype="<i2")
        self.raw = np.concatenate((self.raw, chunk))[-RATE * 10:]
        self.mels = np.vstack((self.mels, self._mel(self.raw[-(CHUNK + 160 * 3):])))[-970:]
        window = self.mels[-MEL_WINDOW:][None, :, :, None]
        embedded = self.embedding.run(None, {"input_1": window})[0].reshape(1, 96)
        self.features = np.vstack((self.features, embedded))[-120:]
        self.steps += 1
        score = self.phrase.run(None, {self.phrase_input: self.features[-FEATURES:][None, :, :].astype(np.float32)})[0]
        return 0.0 if self.steps < WARM_UP else float(score.reshape(-1)[0])


def recorder_command(target: str | None) -> list[str]:
    if sys.platform.startswith("win"):  # the console's own recorder (capture.py), the same sound out
        from voice_console import capture
        return capture.command(target, RATE)
    props = (f'{{ application.name = "{STREAM}" node.name = "voice-console-wake" state.restore-props = false '
             'node.dont-reconnect = true }')
    command = ["pw-record"] + (["--target", target] if target else [])
    return command + ["--raw", "--format", "s16", "--rate", str(RATE), "--channels", "1", "-P", props, "-"]


class WakeListener:
    """Listens on a microphone in a thread of its own while started; on_wake() is called on that thread. `look()`
    hears from the meters, a few times a second, whether the person dictates and whether Claude's voice plays.
    `detector()`, `spawn()`, `microphones()` and `clock()` stand in for the real ones in tests."""

    def __init__(self, on_wake, detector=Detector, spawn=None, list_microphones=microphones, clock=time.monotonic):
        self.on_wake = on_wake
        self._make_detector = detector
        self._spawn = spawn or (lambda command: subprocess.Popen(command, stdout=subprocess.PIPE,
                                                                 stderr=subprocess.DEVNULL))
        self._microphones = list_microphones
        self.clock = clock
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._process = None
        self._wanted: str | None = None  # the chosen microphone; None: the default one
        self._listening_on: str | None = None  # where it listens now
        self._threshold = THRESHOLDS["normal"]
        self._dictating = False
        self._deaf_until = 0.0
        self.problem: str | None = None
        self.missing = False  # the chosen microphone is not there: the default one is listened to

    # Settings

    def start(self, microphone: str | None, sensitivity: str) -> None:
        """Listens on `microphone` (None: the default one) at that sensitivity; again on another if already started."""
        with self._lock:
            self._threshold = THRESHOLDS.get(sensitivity, THRESHOLDS["normal"])
            changed = microphone != self._wanted
            self._wanted = microphone
        if self._thread is not None and self._thread.is_alive():
            if changed:
                self._end_recorder()  # the loop starts it again on the new one
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wake-word", daemon=True)
        self._thread.start()

    def set_sensitivity(self, sensitivity: str) -> None:
        with self._lock:
            self._threshold = THRESHOLDS.get(sensitivity, THRESHOLDS["normal"])

    def stop(self) -> None:
        self._stop.set()
        self._end_recorder()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=3)
        self._thread = None
        with self._lock:
            self._listening_on = None

    @property
    def listening(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and self.problem is None

    def listening_on(self) -> str | None:
        with self._lock:
            return self._listening_on

    # What the meters see

    def look(self, dictating: bool, claude_speaking: bool) -> None:
        with self._lock:
            self._dictating = dictating
            if claude_speaking:
                self._deaf_until = max(self._deaf_until, self.clock() + QUIET_AFTER_VOICE)

    def deaf(self) -> bool:
        with self._lock:
            return self._dictating or self.clock() < self._deaf_until

    # The listening

    def _target(self) -> str | None:
        """The chosen microphone when it is there; else the default one (None), and `missing` says so."""
        wanted = self._wanted
        if wanted is None:
            self.missing = False
            return None
        present = any(m.name == wanted for m in self._microphones())
        self.missing = not present
        return wanted if present else None

    def _run(self) -> None:
        try:
            detector = self._make_detector()
        except Exception as error:  # noqa: BLE001 — Settings says why, the console goes on
            log.warning("the wake word could not start", exc_info=True)
            self.problem = f"The wake word could not start: {error}"
            return
        self.problem = None
        while not self._stop.is_set():
            target = self._target()
            try:
                process = self._spawn(recorder_command(target))
            except OSError as error:
                self.problem = f"The microphone could not be opened: {error.strerror or error}"
                self._stop.wait(RESTART_SECONDS)
                continue
            with self._lock:
                self._process = process
                self._listening_on = target
            detector.reset()
            log.info("wake word: listening on %s", target or "the default microphone")
            self._listen(process, detector, target)
            with self._lock:
                if self._process is process:
                    self._process = None
            _finish(process)
            if not self._stop.is_set():
                self._stop.wait(RESTART_SECONDS if self._wanted == target else 0.1)

    def _listen(self, process, detector, target: str | None) -> None:
        need = CHUNK * 2
        looked = self.clock()
        while not self._stop.is_set():
            data = process.stdout.read(need)
            if not data or len(data) < need:
                return
            score = detector.step(data)
            now = self.clock()
            if score >= self._threshold and not self.deaf():
                with self._lock:
                    self._deaf_until = max(self._deaf_until, now + REFRACTORY)
                log.info("wake word heard (score %.2f)", score)
                try:
                    self.on_wake()
                except Exception:  # noqa: BLE001 — the listening goes on whatever the wake does
                    log.warning("the wake word's action failed", exc_info=True)
            if self.missing and now - looked >= LOOK_FOR_MICROPHONE:
                looked = now
                if any(m.name == self._wanted for m in self._microphones()):
                    return  # the chosen microphone is back: listened to again

    def _end_recorder(self) -> None:
        """Ends the recorder from any thread; the listening thread then lets go of it (_finish)."""
        with self._lock:
            process = self._process
        if process is not None and process.poll() is None:
            process.terminate()


def _finish(process) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    if process.stdout is not None:
        process.stdout.close()


def beep_file(folder: Path) -> Path:
    """A short, soft tone (made once): the phrase was heard, talk now."""
    path = folder / "wake-beep.wav"
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        rate, seconds, pitch = 22050, 0.16, 880.0
        frames = bytearray()
        count = int(rate * seconds)
        for i in range(count):
            t = i / rate
            fade = min(1.0, t / 0.01, (seconds - t) / 0.02)
            frames += struct.pack("<h", int(math.sin(2 * math.pi * pitch * t) * 0.3 * fade * 32767))
        temporary = path.with_name(path.name + ".tmp")
        with wave.open(str(temporary), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(bytes(frames))
        os.replace(temporary, path)
    return path


def play_beep(folder: Path):
    """Plays the beep; its player, which ends once it has played (None when it could not start). Windows: Python's
    own winsound, in a program of its own so the beep has an end to wait for, as pw-play's."""
    if sys.platform.startswith("win"):
        try:
            return subprocess.Popen([sys.executable, "-c", "import sys, winsound; winsound.PlaySound(sys.argv[1], "
                                     "winsound.SND_FILENAME)", str(beep_file(folder))],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            log.warning("the wake word's beep could not be played", exc_info=True)
            return None
    try:
        return subprocess.Popen(["pw-play", "-P", f'{{ application.name = "{STREAM}" state.restore-props = false }}',
                                 str(beep_file(folder))], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        log.warning("the wake word's beep could not be played", exc_info=True)
        return None
