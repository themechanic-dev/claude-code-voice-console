"""The files the person sends Claude: kept on this computer in a folder of their own, <home>/Voice Console/Received/
<date>/, one folder a day, under the name they had (made safe, and made unique), so Claude can open them and the person
can find them again. No Qt here.

A message names its files on lines of their own at its end, "[Attached: <path>]": Claude reads them from there, and
the conversation shows them as pictures and files rather than as those lines (transcript.py).

Files picked in the console's conversation window wait for the person's next voice message: the console lists them in
the voice bridge's state folder (NEXT_FILE), and the bridge, sending the dictation, names them at its end and removes
the list. A file from the phone comes in pieces (phone.py). It is written to <Received>/.incoming/<phone>-<id>.part as
it comes and moved into the day's folder once whole. What came is kept when the connection drops, so the phone carries
on where it was; a file nobody finished within KEEP_SECONDS is removed, and so is the note of a finished one no message
named."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

MAX_FILE = 100 << 20  # bytes of one file
MAX_FILES = 10  # files of one message
ROOM_LEFT = 512 << 20  # a file is refused when the disk would have less than this left after it
KEEP_SECONDS = 3600.0
NAME_LENGTH = 120  # characters of a kept file's name
UPLOAD_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
INCOMING = ".incoming"
NEXT_FILE = "attach-next.json"  # in the bridge's state folder: the files for the next voice message
ATTACHED = re.compile(r"^\[Attached: (.+)\]$")


def received_folder() -> Path:
    """VOICE_CONSOLE_RECEIVED when set (tests), else <home>/Voice Console/Received."""
    configured = os.environ.get("VOICE_CONSOLE_RECEIVED")
    return Path(configured) if configured else Path.home() / "Voice Console" / "Received"


def day_folder(moment: float | None = None, folder: Path | None = None) -> Path:
    """The day's folder of the Received folder (made if needed), for a file kept now."""
    day = (folder if folder is not None else received_folder()) / \
        datetime.fromtimestamp(moment if moment is not None else time.time()).strftime("%Y-%m-%d")
    day.mkdir(parents=True, exist_ok=True)
    return day


def read_next(state: Path) -> list[str]:
    """The files waiting for the next voice message; none when the bridge took them (or nothing was picked)."""
    try:
        paths = json.loads((state / NEXT_FILE).read_text(encoding="utf-8")).get("paths")
    except (OSError, ValueError, AttributeError):
        return []
    return [p for p in paths if isinstance(p, str) and os.path.isabs(p)] if isinstance(paths, list) else []


def write_next(state: Path, paths: list[str]) -> None:
    """Lists the files for the next voice message, all at once; none: the list goes."""
    path = state / NEXT_FILE
    if not paths:
        path.unlink(missing_ok=True)
        return
    state.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps({"v": 1, "paths": paths, "at": int(time.time() * 1000)}, ensure_ascii=False),
                         encoding="utf-8")
    os.replace(temporary, path)


def attached_text(text: str, paths: list[str]) -> str:
    """The message as Claude gets it: the person's words, then a line for each file."""
    lines = "\n".join(f"[Attached: {path}]" for path in paths)
    return f"{text}\n\n{lines}" if text and lines else text or lines


def split_attached(text: str) -> tuple[str, list[str]]:
    """The person's words and the files a message named at its end (attached_text), as they were put together."""
    lines = text.rstrip().split("\n")
    paths: list[str] = []
    while lines:
        found = ATTACHED.match(lines[-1].strip())
        if found is None or not os.path.isabs(found.group(1)):
            break
        paths.insert(0, found.group(1))
        lines.pop()
    if not paths:
        return text, []
    return "\n".join(lines).rstrip(), paths


def safe_name(name) -> str:
    """A file's name as it came, made safe to keep: no folders, no characters a file system or the [Attached: …] line
    would trip on, no leading dots (hidden), not too long (its extension kept)."""
    text = unicodedata.normalize("NFC", str(name or ""))
    text = re.split(r"[/\\]", text)[-1]
    text = "".join(ch for ch in text if ch.isprintable() and ch not in '[]<>:"|?*')
    text = text.strip().lstrip(".").strip()
    if len(text) > NAME_LENGTH:
        stem, dot, extension = text.rpartition(".")
        if dot and 0 < len(extension) <= 10 and stem:
            text = stem[:NAME_LENGTH - len(extension) - 1].rstrip() + "." + extension
        else:
            text = text[:NAME_LENGTH].rstrip()
    return text or "file"


def unique(folder: Path, name: str) -> Path:
    """`name` in `folder`, or "name (2).ext", "name (3).ext"… when it is taken."""
    path = folder / name
    stem, dot, extension = name.rpartition(".")
    if not dot or not stem:
        stem, extension = name, ""
    number = 2
    while path.exists():
        path = folder / (f"{stem} ({number}).{extension}" if extension else f"{stem} ({number})")
        number += 1
    return path


