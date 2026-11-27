"""The Claude app's routines (its scheduled tasks), for the console's Routines card and the full screen's small
Routines panel: each routine's name, whether it runs now, waits, is off or is in trouble, and when it starts next.
No Qt here.

The app keeps them in its settings folder (reopen.claude_app_folder()):

    claude-code-sessions/<org>/<account>/scheduled-tasks.json   each routine: cronExpression, enabled, lastRunAt,
                                                                lastScheduledFor
    claude-code-sessions/<org>/<account>/local_<id>.json        each chat; a routine's runs carry its scheduledTaskId

These are the app's inner files, not a published format: every field is read with care, and anything missing or of
another shape only leaves that part empty. Nothing is ever written to them. Each file is read again only when it
changed (its size or time).

Measured 2026-11-16 (the same reading as the Routine Panel's):
  * A routine starts a few minutes after its cron time, the same few minutes each time for one routine (±1 min):
    lastRunAt − lastScheduledFor. The next start is the next cron time plus that delay.
  * A run's file is written when it starts (no latestUserFrameAt, no completedTurns) and not again until its turn
    ends (completedTurns, a later lastTurnEdgeAt, then postTurnSummary). So a run is in progress while it has no
    completed turn, or a prompt newer than the end of its last turn, and no error came after it.
  * postTurnSummary.status_category: completed, review_ready, blocked (waits for the person: not a fault), or none
    with `error` set ("You've hit your 5-hour limit …")."""

from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from voice_console import cron
from voice_console.reopen import claude_app_folder, claude_app_pids

log = logging.getLogger(__name__)

RUNNING, WAITING, FAULT, OFF = "running", "waiting", "fault", "off"
RUN_LONGEST_S = 45 * 60  # a run older than this is not shown as running, whatever its file says
MISSED_GRACE_S = 15 * 60  # a run this late after its usual start counts as missed
STARTING_S = 120  # fired this recently with no file of its run yet: starting
LOOK_SECONDS = 5.0  # the routines are read again this often
LOOK_BACK_S = 3600  # a routine's latest run is looked for this far before its last start the app noted
_RUN_FIELDS = ("scheduledTaskId", "createdAt", "lastTurnEdgeAt", "latestUserFrameAt", "completedTurns", "error",
               "errorAt", "lastTurnCutShort", "isArchived")
_ORDER = {RUNNING: 0, FAULT: 1, WAITING: 2, OFF: 3}


@dataclass(frozen=True)
class Routine:
    key: str  # the routine's id in the app
    name: str
    status: str  # RUNNING, WAITING, FAULT or OFF
    schedule: str  # in words: "daily 05:00"
    next_at: float | None  # when it starts next (its cron time plus its usual delay), epoch seconds
    since: float | None  # while it runs: since when
    reason: str  # why it is in trouble, or off
    attention: str  # its last run waits for the person ("blocked"): what for
    chat: str | None  # the app's id of its last run (local_<id>): its link opens that chat
    last_end: float | None  # when its last run ended
    last_ok: bool | None  # whether that run went well; None while it runs, or before it ever ran


