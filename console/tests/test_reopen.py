"""Opening the last chat again after a restart, with a made-up clock, app records and opener: nothing is opened for
real."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from voice_console import reopen
from voice_console.catalog import AppCatalog, Record

from voice_console.reopen import (GRACE_SECONDS, QUIET_SECONDS, AppChat, AppRecords, Reopener, chat_link,
                                  claude_app_folder, claude_app_pids)

BRIDGE_ID = "d185ed9c-660e-4de8-8527-1efd7441b86c"
APP_ID = "local_4d3da29b-762c-4606-beb6-8cd9f80362f4"


class Reopening(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        records = root / "Claude" / "claude-code-sessions" / "a" / "b"
        records.mkdir(parents=True)
        (records / f"{APP_ID}.json").write_text(json.dumps({"sessionId": APP_ID, "cliSessionId": BRIDGE_ID,
                                                            "title": "Continue MD2", "isArchived": False}))
        (records / "local_old.json").write_text(json.dumps({"cliSessionId": "gone", "isArchived": True}))
        self.records = AppRecords(AppCatalog(root / "Claude").read)
        self.file = root / "config" / "reopen.json"
        self.now = [100.0]
        self.opened = []

    def tearDown(self):
        self.tmp.cleanup()

    def make(self):
        return Reopener(self.file, open_chat=self.opened.append, clock=lambda: self.now[0], records=self.records)

    def wait(self, reopener, seconds, on_air=None, running=0, pids=None):
        end = self.now[0] + seconds
        while self.now[0] < end:
            self.now[0] += 1
            reopener.look(on_air, running, pids)

    def test_the_chat_is_found_in_the_records_already_read_never_by_reading_the_apps_files(self):
        """Reading every record to find one held the console still for 5.6 s (937 records, 2026-12-07), and again
        every half a minute while a chat with no record (one in a terminal) was on air."""
        given = [Record(APP_ID, BRIDGE_ID, "Continue MD2", "/p", 0.0)]
        with mock.patch.object(reopen.json, "loads", side_effect=AssertionError("read the app's records")), \
                mock.patch.object(Path, "read_text", side_effect=AssertionError("read a file")):
            self.assertEqual(AppRecords(lambda: given).find(BRIDGE_ID), AppChat(APP_ID, "Continue MD2"))
            self.assertIsNone(AppRecords(lambda: given).find("a chat in a terminal"))
            self.assertIsNone(AppRecords(lambda: None).find(BRIDGE_ID))  # before the first reading

    def test_the_chat_on_air_is_remembered_by_the_apps_own_id(self):
        reopener = self.make()
        reopener.look(BRIDGE_ID, 1, None)
        self.assertEqual(reopener.last, AppChat(APP_ID, "Continue MD2"))
        saved = json.loads(self.file.read_text())
        self.assertEqual(saved, {"on": True, "last": {"id": APP_ID, "title": "Continue MD2"}})

    def test_after_a_restart_with_no_chat_running_the_last_one_is_opened_once(self):
        self.make().look(BRIDGE_ID, 1, None)  # before the restart
        reopener = self.make()  # the console starts again
        self.wait(reopener, GRACE_SECONDS - 2)
        self.assertEqual(self.opened, [])  # the person may still open one
        self.wait(reopener, 3)
        self.assertEqual(self.opened, [APP_ID])
        self.wait(reopener, 600)
        self.assertEqual(self.opened, [APP_ID])  # once: never in a loop

    def test_a_chat_running_after_the_start_means_nothing_to_do(self):
        self.make().look(BRIDGE_ID, 1, None)
        reopener = self.make()
        self.wait(reopener, 5, on_air=BRIDGE_ID, running=1)
        self.wait(reopener, 60)  # chats closed later on purpose: not a restart
        self.assertEqual(self.opened, [])

    def test_the_claude_app_starting_again_counts_as_a_restart_but_closing_it_does_not(self):
        reopener = self.make()
        self.wait(reopener, 5, on_air=BRIDGE_ID, running=1, pids=frozenset({"100"}))
        self.wait(reopener, 60, pids=frozenset())  # the person closed the app
        self.assertEqual(self.opened, [])
        self.wait(reopener, 5, pids=frozenset({"200"}))  # it starts again, and shows no chat
        self.wait(reopener, GRACE_SECONDS, pids=frozenset({"200"}))
        self.assertEqual(self.opened, [APP_ID])

    def test_two_starts_close_together_open_it_once(self):
        self.make().look(BRIDGE_ID, 1, None)
        reopener = self.make()
        self.wait(reopener, GRACE_SECONDS + 1, pids=frozenset({"1"}))
        self.wait(reopener, GRACE_SECONDS + 1, pids=frozenset({"2"}))  # the app restarts again at once
        self.assertEqual(self.opened, [APP_ID])
        self.wait(reopener, QUIET_SECONDS, pids=frozenset({"2"}))  # time goes by, the same app running
        self.wait(reopener, GRACE_SECONDS + 1, pids=frozenset({"3"}))
        self.assertEqual(self.opened, [APP_ID, APP_ID])  # a later restart, long after

    def test_switched_off_nothing_is_opened_and_the_switch_is_remembered(self):
        reopener = self.make()
        reopener.look(BRIDGE_ID, 1, None)
        reopener.set_on(False)
        again = self.make()
        self.assertFalse(again.on)
        self.wait(again, GRACE_SECONDS + 5)
        self.assertEqual(self.opened, [])

    def test_nothing_on_air_yet_means_nothing_to_open(self):
        reopener = self.make()
        self.wait(reopener, GRACE_SECONDS + 5)
        self.assertEqual(self.opened, [])

    def test_a_chat_without_a_record_is_looked_for_again_later(self):
        reopener = self.make()
        reopener.look("terminal-session", 1, None)
        self.assertIsNone(reopener.last)

    def test_the_link_is_the_apps_own(self):
        self.assertEqual(chat_link(APP_ID), f"claude://code/continue?session={APP_ID}&source=voice_console")

    @unittest.skipUnless(sys.platform.startswith("linux"), "/proc: Linux (Windows: test_windows_the_apps_own_folder_else_the_store_apps_package)")
    def test_the_apps_main_process_is_found_and_its_helpers_are_not(self):
        with tempfile.TemporaryDirectory() as proc:
            for pid, argv in (("10", [b"/usr/lib/claude-desktop/claude-desktop"]),
                              ("11", [b"/usr/lib/claude-desktop/claude-desktop", b"--type=zygote"]),
                              ("12", [b"/usr/bin/python3", b"claude-desktop"]),
                              # opened with a link: one string, as the app rewrites it
                              ("13", [b"/usr/lib/claude-desktop/claude-desktop claude://code/continue?session=x"]),
                              ("14", [b"/usr/lib/claude-desktop/claude-desktop --type=renderer --lang=en"])):
                (Path(proc) / pid).mkdir()
                (Path(proc) / pid / "cmdline").write_bytes(b"\0".join(argv) + b"\0")
            self.assertEqual(claude_app_pids(Path(proc)), frozenset({"10", "13"}))


class AppFolder(unittest.TestCase):
    def test_windows_the_apps_own_folder_else_the_store_apps_package(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"APPDATA": f"{home}/Roaming", "LOCALAPPDATA": f"{home}/Local"}
            self.assertEqual(claude_app_folder(env, "win32"), Path(home, "Roaming", "Claude"))  # neither: the usual one
            store = Path(home, "Local", "Packages", "Claude_pzs8sxrjxfjjc", "LocalCache", "Roaming", "Claude")
            store.mkdir(parents=True)
            Path(home, "Local", "Packages", "ClaudeNotes_x").mkdir()  # another app's package
            self.assertEqual(claude_app_folder(env, "win32"), store)
            Path(home, "Roaming", "Claude").mkdir(parents=True)
            self.assertEqual(claude_app_folder(env, "win32"), Path(home, "Roaming", "Claude"))

    def test_linux_under_the_config_folder(self):
        self.assertEqual(claude_app_folder({"XDG_CONFIG_HOME": "/c"}, "linux"), Path("/c/Claude"))


if __name__ == "__main__":
    unittest.main()