@dataclass
class _Upload:
    name: str
    size: int
    part: Path
    received: int
    touched: float


class Incoming:
    """The files phones are sending, piece by piece, and the ones they finished, until a message names them. Each phone
    has its own: one phone can neither add to nor name another's. Safe to call from any thread."""

    def __init__(self, folder: Path | None = None, clock=time.time):
        self.folder = folder if folder is not None else received_folder()
        self.clock = clock
        self._lock = threading.Lock()
        self._uploads: dict[tuple[str, str], _Upload] = {}
        self._done: dict[tuple[str, str], tuple[Path, int, float]] = {}  # → where it was put, its size, when

    def begin(self, device: str, upload_id, name, size) -> tuple[int, str | None]:
        """A phone starts sending a file, or starts again after the connection dropped. Returns how much of it is here
        already (the phone goes on from there), or why it cannot be taken."""
        if not isinstance(upload_id, str) or not UPLOAD_ID.match(upload_id):
            return 0, "The file could not be named."
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            return 0, "The file is empty."
        if size > MAX_FILE:
            return 0, f"The file is too large: {MAX_FILE >> 20} MB at most."
        key = (device, upload_id)
        with self._lock:
            self._forget_old()
            if key in self._done:
                return size, None  # the phone missed the answer: it is here
            upload = self._uploads.get(key)
            if upload is not None and upload.size == size:
                upload.touched = self.clock()
                return upload.received, None
            if sum(1 for owner, _ in self._uploads if owner == device) >= 2 * MAX_FILES:
                return 0, "Too many files at once. Send the ones on their way first."
            incoming = self.folder / INCOMING
            try:
                incoming.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(incoming).free < size + ROOM_LEFT:
                    return 0, "There is not enough room for it on the computer."
                part = incoming / f"{device}-{upload_id}.part"
                with open(part, "wb"):
                    pass
            except OSError as error:
                return 0, f"The computer could not keep it: {error.strerror or error}"
            self._uploads[key] = _Upload(safe_name(name), size, part, 0, self.clock())
            return 0, None

    def write(self, device: str, upload_id, at, data: bytes) -> tuple[int, Path | None, str | None]:
        """One piece of a file the phone began: kept when it starts where the last one ended. Returns how much of the
        file is here now, where it was put once whole (else None), and why the piece could not be kept (else None). A
        piece from elsewhere in the file is not kept: the phone goes on from what is here."""
        key = (device, upload_id)
        with self._lock:
            done = self._done.get(key)
            if done is not None:
                return done[1], done[0], None
            upload = self._uploads.get(key)
            if upload is None:
                return 0, None, "The computer has no such file on its way. Send it again."
            if at != upload.received or upload.received + len(data) > upload.size:
                return upload.received, None, None
            try:
                with open(upload.part, "ab") as file:
                    file.write(data)
                upload.received += len(data)
                upload.touched = self.clock()
                if upload.received < upload.size:
                    return upload.received, None, None
                path = unique(day_folder(self.clock(), self.folder), upload.name)
                os.replace(upload.part, path)
            except OSError as error:
                self._drop(key)
                return 0, None, f"The computer could not keep it: {error.strerror or error}"
            del self._uploads[key]
            self._done[key] = (path, upload.size, self.clock())
            return upload.size, path, None

    def cancel(self, device: str, upload_id) -> None:
        """The phone let go of a file before it was whole: what came of it is removed."""
        with self._lock:
            self._drop((device, upload_id))

    def finished(self, device: str, upload_ids) -> tuple[list[Path] | None, str | None]:
        """Where the phone's finished files are, for its message to name them; or why not. They stay named until
        KEEP_SECONDS pass, so a message no chat took can be sent again with them."""
        if not isinstance(upload_ids, list) or not all(isinstance(i, str) for i in upload_ids):
            return None, "The files could not be named."
        if len(upload_ids) > MAX_FILES:
            return None, f"Too many files: {MAX_FILES} in one message at most."
        with self._lock:
            found = [self._done.get((device, i)) for i in upload_ids]
        if any(entry is None for entry in found):
            return None, "A file did not reach the computer. Send it again."
        return [path for path, _, _ in found], None

    def _drop(self, key: tuple[str, str]) -> None:
        upload = self._uploads.pop(key, None)
        if upload is not None:
            upload.part.unlink(missing_ok=True)

    def _forget_old(self) -> None:
        """Called with the lock held: what nobody went on with or named for KEEP_SECONDS. A finished file stays where
        it was put; only the note that a message may still name it goes."""
        now = self.clock()
        for key, upload in list(self._uploads.items()):
            if now - upload.touched > KEEP_SECONDS:
                self._drop(key)
        for key, (_, _, at) in list(self._done.items()):
            if now - at > KEEP_SECONDS:
                del self._done[key]

    def clear_incoming(self) -> None:
        """Parts an earlier console left behind: their phones start those files again."""
        try:
            entries = list((self.folder / INCOMING).iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.name.endswith(".part"):
                entry.unlink(missing_ok=True)

