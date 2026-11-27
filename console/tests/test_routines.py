"""The Claude app's routines, read from made-up app files in a temporary folder: never the real ones."""

import datetime as dt
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from voice_console import routines
from voice_console.routines import FAULT, OFF, RUNNING, WAITING, Routines


def local(text: str) -> float:
    """Epoch seconds for "2026-11-16 13:17:00" in the computer's own time (cron's)."""
    return dt.datetime.fromisoformat(text).timestamp()


def utc_iso(t: float) -> str:
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class ReadingRoutines(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "Claude"
        self.account = root / "claude-code-sessions" / "org" / "acct"
        self.account.mkdir(parents=True)
        self.reader = Routines(root)

    def tearDown(self):
        self.tmp.cleanup()

    def tasks(self, *tasks):
        (self.account / "scheduled-tasks.json").write_text(json.dumps({"scheduledTasks": list(tasks)}),
                                                           encoding="utf-8")

    def run_file(self, name, **fields):
        (self.account / f"local_{name}.json").write_text(json.dumps(fields), encoding="utf-8")

    def help_task(self, **more):
        task = {"id": "keep-worker-alive", "displayName": "Keep the worker alive", "cronExpression": "17 * * * *",
                "enabled": True, "createdAt": local("2026-11-09 12:00:00") * 1000,
                "lastScheduledFor": utc_iso(local("2026-11-16 12:17:00")),
                "lastRunAt": utc_iso(local("2026-11-16 12:26:05"))}
        task.update(more)
        return task

    def one(self, now, app=True):
        [routine] = self.reader.read(now, app)
        return routine

    def test_waiting_with_its_usual_delay(self):
        self.tasks(self.help_task())
        start = local("2026-11-16 12:26:05") * 1000
        self.run_file("a", scheduledTaskId="keep-worker-alive", createdAt=start, latestUserFrameAt=start + 1000,
                      lastTurnEdgeAt=start + 14000, completedTurns=1,
                      postTurnSummary={"status_category": "review_ready", "status_detail": "worker running"})
        self.run_file("chat", cliSessionId="x", title="An ordinary chat")  # not a routine's run
        routine = self.one(local("2026-11-16 13:20:00"))
        self.assertEqual(routine.status, WAITING)
        self.assertEqual(routine.name, "Keep the worker alive")
        self.assertEqual(routine.schedule, "hourly at :17, starts ~9 min later")
        self.assertEqual(routine.next_at, local("2026-11-16 13:26:05"))
        self.assertEqual(routine.chat, "local_a")
        self.assertTrue(routine.last_ok)
        self.assertAlmostEqual(routine.last_end, (start + 14000) / 1000)
        self.assertEqual(routines.state_words(routine, local("2026-11-16 13:20:00")), "in 7 min")

    def test_running_then_done(self):
        self.tasks(self.help_task(lastScheduledFor=utc_iso(local("2026-11-16 13:17:00")),
                                  lastRunAt=utc_iso(local("2026-11-16 13:26:05"))))
        start = local("2026-11-16 13:26:05") * 1000
        # as the app writes it at the start (measured 16/11 13:26:05): no prompt time, no completed turn yet
        self.run_file("b", scheduledTaskId="keep-worker-alive", createdAt=start, lastActivityAt=start,
                      lastTurnEdgeAt=start)
        routine = self.one(local("2026-11-16 13:28:20"))
        self.assertEqual(routine.status, RUNNING)
        self.assertAlmostEqual(routine.since, start / 1000)
        self.assertEqual(routine.next_at, local("2026-11-16 14:26:05"))
        self.assertIsNone(routine.last_ok)
        self.assertEqual(routines.state_words(routine, local("2026-11-16 13:28:20")), "running 2 min")
        # as it is written at the end of the turn (13:26:29)
        self.run_file("b", scheduledTaskId="keep-worker-alive", createdAt=start, lastTurnEdgeAt=start + 23639,
                      latestUserFrameAt=start + 1075, completedTurns=1,
                      postTurnSummary={"status_category": "completed", "status_detail": "worker already running"})
        routine = self.one(local("2026-11-16 13:28:40"))
        self.assertEqual(routine.status, WAITING)
        self.assertTrue(routine.last_ok)
        # a second prompt in the same chat opens the turn again
        self.run_file("b", scheduledTaskId="keep-worker-alive", createdAt=start, lastTurnEdgeAt=start + 23639,
                      latestUserFrameAt=start + 60000, completedTurns=1)
        self.assertEqual(self.one(local("2026-11-16 13:29:10")).status, RUNNING)
        # a run left open for longer than any run lasts is not shown as running
        self.run_file("b", scheduledTaskId="keep-worker-alive", createdAt=start, lastTurnEdgeAt=start)
        self.assertNotEqual(self.one(local("2026-11-16 14:20:00")).status, RUNNING)

    def test_fired_but_no_file_yet(self):
        self.tasks(self.help_task(lastScheduledFor=utc_iso(local("2026-11-16 13:17:00")),
                                  lastRunAt=utc_iso(local("2026-11-16 13:26:05"))))
        routine = self.one(local("2026-11-16 13:26:10"))
        self.assertEqual(routine.status, RUNNING)
        self.assertIsNone(routine.chat)

    def test_an_error_is_trouble(self):
        self.tasks(self.help_task())
        start = local("2026-11-16 12:26:05") * 1000
        self.run_file("c", scheduledTaskId="keep-worker-alive", createdAt=start, latestUserFrameAt=start + 1000,
                      error="You've hit your 5-hour limit", errorAt=start + 3000, lastTurnCutShort=True)
        routine = self.one(local("2026-11-16 12:40:00"))
        self.assertEqual(routine.status, FAULT)
        self.assertEqual(routine.reason, "You've hit your 5-hour limit")
        self.assertFalse(routine.last_ok)

    def test_waiting_for_the_person_is_not_trouble(self):
        self.tasks(self.help_task())
        start = local("2026-11-16 12:26:05") * 1000
        self.run_file("d", scheduledTaskId="keep-worker-alive", createdAt=start, latestUserFrameAt=start,
                      lastTurnEdgeAt=start + 9000, completedTurns=1, isArchived=True,
                      postTurnSummary={"status_category": "blocked", "status_detail": "waits",
                                       "needs_action": "answer the proposal"})
        routine = self.one(local("2026-11-16 12:40:00"))
        self.assertEqual(routine.status, WAITING)
        self.assertEqual(routine.attention, "answer the proposal")
        self.assertIsNone(routine.chat)  # archived: not opened again

    def test_a_missed_run(self):
        self.tasks(self.help_task())  # last run 12:26; at 14:00 the 13:17 run (due ~13:26) never came
        routine = self.one(local("2026-11-16 14:00:00"))
        self.assertEqual(routine.status, FAULT)
        self.assertIn("13:26", routine.reason)
        self.assertEqual(self.one(local("2026-11-16 13:35:00")).status, WAITING)  # not yet: within the grace

    def test_the_app_closed(self):
        self.tasks(self.help_task())
        routine = self.one(local("2026-11-16 13:00:00"), app=False)
        self.assertEqual(routine.status, FAULT)
        self.assertIn("Claude app is closed", routine.reason)
        self.assertEqual(self.one(local("2026-11-16 13:00:00"), app=None).status, WAITING)  # not known: no trouble

    def test_off_odd_files_and_the_order(self):
        self.tasks(self.help_task(enabled=False), {"id": "bad", "cronExpression": "nonsense"}, "not a task",
                   {"id": "soon", "displayName": "Soon", "cronExpression": "30 13 * * *"},
                   {"id": "later", "displayName": "Later", "cronExpression": "0 5 * * *"})
        (self.account / "local_broken.json").write_text("{", encoding="utf-8")
        found = self.reader.read(local("2026-11-16 13:00:00"), True)
        self.assertEqual([r.key for r in found], ["bad", "soon", "later", "keep-worker-alive"])
        off = found[-1]
        self.assertEqual(off.status, OFF)
        self.assertIsNone(off.next_at)
        self.assertEqual(routines.state_words(off, 0), "off")
        self.assertEqual(found[0].status, FAULT)
        self.assertIn("Schedule not understood", found[0].reason)

    def test_files_read_again_only_when_they_change(self):
        self.tasks(self.help_task())
        now = local("2026-11-16 13:20:00")
        self.assertEqual(self.one(now).name, "Keep the worker alive")
        self.tasks(self.help_task(displayName="Renamed, a little longer"))
        self.assertEqual(self.one(now).name, "Renamed, a little longer")
        (self.account / "scheduled-tasks.json").unlink()
        self.assertEqual(self.reader.read(now, True), [])

    def test_only_the_newest_records_are_read(self):
        """The records are read newest first, and no further than a routine's latest run can be."""
        self.tasks(self.help_task(), {"id": "never", "displayName": "Never ran", "cronExpression": "0 5 * * *"})
        start = local("2026-11-16 12:26:05")
        self.run_file("new", scheduledTaskId="keep-worker-alive", createdAt=start * 1000, lastTurnEdgeAt=start * 1000,
                      latestUserFrameAt=start * 1000, completedTurns=1)
        self.run_file("older", scheduledTaskId="keep-worker-alive", createdAt=(start - 3600) * 1000, completedTurns=1)
        self.run_file("ancient", scheduledTaskId="keep-worker-alive", createdAt=(start - 86400) * 1000)
        for name, t in (("new", start + 15), ("older", start - 3590), ("ancient", start - 86390)):
            os.utime(self.account / f"local_{name}.json", (t, t))
        read = []
        real = routines._read_run
        routines._read_run = lambda path: read.append(Path(path).stem) or real(path)
        try:
            found = {r.key: r for r in self.reader.read(local("2026-11-16 13:20:00"), True)}
            self.assertEqual(found["keep-worker-alive"].chat, "local_new")
            self.assertEqual(read, ["local_new"])
            self.reader.read(local("2026-11-16 13:20:00"), True)
            self.assertEqual(read, ["local_new"])  # unchanged: not read again
        finally:
            routines._read_run = real

    def test_nothing_known_is_not_missed(self):
        self.tasks({"id": "new", "displayName": "New", "cronExpression": "7 * * * *", "enabled": True})
        routine = self.one(local("2026-11-16 13:40:00"))
        self.assertEqual(routine.status, WAITING)
        self.assertEqual(routine.next_at, local("2026-11-16 14:07:00"))
        self.assertIsNone(routine.chat)

    def test_no_folder(self):
        self.assertEqual(Routines(Path(self.tmp.name) / "nowhere").read(local("2026-11-16 13:00:00"), True), [])


class Watching(unittest.TestCase):
    def test_reads_on_its_own_thread_and_keeps_the_latest(self):
        seen = []

        class Reader:
            def read(self, now, app_running):
                seen.append(app_running)
                return [routines.Routine("r", "R", WAITING, "daily 05:00", now + 60, None, "", "", None, None, None)]

        watch = routines.RoutineWatch(Reader(), app_running=lambda: False, every=0.01)
        self.assertIsNone(watch.latest())
        watch.start()
        try:
            for _ in range(200):
                if watch.latest() is not None:
                    break
                time.sleep(0.01)
        finally:
            watch.stop()
        self.assertEqual([r.key for r in watch.latest()], ["r"])
        self.assertFalse(seen[0])


class Words(unittest.TestCase):
    def test_countdown(self):
        self.assertEqual(routines.countdown(40), "in 40 s")
        self.assertEqual(routines.countdown(61), "in 2 min")
        self.assertEqual(routines.countdown(12 * 60), "in 12 min")
        self.assertEqual(routines.countdown(2 * 3600 + 5 * 60 + 30), "in 2 h 05 min")
        self.assertEqual(routines.countdown(3 * 86400 + 4 * 3600), "in 3 d 4 h")
        self.assertEqual(routines.countdown(2 * 86400), "in 2 d")
        self.assertEqual(routines.countdown(-5), "in 0 s")

    def test_lasted_and_clock(self):
        self.assertEqual(routines.lasted(42), "42 s")
        self.assertEqual(routines.lasted(65 * 60), "1 h 05 min")
        now = local("2026-11-16 13:00:00")
        self.assertEqual(routines.clock_words(local("2026-11-16 05:14:00"), now), "05:14")
        self.assertEqual(routines.clock_words(local("2026-11-17 05:14:00"), now), "Tue 05:14")
        self.assertEqual(routines.clock_words(local("2026-12-01 05:14:00"), now), "1 Dec 05:14")


if __name__ == "__main__":
    unittest.main()