class Routines:
    """Reads the routines. `folder`: the Claude app's settings folder (the real one by default)."""

    def __init__(self, folder: Path | None = None):
        self.root = (folder if folder is not None else claude_app_folder()) / "claude-code-sessions"
        self._files: dict[str, tuple[tuple[int, int], object]] = {}  # path → (size, time), what it held

    def read(self, now: float | None = None, app_running: bool | None = None) -> list[Routine]:
        """Every routine, the running ones first, then those in trouble, then the waiting ones by their next start,
        and the ones turned off last. `app_running`: whether the Claude app is open (None: not known); its routines
        run only while it is."""
        now = time.time() if now is None else now
        routines = []
        seen: set[str] = set()
        for account in self._accounts():
            tasks_file = os.path.join(account, "scheduled-tasks.json")
            data = self._cached(tasks_file, _stamp(tasks_file), _read_json, seen)
            tasks = data.get("scheduledTasks") if isinstance(data, dict) else None
            if not isinstance(tasks, list):
                continue
            tasks = [task for task in tasks if isinstance(task, dict) and isinstance(task.get("id"), str)]
            if not tasks:
                continue
            runs = self._runs(account, tasks, seen)
            for task in tasks:
                try:
                    routines.append(_routine(task, runs.get(task["id"]), now, app_running))
                except Exception:  # noqa: BLE001 — one odd routine must not hide the others
                    log.warning("routine %s could not be read", task.get("id"), exc_info=True)
        self._files = {path: known for path, known in self._files.items() if path in seen}
        routines.sort(key=lambda r: (_ORDER.get(r.status, 9), r.next_at if r.next_at is not None else float("inf"),
                                     r.name.lower()))
        return routines

    # --- files ------------------------------------------------------------------------------------------------
    def _accounts(self) -> list[str]:
        return [account for organization in _folders(self.root) for account in _folders(organization)]

    def _cached(self, path: str, stamp: tuple[int, int] | None, read, seen: set[str]):
        if stamp is None:
            return None
        seen.add(path)
        known = self._files.get(path)
        if known is not None and known[0] == stamp:
            return known[1]
        value = read(path)
        if value is None and known is not None:
            value = known[1]  # met while the app rewrites it: what it held last time
        self._files[path] = (stamp, value)
        return value

    def _runs(self, account: str, tasks: list[dict], seen: set[str]) -> dict[str, dict]:
        """The latest run of each routine turned on: {routine id: run record}.

        The app keeps a record of every chat, each of them hundreds of kilobytes (measured 2026-11-26: 669 records,
        296 MB, 647 of them routines' runs), so they are not all read. A run's record is written when it starts, so
        a record last changed before some moment holds a run that started before it: the newest records are read
        first, and the reading stops once no older record can hold a routine's latest run, nor one that started
        after its last start the app noted (lastRunAt)."""
        oldest: dict[str, float] = {}  # routine id → how far back its latest run is looked for
        for task in tasks:
            fired = _iso(task.get("lastRunAt"))
            if task.get("enabled") is not False and fired is not None:  # never ran, or off: not looked for
                oldest[task["id"]] = fired - LOOK_BACK_S
        if not oldest:
            return {}
        files = []
        try:
            entries = [e.path for e in os.scandir(account) if e.name.startswith("local_") and e.name.endswith(".json")]
        except OSError:
            entries = []
        for path in entries:
            stamp = _stamp(path)
            if stamp is not None:
                files.append((stamp[1] / 1e9, path, stamp))
        files.sort(reverse=True)
        latest: dict[str, dict] = {}
        for changed, path, stamp in files:
            if not any(changed >= back and not (key in latest and _ms(latest[key].get("createdAt")) / 1000 >= changed)
                       for key, back in oldest.items()):
                break  # nothing older can be a latest run
            record = self._cached(path, stamp, _read_run, seen)
            if not record:
                continue
            task = record["scheduledTaskId"]
            if task not in latest or _ms(record.get("createdAt")) > _ms(latest[task].get("createdAt")):
                latest[task] = record
        return latest


class RoutineWatch:
    """Reads the routines on a thread of its own, every LOOK_SECONDS, so that a first reading of the app's many
    records (seconds, after the app rewrote them all) never holds the window back. latest() gives the last reading at
    once: None before the first one. `app_running()`: whether the Claude app is open (None: not known)."""

    def __init__(self, reader: Routines | None = None, app_running=None, every: float = LOOK_SECONDS):
        self.reader = reader if reader is not None else Routines()
        self.app_running = app_running or app_open
        self.every = every
        self._latest: list[Routine] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="routines", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None

    def latest(self) -> list[Routine] | None:
        return self._latest

    def look(self) -> list[Routine]:
        """One reading now, on the caller's thread."""
        self._latest = self.reader.read(time.time(), self.app_running())
        return self._latest

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.look()
            except Exception:  # noqa: BLE001 — one bad reading never ends the watch
                log.warning("routines: a reading failed", exc_info=True)
            self._stop.wait(self.every)


