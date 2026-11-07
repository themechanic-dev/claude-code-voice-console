"""Dictation inside the console, for whoever has no dictation app: the person's voice from the microphone they chose
(the computer's default one unless they did), written out by Google's free speech recognition (the one the Chrome browser used: no account, no key of
the person's own), to be sent to the chat on air as their words. No Qt here.

Recording: pw-record (PipeWire), 16 kHz mono, its stream named DICTATION_STREAM, so the mouth falls silent and the other
sounds are lowered while it records, as they are for Spokenly (levels.py, voice/mouth.cjs). The recognition takes
about a minute of speech at a time: the recording is cut at the person's pauses into pieces of under a minute, and
each piece is written out as soon as it is cut, while the person goes on; the pieces' words are joined in order.
A piece without speech in it is not sent at all.

Google may close this recognition one day without a word: the person then hears that it could not be reached.

Settings: dictation.json in the console's settings folder, {"on": bool, "language": "el-GR", "hold": bool,
"keyChosen": bool, "keyId": str, "microphone": str | null}: "keyChosen" and "keyId" say a key was chosen, and under
which id the desktop keeps it (shortcut.py), so it is asked for again when the console starts; "microphone" is the
microphone's name in PipeWire (levels.microphones), null for the default one. The wake word (wake.py) starts a
dictation on this microphone too."""

from __future__ import annotations

import array
import http.client
import json
import locale
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from voice_console import tls
from voice_console.levels import OWN_DICTATION, level

RATE = 16000
FRAME = RATE // 10  # samples in one look at the level: 100 ms
FRAME_BYTES = FRAME * 2
SPEECH_LEVEL = 0.3  # louder than this (-42 dB) is speech
PIECE_LEAST = 12.0  # seconds: a pause cuts a piece no shorter than this
PIECE_MOST = 50.0  # and a piece is cut here whatever is said: the recognition takes about a minute at most
PAUSE_SECONDS = 0.5  # a pause this long is a place to cut
END_SILENCE = 3.0  # in press-to-start mode, this long a silence after speech ends the dictation (the person's
# choice, 2026-11-02: time to think before going on)
MOST_SECONDS = 300.0  # a dictation ends after five minutes, whatever happens
DICTATION_STREAM = OWN_DICTATION
SETTINGS_FILE = "dictation.json"
LANGUAGES = [("el-GR", "Ελληνικά"), ("en-US", "English (US)"), ("en-GB", "English (UK)"), ("de-DE", "Deutsch"),
             ("fr-FR", "Français"), ("es-ES", "Español"), ("it-IT", "Italiano"), ("pt-PT", "Português"),
             ("nl-NL", "Nederlands"), ("pl-PL", "Polski"), ("tr-TR", "Türkçe"), ("ru-RU", "Русский")]
RECOGNIZE_HOST = "www.google.com"
RECOGNIZE_PATH = "/speech-api/v2/recognize"
RECOGNIZE_KEY = "AIzaSyBOti4mM-6x9WDnZIjIeyEU21OpBXqWBgw"  # the Chromium browser's own, as it shipped
RECOGNIZE_SECONDS = 20
# Each address of the recognition gets this long to answer before the next is tried, IPv4 ones first. Measured
# 2026-11-01: this home's IPv6 never reaches Google, and Python tried its eight IPv6 addresses first, 20 s each.
CONNECT_SECONDS = 4

log = logging.getLogger(__name__)


class RecognitionError(Exception):
    """The recognition could not be reached, or did not answer as it should, in words for the person."""


def system_language() -> str:
    """The computer's language as a recognition language ("el-GR"); English (US) when it says nothing usable."""
    for name in (os.environ.get("LC_ALL"), os.environ.get("LC_MESSAGES"), os.environ.get("LANG"),
                 locale.getlocale()[0]):
        if name and name not in ("C", "POSIX") and not name.startswith("C."):
            code = name.split(".")[0].replace("_", "-")
            for known, _ in LANGUAGES:
                if known.lower() == code.lower():
                    return known
            for known, _ in LANGUAGES:
                if known.split("-")[0] == code.split("-")[0].lower():
                    return known
    return "en-US"


# The desktop portal's id for the key ("dictate-1730000000"), or on Windows the key itself ("Ctrl+Alt+D", "Meta+F9").
KEY_ID = re.compile(r"^[A-Za-z0-9_+-]{1,64}$")


