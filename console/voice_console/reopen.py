"""Opening the last chat again after a restart. No Qt here.

After the computer or the Claude app restarts, no chat runs until the person opens one in the app, so a phone away
from home has nothing to talk to. The console keeps track of the chat on air and, when no chat runs a little while
after the console started, or after the Claude app started again, it opens that chat with the app's own link,
claude://code/continue?session=local_<id>, which also starts the app if it is not running (measured 2026-10-31: the
chat opens within two seconds). Opened is not running: measured three times later, the chat goes on air only after a
message is typed in it on the computer, so the Help tells the person to type one before leaving home. It opens at most once for each start, never in a loop,
and never because the person closed the app (only a new start of the app counts).

The app keeps a record of each chat, its own id (local_<id>) beside the id the voice bridge knows (cliSessionId), in
claude-code-sessions/*/*/local_*.json inside its settings folder."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

REOPEN_FILE = "reopen.json"
GRACE_SECONDS = 20.0  # no chat this long after a start: the person did not open one, so the console does
QUIET_SECONDS = 120.0  # never twice within this long, whatever happens
MISSING_RETRY_SECONDS = 30.0  # a chat the app has no record of yet is looked for again after this


def claude_app_folder(env=os.environ, platform: str = sys.platform) -> Path:
    """The Claude app's settings folder: %APPDATA%\\Claude on Windows, ~/Library/Application Support/Claude on macOS,
    ~/.config/Claude (XDG_CONFIG_HOME) on Linux. The app from the Microsoft Store keeps it in its package's own folder
    instead, %LOCALAPPDATA%\\Packages\\Claude_<publisher>\\LocalCache\\Roaming\\Claude (measured 2026-11-03: nothing of
    it in %APPDATA%\\Claude)."""
    if platform.startswith("win"):
        own = Path(env.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Claude"
        if own.is_dir():
            return own
        packages = Path(env.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Packages"
        try:
            stores = sorted(packages.glob("Claude_*"))
        except OSError:
            stores = []
        for package in stores:
            store = package / "LocalCache" / "Roaming" / "Claude"
            if store.is_dir():
                return store
        return own
    if platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude"
    return Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Claude"


@dataclass(frozen=True)
class AppChat:
    app_id: str  # local_<id>, as the app's links name it
    title: str


class AppRecords:
    """Finds the app's own id of a chat from the id the bridge knows. Looked up once per chat; a chat without a record
    yet (a new chat, or one in a terminal) is looked up again after a while."""

    def __init__(self, folder: Path | None = None, clock=time.monotonic):
        self.folder = (folder if folder is not None else claude_app_folder()) / "claude-code-sessions"
        self.clock = clock
        self._found: dict[str, tuple[AppChat | None, float]] = {}

    def find(self, bridge_id: str) -> AppChat | None:
        known = self._found.get(bridge_id)
        if known is not None and (known[0] is not None or self.clock() - known[1] < MISSING_RETRY_SECONDS):
            return known[0]
        found = None
        for record in self.folder.glob("*/*/local_*.json"):
            try:
                data = json.loads(record.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("cliSessionId") == bridge_id and not data.get("isArchived"):
                found = AppChat(record.stem, str(data.get("title") or ""))
                break
        self._found[bridge_id] = (found, self.clock())
        return found


def open_link(url: str) -> bool:
    """Hands a link to the system, which gives claude:// links to the Claude app."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(url)  # noqa: S606 — a claude:// link, made here
        else:
            command = ["open", url] if sys.platform == "darwin" else ["xdg-open", url]
            subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError as error:
        log.warning("could not open %s: %s", url, error)
        return False


def chat_link(app_id: str) -> str:
    return f"claude://code/continue?session={app_id}&source=voice_console"


def claude_app_pids(proc: Path = Path("/proc")) -> frozenset[str] | None:
    """The Claude app's main processes now (Linux), to see it start again; None where this cannot be seen."""
    if not sys.platform.startswith("linux"):
        return None
    pids = set()
    try:
        entries = list(os.scandir(proc))
    except OSError:
        return None
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            argv = (proc / entry.name / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        # Opened with a link, the app writes its whole command line as one string, its words split by spaces, not
        # by NULs (measured 2026-11-02: "/usr/lib/claude-desktop/claude-desktop claude://…"): its first word counts.
        program = argv[0].split(b" ", 1)[0] if argv else b""
        if program.endswith(b"claude-desktop") and not any(b"--type=" in a for a in argv):
            pids.add(entry.name)
    return frozenset(pids)


class Reopener:
    """Decides, look after look, whether to open the last chat again. `file` keeps the switch and the last chat on air
    across restarts; `open_chat(app_id)` opens a chat; `clock` gives seconds."""

    def __init__(self, file: Path, open_chat=None, clock=time.monotonic, records: AppRecords | None = None):
        self.file = file
        self.open_chat = open_chat or (lambda app_id: open_link(chat_link(app_id)))
        self.clock = clock
        self.records = records or AppRecords()
        data = self._read()
        self.on = data.get("on") is not False
        last = data.get("last") if isinstance(data.get("last"), dict) else {}
        self.last = AppChat(last["id"], str(last.get("title") or "")) if isinstance(last.get("id"), str) else None
        self._since: float | None = self.clock()  # waiting since: the console just started
        self._app_pids: frozenset[str] | None = None
        self._opened_at: float | None = None

    def _read(self) -> dict:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self) -> None:
        data = {"on": self.on}
        if self.last is not None:
            data["last"] = {"id": self.last.app_id, "title": self.last.title}
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.file.with_name(self.file.name + ".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            temporary.replace(self.file)
        except OSError as error:
            log.warning("could not keep the last chat in %s: %s", self.file, error)

    def set_on(self, on: bool) -> None:
        self.on = on
        self._save()

    def look(self, on_air_bridge_id: str | None, chats_running: int, app_pids: frozenset[str] | None) -> None:
        """One look, once a second: the chat on air now (the bridge's id), how many chats run, and the app's processes."""
        now = self.clock()
        if on_air_bridge_id is not None:
            chat = self.records.find(on_air_bridge_id)
            if chat is not None and chat != self.last:
                self.last = chat
                self._save()
        if app_pids is not None:
            if self._app_pids is not None and app_pids - self._app_pids:  # the app started again
                self._since = now
            self._app_pids = app_pids
        if chats_running:
            self._since = None  # a chat runs: nothing to do until the next start
            return
        if self._since is None or now - self._since < GRACE_SECONDS:
            return
        self._since = None  # once per start
        if not self.on or self.last is None:
            return
        if self._opened_at is not None and now - self._opened_at < QUIET_SECONDS:
            return
        self._opened_at = now
        log.info("no chat runs after a restart: opening %s again", self.last.title or self.last.app_id)
        self.open_chat(self.last.app_id)