def app_open() -> bool | None:
    """Whether the Claude app runs now: seen on Linux; None (not known) elsewhere."""
    if not sys.platform.startswith("linux"):
        return None
    pids = claude_app_pids()
    return None if pids is None else bool(pids)


def _stamp(path: str) -> tuple[int, int] | None:
    """A file's size and time, which change whenever it is written; None when it is not there."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_size, info.st_mtime_ns


def _routine(task: dict, run: dict | None, now: float, app_running: bool | None) -> Routine:
    name = str(task.get("displayName") or task["id"]).strip() or task["id"]
    enabled = task.get("enabled") is not False
    expression = str(task.get("cronExpression") or "")
    try:
        schedule = cron.parse(expression)
    except cron.CronError:
        schedule = None
    last_scheduled = _iso(task.get("lastScheduledFor"))
    last_fired = _iso(task.get("lastRunAt"))
    delay = None
    if last_scheduled is not None and last_fired is not None and 0 <= last_fired - last_scheduled < 6 * 3600:
        delay = last_fired - last_scheduled

    status, reason, attention = WAITING, "", ""
    since = last_end = last_ok = chat = None

    # its last run
    start = None
    in_progress = False
    if run is not None:
        chat = None if run.get("isArchived") else run.get("app_id")  # an archived chat is not opened again
        created = _ms(run.get("createdAt")) / 1000 or None
        prompt = _ms(run.get("latestUserFrameAt")) / 1000 or None
        start = prompt or created
        edge = _ms(run.get("lastTurnEdgeAt")) / 1000 or None
        error_at = _ms(run.get("errorAt")) / 1000 or None
        turn_open = not run.get("completedTurns") or (prompt is not None and (edge is None or edge < prompt))
        in_progress = (start is not None and turn_open and not (error_at and error_at >= start - 1)
                       and now - start < RUN_LONGEST_S)
        error = run.get("error") if isinstance(run.get("error"), str) and error_at and error_at >= (start or 0) - 1 \
            else None
        if not in_progress:
            last_end = edge if edge and start and edge >= start else error_at
            last_ok = not error and not run.get("lastTurnCutShort")
        summary = run.get("postTurnSummary") if isinstance(run.get("postTurnSummary"), dict) else {}
        if error:
            status, reason = FAULT, error.strip()
        elif run.get("lastTurnCutShort") and not in_progress:
            status, reason = FAULT, "Its last run was cut short"
        if summary.get("status_category") == "blocked":
            attention = str(summary.get("needs_action") or summary.get("status_detail") or "Needs you")

    # fired, with no file of its run yet
    if not in_progress and last_fired is not None and now - last_fired < STARTING_S and \
            (start is None or last_fired > start + 30):
        in_progress, start = True, last_fired
        chat = None  # the chat opened would be the previous run's
        last_end = last_ok = None
        attention = ""

    if in_progress:
        status, since, reason = RUNNING, start, ""

    # its next run
    next_at = None
    if not enabled:
        status, reason = OFF, "Turned off in the Claude app"
    elif schedule is None:
        status, reason = FAULT, f"Schedule not understood: {expression}"
    else:
        base = max(last_scheduled or 0.0, now - (delay or 0.0))
        if in_progress and start:
            base = max(base, start - (delay or 0.0))
        slot = schedule.next_after(base)
        if slot is not None:
            next_at = slot + (delay or 0.0)
        if not in_progress and status != FAULT:
            missed = _missed(schedule, task, last_scheduled, delay, run, now)
            if missed is not None:
                status, reason = FAULT, f"No run since the one due {clock_words(missed + (delay or 0.0), now)}"
        if app_running is False and not in_progress:
            status, reason = FAULT, "The Claude app is closed: its routines run only while it is open"

    return Routine(key=task["id"], name=name, status=status, schedule=schedule_words(schedule, expression, delay),
                   next_at=next_at, since=since, reason=reason, attention=attention, chat=chat, last_end=last_end,
                   last_ok=last_ok)


def _missed(schedule: cron.Cron, task: dict, last_scheduled: float | None, delay: float | None, run: dict | None,
            now: float) -> float | None:
    """The cron time of a run that should have started by now and did not; None if none is missing."""
    delay = delay or 0.0
    slot = schedule.last_at_or_before(now - delay - MISSED_GRACE_S)
    if slot is None:
        return None
    known = last_scheduled or 0.0
    if run is not None:
        known = max(known, _ms(run.get("createdAt")) / 1000 - delay - 60)
    created = _ms(task.get("createdAt")) / 1000
    if not known and not created:
        return None  # nothing says since when it should have run: not called missed
    if slot > known + 60 and slot > created:
        return slot
    return None


# --- words --------------------------------------------------------------------------------------------------------
def countdown(seconds: float) -> str:
    """How long until something: "in 40 s", "in 12 min", "in 2 h 05 min", "in 3 d 4 h"."""
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f"in {seconds} s"
    minutes = (seconds + 59) // 60  # never "in 0 min" a few seconds before
    if minutes < 60:
        return f"in {minutes} min"
    hours, minutes = divmod(seconds // 60, 60)
    if hours < 24:
        return f"in {hours} h {minutes:02d} min"
    days, hours = divmod(hours, 24)
    return f"in {days} d {hours} h" if hours else f"in {days} d"


def lasted(seconds: float) -> str:
    """How long something has gone on: "40 s", "12 min", "1 h 05 min"."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60:02d} min"


