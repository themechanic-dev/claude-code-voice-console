"""What each running chat is doing, for the console's list, the chat on air, the conversation window and the phone:
thinking, working (and on what), or waiting for the person. Read from the end of each chat's own record (transcript.py)
as the full screen's instrument reads it (instruments.activity), and read again only when the record changed. So the
person sees that their words arrived and Claude is on them (his report, 2026-11-04: "I let go of the keys and cannot
tell whether you took it"). No Qt here."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

from voice_console import instruments, transcript

THINKING, WORKING, WAITING = "thinking", "working", "waiting"
LOOK_AGAIN_SECONDS = 30.0  # a chat whose record was not found is looked for again after this
LONG_TAIL = 4 << 20  # bytes read when the usual end holds no message whole (a big picture last)


@dataclass(frozen=True)
class Doing:
    state: str  # THINKING, WORKING or WAITING
    now: str | None = None  # what it does, while it works ("Reading window.py")


def words(doing: Doing | None) -> str:
    """For people: “Thinking…”, “Working: Reading window.py”, “Waiting for you”; nothing when it is not known."""
    if doing is None:
        return ""
    if doing.state == WORKING:
        return f"Working: {doing.now}" if doing.now else "Working…"
    if doing.state == THINKING:
        return "Thinking…"
    return "Waiting for you"


class ActivityWatch:
    """Looks at the running chats' records. `find(session_id)`: a chat's record (transcript.find); `read(path, tail)`:
    what it says (instruments.activity)."""

    def __init__(self, find=transcript.find, read=instruments.activity, clock=time.monotonic):
        self.find = find
        self.read = read
        self.clock = clock
        self._paths: dict[str, tuple[Path | None, float]] = {}  # session → its record (None: not found), when looked
        self._known: dict[str, tuple[tuple[int, int], Doing | None]] = {}  # session → (size, time), what it said

    def look(self, session_ids) -> dict[str, Doing]:
        """What each of these running chats does now: those whose record is found and says."""
        alive = set(session_ids)
        found: dict[str, Doing] = {}
        for session_id in alive:
            path = self._path(session_id)
            if path is None:
                continue
            try:
                info = os.stat(path)
            except OSError:
                self._paths.pop(session_id, None)  # moved: looked for again next time
                continue
            stamp = (info.st_size, info.st_mtime_ns)
            known = self._known.get(session_id)
            if known is not None and known[0] == stamp:
                doing = known[1]
            else:
                doing = self._read(path, info.st_size)
                self._known[session_id] = (stamp, doing)
            if doing is not None:
                found[session_id] = doing
        self._paths = {key: value for key, value in self._paths.items() if key in alive}
        self._known = {key: value for key, value in self._known.items() if key in alive}
        return found

    def _path(self, session_id: str) -> Path | None:
        known = self._paths.get(session_id)
        if known is not None and (known[0] is not None or self.clock() - known[1] < LOOK_AGAIN_SECONDS):
            return known[0]
        path = self.find(session_id)
        self._paths[session_id] = (path, self.clock())
        return path

    def _read(self, path: Path, size: int) -> Doing | None:
        activity = self.read(path)
        if activity is None and size > instruments.TAIL_BYTES:
            activity = self.read(path, tail=LONG_TAIL)
        if activity is None:
            return None
        return Doing(activity.state, activity.now if activity.state == WORKING else None)
