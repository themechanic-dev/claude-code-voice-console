"""The microphones' own volumes, for the mixer: the dictation's microphone, and the wake word's when it is another one.
The volume is the system's own setting for that microphone (the same as the desktop's sound settings show), read and
changed with wpctl; the sound server keeps it, so it stays where the person left it, whoever changed it. No Qt here.

A microphone is named by PipeWire's name for it (levels.microphones), which stays the same; its number in PipeWire,
which wpctl takes, is looked up each time. Windows: its own microphone volumes, by the names Windows gives the
microphones (winaudio.py), the same scale as its sound settings."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from dataclasses import dataclass

from voice_console.levels import list_nodes

_VOLUME = re.compile(r"^Volume:\s*([0-9.]+)(\s*\[MUTED\])?")
_NAME = re.compile(r'^\s*\*?\s*node\.name = "(.*)"\s*$', re.MULTILINE)


@dataclass(frozen=True)
class Level:
    percent: int  # 0-100 on the desktop's own scale (wpctl's)
    muted: bool


def _windows() -> bool:
    return sys.platform.startswith("win")


def available() -> bool:
    if _windows():
        from voice_console import winaudio
        return winaudio.available()
    return shutil.which("wpctl") is not None


def _wpctl(arguments: list[str]) -> str | None:
    """What wpctl printed; None when it failed."""
    try:
        result = subprocess.run(["wpctl", *arguments], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def default_microphone(wpctl=_wpctl) -> str | None:
    """PipeWire's name for the default microphone now; None when there is none."""
    if _windows():
        from voice_console import winaudio
        return winaudio.default_microphone()
    match = _NAME.search(wpctl(["inspect", "@DEFAULT_AUDIO_SOURCE@"]) or "")
    return match.group(1) if match else None


def node_number(name: str, nodes=list_nodes) -> str | None:
    try:
        return next((node.node_id for node in nodes() if node.name == name and node.kind == "Audio/Source"), None)
    except (OSError, subprocess.SubprocessError):
        return None


def read_level(name: str, wpctl=_wpctl, nodes=list_nodes) -> Level | None:
    """The microphone's volume now; None when it is not there."""
    if _windows():
        from voice_console import winaudio
        found = winaudio.microphone_volume(name)
        return Level(*found) if found is not None else None
    number = node_number(name, nodes)
    if number is None:
        return None
    match = _VOLUME.match((wpctl(["get-volume", number]) or "").strip())
    if not match:
        return None
    return Level(max(0, round(float(match.group(1)) * 100)), match.group(2) is not None)


def write_level(name: str, percent: int, wpctl=_wpctl, nodes=list_nodes) -> bool:
    """Sets the microphone's volume (0-100 %); False when it is not there or wpctl said no."""
    if _windows():
        from voice_console import winaudio
        return winaudio.set_microphone_volume(name, percent)
    number = node_number(name, nodes)
    if number is None:
        return False
    return wpctl(["set-volume", number, f"{max(0, min(100, percent)) / 100:.2f}"]) is not None