def clock_words(t: float, now: float) -> str:
    """A moment by the clock: "05:14" today, "Tue 05:14" within a week, "28 Nov 05:14" further."""
    moment = _dt.datetime.fromtimestamp(t)
    today = _dt.datetime.fromtimestamp(now).date()
    if moment.date() == today:
        return moment.strftime("%H:%M")
    if abs((moment.date() - today).days) < 7:
        return moment.strftime("%a %H:%M")
    return moment.strftime("%d %b %H:%M").lstrip("0")


def state_words(routine: Routine, now: float) -> str:
    """The few words beside a routine's name: running for how long, when it starts next, off, or in trouble."""
    if routine.status == RUNNING:
        return f"running {lasted(now - routine.since)}" if routine.since else "running"
    if routine.status == OFF:
        return "off"
    if routine.next_at is not None:
        return countdown(routine.next_at - now)
    return "no next run"


def schedule_words(schedule: cron.Cron | None, expression: str, delay: float | None) -> str:
    words = schedule.describe() if schedule is not None else (f"cron {expression}" if expression else "no schedule")
    if delay is not None and delay >= 30:
        minutes = int(round(delay / 60))
        words += f", starts ~{minutes} min later" if minutes else f", starts ~{int(delay)} s later"
    return words


# --- reading ------------------------------------------------------------------------------------------------------
def _folders(path: Path | str) -> list[str]:
    try:
        return sorted(entry.path for entry in os.scandir(path) if entry.is_dir())
    except OSError:
        return []


def _read_json(path: str):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError) as e:
        log.debug("%s not read: %s", path, e)
        return None


def _read_run(path: str) -> dict | None:
    """What a run's record says of it; an empty dict for a chat that is not a routine's run (remembered as such, so
    the file is not read again until it changes)."""
    data = _read_json(path)
    if data is None:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("scheduledTaskId"), str) or not data["scheduledTaskId"]:
        return {}
    record = {k: data.get(k) for k in _RUN_FIELDS}
    record["app_id"] = Path(path).stem
    summary = data.get("postTurnSummary")
    if isinstance(summary, dict):
        record["postTurnSummary"] = {k: summary.get(k) for k in ("status_category", "status_detail", "needs_action")}
    return record


def _ms(value) -> float:
    return float(value) if isinstance(value, (int, float)) and value > 0 else 0.0


def _iso(text) -> float | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        return _dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
