"""Where Claude's voice is heard, and the sound on its way to the phone. No Qt here: plain files in, plain values out.

The voice bridge writes heard-from.json in its state folder, {"from": "phone" | "computer", "at"}: where the person last
spoke or wrote from. Claude's voice goes there. For the phone, the mouth (the program that reads Claude's messages
aloud) plays nothing on this computer: it leaves each sentence as a clip file in phone-voice/ (a line of JSON with the
sentence, then the MP3), a .stop file when the voice is to fall silent, and a .finish file when it ends (the air moved
to another chat): the phone then says the sentence it is on to its end and drops the rest. The console sends the clips
to the phone in name order, which is the order they were said in."""

from __future__ import annotations

import json
import os
from pathlib import Path

HEARD_FROM_FILE = "heard-from.json"
VOICE_FOLDER = "phone-voice"
KEEP_SECONDS = 120.0  # a clip no phone took this long is no use any more (the mouth drops it too)
PHONE, COMPUTER = "phone", "computer"
STOP, FINISH = "stop", "finish"  # what the mouth asks of the phone's voice: silence now, or the sentence on to its end


def heard_from(folder: Path) -> str:
    """Where Claude's voice goes now: PHONE, or COMPUTER while nothing (or nothing readable) says otherwise."""
    try:
        value = json.loads((folder / HEARD_FROM_FILE).read_text(encoding="utf-8")).get("from")
    except (OSError, ValueError, AttributeError):
        return COMPUTER
    return PHONE if value == PHONE else COMPUTER


def collect(voice: Path, now: float) -> tuple[str | None, list[Path]]:
    """What the mouth left for the phone since the last look: STOP (fall silent now), FINISH (say the sentence on to its
    end, then nothing more of what was sent) or None, and the clips to send, in order. A stop outweighs a finish. The
    stop and finish files are removed with every clip left before the last of them, and so are clips older than
    KEEP_SECONDS; a clip still being written (its .tmp) is not looked at."""
    try:
        entries = sorted((entry for entry in os.scandir(voice) if entry.is_file()), key=lambda entry: entry.name)
    except OSError:
        return None, []
    ends = [entry for entry in entries if entry.name.endswith((".stop", ".finish"))]
    last_end = Path(ends[-1].name).stem if ends else ""
    signal = STOP if any(entry.name.endswith(".stop") for entry in ends) else FINISH if ends else None
    clips: list[Path] = []
    for entry in entries:
        if entry.name.endswith((".stop", ".finish")):
            _remove(entry.path)
        elif entry.name.endswith(".clip"):
            try:
                old = now - entry.stat().st_mtime > KEEP_SECONDS
            except OSError:
                continue
            if old or Path(entry.name).stem < last_end:
                _remove(entry.path)
            else:
                clips.append(Path(entry.path))
    return signal, clips


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
