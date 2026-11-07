"""What Spokenly heard: its history, where it keeps each dictation as a JSON file (<home>/.local/share/Spokenly/
History/<day>/<id>.json, the same place the voice bridge reads), with the words and the mode they were made in. No Qt
here.

The person's rule (2026-11-04): Spokenly's "Claude" mode (his Alt+Win, saved to the history only) is for Claude alone,
wherever the chat is and with no chat open; its other modes (his Ctrl+Win) type where the cursor is, into the chat or
an email or any document. The voice bridge sends the Claude mode's words to the chat on air; the console looks too,
for what reached no chat:
- words of the Claude mode while no chat was on air (the bridge drops those): the console puts a chat on air, opening
  it in the Claude app if it must, and sends them (window.py);
- words of another mode that no chat received: typed where nothing takes words (measured 2026-11-04: twice that day
  Ctrl+Win was pressed for Alt+Win, the keys side by side, and the words went nowhere). The console offers to send
  them to Claude, quietly; they may well have gone into an email.

Only what is said after the console started counts. Spokenly does not say where it typed (paste_destination is null
in every dictation on Linux, 2026-11-02 to 11-04), so whether words reached a chat is read from the chats themselves:
a chat the person wrote or spoke to after them (sessions.Chat.last_used)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

CLAUDE_MODE_NAME = "claude"  # as the bridge finds it: the mode named so, whatever the case
DAY_FOLDERS = 2  # the newest day folders: a dictation around midnight is still found
PARSE_TRIES = 3  # a file met while Spokenly writes it is read again, this many times at most


def history_folder() -> Path:
    """VOICE_CONSOLE_SPOKENLY_HISTORY when set (tests), else where Spokenly keeps it."""
    configured = os.environ.get("VOICE_CONSOLE_SPOKENLY_HISTORY")
    return Path(configured) if configured else Path.home() / ".local" / "share" / "Spokenly" / "History"


def settings_file() -> Path:
    configured = os.environ.get("VOICE_CONSOLE_SPOKENLY_SETTINGS")
    return Path(configured) if configured else \
        Path.home() / ".local" / "share" / "app.spokenly.linux" / "settings.json"


@dataclass(frozen=True)
class Heard:
    moment: float  # when Spokenly wrote it down, seconds since the epoch
    text: str
    for_claude: bool  # made in the Claude mode


@dataclass(frozen=True)
class Lost:
    """Words of another mode that no chat received, offered to Claude until `until` (the console's clock)."""
    text: str
    moment: float  # when Spokenly wrote them down, seconds since the epoch
    keys: str | None  # the Claude mode's own keys, for people
    until: float


def claude_mode(text: str) -> tuple[str, str | None] | None:
    """Spokenly's mode named "Claude", from its settings: its id and its keys as Spokenly writes them
    ("alt_left+super_left"); None when there is none."""
    data = json.loads(text)
    items = (((data.get("modes.v2") or {}).get("envelope") or {}).get("items")) if isinstance(data, dict) else None
    for item in items if isinstance(items, list) else []:
        mode = item.get("value") if isinstance(item, dict) else None
        if not isinstance(mode, dict) or not isinstance(mode.get("id"), str) or not isinstance(mode.get("name"), str):
            continue
        if mode["name"].strip().lower() == CLAUDE_MODE_NAME:
            shortcuts = mode.get("shortcutsTauri")
            shortcut = shortcuts[0] if isinstance(shortcuts, list) and shortcuts else mode.get("shortcutWindows")
            keys = shortcut.get("keys") if isinstance(shortcut, dict) else None
            return mode["id"], keys if isinstance(keys, str) and keys else None
    return None


KEY_WORDS = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "super": "Super", "win": "Super",
             "meta": "Super", "cmd": "Super", "space": "Space"}


def keys_for_people(keys: str) -> str:
    """Spokenly's way of writing keys, as people read them: "alt_left+super_left" is "Left Alt + Left Super" (as the
    bridge says it)."""
    named = []
    for key in keys.split("+"):
        base, _, side = key.strip().lower().partition("_")
        word = KEY_WORDS.get(base, base.capitalize())
        named.append(f"{side.capitalize()} {word}" if side in ("left", "right") else word)
    return " + ".join(named)


class History:
    """The dictations Spokenly writes down from now on. `root`, `settings`: its history folder and settings file."""

    def __init__(self, root: Path | None = None, settings: Path | None = None, clock=time.time):
        self.root = root if root is not None else history_folder()
        self.settings = settings if settings is not None else settings_file()
        self.since = clock()
        self._seen: set[str] = set()
        self._tries: dict[str, int] = {}
        self._settings_stamp: tuple[int, int] | None = None
        self.mode: str | None = None  # the Claude mode's id, while there is one
        self.keys: str | None = None  # and its keys, for people ("Left Alt + Left Super")

    def uses_claude_mode(self) -> bool:
        """Whether Spokenly has a Claude mode: the person talks to Claude through it."""
        self._read_mode()
        return self.mode is not None

    def new(self) -> list[Heard]:
        """The dictations written down since the last look, oldest first."""
        self._read_mode()
        try:
            days = sorted(entry.name for entry in os.scandir(self.root) if entry.is_dir())[-DAY_FOLDERS:]
        except OSError:
            return []
        found: list[Heard] = []
        for day in days:
            try:
                files = [entry for entry in os.scandir(self.root / day)
                         if entry.name.endswith(".json") and entry.path not in self._seen]
            except OSError:
                continue
            for entry in files:
                try:
                    moment = entry.stat().st_mtime
                except OSError:
                    continue
                if moment < self.since:
                    self._seen.add(entry.path)
                    continue
                heard = self._read(Path(entry.path), moment)
                if heard is not None:
                    found.append(heard)
        return sorted(found, key=lambda h: h.moment)

    def _read(self, path: Path, moment: float) -> Heard | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            tries = self._tries.get(str(path), 0) + 1
            self._tries[str(path)] = tries
            if tries >= PARSE_TRIES:
                self._seen.add(str(path))
            return None
        self._seen.add(str(path))
        self._tries.pop(str(path), None)
        content = data.get("content") if isinstance(data, dict) else None
        dictation = content.get("dictation") if isinstance(content, dict) else None
        success = dictation.get("success") if isinstance(dictation, dict) else None
        if not isinstance(success, dict):
            return None
        text = success.get("ai_result_text") or success.get("transcription_text") or ""
        text = text.strip() if isinstance(text, str) else ""
        if not text:
            return None
        return Heard(moment, text, self.mode is not None and success.get("mode_id") == self.mode)

    def _read_mode(self) -> None:
        """The Claude mode, read again whenever Spokenly's settings change (a mode made, renamed or removed)."""
        try:
            info = os.stat(self.settings)
        except OSError:
            self._settings_stamp, self.mode, self.keys = None, None, None
            return
        stamp = (info.st_size, info.st_mtime_ns)
        if stamp == self._settings_stamp:
            return
        try:
            found = claude_mode(self.settings.read_text(encoding="utf-8"))
        except (OSError, ValueError, AttributeError):
            return  # being rewritten: read again at the next look; the mode read last time stands
        self._settings_stamp = stamp
        self.mode = found[0] if found is not None else None
        self.keys = keys_for_people(found[1]) if found is not None and found[1] else None