def read_settings(folder: Path) -> dict:
    """{"on", "language", "hold", "keyChosen", "keyId", "microphone"}: off, the computer's language, hold-to-talk,
    no key and the default microphone until set."""
    try:
        data = json.loads((folder / SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    language = data.get("language")
    key_id = data.get("keyId")
    return {"on": data.get("on") is True,
            "language": language if language in dict(LANGUAGES) else system_language(),
            "hold": data.get("hold") is not False,
            "keyChosen": data.get("keyChosen") is True,
            "keyId": key_id if isinstance(key_id, str) and KEY_ID.match(key_id) else None,
            "microphone": microphone_name(data.get("microphone"))}


def microphone_name(value) -> str | None:
    """A microphone's name in PipeWire as a setting keeps it; None (the default microphone) for anything else."""
    return value if isinstance(value, str) and 0 < len(value) <= 300 and value.isprintable() else None


def write_settings(folder: Path, **changes) -> dict:
    """Changes some settings and keeps the rest, the file written whole or not at all."""
    data = read_settings(folder)
    data.update(changes)
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{SETTINGS_FILE}.{os.getpid()}.tmp"
    temporary.write_text(json.dumps(data), encoding="utf-8")
    os.replace(temporary, folder / SETTINGS_FILE)
    return data


def open_connection(host: str, port: int, seconds: float = CONNECT_SECONDS) -> socket.socket:
    """A connection to the first of a host's addresses that answers within `seconds`, IPv4 ones first: a network
    whose IPv6 goes nowhere costs a few seconds at most, not minutes."""
    error: OSError | None = None
    addresses = sorted(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM),
                       key=lambda address: address[0] != socket.AF_INET)
    for family, kind, protocol, _, address in addresses:
        sock = socket.socket(family, kind, protocol)
        sock.settimeout(seconds)
        try:
            sock.connect(address)
            return sock
        except OSError as e:
            sock.close()
            error = e
    raise error or OSError(f"{host} has no address")


class _Recognition(http.client.HTTPSConnection):
    """HTTPS to the recognition, connected by open_connection."""

    def connect(self) -> None:
        sock = open_connection(self.host, self.port)
        sock.settimeout(self.timeout)
        self.sock = tls.client_context().wrap_socket(sock, server_hostname=self.host)


def google_recognize(pcm: bytes, language: str) -> str:
    """The words in some speech (16 kHz mono 16-bit), as Google writes them out; "" when it heard none."""
    connection = _Recognition(RECOGNIZE_HOST, timeout=RECOGNIZE_SECONDS)
    try:
        path = f"{RECOGNIZE_PATH}?client=chromium&lang={language}&key={RECOGNIZE_KEY}&output=json"
        connection.request("POST", path, body=pcm, headers={"Content-Type": f"audio/l16; rate={RATE}",
                                                             "User-Agent": "Mozilla/5.0 Voice Console"})
        answer = connection.getresponse()
        status, text = answer.status, answer.read().decode("utf-8", "replace")
    except (OSError, http.client.HTTPException) as error:
        raise RecognitionError("Google's speech recognition could not be reached. Is the internet up?") from error
    finally:
        connection.close()
    if status != 200:
        raise RecognitionError(f"Google's speech recognition said no (HTTP {status}).")
    return best_transcript(text)


def best_transcript(text: str) -> str:
    """The first alternative of the final result in what the recognition answered (one JSON object a line)."""
    for line in text.splitlines():
        try:
            results = json.loads(line).get("result") or []
        except (ValueError, AttributeError):
            continue
        for result in results:
            alternatives = (result.get("alternative") or []) if isinstance(result, dict) else []
            if alternatives and isinstance(alternatives[0], dict):
                words = alternatives[0].get("transcript")
                if isinstance(words, str) and words.strip():
                    return words.strip()
    return ""


def recorder_command(target: str | None = None) -> list[str]:
    """pw-record on `target` (a microphone's name in PipeWire), or on the default microphone. A target that is not
    there falls back to the default one. Windows: the console's own recorder (capture.py), the same sound out."""
    if sys.platform.startswith("win"):
        from voice_console import capture
        return capture.command(target, RATE)
    props = (f'{{ application.name = "{DICTATION_STREAM}" node.name = "voice-console-dictation" '
             'state.restore-props = false node.dont-reconnect = true }')
    command = ["pw-record"] + (["--target", target] if target else [])
    return command + ["--raw", "--format", "s16", "--rate", str(RATE), "--channels", "1", "-P", props, "-"]


def available() -> bool:
    if sys.platform.startswith("win"):
        from voice_console import capture
        return capture.available()
    return shutil.which("pw-record") is not None


class Dictation:
    """One dictation at a time: start() records, stop() ends it; the words come once, to on_done(text, problem), with
    problem None when all went well. While it records, on_level(level) hears the voice's loudness ten times a second.
    `hold`: the key is held while talking, and only stop() ends it; otherwise a silence of END_SILENCE after the
    person spoke ends it too, and with `wait_for_speech` so does that long a wait with no speech at all (the wake word:
    a wake nobody meant records nothing). Nothing in the first `ignore_first` seconds counts as speech (the wake word's
    beep, still in the room a moment after it played). Callbacks come on the dictation's own threads."""

    def __init__(self, on_done, on_level=None, recognize=google_recognize, spawn=None):
        self.on_done = on_done
        self.on_level = on_level
        self.recognize = recognize
        self._spawn = spawn or (lambda command: subprocess.Popen(command, stdout=subprocess.PIPE,
                                                                 stderr=subprocess.DEVNULL))
        self._lock = threading.Lock()
        self._process = None
        self._thread: threading.Thread | None = None

    @property
    def recording(self) -> bool:
        with self._lock:
            return self._process is not None

    def start(self, language: str, hold: bool = True, microphone: str | None = None,
              wait_for_speech: float | None = None, ignore_first: float = 0.0) -> str | None:
        """Starts recording on `microphone` (its name in PipeWire; None: the default one); None, or why it could
        not."""
        with self._lock:
            if self._process is not None:
                return None
            try:
                process = self._spawn(recorder_command(microphone))
            except OSError as error:
                return f"The microphone could not be opened: {error.strerror or error}"
            self._process = process
        self._thread = threading.Thread(target=self._record,
                                        args=(process, language, hold, wait_for_speech, ignore_first),
                                        name="dictation", daemon=True)
        self._thread.start()
        return None

    def stop(self) -> None:
        """Ends the recording; what was said is written out and comes to on_done."""
        with self._lock:
            process = self._process
        if process is not None:
            _end(process)

    def _record(self, process, language: str, hold: bool, wait_for_speech: float | None = None,
                ignore_first: float = 0.0) -> None:
        pieces = ThreadPoolExecutor(max_workers=1, thread_name_prefix="recognize")  # in order, one at a time
        futures = []
        piece = bytearray()
        loudest = 0.0
        spoke_in_piece = False
        spoke = False
        quiet = 0.0
        total = 0.0
        try:
            while True:
                data = process.stdout.read(FRAME_BYTES)
                if not data or len(data) < 2:
                    break
                samples = array.array("h")
                samples.frombytes(data[: len(data) // 2 * 2])
                loud = level(array.array("f", (s / 32768 for s in samples)))
                loudest = max(loudest, loud)
                if self.on_level is not None:
                    self.on_level(loud)
                seconds = len(samples) / RATE
                total += seconds
                piece += data[: len(data) // 2 * 2]
                if loud > SPEECH_LEVEL and total > ignore_first:
                    spoke = spoke_in_piece = True
                    quiet = 0.0
                else:
                    quiet += seconds
                length = len(piece) / 2 / RATE
                if (quiet >= PAUSE_SECONDS and length >= PIECE_LEAST) or length >= PIECE_MOST:
                    if spoke_in_piece:
                        futures.append(pieces.submit(self.recognize, bytes(piece), language))
                    piece, spoke_in_piece = bytearray(), False
                if (not hold and spoke and quiet >= END_SILENCE) or total >= MOST_SECONDS:
                    break
                if wait_for_speech is not None and not spoke and total >= wait_for_speech:
                    break
        finally:
            _end(process)
            with self._lock:
                self._process = None
        if spoke_in_piece:
            futures.append(pieces.submit(self.recognize, bytes(piece), language))
        log.info("dictation: %.1f s recorded, loudest %.2f, %d piece(s) to write out", total, loudest, len(futures))
        words, problem = [], None
        for future in futures:
            try:
                text = future.result()
            except RecognitionError as error:
                problem = str(error)
                continue
            except Exception as error:  # noqa: BLE001 — the person hears it, whatever it is
                log.warning("a piece of a dictation could not be written out", exc_info=True)
                problem = f"The speech could not be written out: {error}"
                continue
            if text:
                words.append(text)
        pieces.shutdown()
        self.on_done(" ".join(words), problem)


def _end(process) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
