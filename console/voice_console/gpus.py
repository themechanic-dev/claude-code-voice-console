"""The computer's graphics cards, for the full screen's video: Settings lists them ("Video card"), and the scene decodes
its video on the one chosen (decoder.py). "Automatic" lets the system choose.

Cards are listed by their makers' own tools: NVIDIA's (nvidia-smi), which names each card by an id that stays the same
whatever order the system counts them in (the order differs between tools: on a computer with two NVIDIA cards,
nvidia-smi's first can be CUDA's second). A card that drives no screen does the decoding without taking anything from
the one the screens hang on. Other makers' cards are not listed yet: there, "Automatic" decodes where the system
chooses. The choice is kept with the full screen's other settings (scene.py). No Qt here."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass

AUTOMATIC = "auto"


@dataclass(frozen=True)
class Card:
    key: str  # what the setting keeps: "nvidia:<the card's own id>"
    name: str
    screens: bool  # drives a screen now

    @property
    def nvidia_id(self) -> str | None:
        return self.key.split(":", 1)[1] if self.key.startswith("nvidia:") else None

    def describe(self) -> str:
        return f"{self.name} ({'drives the screens' if self.screens else 'no screen on it'})"


def cards(run=subprocess.run) -> list[Card]:
    """The graphics cards found; none when no maker's tool answers."""
    if run is subprocess.run and shutil.which("nvidia-smi") is None:
        return []
    try:
        result = run(["nvidia-smi", "--query-gpu=uuid,name,display_active", "--format=csv,noheader"],
                     capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    found = []
    for line in result.stdout.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) >= 3 and parts[0].startswith("GPU-"):
            found.append(Card(f"nvidia:{parts[0]}", parts[1], parts[2].lower() == "enabled"))
    return found

