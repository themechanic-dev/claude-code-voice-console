"""Every chat the Claude app keeps, running or not, grouped by project: the chat's folder, as the app's own sidebar
groups them. No Qt here.

The app keeps a record of each chat in claude-code-sessions/*/*/local_*.json inside its settings folder (reopen.py):
its own id (local_<id>, which its links open), the id the voice bridge knows (cliSessionId), the title, the folder,
when it was last active, and whether it was archived. An archived chat is left out; a deleted one has no record any
more. A chat running outside the app (a terminal) has no record: it is shown, from what the bridge says, while it runs.

Each file is read again only when it changed (its size or time). The records are big (half a megabyte, most of it the
app's list of connectors) and many, and the app at times rewrites every one of them: reading them all again takes
seconds (692 records, 3.4 s, measured 2026-11-27), so the window reads them on a thread of its own (CatalogWatch)."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from voice_console.reopen import claude_app_folder
from voice_console.sessions import Chat

log = logging.getLogger(__name__)

APP_ID = re.compile(r"^local_[A-Za-z0-9-]{1,64}$")  # the app's own ids, as its links take them
LOOK_SECONDS = 1.0  # the records are read again this often: a new chat shows within a second or two


@dataclass(frozen=True)
class Record:
    """One chat as the app keeps it."""
    app_id: str
    bridge_id: str | None
    title: str
    folder: str
    last_used: float  # seconds since the epoch: when it was last active, or made


@dataclass(frozen=True)
class Entry:
    """One chat in the list."""
    app_id: str | None  # opens it; None for a chat the app has no record of (one running in a terminal)
    bridge_id: str | None  # a running chat's id, as the bridge knows it
    title: str
    running: bool
    on_air: bool
    last_used: float

    @property
    def place(self) -> str:
        """Where the chat runs: "app" (the Claude app keeps a record of it) or "terminal" (none: `claude` started on
        the command line)."""
        return "app" if self.app_id is not None else "terminal"


@dataclass(frozen=True)
class Project:
    folder: str
    name: str  # the folder's name, as the app's sidebar shows it
    hint: str  # where it is, only when another project has the same name ("~/Claude", "BACKUP/Claude"); else ""
    chats: tuple[Entry, ...]

    @property
    def key(self) -> str:
        """What a folded project is remembered by."""
        return self.folder


class AppCatalog:
    """Reads the app's chat records. `folder`: the app's settings folder (the real one by default)."""

    def __init__(self, folder: Path | None = None):
        self.records_folder = (folder if folder is not None else claude_app_folder()) / "claude-code-sessions"
        self._files: dict[str, tuple[tuple[int, int], Record | None]] = {}  # path → (size, time), what it held

    def read(self) -> list[Record]:
        found: dict[str, tuple[tuple[int, int], Record | None]] = {}
        for path in self._paths():
            try:
                info = os.stat(path)
            except OSError:
                continue
            stamp = (info.st_size, info.st_mtime_ns)
            known = self._files.get(path)
            if known is not None and known[0] == stamp:
                found[path] = known
                continue
            try:
                record = _parse(Path(path))
            except (OSError, ValueError):
                if known is None:
                    continue
                record = known[1]  # met while the app rewrites it: what it held last time
            found[path] = (stamp, record)
        self._files = found
        return [record for _, record in found.values() if record is not None]

    def _paths(self) -> list[str]:
        paths = []
        for account in _folders(self.records_folder):
            for organization in _folders(account):
                try:
                    entries = list(os.scandir(organization))
                except OSError:
                    continue
                paths += [e.path for e in entries if e.name.startswith("local_") and e.name.endswith(".json")]
        return paths


class CatalogWatch:
    """Reads the app's chat records on a thread of its own, every LOOK_SECONDS, so that reading them all again after
    the app rewrote them (seconds) never holds the window back. latest() gives the last reading at once: None before
    the first one. look() reads once on the caller's thread: the window does so before it shows, so that it opens
    with its chats. The thread's first reading comes one LOOK_SECONDS after start()."""

    def __init__(self, catalog: AppCatalog | None = None, every: float = LOOK_SECONDS):
        self.catalog = catalog if catalog is not None else AppCatalog()
        self.every = every
        self._latest: list[Record] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="chat records", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None

    def latest(self) -> list[Record] | None:
        return self._latest

    def look(self) -> list[Record]:
        """One reading now, on the caller's thread (only before start(): the catalog is not read on two at once)."""
        self._latest = self.catalog.read()
        return self._latest

    def _run(self) -> None:
        while not self._stop.wait(self.every):
            try:
                self.look()
            except Exception:  # noqa: BLE001 — one bad reading never ends the watch
                log.warning("chat records: a reading failed", exc_info=True)


