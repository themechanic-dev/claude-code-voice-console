"""The mixer's settings, shared with the mouth (the program that reads Claude's messages aloud): mixer.json in the
bridge's state folder. The console writes it; the mouth reads Claude's voice volume from it a few times a second, and
the console's ducking (ducking.py) reads what to do with the other sounds. No Qt here.

    {"claudeVoice": 0-100, "othersWhileClaude": 0-100, "muteOthersWhileTalking": true | false}"""

from __future__ import annotations

import json
import os
from pathlib import Path

MIXER_FILE = "mixer.json"
DEFAULT_PERCENT = 100
DEFAULT_OTHERS_PERCENT = 33  # other sounds while Claude speaks: a third, as a volume slider shows it
DEFAULT_MUTE_OTHERS = True


def read_mixer(folder: Path) -> dict:
    """Everything in the file; nothing when it is missing or cannot be read."""
    try:
        data = json.loads((folder / MIXER_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _percent(value, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return max(0, min(100, round(value)))


def read_voice_percent(folder: Path) -> int:
    """The volume of Claude's voice, 0-100 %; 100 when nothing was set yet or the file cannot be read."""
    return _percent(read_mixer(folder).get("claudeVoice"), DEFAULT_PERCENT)


def read_others_percent(folder: Path) -> int:
    """How loud the other sounds stay while Claude speaks, 0-100 % of their own volume (100: not lowered)."""
    return _percent(read_mixer(folder).get("othersWhileClaude"), DEFAULT_OTHERS_PERCENT)


def read_mute_others(folder: Path) -> bool:
    """Whether the other sounds fall silent while the person talks to Spokenly."""
    value = read_mixer(folder).get("muteOthersWhileTalking")
    return value if isinstance(value, bool) else DEFAULT_MUTE_OTHERS


def write_mixer(folder: Path, **changes) -> None:
    """Changes some settings and keeps the rest, writing the file whole or not at all: the mouth never reads half a
    file."""
    folder.mkdir(parents=True, exist_ok=True)
    data = read_mixer(folder)
    data.update(changes)
    target = folder / MIXER_FILE
    temporary = folder / f".{MIXER_FILE}.{os.getpid()}.tmp"
    temporary.write_text(json.dumps(data), encoding="utf-8")
    os.replace(temporary, target)


def write_voice_percent(folder: Path, percent: int) -> None:
    write_mixer(folder, claudeVoice=max(0, min(100, int(percent))))
