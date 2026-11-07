"""What the voice bridge says about the chats. Each running chat session keeps a small JSON file in the bridge's
state folder (sessions/<id>.json), rewritten every few seconds, with the chat's title and folder, whether it holds
the air, and when the person last opened or wrote to it. A file not rewritten for a while belongs to a session that
is gone. No Qt here: plain files in, plain values out."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

# The bridge rewrites its file every 5 s and counts a session gone after 15 s; the same limit here.
ALIVE_SECONDS = 15.0


def state_folder() -> Path:
    """The bridge's state folder: VOICE_BRIDGE_STATE when set, else ~/.local/state/voice-bridge."""
    configured = os.environ.get("VOICE_BRIDGE_STATE")
    return Path(configured) if configured else Path.home() / ".local" / "state" / "voice-bridge"


@dataclass(frozen=True)
class Chat:
    session_id: str
    title: str | None
    folder: str | None
    claims_air: bool | None  # what the bridge says; None from a bridge older than 0.6.0, which does not say
    last_used: float  # when the person last opened or wrote to it, seconds since the epoch; 0 = not yet

    @property
    def name(self) -> str:
        """What to call the chat: its title, else its folder's name, else the start of its id."""
        if self.title and self.title.strip():
            return self.title.strip()
        if self.folder:
            return Path(self.folder).name or self.folder
        return self.session_id[:8]


class ChatReader:
    """Reads the running chats from the bridge's folder. A file met while the bridge rewrites it keeps the values read
    from it last time, so a chat never blinks out of the list for one read."""

    def __init__(self, folder: Path):
        self.folder = folder
        self._known: dict[str, Chat] = {}

    def read(self, now: float | None = None) -> list[Chat]:
        """The running chats: the one on air first, then the most recently used."""
        now = time.time() if now is None else now
        chats: list[Chat] = []
        try:
            entries = list(os.scandir(self.folder / "sessions"))
        except OSError:
            entries = []
        for entry in entries:
            if not entry.name.endswith(".json"):
                continue
            session_id = entry.name[: -len(".json")]
            try:
                if not entry.is_file() or now - entry.stat().st_mtime > ALIVE_SECONDS:
                    continue
                chat = _parse(session_id, Path(entry.path).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                chat = self._known.get(session_id)
                if chat is None:
                    continue
            self._known[session_id] = chat
            chats.append(chat)
        alive = {chat.session_id for chat in chats}
        self._known = {key: value for key, value in self._known.items() if key in alive}
        top = on_air(chats)
        return sorted(chats, key=lambda c: (c is not top, -c.last_used, c.name.casefold(), c.session_id))


def _parse(session_id: str, text: str) -> Chat:
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("not an object")
    title = data.get("title")
    folder = data.get("cwd")
    claims = data.get("onAir")
    last_used = data.get("lastUserAt")
    return Chat(
        session_id=session_id,
        title=title if isinstance(title, str) and title.strip() else None,
        folder=folder if isinstance(folder, str) and folder else None,
        claims_air=claims if isinstance(claims, bool) else None,
        last_used=last_used / 1000 if isinstance(last_used, (int, float)) and last_used > 0 else 0.0,
    )


def on_air(chats: list[Chat]) -> Chat | None:
    """The chat on air: the one whose bridge says it holds the air (the latest used, while the air is moving and two
    say so for a moment). Where none says, as with bridges older than 0.6.0, the bridge's own rule: the chat the
    person opened or wrote to last; none before they have used any."""
    claiming = [c for c in chats if c.claims_air]
    if claiming:
        return min(claiming, key=lambda c: (-c.last_used, c.session_id))
    if any(c.claims_air is False for c in chats) and all(c.claims_air is not None for c in chats):
        return None
    used = [c for c in chats if c.last_used > 0]
    return min(used, key=lambda c: (-c.last_used, c.session_id)) if used else None