def _folders(path: Path | str) -> list[str]:
    try:
        return [entry.path for entry in os.scandir(path) if entry.is_dir()]
    except OSError:
        return []


def _parse(path: Path) -> Record | None:
    """The record's chat, or None when it is archived or not a chat the app's links can open."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("not an object")
    app_id = path.stem
    if data.get("isArchived") or not APP_ID.match(app_id):
        return None
    folder = next((v for v in (data.get("originCwd"), data.get("cwd")) if isinstance(v, str) and v), "")
    title = data.get("title") if isinstance(data.get("title"), str) else ""
    bridge_id = data.get("cliSessionId")
    moments = [v for v in (data.get("lastActivityAt"), data.get("createdAt")) if isinstance(v, (int, float)) and v > 0]
    return Record(app_id=app_id, bridge_id=bridge_id if isinstance(bridge_id, str) and bridge_id else None,
                  title=title.strip() or (Path(folder).name if folder else app_id),
                  folder=folder, last_used=max(moments) / 1000 if moments else 0.0)


def group(records: list[Record], running: list[Chat], top: Chat | None) -> list[Project]:
    """Every chat in its project: the project with the latest used chat first, and in each project the latest used
    chat first. A running chat is marked, and the one on air; a running chat the app has no record of is added."""
    alive = {chat.session_id: chat for chat in running}
    entries: dict[str, list[Entry]] = {}
    recorded = set()
    for record in records:
        chat = alive.get(record.bridge_id) if record.bridge_id else None
        if chat is not None:
            recorded.add(chat.session_id)
        entries.setdefault(record.folder, []).append(Entry(
            app_id=record.app_id, bridge_id=record.bridge_id, title=record.title, running=chat is not None,
            on_air=chat is not None and chat is top, last_used=max(record.last_used, chat.last_used if chat else 0)))
    for chat in running:
        if chat.session_id not in recorded:
            entries.setdefault(chat.folder or "", []).append(Entry(
                app_id=None, bridge_id=chat.session_id, title=chat.name, running=True, on_air=chat is top,
                last_used=chat.last_used))
    projects = []
    for folder, chats in entries.items():
        chats.sort(key=lambda e: (-e.last_used, e.title.casefold(), e.app_id or e.bridge_id or ""))
        projects.append((folder, tuple(chats)))
    projects.sort(key=lambda p: (-p[1][0].last_used, project_name(p[0]).casefold(), p[0]))
    hints = _hints([folder for folder, _ in projects])
    return [Project(folder, project_name(folder), hints.get(folder, ""), chats) for folder, chats in projects]


def project_name(folder: str) -> str:
    return (Path(folder).name or folder) if folder else "No folder"


def _hints(folders: list[str]) -> dict[str, str]:
    """For projects that share a name, the end of the path above each that tells them apart: ~/Claude and
    /run/media/me/BACKUP/Claude give "~/Claude" and "BACKUP/Claude"."""
    by_name: dict[str, list[str]] = {}
    for folder in folders:
        if folder:
            by_name.setdefault(project_name(folder).casefold(), []).append(folder)
    hints = {}
    home = Path.home().parts
    for same in by_name.values():
        if len(same) < 2:
            continue
        parents = {}
        for folder in same:
            parts = Path(folder).parent.parts
            parents[folder] = ("~",) + parts[len(home):] if parts[:len(home)] == home else parts
        for folder, parts in parents.items():
            others = [p for f, p in parents.items() if f != folder]
            depth = 1
            while depth < len(parts) and any(o[-depth:] == parts[-depth:] for o in others):
                depth += 1
            hints[folder] = "/".join(parts[-depth:]).replace("//", "/") if parts else "/"
    return hints
