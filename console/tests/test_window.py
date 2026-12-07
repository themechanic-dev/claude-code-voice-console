"""The window, driven without a screen (Qt's offscreen platform) against session files in a temporary folder.
Needs PySide6 (.venv)."""

import atexit
import contextlib
import gc
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a real window, whatever the desktop says
# The console's own settings (the rain switch…) go to a folder of the tests, never the real one.
_CONFIG = tempfile.TemporaryDirectory()
atexit.register(_CONFIG.cleanup)  # gone with the tests, not left to the interpreter's end
os.environ["VOICE_CONSOLE_CONFIG"] = _CONFIG.name
# The Claude app's chat records too: a window made without a catalog of its own reads an empty folder, never the real.
_APP = tempfile.TemporaryDirectory()
atexit.register(_APP.cleanup)  # gone with the tests, not left to the interpreter's end
os.environ["XDG_CONFIG_HOME"] = _APP.name
os.environ["APPDATA"] = _APP.name
# And Claude Code's transcripts: the conversation window reads a folder of the tests.
_CLAUDE = tempfile.TemporaryDirectory()
atexit.register(_CLAUDE.cleanup)  # gone with the tests, not left to the interpreter's end
os.environ["CLAUDE_CONFIG_DIR"] = _CLAUDE.name
# And the files the person sends Claude: never the real Received folder.
_RECEIVED = tempfile.TemporaryDirectory()
atexit.register(_RECEIVED.cleanup)  # gone with the tests, not left to the interpreter's end
os.environ["VOICE_CONSOLE_RECEIVED"] = _RECEIVED.name

from PySide6.QtCore import QEvent, QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from voice_console import theme  # noqa: E402
from voice_console.levels import Microphone  # noqa: E402
from voice_console import place  # noqa: E402
from voice_console.catalog import AppCatalog  # noqa: E402
from voice_console import window as window_module  # noqa: E402
from voice_console import backdrop as backdrop_module  # noqa: E402
from voice_console.window import COLUMN_MIN, MainWindow, columns_for, phone_state, when  # noqa: E402

app = QApplication.instance() or QApplication([])

# A window made without an open_chat of its own never hands a link to the system: that would start the real Claude app
# (with the tests' own settings folder, a second one).
LINKS_OPENED: list[str] = []
window_module.open_link = lambda url: LINKS_OPENED.append(url) or True


def let_windows_go():
    """Every window a test made goes, deleted with all it holds. A closed one stays (its own connections keep it), and
    each one kept slows the app's stylesheet for every test after it: twelve windows, four seconds a theme change
    (measured 2026-11-27)."""
    for widget in QApplication.topLevelWidgets():
        if widget.parent() is None:  # its own windows and popups go with it
            widget.close()
            widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()


class Window(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)  # the last of all, after the windows
        self.folder = Path(self.tmp.name)
        (self.folder / "sessions").mkdir()
        from unittest import mock
        microphones_off = mock.patch.object(window_module.mic_volume, "available", lambda: False)  # never this host's
        microphones_off.start()
        self.addCleanup(microphones_off.stop)
        from voice_console import windows_helper
        helper_off = mock.patch.object(windows_helper, "state", lambda: windows_helper.UNSUPPORTED)  # never this desktop
        helper_off.start()
        self.addCleanup(helper_off.stop)
        self.addCleanup(let_windows_go)  # after the test's own cleanups, while the stand-ins still stand

    def write(self, session_id, data):
        (self.folder / "sessions" / f"{session_id}.json").write_text(json.dumps(data), encoding="utf-8")

    def texts(self, window):
        return [f"{row.name_label.text()}\n{row.detail_label.text()}" for row in window.rows()]

    def test_nothing_running(self):
        for dark in (False, True):
            theme.apply(app, dark=dark)
            window = MainWindow(self.folder)
            self.assertEqual(window.air_pill.text(), "Nothing on air")
            self.assertEqual(window.air_name.text(), "No chat is on air")
            self.assertTrue(window.chat_list.isHidden())
            self.assertFalse(window.empty.isHidden())
            window.close()

    def test_the_routines_card_shows_only_with_routines_and_a_click_opens_the_last_run(self):
        from voice_console.routines import FAULT, OFF, RUNNING, WAITING, Routine, RoutineWatch

        class Reader:
            found: list = []

            def read(self, now, app_running):
                return list(self.found)

        reader = Reader()
        opened = []
        for dark in (False, True):
            theme.apply(app, dark=dark)
            now = time.time()  # each round its own: the words below hold for half a minute
            reader.found = []
            watch = RoutineWatch(reader, app_running=lambda: True)
            chats_file = self.folder / f"chats-{dark}.json"
            window = MainWindow(self.folder, open_chat=opened.append, routines=watch, chats_file=chats_file)
            window.show()
            self.assertFalse(window.routines_block.isVisible())  # none read yet
            watch.look()
            window.refresh()
            self.assertFalse(window.routines_block.isVisible())  # none at all
            reader.found = [
                Routine("morning", "Morning report", RUNNING, "daily 05:00", now + 86000, now - 130, "", "", "local_a",
                        None, None),
                Routine("worker", "Keep the worker alive", FAULT, "hourly at :17", now + 1200, None,
                        "You've hit your 5-hour limit", "", "local_b", now - 3000, False),
                Routine("weekly", "Weekly look", WAITING, "Mondays 11:00", now + 7530, None, "", "answer it", None,
                        None, None),
                Routine("posts", "Posts", OFF, "every 15 minutes", None, None, "Turned off in the Claude app", "",
                        None, None, None)]
            watch.look()
            window.refresh()
            self.assertTrue(window.routines_block.isVisible())
            rows = window.routine_rows
            self.assertEqual([(r.name_label.text(), r.state_label.text(), r.detail_label.text()) for r in rows],
                             [("Morning report", "running 2 min", "daily 05:00"),
                              ("Keep the worker alive", "needs a look", "You've hit your 5-hour limit"),
                              ("Weekly look", "in 2 h 05 min", "Waits for you: answer it"),
                              ("Posts", "off", "every 15 minutes")])
            self.assertIs(window.scene_state.routines, watch.latest())  # and the full screen's panel
            QTest.mouseClick(rows[0], Qt.MouseButton.LeftButton)
            QTest.mouseClick(rows[2], Qt.MouseButton.LeftButton)  # nothing to open: nothing happens
            self.assertEqual(opened, ["local_a"])
            opened.clear()
            # the countdowns go on between two readings, in the same rows
            window._show_routines(now + 60)
            self.assertIs(window.routine_rows[0], rows[0])
            self.assertEqual(rows[0].state_label.text(), "running 3 min")
            # folded to one line: with the room until the person chooses, then as they left it
            window.set_compact(False)
            self.assertTrue(window.routines_card.isVisible())
            self.assertEqual(window.routines_note.full, "")
            window.set_compact(True)
            self.assertFalse(window.routines_card.isVisible())
            self.assertEqual(window.routines_arrow.text(), "▸")
            self.assertTrue(window.routines_note.full.startswith("Morning report · running "))
            QTest.mouseClick(window.routines_header, Qt.MouseButton.LeftButton)  # open, though the room is short
            self.assertTrue(window.routines_card.isVisible())
            QTest.mouseClick(window.routines_header, Qt.MouseButton.LeftButton)
            self.assertFalse(window.routines_card.isVisible())
            window.set_compact(False)
            self.assertFalse(window.routines_card.isVisible())  # the person's choice, whatever the room
            window.fold("/home/u/Claude/Voice", True)  # a project folded keeps it
            self.assertEqual(json.loads(chats_file.read_text(encoding="utf-8")),
                             {"folded": ["/home/u/Claude/Voice"], "routinesFolded": True})
            window.close()
            again = MainWindow(self.folder, open_chat=opened.append, routines=watch, chats_file=chats_file)
            again.show()
            again.refresh(force=True)
            self.assertFalse(again.routines_card.isVisible())
            self.assertEqual(again.folded, frozenset({"/home/u/Claude/Voice"}))
            again.close()

    def test_on_air_and_list_follow_the_files(self):
        now = time.time()
        for dark in (False, True):
            self.write("aaa", {"title": "Continue MD", "cwd": "/home/u/Claude/Voice", "onAir": True,
                               "lastUserAt": now * 1000})
            self.write("bbb", {"title": "Trance AutoDJ project", "cwd": "/home/u/Claude/DJ", "onAir": False})
            theme.apply(app, dark=dark)
            window = MainWindow(self.folder)
            self.assertEqual(window.air_pill.text(), "On air")
            self.assertEqual(window.air_pill.property("state"), "online")
            self.assertEqual(window.air_name.text(), "Continue MD")
            self.assertEqual(window.air_folder.text(), "/home/u/Claude/Voice")
            self.assertEqual(window.air_when.text(), f"Last opened or written to at {when(now, now)}")
            # Each chat under its project (its folder), the latest used first.
            self.assertEqual(self.texts(window), ["Continue MD\non air",
                                                  "Trance AutoDJ project\nrunning · not used yet"])
            self.assertEqual([row.name_label.text() for row in window.project_rows()], ["Voice", "DJ"])
            self.assertTrue(window.rows()[0].name_label.font().bold())
            self.assertFalse(window.rows()[1].name_label.font().bold())
            self.assertEqual(window.project_rows()[0].toolTip(), "/home/u/Claude/Voice")

            # The air moves to the other chat: the next refresh shows it.
            self.write("aaa", {"title": "Continue MD", "cwd": "/home/u/Claude/Voice", "onAir": False,
                               "lastUserAt": now * 1000})
            self.write("bbb", {"title": "Trance AutoDJ project", "cwd": "/home/u/Claude/DJ", "onAir": True,
                               "lastUserAt": now * 1000 + 5})
            window.refresh()
            self.assertEqual(window.air_name.text(), "Trance AutoDJ project")
            self.assertEqual(self.texts(window)[0], "Trance AutoDJ project\non air")
            window.close()

    def record(self, app, app_id, title, folder, minutes_ago, bridge_id=None, archived=False):
        """A chat record as the Claude app keeps it."""
        records = app / "claude-code-sessions" / "account" / "org"
        records.mkdir(parents=True, exist_ok=True)
        data = {"sessionId": app_id, "title": title, "cwd": folder, "originCwd": folder, "isArchived": archived,
                "lastActivityAt": (time.time() - minutes_ago * 60) * 1000, "createdAt": 1}
        if bridge_id:
            data["cliSessionId"] = bridge_id
        (records / f"{app_id}.json").write_text(json.dumps(data), encoding="utf-8")
        return records / f"{app_id}.json"

    def test_every_chat_by_project_running_ones_marked(self):
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        self.record(app, "local_a2", "Voice panel", "/home/u/Claude/Voice", 120)
        self.record(app, "local_b1", "Old setup", "/home/u/Claude/setup", 30)
        self.record(app, "local_c1", "Disk setup", "/media/u/BACKUP/Claude/setup", 60)
        self.record(app, "local_x1", "Gone", "/home/u/Claude/Voice", 0, archived=True)
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": True,
                           "lastUserAt": time.time() * 1000})
        self.write("ttt", {"title": "In a terminal", "cwd": "/home/u/Claude/Voice", "onAir": False})
        for dark in (False, True):
            theme.apply(QApplication.instance(), dark=dark)
            window = MainWindow(self.folder, catalog=AppCatalog(app))
            self.assertEqual([(r.name_label.text(), r.count_label.text()) for r in window.project_rows()],
                             [("Voice", "2 of 3 running"), ("setup", "1 chat"), ("setup", "1 chat")])
            # Two projects with the same name say where each is.
            hints = [[w.text() for w in r.findChildren(type(r.name_label)) if w.objectName() == "caption"]
                     for r in window.project_rows()]
            self.assertEqual(hints[1][0], "~/Claude" if str(Path.home()) == "/home/u" else "u/Claude")
            self.assertEqual(hints[2][0], "BACKUP/Claude")
            texts = self.texts(window)
            self.assertEqual(texts[0], "Voice bridge\non air")
            self.assertTrue(texts[1].startswith("Voice panel\nlast used "))
            self.assertEqual(texts[2].split("\n"), ["In a terminal", "running · not used yet"])  # never used: last
            self.assertNotIn("Gone", "".join(texts))  # archived
            rows = window.rows()
            self.assertTrue(rows[0].entry.running and rows[0].entry.on_air and rows[0].clickable)
            self.assertTrue(rows[1].clickable and not rows[1].entry.running)
            self.assertTrue(rows[2].clickable and rows[2].entry.app_id is None)  # its conversation, by its own id
            window.close()

        # A new chat shows up, a deleted one goes.
        window = MainWindow(self.folder, catalog=AppCatalog(app))
        self.record(app, "local_d1", "Brand new", "/home/u/Claude/New", 0)
        (app / "claude-code-sessions" / "account" / "org" / "local_b1.json").unlink()
        window.refresh()
        names = [r.name_label.text() for r in window.project_rows()]
        self.assertEqual(names[0], "New")
        self.assertEqual(names.count("setup"), 1)
        window.close()

    def test_with_a_watch_the_records_are_read_on_its_thread_never_on_the_windows(self):
        """The app at times rewrites all its records, and reading them all again takes seconds (3.4 s for 692,
        measured 2026-11-27): the window then reads them once before it shows, and from then on only takes the
        watch's latest reading. Closing the console stops the watch."""
        import threading
        from voice_console.catalog import CatalogWatch
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice panel", "/home/u/Claude/Voice", 120)
        on_the_window = []

        class Counting(AppCatalog):
            def read(self, seconds=None):
                on_the_window.append(threading.current_thread() is threading.main_thread())
                return super().read(seconds)

        window = MainWindow(self.folder, catalog=CatalogWatch(Counting(app), every=0.01))
        try:
            self.assertTrue(on_the_window[0])  # the first, before it shows: it opens with its chats
            self.assertEqual([r.name_label.text() for r in window.rows()], ["Voice panel"])
            self.record(app, "local_b1", "Brand new", "/home/u/Claude/New", 0)
            for _ in range(300):
                window.refresh()
                if "Brand new" in [r.name_label.text() for r in window.rows()]:
                    break
                time.sleep(0.01)
            self.assertEqual([r.name_label.text() for r in window.rows()], ["Brand new", "Voice panel"])
            self.assertNotIn(True, on_the_window[1:])  # never again on the window's thread
        finally:
            window.close()
        time.sleep(0.05)  # a reading under way ends
        readings = len(on_the_window)
        time.sleep(0.1)
        self.assertEqual(len(on_the_window), readings)

    def test_the_first_look_reads_for_a_moment_and_the_rest_come_from_the_watch(self):
        """937 records took 5.4 s to read before the window showed (2026-12-07): it now reads the newest for a
        moment, and the watch's thread reads the rest at once."""
        import voice_console.catalog as catalog_module
        from voice_console.catalog import CatalogWatch
        app = self.folder / "app"
        for i in range(40):
            path = self.record(app, f"local_c{i:02}", f"Chat {i:02}", "/home/u/Claude/Voice", 40 - i)
            os.utime(path, ns=(10**18 + i * 10**9, 10**18 + i * 10**9))  # chat 39 the newest
        real = catalog_module._parse

        def slow(path):  # 40 of them: 3.2 s
            time.sleep(0.08)
            return real(path)

        with mock.patch.object(catalog_module, "_parse", side_effect=slow):
            started = time.monotonic()
            window = MainWindow(self.folder, catalog=CatalogWatch(AppCatalog(app), every=0.01))
            took = time.monotonic() - started
            try:
                first = [r.title for r in window.records()]
                self.assertLess(took, 2.5)
                self.assertIn("Chat 39", first)
                self.assertLess(len(first), 40)
                for _ in range(1000):
                    if len(window.records()) == 40:
                        break
                    time.sleep(0.01)
                self.assertEqual(len(window.records()), 40)
            finally:
                window.close()

    def test_rows_made_before_the_window_had_its_size_are_as_wide_as_the_list_once_shown(self):
        """At every start but the first the window's size comes back after it is made: its rows kept the width of
        then, and their right end, the App tag and a project's count, was cut off (2026-12-07, and in 0.46.1)."""
        from voice_console.window import ChatRow, ProjectRow
        app = self.folder / "app"
        for i in range(3):
            self.record(app, f"local_c{i}", f"Chat {i}", "/home/u/Claude/Voice Console", i)
        window = MainWindow(self.folder, catalog=AppCatalog(app))
        try:
            window.resize(460, 900)  # as place.restore does, before it shows
            window.show()
            for _ in range(20):
                QApplication.processEvents()
                time.sleep(0.01)
            viewport = window.chat_list.viewport()
            ends = []
            for i in range(window.chat_list.count()):
                row = window.chat_list.itemWidget(window.chat_list.item(i))
                end = row.place_label if isinstance(row, ChatRow) else row.count_label
                self.assertIsInstance(row, (ChatRow, ProjectRow))
                ends.append(end.mapTo(viewport, QPoint(end.width(), 0)).x())
            self.assertEqual(len(ends), 4)
            for right in ends:
                self.assertLessEqual(right, viewport.width())
        finally:
            window.close()

    def test_the_reopener_finds_the_chat_on_air_in_the_windows_records(self):
        """It never reads the app's records itself on the window's thread (5.6 s for 937, 2026-12-07)."""
        from voice_console.reopen import AppChat, Reopener
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice panel", "/home/u/Claude/Voice", 1, bridge_id="bridge-a1")
        reopener = Reopener(self.folder / "reopen.json", open_chat=lambda app_id: None)
        window = MainWindow(self.folder, catalog=AppCatalog(app), reopener=reopener)
        try:
            self.assertEqual(reopener.records.find("bridge-a1"), AppChat("local_a1", "Voice panel"))
            self.assertIsNone(reopener.records.find("a chat in a terminal"))
        finally:
            window.close()

    def click(self, window, row):
        for i in range(window.chat_list.count()):
            if window.chat_list.itemWidget(window.chat_list.item(i)) is row:
                rect = window.chat_list.visualItemRect(window.chat_list.item(i))
                QTest.mouseClick(window.chat_list.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
                return
        self.fail("row not shown")

    def test_dragging_over_the_list_or_resizing_the_window_opens_no_chat(self):
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice panel", "/home/u/Claude/Voice", 120)
        opened = []
        window = MainWindow(self.folder, catalog=AppCatalog(app), open_chat=opened.append)
        window.resize(460, 900)
        window.show()
        QApplication.instance().processEvents()
        item = next(window.chat_list.item(i) for i in range(window.chat_list.count())
                    if window.chat_list.itemWidget(window.chat_list.item(i)) is window.rows()[0])
        center = window.chat_list.visualItemRect(item).center()
        viewport = window.chat_list.viewport()
        # Pressed, then let go far away (the window's edge dragged): nothing opens.
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=center)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=center + QPoint(0, 40))
        # Pressed, the window resized meanwhile, let go on the same row: nothing opens either.
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=center)
        window.resize(460, 880)
        QApplication.instance().processEvents()
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=center)
        # Let go without a press here (the desktop's own resize took the press): nothing.
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=center)
        self.assertEqual(opened, [])
        self.assertIsNone(window.conversation)
        # A click: opens.
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=center)
        self.assertEqual(opened, ["local_a1"])
        window.quit()

    def test_the_first_time_it_opens_narrow_showing_three_chats(self):
        """In the usual room, three chats whole: with this computer's letters, and with chats as short as Windows
        draws them (44 pixels, measured 2026-11-27), where three need less than the list's own 192 pixels."""
        from unittest import mock
        from voice_console import window as window_module
        app = self.folder / "app"
        for i in range(12):
            self.record(app, f"local_c{i}", f"Chat {i}", "/home/u/Claude/Voice", i)

        def first_open(row: int | None) -> MainWindow:
            rows = (mock.patch.object(window_module.ChatRow, "heightForWidth", lambda widget, width: row) if row
                    else contextlib.nullcontext())
            with rows:
                window = MainWindow(self.folder, catalog=AppCatalog(app), open_chat=lambda app_id: True)
                window.show()  # measured once shown, as the console does: the style's sizes are in place then
                QApplication.instance().processEvents()
                for screen in (1400, 1000):
                    window.fit_first_time(screen_height=screen)
                    QApplication.instance().processEvents()
                    self.assertEqual(window.width(), window_module.FIRST_WIDTH)
                    self.assertFalse(window.compact, (row, screen, window.height()))
                    bottom = window.chat_list.viewport().rect().bottom()
                    items = [window.chat_list.item(i) for i in range(window.chat_list.count())]
                    shown = [item for item in items
                             if isinstance(window.chat_list.itemWidget(item), window_module.ChatRow)
                             and 0 <= window.chat_list.visualItemRect(item).top()
                             and window.chat_list.visualItemRect(item).bottom() <= bottom]  # whole, top to bottom
                    self.assertEqual(len(shown), window_module.FIRST_CHATS, (row, screen, window.height()))
                    self.assertEqual(window.scroll.verticalScrollBar().maximum(), 0)  # all in sight, nothing scrolls
            return window

        first_open(44).close()
        window = first_open(None)  # this computer's own letters: the rest goes on with this one
        usual = window.height()
        # A screen too short for that: closer together, and no taller than nine tenths of it.
        window.fit_first_time(screen_height=600)
        QApplication.instance().processEvents()
        self.assertEqual(window.height(), 540)
        self.assertTrue(window.compact)
        window.close()
        # Few chats yet: room for three all the same.
        few = MainWindow(self.folder, catalog=AppCatalog(self.folder / "none"), open_chat=lambda app_id: True)
        few.show()
        few.fit_first_time(screen_height=1400)
        self.assertGreaterEqual(few.height(), usual - 60)  # no project's line yet: a little shorter
        few.close()

    def test_a_short_window_draws_its_cards_closer_together(self):
        window = MainWindow(self.folder)
        window.resize(460, 940)
        window.show()
        QApplication.instance().processEvents()
        self.assertFalse(window.compact)
        tall = window.voices_block.sizeHint().height() + window.air_block.sizeHint().height()
        window.resize(460, 700)
        QApplication.instance().processEvents()
        self.assertTrue(window.compact)
        self.assertLess(window.voices_block.sizeHint().height() + window.air_block.sizeHint().height(), tall - 40)
        self.assertTrue(window.air_when.isHidden())
        window.resize(460, 940)
        QApplication.instance().processEvents()
        self.assertFalse(window.compact)
        self.assertEqual(window.voices_block.sizeHint().height() + window.air_block.sizeHint().height(), tall)
        window.close()

    def test_a_click_opens_a_chat_and_a_folded_project_is_remembered(self):
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        self.record(app, "local_a2", "Voice panel", "/home/u/Claude/Voice", 120)
        self.record(app, "local_b1", "Proxmox", "/home/u/Claude/Server", 30)
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": True,
                           "lastUserAt": time.time() * 1000})
        opened = []
        chats_file = self.folder / "chats.json"
        window = MainWindow(self.folder, catalog=AppCatalog(app), open_chat=opened.append, chats_file=chats_file)
        window.resize(460, 900)
        window.show()
        QApplication.instance().processEvents()
        self.click(window, window.rows()[0])  # on air already: its conversation only
        self.assertEqual(opened, [])
        self.assertTrue(window.conversation.isVisible())
        self.assertEqual(window.conversation.title.text(), "Voice bridge")
        self.assertEqual(window.conversation.pill.text(), "On air")
        self.assertFalse((self.folder / "inbox").exists())
        panel = next(r for r in window.rows() if r.entry.app_id == "local_a2")
        self.click(window, panel)  # not running: opened in the Claude app
        self.assertEqual(opened, ["local_a2"])
        self.assertEqual(next(r for r in window.rows() if r.entry.app_id == "local_a2").detail_label.text(),
                         "opening in the Claude app…")
        self.assertEqual((window.conversation.title.text(), window.conversation.pill.text()), ("Voice panel", "Opening…"))
        # Once it runs on air, it says so.
        self.write("pnl", {"title": "Voice panel", "cwd": "/home/u/Claude/Voice", "onAir": True,
                           "lastUserAt": time.time() * 1000 + 10})
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": False,
                           "lastUserAt": time.time() * 1000})
        self.record(app, "local_a2", "Voice panel", "/home/u/Claude/Voice", 0, bridge_id="pnl")
        window.refresh()
        self.assertEqual(next(r for r in window.rows() if r.entry.app_id == "local_a2").detail_label.text(), "on air")

        # A click on a project folds it, and the next start remembers.
        server = next(r for r in window.project_rows() if r.name_label.text() == "Server")
        self.click(window, server)
        self.assertNotIn("Proxmox", [r.name_label.text() for r in window.rows()])
        self.assertEqual(json.loads(chats_file.read_text())["folded"], ["/home/u/Claude/Server"])
        window.quit()
        again = MainWindow(self.folder, catalog=AppCatalog(app), chats_file=chats_file)
        self.assertNotIn("Proxmox", [r.name_label.text() for r in again.rows()])
        again.fold("/home/u/Claude/Server", False)
        self.assertIn("Proxmox", [r.name_label.text() for r in again.rows()])
        again.close()

    def test_a_running_chat_goes_on_air_quietly_through_the_bridge(self):
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        self.record(app, "local_b1", "Proxmox", "/home/u/Claude/Server", 30, bridge_id="bbb")
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": True,
                           "lastUserAt": time.time() * 1000})
        self.write("bbb", {"title": "Proxmox", "cwd": "/home/u/Claude/Server", "onAir": False})
        opened = []
        window = MainWindow(self.folder, catalog=AppCatalog(app), open_chat=opened.append)
        proxmox = next(r for r in window.rows() if r.entry.app_id == "local_b1")
        window.open(proxmox.entry)
        self.assertEqual(opened, [])  # the Claude app is left as it is
        left = list((self.folder / "inbox").glob("*.json"))
        self.assertEqual(len(left), 1)
        # From this computer: the bridge keeps Claude's voice on its speakers.
        self.assertEqual(json.loads(left[0].read_text(encoding="utf-8")),
                         {"v": 1, "kind": "air", "chat": "bbb", "from": "computer"})
        self.assertTrue(left[0].name.endswith("-console.json"))
        self.assertEqual(next(r for r in window.rows() if r.entry.app_id == "local_b1").detail_label.text(),
                         "putting it on air…")
        window.open(next(r for r in window.rows() if r.entry.app_id == "local_b1").entry)  # once is enough
        self.assertEqual(len(list((self.folder / "inbox").glob("*.json"))), 1)
        window.quit()

    def transcript(self, session_id, lines):
        folder = Path(_CLAUDE.name) / "projects" / "-home-u-Claude-Voice"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{session_id}.jsonl"
        with open(path, "a", encoding="utf-8") as file:
            for line in lines:
                file.write(json.dumps(line, ensure_ascii=False) + "\n")
        return path

    def test_the_conversation_window_shows_the_words_pictures_and_files_and_follows(self):
        from PySide6.QtGui import QColor, QImage
        picture = self.folder / "shot.png"
        image = QImage(800, 400, QImage.Format.Format_RGB32)
        image.fill(QColor("teal"))
        image.save(str(picture))
        report = self.folder / "report.md"
        report.write_text("# report", encoding="utf-8")
        session = "conv-1"
        self.transcript(session, [
            {"type": "user", "uuid": "u1", "timestamp": "2026-10-31T20:00:00Z", "message": {"content": "Hello there"}},
            {"type": "assistant", "uuid": "a1", "message": {"content": [
                {"type": "text", "text": "**Good evening.** Look:\n\n- one\n- two"}]}},
            {"type": "assistant", "uuid": "a2", "message": {"content": [{"type": "tool_use", "name": "SendUserFile",
                "input": {"files": [str(picture), str(report), str(self.folder / "gone.png")], "caption": "The pictures"}}]}},
            {"type": "user", "uuid": "u2", "message": {"content": [{"type": "tool_result", "content": "hidden"}]}}])
        app = self.folder / "app"
        self.record(app, "local_c1", "Conversation", "/home/u/Claude/Voice", 1, bridge_id=session)
        self.write(session, {"title": "Conversation", "cwd": "/home/u/Claude/Voice", "onAir": True,
                             "lastUserAt": time.time() * 1000})
        for dark in (False, True):
            theme.apply(QApplication.instance(), dark=dark)
            window = MainWindow(self.folder, catalog=AppCatalog(app))
            window.open(window.rows()[0].entry)
            conversation = window.conversation
            bubbles = conversation.bubbles()
            self.assertEqual([b.message.who for b in bubbles], ["you", "claude", "claude"])
            self.assertEqual(bubbles[0].objectName(), "bubble-you")
            words = bubbles[1].findChildren(type(conversation.title))[0].text()
            self.assertIn("<b>Good evening.</b>", words)
            self.assertIn("<li>one</li>", words)
            from voice_console.conversation import PictureLabel
            from PySide6.QtWidgets import QPushButton
            shown = bubbles[2].findChildren(PictureLabel)
            self.assertEqual(len(shown), 1)
            self.assertEqual(shown[0].pixmap().width(), 360)  # made to fit the message
            self.assertEqual([b.text() for b in bubbles[2].findChildren(QPushButton)], ["📄  report.md"])
            self.assertIn("gone.png: not on this computer any more",
                          [label.text() for label in bubbles[2].findChildren(type(conversation.title))])
            window.quit()
        # A new message appears at the next look.
        window = MainWindow(self.folder, catalog=AppCatalog(app))
        window.open(window.rows()[0].entry)
        self.transcript(session, [{"type": "assistant", "uuid": "a3", "message": {"content": [
            {"type": "text", "text": "New"}]}}])
        window.conversation.follow()
        self.assertEqual(window.conversation.bubbles()[-1].message.text, "New")
        window.quit()

    def test_where_the_system_has_no_window_for_the_key_the_console_asks_and_claude_falls_silent(self):
        """Windows: the key is chosen in the console's own window and handed to the key; once the person talks,
        Claude's voice is told to stop with a STOP file (on Linux it hears the recording by itself)."""
        import sys
        from unittest import mock

        from voice_console import dictation_ui

        class Key:
            chooses_in_console = True

            def __init__(self):
                self.ready, self.trigger, self.problem, self.used = False, None, None, []

            def start(self, bind_again=False):
                self.ready = True
                window.dictation.changed.emit()

            def use(self, text):
                self.used.append(text)
                self.trigger = text or self.trigger
                window.dictation.changed.emit()

            def stop(self):
                self.ready = False

        class Recorder:
            recording = False

            def start(self, language, hold=True, microphone=None, wait_for_speech=None, ignore_first=0.0):
                Recorder.recording = True

            def stop(self):
                Recorder.recording = False

        key = Key()
        asked = []
        with mock.patch.object(dictation_ui.DictationControl, "supported", staticmethod(lambda: True)), \
                mock.patch.object(dictation_ui.autostart, "has_app_entry", lambda: True):  # never the real folder
            window = MainWindow(self.folder, dictation_key=lambda: key, dictation_recorder=Recorder())
            self.addCleanup(window.close)
            control = window.dictation
            # Off again whatever happens: the settings folder is the tests' own, shared, and a dictation left on would
            # open the real desktop's key in the tests after this one.
            self.addCleanup(control.set_on, False)
            control.ask_key = lambda parent, current: asked.append(current) or "Ctrl+Alt+D"
            control.set_on(True)
            self.assertTrue(self.wait_until(lambda: key.ready))
            if not key.used:  # chosen by an earlier test: asked for on Change… instead of at once
                control.choose()
            self.assertEqual(key.used, ["Ctrl+Alt+D"])
            self.assertEqual(asked, [None])
            self.assertEqual(control.key_words(), "Key: Ctrl+Alt+D")
            control.ask_key = lambda parent, current: asked.append(current)  # Change…, then cancelled
            control.choose()
            self.assertEqual((asked[-1], key.used[-1], key.trigger), ("Ctrl+Alt+D", None, "Ctrl+Alt+D"))
            stop = self.folder / "speak" / "STOP"
            with mock.patch.object(sys, "platform", "linux"):
                control.pressed.emit()  # Linux: no STOP file, the voice hears the recording by itself
            self.assertTrue(Recorder.recording)
            self.assertFalse(stop.exists())
            control.pressed.emit()  # pressed again: sent
            self.assertFalse(Recorder.recording)
            with mock.patch.object(sys, "platform", "win32"):
                control.pressed.emit()  # Windows: the voice is told, with a STOP file
            self.assertTrue(stop.exists())
            control.pressed.emit()

    def test_dictation_with_a_key_sends_the_words_to_the_chat_on_air(self):
        from voice_console import dictation_ui

        class Key:
            def __init__(self):
                self.ready, self.trigger, self.problem, self.chosen = False, None, None, 0

            def start(self, bind_again=False):
                self.ready = True
                window.dictation.changed.emit()

            def choose(self):
                self.chosen += 1
                self.trigger = "Ctrl+Alt+Space"
                window.dictation.changed.emit()

            def stop(self):
                self.ready = False

        class Recorder:
            recording = False

            def start(self, language, hold=True, microphone=None, wait_for_speech=None, ignore_first=0.0):
                Recorder.recording, Recorder.asked = True, (language, hold, microphone, wait_for_speech)

            def stop(self):
                Recorder.recording = False

        key = Key()
        from unittest import mock
        with mock.patch.object(dictation_ui.DictationControl, "supported", staticmethod(lambda: True)), \
                mock.patch.object(dictation_ui.autostart, "has_app_entry", lambda: True):  # never the real folder
            window = MainWindow(self.folder, dictation_key=lambda: key, dictation_recorder=Recorder())
            control = window.dictation
            self.assertIsNone(control.key)  # off until switched on
            control.set_on(True)
            self.assertTrue(self.wait_until(lambda: key.chosen == 1))  # first time on: the desktop asks for a key
            self.assertEqual(control.key_words(), "Key: Ctrl+Alt+Space")
            settings = window.show_settings()
            self.assertEqual(settings.key_words.text(), "Key: Ctrl+Alt+Space")
            self.assertEqual(settings.key_button.text(), "Change…")
            # Held: the key down records, up sends; the words go to the chat on air as this computer's.
            control.pressed.emit()
            self.assertTrue(control.recording)
            self.assertEqual(Recorder.asked[1], True)
            window.move_graphs()
            self.assertEqual(window.graphs["you"].status, "Dictating")
            control.released.emit()  # said to come up at once: a tap, so it goes on recording
            self.assertTrue(control.recording)
            self.assertEqual(control.note.text(), "Listening… press the key again to send.")
            # Held long enough. A little more than HOLD_LEAST: Windows' clock moves in 15.6 ms steps, and with no step
            # between down and up, now - (down - 0.6) came out 0.5999… (measured 2026-11-27 on VM 100).
            control._down_at -= dictation_ui.HOLD_LEAST + 0.05
            control.released.emit()
            self.assertFalse(control.recording)
            control.finished.emit("Good evening Claude", "")
            request = sorted((self.folder / "inbox").glob("*-console.json"))[-1]
            self.assertEqual(json.loads(request.read_text(encoding="utf-8")),
                             {"v": 1, "kind": "message", "text": "Good evening Claude", "from": "computer"})
            self.assertEqual(control.note.text(), "Sent: “Good evening Claude”")
            control.finished.emit("", "")
            self.assertEqual(control.note.text(), "Nothing was heard.")
            # Tapped, then pressed again: sent.
            control.pressed.emit()
            control.released.emit()
            self.assertTrue(control.recording)
            control.pressed.emit()
            self.assertFalse(control.recording)
            # Press-to-start: pressing again sends.
            control.set_hold(False)
            control.pressed.emit()
            self.assertEqual(Recorder.asked[1], False)
            control.pressed.emit()
            self.assertFalse(control.recording)
            control.set_on(False)
            self.assertIsNone(control.key)
            window.quit()

    def test_the_mixer_shows_each_microphone_in_use_at_its_own_volume(self):
        from unittest import mock
        from voice_console import mic_volume
        razer, camera = "alsa_input.usb-Razer-00.mono-fallback", "alsa_input.usb-Camera-02.analog-stereo"
        levels = {razer: mic_volume.Level(100, False), camera: mic_volume.Level(70, False)}
        writes = []
        found = [Microphone(razer, "Razer Seiren V3 Mini Mono"), Microphone(camera, "Creative Live! Cam")]
        with mock.patch.object(window_module.mic_volume, "available", lambda: True), \
                mock.patch.object(window_module.mic_volume, "default_microphone", lambda: razer), \
                mock.patch.object(window_module.mic_volume, "read_level", lambda name, nodes=None: levels.get(name)), \
                mock.patch.object(window_module.mic_volume, "write_level",
                                  lambda name, percent: writes.append((name, percent)) or True), \
                mock.patch.object(window_module, "list_nodes", lambda: []), \
                mock.patch.object(window_module, "microphones", lambda: found):
            window = MainWindow(self.folder)
            window._mic_look.stop()  # looked at by hand here
            rows = lambda: [(role, name, value.text()) for role, name, _, _, value in window.mic_rows]
            self.assertEqual(rows(), [("Microphone", razer, "100 %")])  # one microphone in use: one row
            self.assertEqual(window.mic_rows[0][2].toolTip(), "Razer Seiren V3 Mini Mono")
            control = window.dictation
            control.wake_settings = {"on": True, "microphone": None, "sensitivity": "normal"}
            window.show_microphones()
            self.assertEqual(len(window.mic_rows), 1)  # the wake word on the same microphone: still one
            control.wake_settings = {"on": True, "microphone": camera, "sensitivity": "normal"}
            window.show_microphones()
            self.assertEqual(rows(), [("Microphone", razer, "100 %"), ("Wake word mic", camera, "70 %")])
            window.mic_rows[1][3].setValue(55)  # moved here: set in the system
            self.assertTrue(self.wait_until(lambda: writes == [(camera, 55)]))
            self.assertEqual(rows()[1][2], "55 %")
            levels[camera] = mic_volume.Level(40, False)  # moved in the desktop's sound settings: shown here
            levels[razer] = mic_volume.Level(100, True)
            window.show_microphones()
            self.assertEqual(rows(), [("Microphone", razer, "Muted"), ("Wake word mic", camera, "40 %")])
            self.assertEqual(window.mic_rows[1][3].value(), 40)
            del levels[camera]  # unplugged
            window.show_microphones()
            self.assertEqual(rows()[1][2], "—")
            self.assertFalse(window.mic_rows[1][3].isEnabled())
            control.wake_settings = {"on": False, "microphone": camera, "sensitivity": "normal"}
            window.show_microphones()
            self.assertEqual([role for role, *_ in rows()], ["Microphone"])
            window.quit()

    def test_the_wake_word_starts_a_dictation_on_the_dictations_microphone(self):
        razer, camera = "alsa_input.usb-Razer-00.mono-fallback", "alsa_input.usb-Camera-02.analog-stereo"
        found = [Microphone(razer, "Razer Seiren V3 Mini Mono"), Microphone(camera, "Creative Live! Cam")]

        class Listener:
            def __init__(self, on_wake):
                Listener.instance, self.on_wake, self.started, self.looks = self, on_wake, [], []
                self.missing, self.problem = False, None

            def start(self, microphone, sensitivity):
                self.started.append((microphone, sensitivity))

            def stop(self):
                self.started.append("stopped")

            def set_sensitivity(self, sensitivity):
                self.started.append(("sensitivity", sensitivity))

            def look(self, dictating, claude_speaking):
                self.looks.append((dictating, claude_speaking))

        class Recorder:
            recording, asked = False, None

            def start(self, language, hold=True, microphone=None, wait_for_speech=None, ignore_first=0.0):
                Recorder.recording, Recorder.asked = True, (hold, microphone, wait_for_speech, ignore_first)

            def stop(self):
                Recorder.recording = False

        class Player:
            """The beep, playing until the test says it has played."""
            def __init__(self):
                self.played = False

            def poll(self):
                return 0 if self.played else None

        beeps = []

        def play(folder):
            beeps.append(Player())
            return beeps[-1]

        from unittest import mock
        from voice_console import dictation_ui
        from voice_console import settings as settings_dialog
        with mock.patch.object(dictation_ui.wake, "WakeListener", Listener), \
                mock.patch.object(dictation_ui.wake, "play_beep", play), \
                mock.patch.object(dictation_ui.DictationControl, "wake_supported", staticmethod(lambda: True)), \
                mock.patch.object(dictation_ui, "microphones", lambda: found), \
                mock.patch.object(settings_dialog, "microphones", lambda: found):
            window = MainWindow(self.folder, dictation_recorder=Recorder())
            control = window.dictation
            listener = Listener.instance
            self.assertEqual(listener.started, [])  # off until switched on
            control.set_microphone(razer)
            control.set_wake_on(True)
            self.assertEqual(listener.started[-1], (razer, "normal"))  # same as dictation, until told otherwise
            control.set_wake_microphone(camera)
            self.assertEqual(listener.started[-1], (camera, "normal"))
            self.assertEqual(control.wake_words(), "Listening for “Hey Jarvis” on Creative Live! Cam.")
            control.set_sensitivity("high")
            self.assertEqual(listener.started[-1], ("sensitivity", "high"))
            control.look(True, False)
            self.assertEqual(listener.looks, [(True, False)])
            # Where no meters look (Windows): the console tells it, from the recording and the mouth's own note.
            now = time.time() * 1000
            (self.folder / "saying.json").write_text(json.dumps({"text": "Hi.", "at": now - 500, "ms": 2000, "n": 1}),
                                                     encoding="utf-8")
            control.look_without_meters()
            self.assertEqual(listener.looks[-1], (False, True))
            self.assertFalse(dictation_ui.voice_playing(self.folder, now + 1600))  # that sentence has ended
            (self.folder / "saying.json").unlink()
            self.assertFalse(dictation_ui.voice_playing(self.folder))

            listener.on_wake()  # heard: a beep, then the dictation on the dictation's microphone
            self.assertEqual(len(beeps), 1)
            self.assertEqual(control.note.text(), "Heard you: talk after the beep…")
            self.assertFalse(self.wait_until(lambda: Recorder.recording, 0.5))  # not while the beep plays
            listener.on_wake()  # heard again meanwhile: one beep is enough
            self.assertEqual(len(beeps), 1)
            beeps[0].played = True
            self.assertTrue(self.wait_until(lambda: Recorder.recording))
            self.assertEqual(Recorder.asked, (False, razer, dictation_ui.WAKE_WAIT, dictation_ui.BEEP_ECHO))
            self.assertEqual(control.note.text(), "Listening… stop talking to send.")
            listener.on_wake()  # heard again while it records: nothing more
            self.assertEqual(len(beeps), 1)
            control.finished.emit("What is the weather like", "")
            request = sorted((self.folder / "inbox").glob("*-console.json"))[-1]
            self.assertEqual(json.loads(request.read_text(encoding="utf-8")),
                             {"v": 1, "kind": "message", "text": "What is the weather like", "from": "computer"})

            settings = window.show_settings()
            self.assertEqual(settings.microphone.currentData(), razer)
            self.assertEqual(settings.wake_microphone.currentData(), camera)
            self.assertEqual(settings.wake_microphone.itemText(0), "Same as dictation")
            self.assertEqual(settings.sensitivity.currentData(), "high")
            self.assertTrue(settings.wake_on.isChecked())
            self.assertEqual(settings.wake_words.text(), "Listening for “Hey Jarvis” on Creative Live! Cam.")
            settings.wake_microphone.setCurrentIndex(0)  # back to the dictation's
            self.assertEqual(listener.started[-1], (razer, "high"))
            control.set_wake_on(False)
            self.assertEqual(listener.started[-1], "stopped")
            self.assertTrue(control.wake_words().startswith("Off."))
            window.quit()

    def wait_until(self, check, seconds=3.0):
        deadline = time.time() + seconds
        while time.time() < deadline:
            QApplication.processEvents()
            if check():
                return True
            time.sleep(0.01)
        return check()

    def test_a_right_click_saves_a_copy_or_shows_the_file_in_its_folder(self):
        from voice_console import conversation as conversation_module
        from voice_console.transcript import Attachment, _sent
        report = self.folder / "report.pdf"
        report.write_bytes(b"%PDF-1.7 report")
        opened, shown = [], []
        old = conversation_module.open_file, conversation_module.show_in_folder, conversation_module.QFileDialog
        conversation_module.open_file = opened.append  # never the real file manager or apps in a test
        conversation_module.show_in_folder = shown.append
        chosen = [str(self.folder / "copy.pdf")]

        class Dialog:
            @staticmethod
            def getSaveFileName(parent, title, start):
                Dialog.start = start
                return chosen[0], ""
        conversation_module.QFileDialog = Dialog
        try:
            from PySide6.QtWidgets import QWidget
            parent = QWidget()
            menu = conversation_module.attachment_menu(_sent(str(report)), parent)
            actions = {action.text(): action for action in menu.actions()}
            self.assertEqual(list(actions), ["Open", "Save as…", "Show in folder"])
            actions["Open"].trigger()
            actions["Show in folder"].trigger()
            self.assertEqual((opened, shown), ([str(report)], [str(report)]))
            actions["Save as…"].trigger()
            self.assertEqual((self.folder / "copy.pdf").read_bytes(), b"%PDF-1.7 report")
            self.assertEqual(Path(Dialog.start).name, "report.pdf")
            # A pasted picture is in the transcript only: it can be saved, named by its kind.
            pasted = Attachment(id="p1", name="Picture (png)", picture=True, data=b"\x89PNG-data", media="image/png")
            menu = conversation_module.attachment_menu(pasted, parent)
            self.assertEqual([action.text() for action in menu.actions()], ["Save as…"])
            chosen[0] = str(self.folder / "picture.png")
            menu.actions()[0].trigger()
            self.assertEqual(Path(Dialog.start).name, "Picture.png")
            self.assertEqual((self.folder / "picture.png").read_bytes(), b"\x89PNG-data")
            # Cancelled: nothing written.
            chosen[0] = ""
            self.assertIsNone(conversation_module.save_copy(pasted, parent))
        finally:
            conversation_module.open_file, conversation_module.show_in_folder, conversation_module.QFileDialog = old

    def test_claudes_choices_are_buttons_that_answer_the_chat(self):
        from PySide6.QtWidgets import QPushButton
        session = "choices-1"
        ask = {"type": "assistant", "uuid": "a1", "message": {"content": [{"type": "tool_use",
               "name": "mcp__ccd_turn__wrap_up", "input": {"recap": "Done.", "ask": "Add it?",
               "actions": [{"label": "Yes, add it"}, {"label": "Not yet"}]}}]}}
        self.transcript(session, [
            {"type": "user", "uuid": "u1", "message": {"content": "Hello there"}},
            {"type": "assistant", "uuid": "a0", "message": {"content": [{"type": "tool_use", "name": "AskUserQuestion",
             "input": {"questions": [{"question": "Old question?", "options": [{"label": "A"}, {"label": "B"}]}]}}]}},
            {"type": "user", "uuid": "r0", "message": {"content": [{"type": "tool_result", "content": "answered"}]},
             "toolUseResult": {"answers": {"Old question?": "A"}}},
            ask,
            {"type": "assistant", "uuid": "a2", "message": {"content": [{"type": "text", "text": "Closing words."}]}}])
        app = self.folder / "app"
        self.record(app, "local_k1", "Choices", "/home/u/Claude/Voice", 1, bridge_id=session)
        self.write(session, {"title": "Choices", "cwd": "/home/u/Claude/Voice", "onAir": True,
                             "lastUserAt": time.time() * 1000})
        window = MainWindow(self.folder, catalog=AppCatalog(app))
        window.open(window.rows()[0].entry)
        conversation = window.conversation
        bubbles = conversation.bubbles()
        self.assertEqual([(b.message.who, b.message.text) for b in bubbles],
                         [("you", "Hello there"), ("claude", ""), ("you", "A"), ("claude", ""),
                          ("claude", "Closing words.")])
        old, new = bubbles[1].choice_box, bubbles[3].choice_box
        self.assertEqual([b.text() for b in new.buttons[0]], ["Yes, add it", "Not yet"])
        self.assertEqual(len(new.findChildren(QPushButton)), 3)  # and Send, hidden
        # Answered in the app already: the old question takes no click; the newest does, past Claude's last words.
        self.assertFalse(any(b.isEnabled() for b in old.buttons[0]))
        self.assertTrue(all(b.isEnabled() for b in new.buttons[0]))
        self.assertTrue(new.send.isHidden())  # one question, one answer: sent at the click
        new.buttons[0][0].click()
        requests = sorted((self.folder / "inbox").glob("*-console.json"))
        self.assertEqual([json.loads(r.read_text(encoding="utf-8")) for r in requests],
                         [{"v": 1, "kind": "message", "text": "Yes, add it", "from": "computer"}])
        self.assertTrue(new.buttons[0][0].isChecked())
        self.assertFalse(any(b.isEnabled() for b in new.buttons[0]))  # once
        requests[0].unlink()  # taken by the chat
        # A question with several answers, in a chat not on air: picks, then Send; the chat goes on air first, and the
        # answer only once it is (sent before, the chat on air until then would take it).
        self.transcript(session, [{"type": "user", "uuid": "u2", "message": {"content": "Yes, add it"}},
                                  {"type": "assistant", "uuid": "a3", "message": {"content": [{"type": "tool_use",
                                   "name": "AskUserQuestion", "input": {"questions": [
                                       {"question": "Which?", "multiSelect": True,
                                        "options": [{"label": "Buttons"}, {"label": "Voice"}, {"label": "Recap"}]},
                                       {"question": "When?", "options": [{"label": "Now"}, {"label": "Later"}]}]}}]}}])
        conversation.follow()
        self.write(session, {"title": "Choices", "cwd": "/home/u/Claude/Voice", "onAir": False,
                             "lastUserAt": time.time() * 1000})
        self.write("other", {"title": "Other", "cwd": "/home/u/Claude/Voice", "onAir": True,
                             "lastUserAt": time.time() * 1000})
        window.refresh(force=True)
        # The air moved to Other, so the window moved with it; the question is answered from its own chat, shown again
        # from the list (a click puts that chat on air, as always).
        self.assertEqual(conversation.key, "other")
        window.open(next(row.entry for row in window.rows() if row.entry.title == "Choices"))
        box = conversation.bubbles()[-1].choice_box
        self.assertFalse(conversation.bubbles()[3].choice_box.buttons[0][1].isEnabled())  # answered by "you" after it
        self.assertFalse(box.send.isHidden())
        box.buttons[0][0].click()
        box.buttons[0][1].click()
        self.assertFalse(box.send.isEnabled())  # "When?" is not answered yet
        box.buttons[1][1].click()
        box.buttons[1][0].click()  # one answer to it: the other is let go
        self.assertEqual(box.picks(), [["Buttons", "Voice"], ["Now"]])
        box.send.click()
        requests = sorted((self.folder / "inbox").glob("*-console.json"))
        self.assertEqual([json.loads(r.read_text(encoding="utf-8"))["kind"] for r in requests], ["air"])
        requests[0].unlink()
        self.write(session, {"title": "Choices", "cwd": "/home/u/Claude/Voice", "onAir": True,
                             "lastUserAt": time.time() * 1000 + 5})
        self.write("other", {"title": "Other", "cwd": "/home/u/Claude/Voice", "onAir": False,
                             "lastUserAt": time.time() * 1000})
        window.refresh(force=True)
        requests = sorted((self.folder / "inbox").glob("*-console.json"))
        self.assertEqual([json.loads(r.read_text(encoding="utf-8")) for r in requests],
                         [{"v": 1, "kind": "message", "text": "Which? — Buttons, Voice\nWhen? — Now",
                           "from": "computer"}])
        self.assertFalse(box.send.isEnabled())
        window.quit()

    def test_files_wait_in_the_conversation_window_for_the_next_voice_message(self):
        from PySide6.QtCore import QMimeData, QUrl
        from PySide6.QtGui import QColor, QImage
        from voice_console import received
        from voice_console.conversation import local_files
        photo = self.folder / "photo.png"
        image = QImage(300, 200, QImage.Format.Format_RGB32)
        image.fill(QColor("orange"))
        image.save(str(photo))
        notes = self.folder / "notes.pdf"
        notes.write_bytes(b"%PDF")
        session = "files-1"
        self.transcript(session, [{"type": "user", "uuid": "u1", "message": {"content": "Hello there"}}])
        app = self.folder / "app"
        self.record(app, "local_f1", "Files", "/home/u/Claude/Voice", 1, bridge_id=session)
        self.write(session, {"title": "Files", "cwd": "/home/u/Claude/Voice", "onAir": True,
                             "lastUserAt": time.time() * 1000})
        (self.folder / received.NEXT_FILE).write_text('{"paths": ["/left/by/an/earlier/console.png"]}')
        window = MainWindow(self.folder, catalog=AppCatalog(app))
        self.assertFalse((self.folder / received.NEXT_FILE).exists())  # nobody sees those: they never go
        window.open(window.rows()[0].entry)
        conversation = window.conversation
        self.assertTrue(conversation.tray.isHidden())
        # Dropped, the same one twice: each once, listed for the bridge while this chat is on air.
        drop = QMimeData()
        drop.setUrls([QUrl.fromLocalFile(str(photo)), QUrl.fromLocalFile(str(notes)), QUrl.fromLocalFile(str(photo))])
        self.assertEqual(local_files(drop), [str(photo), str(notes), str(photo)])  # as this computer writes them
        conversation.attach(local_files(drop))
        self.assertEqual(conversation.waiting, [str(photo), str(notes)])
        conversation.attach([f"{photo.parent}{os.sep}.{os.sep}{photo.name}"])  # picked again, written otherwise: one
        self.assertEqual(conversation.waiting, [str(photo), str(notes)])
        self.assertFalse(conversation.tray.isHidden())
        self.assertEqual(received.read_next(self.folder), [str(photo), str(notes)])
        self.assertIn("These 2 files go with your next voice message", conversation.tray_words.text())
        # A picture pasted (a screenshot): kept in the Received folder first.
        QApplication.clipboard().setImage(image)
        conversation.paste()
        pasted = Path(conversation.waiting[-1])
        self.assertTrue(pasted.name.startswith("Pasted ") and pasted.suffix == ".png", pasted)
        self.assertEqual(pasted.parent.parent, Path(os.environ["VOICE_CONSOLE_RECEIVED"]))
        self.assertTrue(pasted.exists())
        # ✕ leaves one out.
        conversation.set_waiting([p for p in conversation.waiting if p != str(notes)])
        self.assertEqual(received.read_next(self.folder), [str(photo), str(pasted)])
        # The bridge took them with a voice message: the tray empties.
        (self.folder / received.NEXT_FILE).unlink()
        conversation.follow()
        self.assertEqual(conversation.waiting, [])
        self.assertTrue(conversation.tray.isHidden())
        # Send now: a message of the files from this computer, for the chat on air.
        conversation.attach([str(notes)])
        conversation.send_waiting()
        requests = sorted((self.folder / "inbox").glob("*-console.json"))
        self.assertEqual(json.loads(requests[-1].read_text(encoding="utf-8")),
                         {"v": 1, "kind": "message", "text": f"[Attached: {notes}]", "from": "computer"})
        self.assertFalse((self.folder / received.NEXT_FILE).exists())
        self.assertTrue(conversation.tray.isHidden())
        # Not on air: nothing listed, and Send now waits.
        conversation.attach([str(photo)])
        self.write(session, {"title": "Files", "cwd": "/home/u/Claude/Voice", "onAir": False,
                             "lastUserAt": time.time() * 1000})
        window.refresh(force=True)
        self.assertFalse((self.folder / received.NEXT_FILE).exists())
        self.assertEqual(conversation.tray_words.text(), "Put this chat on air to send them to it.")
        self.assertFalse(conversation.send_now.isEnabled())
        self.write(session, {"title": "Files", "cwd": "/home/u/Claude/Voice", "onAir": True,
                             "lastUserAt": time.time() * 1000})
        window.refresh(force=True)
        self.assertEqual(received.read_next(self.folder), [str(photo)])
        # Closed: files nobody sees waiting go with no voice message.
        conversation.close()
        self.assertFalse((self.folder / received.NEXT_FILE).exists())
        window.quit()

    def test_the_conversation_grows_with_its_window_and_with_ctrl_and_has_the_consoles_background(self):
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        from voice_console.conversation import BASE_WIDTH, PictureLabel
        from PySide6.QtGui import QColor, QImage
        picture = self.folder / "shot.png"
        image = QImage(1600, 800, QImage.Format.Format_RGB32)
        image.fill(QColor("teal"))
        image.save(str(picture))
        session = "conv-z"
        self.transcript(session, [
            {"type": "user", "uuid": "u1", "message": {"content": "Hello there"}},
            {"type": "assistant", "uuid": "a1", "message": {"content": [{"type": "tool_use", "name": "SendUserFile",
                                                                          "input": {"files": [str(picture)]}}]}}])
        app = self.folder / "app"
        self.record(app, "local_z1", "Zoom", "/home/u/Claude/Voice", 1, bridge_id=session)
        place_file = self.folder / "window.json"
        window = MainWindow(self.folder, catalog=AppCatalog(app), place_file=place_file)
        window.open(window.rows()[0].entry)
        conversation = window.conversation
        self.assertEqual(conversation.backdrop.kind, "plain")  # the console's background: plain by default
        window.set_background("space")
        self.assertEqual(conversation.backdrop.kind, "space")
        self.assertIs(conversation.backdrop.player, window.backdrop.player)  # one player for both windows
        window.set_background("rain")
        self.assertEqual(conversation.backdrop.kind, "rain")
        self.assertTrue(conversation.backdrop.on)  # it rains there too
        conversation.resize(BASE_WIDTH, 700)
        conversation.apply_zoom()
        self.assertEqual(conversation.zoom, 1.0)
        self.assertEqual(conversation.bubbles()[1].findChildren(PictureLabel)[0].pixmap().width(), 360)
        conversation.resize(BASE_WIDTH * 3 // 2, 700)  # half as wide again: half as large again
        conversation.apply_zoom()
        self.assertEqual(conversation.zoom, 1.5)
        self.assertIn("font-size: 15.8pt", conversation.content.styleSheet())
        self.assertEqual(conversation.bubbles()[1].findChildren(PictureLabel)[0].pixmap().width(), 540)
        self.assertEqual(len(conversation.bubbles()), 2)  # drawn again, none lost
        conversation.resize(BASE_WIDTH * 4, 700)
        conversation.apply_zoom()
        self.assertEqual(conversation.zoom, 2.0)  # twice at most, by the width
        conversation.choose_zoom(1)  # Ctrl and +
        self.assertEqual(conversation.zoom, 2.2)
        wheel = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(0, 0), QPoint(0, -120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.ControlModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(conversation.scroll.viewport(), wheel)  # Ctrl and the wheel, down: smaller
        self.assertEqual(conversation.zoom_chosen, 1.0)
        conversation.choose_zoom(1)
        self.assertEqual(json.loads(place_file.read_text())["conversationZoom"], 1.1)  # remembered
        conversation.choose_zoom(0)  # Ctrl+0
        self.assertEqual(conversation.zoom_chosen, 1.0)
        window.quit()

    def test_closing_the_console_with_the_conversation_open_only_hides_it(self):
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": True,
                           "lastUserAt": time.time() * 1000})
        window = MainWindow(self.folder, catalog=AppCatalog(app))
        window.show()
        window.open(window.rows()[0].entry)
        window.close()
        self.assertFalse(window.isVisible())
        self.assertTrue(window.timer.isActive())  # still working: the air, the phone, the sounds
        window.show_again()
        self.assertTrue(window.isVisible())
        window.close()
        window.conversation.close()  # the last window: the console ends now
        self.assertFalse(window.timer.isActive())
        # Quit ends both at once.
        window = MainWindow(self.folder, catalog=AppCatalog(app))
        window.show()
        window.open(window.rows()[0].entry)
        window.quit()
        self.assertFalse(window.conversation.isVisible())
        self.assertFalse(window.timer.isActive())

    def test_the_phone_is_told_every_chat_by_project(self):
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        self.record(app, "local_b1", "Proxmox", "/home/u/Claude/Server", 30, bridge_id="bbb")
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": True,
                           "lastUserAt": time.time() * 1000})
        window = MainWindow(self.folder, catalog=AppCatalog(app))
        chats = window.reader.read()
        from voice_console.catalog import group
        from voice_console.sessions import on_air
        state = phone_state(chats, on_air(chats), "computer", group(AppCatalog(app).read(), chats, on_air(chats)))
        self.assertEqual(state["onAir"], "aaa")
        self.assertEqual(state["bar"], {"number": "3", "size": "medium"})  # the voice's bar, unless chosen
        self.assertEqual([c["id"] for c in state["chats"]], ["aaa"])  # what phone apps before 0.7.0 list
        self.assertEqual([(p["name"], p["hint"]) for p in state["projects"]], [("Voice", ""), ("Server", "")])
        voice, server = (p["chats"][0] for p in state["projects"])
        self.assertEqual((voice["id"], voice["app"], voice["running"], voice["onAir"]), ("aaa", "local_a1", True, True))
        # Not running: no bridge id to put on air, only the app's id to open it with.
        self.assertEqual((server["id"], server["app"], server["running"], server["onAir"]),
                         (None, "local_b1", False, False))
        window.close()

    def test_claudes_graph_says_when_the_voice_goes_to_the_phone(self):
        from voice_console.levels import CLAUDE
        window = MainWindow(self.folder)
        self.assertIsNone(window.graphs[CLAUDE].status)
        (self.folder / "heard-from.json").write_text('{"from": "phone", "at": 1}')
        window.refresh()
        self.assertEqual(window.graphs[CLAUDE].status, "On the phone")
        (self.folder / "heard-from.json").write_text('{"from": "computer", "at": 2}')
        window.refresh()
        self.assertIsNone(window.graphs[CLAUDE].status)
        window.close()

    def test_the_other_sounds_controls_write_the_mixers_settings(self):
        class Sounds:
            released = False

            def release(self):
                self.released = True

        sounds = Sounds()
        window = MainWindow(self.folder, sounds=sounds)
        self.assertEqual(window.others_slider.value(), 33)
        self.assertTrue(window.mute_on.isChecked())
        window.others_slider.setValue(50)
        self.assertEqual(window.others_value.text(), "50 %")
        window.save_others()
        window.mute_off.click()
        data = json.loads((self.folder / "mixer.json").read_text())
        self.assertEqual((data["othersWhileClaude"], data["muteOthersWhileTalking"]), (50, False))
        window.close()
        self.assertTrue(sounds.released)  # every sound back as it was when the console closes
        again = MainWindow(self.folder, sounds=Sounds())
        self.assertEqual((again.others_slider.value(), again.mute_off.isChecked()), (50, True))
        again.close()

    def test_full_screen_is_a_stage_that_the_console_feeds_and_waits_behind(self):
        made = []

        class FakeStage:
            def __init__(self, leave, state, settings, background):
                self.leave, self.state, self.settings, self.background = leave, state, settings, background
                self.opened_on, self.shut_down, self.said = None, False, []
                made.append(self)

            def say(self, text, ms):
                self.said.append((text, ms))

            def open_on(self, screen):
                self.opened_on = screen

            def leave_desktop(self):
                pass

            def shut(self):
                self.shut_down = True

        from voice_console import scene as scene_module
        scene_module.write_settings(self.folder / "scene.json", bar="2")
        window = MainWindow(self.folder, scene_factory=FakeStage, look=self.folder / "look.json")
        window.scene_file = self.folder / "scene.json"
        window.set_background("network")
        saying = self.folder / "saying.json"  # the mouth's (the bridge's folder): said before the stage
        saying.write_text('{"text": "Before.", "at": 1, "ms": 500, "n": 7}', encoding="utf-8")
        window.show()
        app.processEvents()
        button = next(b for b in window.findChildren(window_module.QPushButton) if b.text() == "⛶")
        button.click()
        stage = made[0]
        self.assertIs(window.scene, stage)
        self.assertFalse(window.isVisible())  # the console waits hidden behind the stage
        self.assertTrue(backdrop_module._stage["up"])  # the windows' backgrounds rest meanwhile
        self.assertEqual(stage.settings, {"bar": "2"})
        self.assertEqual(stage.background, "network")
        self.assertIsNotNone(stage.opened_on)
        self.assertFalse(stage.state.on_air)  # no chat on air here
        # The graphs' steps reach it twenty times a second.
        window.move_graphs()
        self.assertEqual(stage.state.levels[-1], 0.0)  # (no meters here: silence)
        window._wake_glow()
        self.assertEqual(stage.state.glow, 1.0)
        # Subtitles: each sentence the mouth starts reaches the stage once; what was said before it, never.
        window.pass_saying()
        self.assertEqual(stage.said, [])
        saying.write_text('{"text": "Now.", "at": 2, "ms": 800, "n": 8}', encoding="utf-8")
        window.pass_saying()
        window.pass_saying()
        self.assertEqual(stage.said, [("Now.", 800)])
        # Esc on the stage: back to the console.
        stage.leave()
        self.assertTrue(stage.shut_down)
        self.assertIsNone(window.scene)
        self.assertTrue(window.isVisible())
        self.assertFalse(backdrop_module._stage["up"])
        # The menu and F11 go in too; closing the console takes the stage down with it.
        action = next(a for a in window.menu.actions() if a.text() == "Full screen")
        self.assertEqual(action.shortcut().toString(), "F11")
        action.trigger()
        self.assertIs(window.scene, made[1])
        window.show()
        window.close()
        self.assertTrue(made[1].shut_down)
        self.assertIsNone(window.scene)
        self.assertFalse(backdrop_module._stage["up"])

    def test_without_pipewire_the_other_sounds_controls_are_left_out(self):
        window = MainWindow(self.folder)
        self.assertIsNone(window.others_slider)
        self.assertIsNone(window.mute_on)
        window.close()

    def test_a_long_microphone_name_stays_inside_the_settings_window(self):
        window = MainWindow(self.folder, look=self.folder / "look.json")
        self.addCleanup(window.close)
        settings = window.show_settings()
        settings.microphone.addItem("82801I (ICH9 Family) HD Audio Controller (QEMU Virtual Machine) Analog Stereo", "a")
        page = settings.page_scrolls["Dictation"]
        self.assertLessEqual(page.widget().minimumSizeHint().width() + settings.topics.width(), settings.width())

    def test_settings_end_with_the_signature(self):
        window = MainWindow(self.folder, look=self.folder / "look.json")
        self.addCleanup(window.close)
        settings = window.show_settings()
        self.assertEqual(settings.findChild(QLabel, "signatureMark").text(), "HOME LAB")
        self.assertEqual(settings.findChild(QLabel, "signatureLine").text(), "by the mechanic")

    def test_in_the_light_theme_a_video_shows_with_no_veil_and_the_headings_on_it_turn_white(self):
        """The person's choice (2026-11-03): a light veil washed the video out on Windows' light theme."""
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import QLabel
        from voice_console import backdrop

        def headings(widget):
            return [label for label in widget.findChildren(QLabel) if label.objectName() in ("title", "heading")]

        self.assertEqual(backdrop.VEIL[False], 0.0)
        self.assertGreater(backdrop.VEIL[True], 0.0)  # dark: the veil stays
        window = MainWindow(self.folder, look=self.folder / "look.json")
        self.addCleanup(window.close)
        try:
            theme.apply(app, dark=False)
            settings = window.show_settings()  # a dialog of the window's own, not on the video
            window.set_background("core")
            self.assertTrue(window.backdrop.property("overVideo"))
            self.assertTrue(headings(window.backdrop))
            for label in headings(window.backdrop):
                self.assertIsNotNone(label.graphicsEffect(), label.text())  # a shadow for the video's bright parts
                self.assertEqual(label.palette().color(QPalette.ColorRole.WindowText).name(), "#ffffff", label.text())
            self.assertTrue(headings(settings))
            for label in headings(settings):  # white on white in Settings once (2026-11-03): the theme's own colour
                self.assertIsNone(label.graphicsEffect(), label.text())
                self.assertEqual(label.palette().color(QPalette.ColorRole.WindowText).name(), theme.LIGHT.text,
                                 label.text())
            settings.close()
            window.set_background("rain")  # the rain is drawn in the theme's own colours: as before
            self.assertFalse(window.backdrop.property("overVideo"))
            self.assertTrue(all(label.graphicsEffect() is None for label in headings(window.backdrop)))
            window.set_background("core")
            theme.apply(app, dark=True)
            window._over_video()  # as when the system's scheme changes
            self.assertFalse(window.backdrop.property("overVideo"))
            self.assertNotEqual(headings(window.backdrop)[0].palette().color(QPalette.ColorRole.WindowText).name(),
                                "#ffffff")
        finally:
            theme.apply(app, dark=False)
            window.set_background("plain")

    def test_the_background_is_chosen_remembered_and_rests_while_minimized(self):
        look = self.folder / "look.json"
        window = MainWindow(self.folder, look=look)
        settings = window.show_settings()
        self.assertEqual(settings.background.currentData(), "plain")  # off until one is chosen
        self.assertEqual([settings.background.itemData(i) for i in range(settings.background.count())],
                         ["plain", "rain", "core", "space", "space2", "network"])
        window.show()
        app.processEvents()
        self.assertFalse(window.backdrop.timer.isActive())
        settings.background.setCurrentIndex(settings.background.findData("rain"))
        self.assertTrue(window.backdrop.timer.isActive())
        window.showMinimized()
        app.processEvents()
        self.assertFalse(window.backdrop.timer.isActive())
        window.showNormal()
        app.processEvents()
        settings.background.setCurrentIndex(settings.background.findData("core"))
        self.assertFalse(window.backdrop.timer.isActive())  # no rain under a video
        self.assertTrue(window.backdrop.player.running())
        self.assertTrue(theme._glass)  # the cards let it show through
        window.showMinimized()
        app.processEvents()
        self.assertFalse(window.backdrop.player.running())  # minimized: the video rests
        window.showNormal()
        app.processEvents()
        self.assertTrue(window.backdrop.player.running())
        self.assertEqual(json.loads(look.read_text()), {"background": "core"})
        settings.background.setCurrentIndex(settings.background.findData("plain"))
        self.assertIsNone(window.backdrop.player)
        self.assertFalse(theme._glass)
        settings.background.setCurrentIndex(settings.background.findData("network"))
        window.close()
        again = MainWindow(self.folder, look=look)
        self.assertEqual(again.show_settings().background.currentData(), "network")
        again.close()

    def test_the_reopen_switch_shows_the_last_chat_and_is_left_out_without_a_reopener(self):
        from voice_console.reopen import AppChat

        class Reopener:
            on, last, looks = True, AppChat("local_1", "Continue MD2"), []

            def look(self, *args):
                self.looks.append(args)

            def set_on(self, on):
                self.on = on

        reopener = Reopener()
        window = MainWindow(self.folder, reopener=reopener)
        self.assertTrue(reopener.looks)  # it looks whether Settings is open or not
        settings = window.show_settings()
        self.assertTrue(settings.reopen_on.isChecked())
        self.assertEqual(settings.reopen_note.text(), "Last chat on air: Continue MD2")
        settings.reopen_off.click()
        self.assertFalse(reopener.on)
        window.close()
        plain = MainWindow(self.folder)
        self.assertIsNone(plain.show_settings().reopen_on)
        plain.close()

    def test_the_login_switch_writes_and_removes_the_entry(self):
        entry = self.folder / "autostart" / "voice-console.desktop"
        window = MainWindow(self.folder, autostart_file=entry)
        settings = window.show_settings()
        self.assertTrue(settings.login_off.isChecked())
        settings.login_on.click()
        self.assertTrue(entry.exists())
        self.assertTrue(settings.login_on.isChecked())
        window.close()
        again = MainWindow(self.folder, autostart_file=entry)
        settings = again.show_settings()
        self.assertTrue(settings.login_on.isChecked())
        settings.login_off.click()
        self.assertFalse(entry.exists())
        again.close()

    def test_the_phone_card_says_how_a_phone_reaches_this_computer_away_from_home(self):
        from voice_console.phone import PhoneLink
        from voice_console.phone_card import PhoneCard
        link = PhoneLink(self.folder / "config", host="127.0.0.1")
        card = PhoneCard(link, addresses=lambda: ["192.168.1.10", "100.101.102.103"])
        self.assertEqual(card.away.text(), "Away from home: through Tailscale, at 100.101.102.103.")
        home_only = PhoneCard(link, addresses=lambda: ["192.168.1.10"])
        self.assertEqual(home_only.away.text(), "Away from home: not set up (Help → Away from home).")

    def test_mixer_slider_writes_the_volume_for_the_mouth(self):
        (self.folder / "mixer.json").write_text('{"claudeVoice": 40}')
        for dark in (False, True):
            theme.apply(app, dark=dark)
            window = MainWindow(self.folder)
            self.assertEqual(window.voice_slider.value(), 40)
            self.assertEqual(window.voice_value.text(), "40 %")
            window.voice_slider.setValue(65)
            self.assertEqual(window.voice_value.text(), "65 %")
            self.assertTrue(window._volume_timer.isActive())  # written a moment later, not on every step of a drag
            window.save_volume()
            mixer = json.loads((self.folder / "mixer.json").read_text())
            self.assertEqual(mixer["claudeVoice"], 65)
            self.assertIn("voiceLanguage", mixer)  # Claude's voice, settled to the dictation's language on start
            window.voice_slider.setValue(40)
            window.close()  # a change still waiting is written on closing
            self.assertEqual(json.loads((self.folder / "mixer.json").read_text())["claudeVoice"], 40)

    def test_the_wheel_over_the_mixer_scrolls_the_page_and_moves_no_volume(self):
        """Scrolling the console with the wheel passes over the mixer: it scrolls on, as in Settings, and no volume
        moves, the system's microphone least of all (seen 2026-11-27: Microphone 67 → 37 %). A click still moves one."""
        from unittest import mock
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        from voice_console import mic_volume
        razer = "alsa_input.usb-Razer-00.mono-fallback"
        writes = []
        with mock.patch.object(window_module.mic_volume, "available", lambda: True), \
                mock.patch.object(window_module.mic_volume, "default_microphone", lambda: razer), \
                mock.patch.object(window_module.mic_volume, "read_level",
                                  lambda name, nodes=None: mic_volume.Level(67, False)), \
                mock.patch.object(window_module.mic_volume, "write_level",
                                  lambda name, percent: writes.append((name, percent)) or True), \
                mock.patch.object(window_module, "list_nodes", lambda: []), \
                mock.patch.object(window_module, "microphones", lambda: [Microphone(razer, "Razer")]):
            window = MainWindow(self.folder)
            window._mic_look.stop()
            window.resize(window.width(), 300)  # short: the page scrolls
            window.show()
            QApplication.instance().processEvents()
            self.assertGreater(window.scroll.verticalScrollBar().maximum(), 0)
            microphone = window.mic_rows[0][3]
            voice = window.voice_slider.value()
            for slider in (window.voice_slider, microphone):
                for steps in (-120, 120, -120):
                    wheel = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, steps),
                                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                        Qt.ScrollPhase.NoScrollPhase, False)
                    QApplication.sendEvent(slider, wheel)
            self.assertEqual(window.voice_slider.value(), voice)
            self.assertEqual(microphone.value(), 67)
            self.assertGreater(window.scroll.verticalScrollBar().value(), 0)  # the page moved instead
            QApplication.instance().processEvents()
            self.assertEqual(writes, [])
            self.assertFalse(window._volume_timer.isActive())
            microphone.setValue(55)  # a click or the keys still move it
            self.assertTrue(self.wait_until(lambda: writes == [(razer, 55)]))
            window.close()

    def test_mixer_says_when_the_volume_cannot_be_saved(self):
        (self.folder / "mixer.json").mkdir()  # a folder where the file should be: the write fails
        window = MainWindow(self.folder)
        self.assertEqual(window.voice_slider.value(), 100)
        window.voice_slider.setValue(30)
        window.save_volume()
        self.assertEqual(window.voice_value.text(), "Not saved")
        self.assertIn("could not be saved", window.voice_value.toolTip())
        window.close()

    def test_graphs_move_with_the_meters_and_stop_with_the_window(self):
        class FakeMeters:
            def __init__(self):
                self.started = self.stopped = False
                self.levels = {"claude": [0.2, 0.7], "you": []}
                self.person = "idle"

            def person_state(self):
                return self.person

            def start(self):
                self.started = True

            def stop(self):
                self.stopped = True

            def take(self, voice):
                values, self.levels[voice] = self.levels[voice], []
                return values

        meters = FakeMeters()
        for dark in (False, True):
            theme.apply(app, dark=dark)
            meters.levels = {"claude": [0.2, 0.7], "you": []}
            window = MainWindow(self.folder, meters)
            self.assertTrue(meters.started)
            self.assertTrue(window.graph_timer.isActive())
            window.move_graphs()
            self.assertEqual(window.graphs["claude"].values[-1], 0.7)  # the loudest since the last step
            self.assertEqual(window.graphs["you"].values[-1], 0.0)
            window.move_graphs()
            self.assertEqual(window.graphs["claude"].values[-1], 0.0)  # nothing new: silence
            window.graphs["you"].set_values([0.5] * 10)
            window.grab()  # draws without failing
            self.assertIsNone(window.graphs["you"].status)
            meters.person = "recording"  # Spokenly keeps the microphone: steps are marked, and the graph says so
            window.move_graphs()
            self.assertEqual(window.graphs["you"].values[-1], -1.0)
            self.assertEqual(window.graphs["you"].status, "Recording")
            self.assertTrue(window.voices_note.isHidden())  # why it says Recording is told in Help
            window.grab()
            meters.person = "idle"
            window.move_graphs()
            self.assertEqual(window.graphs["you"].values[-1], 0.0)
            self.assertIsNone(window.graphs["you"].status)
            window.close()
            self.assertTrue(meters.stopped)
            self.assertFalse(window.graph_timer.isActive())

    def test_the_conversation_window_has_the_full_screens_bar_and_says_app_or_terminal(self):
        from PySide6.QtCore import QSize
        from voice_console import scene
        from voice_console.conversation import BAR_MARGIN

        class FakeMeters:
            levels = {"claude": [], "you": []}

            def person_state(self):
                return "idle"

            def start(self):
                pass

            def stop(self):
                pass

            def take(self, voice):
                values, self.levels[voice] = self.levels[voice], []
                return values

        app_folder = self.folder / "app"
        self.record(app_folder, "local_v1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": True,
                           "lastUserAt": time.time() * 1000})
        for dark in (False, True):
            theme.apply(app, dark=dark)
            meters = FakeMeters()
            window = MainWindow(self.folder, meters, catalog=AppCatalog(app_folder), open_chat=lambda app_id: True)
            scene.write_settings(window.scene_file, bar="1", barSize="small")
            window.open(next(r.entry for r in window.rows() if r.entry.title == "Voice bridge"))
            conversation = window.conversation
            self.assertEqual((conversation.place_tag.text(), conversation.place_tag.toolTip()),
                             ("App", "A chat of the Claude app."))
            import dataclasses
            conversation.set_entry(dataclasses.replace(conversation.entry, app_id=None))  # no record: a terminal's
            self.assertEqual((conversation.place_tag.text(), conversation.place_tag.property("place")),
                             ("Terminal", "terminal"))
            conversation.set_entry(None)
            self.assertTrue(conversation.place_tag.isHidden())
            # The bar chosen for the full screen, at its size, in a strip of its own under the messages.
            bar = conversation.voice_bar
            self.assertFalse(bar.isHidden())
            self.assertEqual(scene.bar_room("1")[1], bar.inner)
            conversation.resize(1920, 1040)
            app.processEvents()
            wide, tall = bar.bar_size()
            # Small: a quarter of the width, unless taller than 8 % of the height (bar 1 is a tall one).
            self.assertAlmostEqual(wide, min(1920 * 0.24, 1040 * 0.08 * 1800 / 446), delta=1)
            self.assertEqual(bar.height(), int(-(-tall // 1)))  # …and the strip as tall as the bar
            conversation.resize(560, 760)
            app.processEvents()
            self.assertLessEqual(bar.bar_size()[0], 560 - 2 * BAR_MARGIN)  # a narrow window: as if wider, within it
            self.assertGreater(bar.bar_size()[0], 560 * 0.24)
            # Silent: nothing drawn; a voice: it fades in, in that voice's colour; then out again.
            self.assertEqual(bar.wave.bar, 0.0)
            meters.levels = {"claude": [0.8], "you": []}
            window.move_graphs()
            self.assertGreater(bar.wave.bar, 0.0)
            self.assertEqual((bar.wave.speaker_color, bar.wave.levels[-1]), ("success", 0.8))
            meters.levels = {"claude": [], "you": [0.9]}
            window.move_graphs()
            self.assertEqual(bar.wave.speaker_color, "accent")
            conversation.grab()  # draws without failing, over the theme's own background (a plate when it is light)
            self.assertEqual(bar.dark_behind, dark)
            bar.wave.heard_at = -1e9
            for _ in range(20):
                window.move_graphs()
            self.assertEqual(bar.wave.bar, 0.0)
            # Another bar and size in Settings: the conversation window's changes at once.
            settings = window.show_settings()
            settings.scene_bar_size.setCurrentIndex(settings.scene_bar_size.findData("large"))
            settings.scene_bar.setCurrentIndex(settings.scene_bar.findData("3"))
            self.assertEqual(scene.read_settings(window.scene_file)["barSize"], "large")
            self.assertEqual((bar.inner, bar.share), (scene.bar_room("3")[1], 0.44))
            self.assertEqual(window.bar, ("3", "large"))  # and the phone is told of it
            self.assertEqual(phone_state([], None, "computer", bar=window.bar)["bar"], {"number": "3", "size": "large"})
            settings.close()
            conversation.close()
            window.close()
        # Where no voice is measured, no room is kept for the bar.
        window = MainWindow(self.folder, catalog=AppCatalog(app_folder), open_chat=lambda app_id: True)
        window.open(window.rows()[0].entry)
        self.assertTrue(window.conversation.voice_bar.isHidden())
        window.conversation.close()
        window.close()

    def test_without_meters_the_graphs_stay_still_and_say_why(self):
        window = MainWindow(self.folder)
        self.assertFalse(window.graph_timer.isActive())
        self.assertIn("PipeWire", window.voices_note.text())
        self.assertFalse(window.voices_note.isHidden())
        window.close()

    def test_columns_follow_the_width(self):
        self.assertEqual(columns_for(460), 1)
        self.assertEqual(columns_for(2 * COLUMN_MIN + 18 + 36 - 1), 1)
        self.assertEqual(columns_for(2 * COLUMN_MIN + 18 + 36), 2)
        self.assertEqual(columns_for(3 * COLUMN_MIN + 2 * 18 + 36 - 1), 2)
        self.assertEqual(columns_for(3 * COLUMN_MIN + 2 * 18 + 36), 3)
        self.assertEqual(columns_for(5000), 3)

    def test_the_cards_move_into_columns_as_the_window_widens(self):
        from voice_console.phone import PhoneLink
        self.write("aaa", {"title": "Continue MD", "cwd": "/home/u/Claude/Voice", "onAir": True})
        link = PhoneLink(self.folder / "config", host="127.0.0.1")
        window = MainWindow(self.folder, link=link)
        window.show()

        def columns():
            app.processEvents()
            app.processEvents()
            blocks = {window.phone_block: "phone", window.air_block: "air", window.voices_block: "voices",
                      window.mixer_block: "mixer", window.chats_block: "chats", window.routines_block: "routines"}
            found = []
            for i in range(window.columns.count()):
                column = window.columns.itemAt(i).layout()
                found.append([blocks[column.itemAt(j).widget()] for j in range(column.count())
                              if column.itemAt(j).widget() in blocks])
            return found

        window.resize(460, 900)
        self.assertEqual(columns(), [["phone", "air", "voices", "mixer", "chats", "routines"]])
        window.resize(1000, 900)
        self.assertEqual(columns(), [["phone", "air", "chats"], ["voices", "mixer", "routines"]])
        self.assertGreater(window.voices_block.x(), window.air_block.x() + 300)  # side by side, not under
        window.resize(1400, 900)
        self.assertEqual(columns(), [["phone", "routines"], ["air", "chats"], ["voices", "mixer"]])
        self.assertEqual(len(window.rows()), 1)  # the chat list is drawn again in its new column
        window.resize(460, 900)
        self.assertEqual(columns(), [["phone", "air", "voices", "mixer", "chats", "routines"]])
        window.close()
        without_phone = MainWindow(self.folder)
        without_phone.arrange(3)
        self.assertEqual(without_phone.columns.count(), 2)  # no empty column where the phone would be
        without_phone.close()

    def test_the_window_remembers_its_size(self):
        window_file = self.folder / "window.json"
        window = MainWindow(self.folder, place_file=window_file)
        window.show()
        window.resize(720, 520)  # within the offscreen screen (800×600)
        app.processEvents()
        window.close()
        self.assertIn("geometry", place.read(window_file))
        again = MainWindow(self.folder, place_file=window_file)
        self.assertTrue(place.restore(again, window_file))
        self.assertEqual((again.width(), again.height()), (720, 520))
        again.close()
        unsaved = MainWindow(self.folder)  # pictures and tests never touch the real window's place
        unsaved.show()
        unsaved.close()
        self.assertFalse((Path(_CONFIG.name) / "window.json").exists())

    def test_leaving_the_full_screen_gives_the_console_back_its_size_and_columns(self):
        told = []  # whether the console was shown when the desktop was told the stage is over

        class Stage:
            def __init__(self, leave, state, settings, background):
                pass

            def open_on(self, screen):
                pass

            def leave_desktop(self):
                told.append(window.isVisible())

            def shut(self):
                pass

        window = MainWindow(self.folder, scene_factory=Stage, look=self.folder / "look.json")
        window.scene_file = self.folder / "scene.json"
        window.show()
        window.resize(460, 900)
        QApplication.processEvents()
        self.assertEqual(window.column_count, 1)
        window.enter_scene()
        self.assertFalse(window.isVisible())
        window.resize(1400, 900)  # what the desktop may do with it while it is hidden (three columns: 2026-11-03)
        window.leave_scene()
        QApplication.processEvents()
        self.assertTrue(window.isVisible())
        self.assertEqual(window.size().width(), 460)
        self.assertEqual(window.column_count, 1)
        # Told before it showed: shown while the stage is up, the desktop deals it into the stage's middle (2380×1555).
        self.assertEqual(told, [False])
        window.close()

    def test_full_screen_opens_on_the_screen_chosen_while_it_is_there_and_tells_the_chat(self):
        opened = []

        class Stage:
            def __init__(self, leave, state, settings, background):
                self.state = state

            def open_on(self, screen):
                opened.append((screen, self.state.claude.title))

            def say(self, text, ms):
                pass

            def leave_desktop(self):
                pass

            def shut(self):
                pass

        from PySide6.QtGui import QGuiApplication
        from voice_console import scene as scene_module
        self.write("aaa", {"title": "Continue MD", "cwd": "/home/u/Claude/Voice", "onAir": True,
                           "lastUserAt": time.time() * 1000})
        window = MainWindow(self.folder, scene_factory=Stage, look=self.folder / "look.json")
        window.scene_file = self.folder / "scene.json"
        here = QGuiApplication.screens()[-1]
        scene_module.write_settings(window.scene_file, screen=here.name())
        window.show()
        window.enter_scene()
        self.assertEqual(opened[-1], (here, "Continue MD"))
        window.leave_scene()
        scene_module.write_settings(window.scene_file, screen="NOT-CONNECTED-9")
        window.enter_scene()
        self.assertEqual(opened[-1][0], window.screen())  # not connected: the console's own
        window.leave_scene()
        settings = window.show_settings()
        self.assertEqual(settings.scene_screen.itemText(0), "Where the console is")
        self.assertIn("(not connected)", settings.scene_screen.currentText())
        self.assertEqual(settings.scene_screen.count(), 1 + len(QGuiApplication.screens()) + 1)
        self.assertEqual(settings.scene_screen.currentData(), "NOT-CONNECTED-9")
        scene_module.write_settings(window.scene_file, screen="")
        settings.fill_monitors()  # a monitor plugged in or out: the list again, with what is chosen now
        self.assertEqual(settings.scene_screen.currentIndex(), 0)
        self.assertEqual(settings.scene_screen.count(), 1 + len(QGuiApplication.screens()))
        settings.panel_switches["market"][1].click()
        self.assertEqual(scene_module.read_settings(window.scene_file)["show"], {"market": True})
        settings.city.setText(" Lisbon ")
        settings.city.editingFinished.emit()
        self.assertEqual(scene_module.read_settings(window.scene_file)["city"], "Lisbon")
        self.assertEqual(settings.turn.currentData(), "cards")
        settings.turn.setCurrentIndex(settings.turn.findData("fan"))
        self.assertEqual(scene_module.read_settings(window.scene_file)["turn"], "fan")
        window.close()

    def test_the_menu_opens_settings_and_help(self):
        window = MainWindow(self.folder, place_file=self.folder / "window.json")
        texts = [action.text() for action in window.menu.actions() if not action.isSeparator()]
        self.assertEqual(texts, ["Full screen", "Settings…", "Help", "Set up…", "Welcome tour", "Quit"])
        settings = window.show_settings()
        # Its categories on the left, one shown at a time on the right, as the Help's topics.
        titles = [settings.topics.item(i).text() for i in range(settings.topics.count())]
        self.assertEqual(titles[:3], ["Look", "Full screen", "Instruments"])
        self.assertIn("Claude's voice", titles)
        self.assertEqual(titles[-1], "Window")
        settings.resize(560, 300)  # as small as the person likes: a category's cards scroll inside it
        self.assertEqual((settings.width(), settings.height()), (560, 300))
        settings.show_page("Instruments")
        self.assertIs(settings.scroll, settings.page_scrolls["Instruments"])
        self.assertGreater(settings.scroll.verticalScrollBar().maximum(), 0)
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        settings.show()
        before = settings.deck_keys.currentIndex()
        wheel = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, -120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(settings.deck_keys, wheel)  # scrolling down over a list: the page moves, not it
        self.assertEqual(settings.deck_keys.currentIndex(), before)
        self.assertGreater(settings.scroll.verticalScrollBar().value(), 0)
        self.assertEqual(settings.voice_language.currentData(), window.dictation.settings["language"])
        settings.voice_gender.setCurrentIndex(settings.voice_gender.findData("female"))
        self.assertEqual(json.loads((self.folder / "mixer.json").read_text())["voiceGender"], "female")
        self.assertTrue(settings.place_on.isChecked())  # on until switched off
        settings.place_off.click()
        self.assertFalse(place.remember_place(self.folder / "window.json"))
        self.assertTrue(settings.place_off.isChecked())
        self.assertIs(window.show_settings(), settings)  # one Settings window, brought to the front again
        help_window = window.show_help()
        titles = [help_window.topics.item(i).text() for i in range(help_window.topics.count())]
        self.assertIn("Mixer", titles)
        self.assertIn("Away from home", titles)
        help_window.show_topic("Mixer")
        self.assertEqual(help_window.pages.currentIndex(), titles.index("Mixer"))
        for dark in (False, True):
            theme.apply(app, dark=dark)
            help_window.grab()
            settings.grab()
        window.close()

    def test_settings_put_the_windows_helper_in_place(self):
        from unittest import mock
        from voice_console import windows_helper
        states = [windows_helper.MISSING, windows_helper.WAITING]
        installs = []
        with mock.patch.object(windows_helper, "state", lambda: states[0]), \
                mock.patch.object(windows_helper, "install", lambda: installs.append(1)), \
                mock.patch.object(windows_helper, "default_launcher", lambda: self.folder / "bin" / "desk"):
            window = MainWindow(self.folder, place_file=self.folder / "window.json")
            settings = window.show_settings()
            self.assertEqual(settings.helper_button.text(), "Install")
            self.assertIn("cannot open apps", settings.helper_words.text())
            states.pop(0)
            settings.helper_button.click()
            self.assertEqual(installs, [1])
            self.assertTrue((self.folder / "bin" / "desk").is_file())
            self.assertIn("next time you log in", settings.helper_words.text())
            self.assertEqual(settings.helper_button.text(), "Install again")
            window.close()

    def test_when(self):
        now = time.mktime((2026, 10, 30, 18, 50, 0, 0, 0, -1))
        self.assertEqual(when(now - 600, now), "18:40")
        self.assertEqual(when(now - 86400, now), "29/10 18:50")



class PhoneCardInWindow(unittest.TestCase):
    """The Phone card with a real phone link on 127.0.0.1 and a made-up phone (the one of test_phone)."""

    def setUp(self):
        from voice_console.phone import PhoneLink
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "bridge"
        (self.folder / "sessions").mkdir(parents=True)
        self.config = Path(self.tmp.name) / "config"
        self.config.mkdir()
        (self.config / "phone.json").write_text('{"port": 0}')
        self.link = PhoneLink(self.config, host="127.0.0.1")
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.link.shutdown)
        self.addCleanup(let_windows_go)  # first of these: the windows, then the link, then the folder

    def window(self):
        window = MainWindow(self.folder, link=self.link)
        window.phone_card.addresses = lambda: ["127.0.0.1"]
        window.phone_card.update_view()
        return window

    def test_switch_pairing_and_removal(self):
        from tests.test_phone import FakePhone, receive
        (self.folder / "sessions" / "aaa.json").write_text(json.dumps(
            {"title": "Continue MD", "cwd": "/home/u/Claude/Voice", "onAir": True, "lastUserAt": time.time() * 1000}))
        for dark in (False, True):
            theme.apply(app, dark=dark)
            window = self.window()
            card = window.phone_card
            self.assertEqual(card.pill.text(), "Off")  # off until switched on
            self.assertTrue(card.off_button.isChecked())
            self.assertFalse(card.pair_button.isEnabled())
            self.assertFalse(card.no_phone.isHidden())

            card.on_button.click()
            self.assertTrue(self.link.status().listening)
            self.assertEqual(card.pill.text(), "Waiting")
            self.assertIn("127.0.0.1, port", card.detail.text())
            self.assertTrue(card.pair_button.isEnabled())

            card.pair_button.click()
            self.assertFalse(card.pairing.isHidden())
            self.assertTrue(card.qr.text.startswith("voiceconsole://pair?"))
            self.assertIn("2:00", card.countdown.text())
            window.grab()  # draws with the QR code shown

            fake = FakePhone(card.qr.text)
            ws = fake.open()
            ws.send(json.dumps({"type": "pair", "secret": fake.secret, "device": f"Galaxy {dark}"}))
            self.assertEqual(receive(ws)["type"], "paired")
            state = receive(ws)
            self.assertEqual(state["onAir"], "aaa")  # what the window shows reaches the phone
            self.assertEqual(state["chats"][0]["title"], "Continue MD")
            self.assertEqual(state["chats"][0]["folder"], "Voice")
            window.refresh()
            self.assertTrue(card.pairing.isHidden())
            self.assertEqual(card.message.text(), f"Galaxy {dark} is paired.")
            self.assertEqual(card.pill.text(), "Connected")
            self.assertEqual([row.detail_label.text() for row in card.rows()], ["connected now"])
            self.assertTrue(card.no_phone.isHidden())
            window.grab()

            asked = []
            card.confirm_remove = lambda name: asked.append(name) or True
            card.rows()[0].remove_button.click()
            self.assertEqual(asked, [f"Galaxy {dark}"])
            self.assertEqual(self.link.phones(), [])
            ws.close()
            deadline = time.time() + 3  # the server sees the phone go a moment later
            while self.link.status().connected and time.time() < deadline:
                time.sleep(0.02)
            window.refresh()
            self.assertEqual(card.rows(), [])
            self.assertFalse(card.no_phone.isHidden())
            self.assertEqual(card.pill.text(), "Waiting")

            card.off_button.click()
            self.assertFalse(self.link.status().listening)
            self.assertFalse(self.link.enabled)
            self.assertEqual(card.pill.text(), "Off")
            window.close()

    def test_a_pairing_code_that_runs_out_says_so(self):
        now = [5000.0]
        self.link.clock = lambda: now[0]
        window = self.window()
        card = window.phone_card
        card.on_button.click()
        card.pair_button.click()
        now[0] += 200
        window.refresh()
        self.assertTrue(card.pairing.isHidden())
        self.assertIn("ran out", card.message.text())
        card.pair_button.click()
        card.off_button.click()  # switching off hides the code at once
        self.assertTrue(card.pairing.isHidden())
        window.close()

    def test_left_on_it_listens_again_and_closing_keeps_the_switch(self):
        self.link.start()
        self.link.shutdown()
        window = self.window()
        self.assertTrue(self.link.status().listening)
        self.assertTrue(window.phone_card.on_button.isChecked())
        window.close()
        self.assertFalse(self.link.status().listening)
        self.assertTrue(self.link.enabled)

    def test_a_busy_port_shows_the_error(self):
        import socket
        from voice_console.phone import PhoneLink
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            (self.config / "phone.json").write_text(json.dumps({"port": busy.getsockname()[1]}))
            self.link = PhoneLink(self.config, host="127.0.0.1")
            window = self.window()
            window.phone_card.on_button.click()
            self.assertEqual(window.phone_card.pill.text(), "Error")
            self.assertIn("already used", window.phone_card.detail.text())
            window.close()

    def test_without_a_link_there_is_no_phone_card(self):
        window = MainWindow(self.folder)
        self.assertIsNone(window.phone_card)
        window.close()


class Doings:
    """What Claude does in each chat, as the tests say (chat_status.ActivityWatch's place)."""

    def __init__(self, doings=None):
        self.doings = dict(doings or {})

    def look(self, session_ids):
        return {key: value for key, value in self.doings.items() if key in set(session_ids)}


class Spokenly:
    """Spokenly's history, as the tests write it down (dictations.History's place)."""

    def __init__(self, mode="claude-mode", keys="Left Alt + Left Super"):
        self.mode, self.keys, self.waiting = mode, keys, []

    def new(self):
        heard, self.waiting = self.waiting, []
        return heard


class WhatClaudeDoes(unittest.TestCase):
    """The list, the chat on air, the conversation window and the phone say where each chat runs and what Claude does in
    it; the console's dictation and Spokenly's Claude mode reach Claude wherever the chat is, even with none on air; and
    words Spokenly typed where nothing took them are offered to Claude (the person's report and rule, 2026-11-04)."""

    setUp, write, record = Window.setUp, Window.write, Window.record  # not its tests

    def inbox(self, kind=None):
        found = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((self.folder / "inbox").glob("*.json"))]
        return [r for r in found if kind is None or r["kind"] == kind]

    def test_where_each_chat_runs_and_what_claude_does_in_it(self):
        from voice_console.chat_status import Doing
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        self.record(app, "local_a2", "Voice panel", "/home/u/Claude/Voice", 120)
        now = time.time() * 1000
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": True, "lastUserAt": now})
        self.write("ttt", {"title": "In a terminal", "cwd": "/home/u/Claude/Voice", "onAir": False,
                           "lastUserAt": now - 1000})
        doings = Doings({"aaa": Doing("thinking"), "ttt": Doing("waiting")})
        for dark in (False, True):
            theme.apply(QApplication.instance(), dark=dark)
            window = MainWindow(self.folder, catalog=AppCatalog(app), activity=doings)
            rows = {row.name_label.text(): row for row in window.rows()}
            self.assertEqual({name: row.place_label.text() for name, row in rows.items()},
                             {"Voice bridge": "App", "Voice panel": "App", "In a terminal": "Terminal"})
            self.assertEqual(rows["In a terminal"].place_label.property("place"), "terminal")
            # The chat on air always says; another running one only while Claude thinks or works in it.
            self.assertEqual(rows["Voice bridge"].doing_label.text(), "Thinking…")
            self.assertFalse(rows["Voice bridge"].doing_label.isHidden())
            self.assertTrue(rows["In a terminal"].doing_label.isHidden())
            self.assertTrue(rows["Voice panel"].doing_label.isHidden())  # not running
            self.assertEqual((window.air_doing.text(), window.air_doing.property("state")), ("Thinking…", "thinking"))
            doings.doings["aaa"] = Doing("working", "Reading window.py")
            doings.doings["ttt"] = Doing("thinking")
            window.refresh()
            rows = {row.name_label.text(): row for row in window.rows()}
            self.assertEqual(window.air_doing.text(), "Working: Reading window.py")
            self.assertEqual(rows["In a terminal"].doing_label.text(), "Thinking…")
            self.assertFalse(rows["In a terminal"].doing_label.isHidden())
            # The conversation window says it too.
            window.open(rows["Voice bridge"].entry)
            self.assertEqual(window.conversation.doing.text(), "Working: Reading window.py")
            doings.doings["aaa"] = Doing("waiting")
            window.refresh()
            self.assertEqual(window.conversation.doing.text(), "Waiting for you")
            self.assertEqual(window.air_doing.text(), "Waiting for you")
            # And the phone.
            chats = {c["title"]: c for p in phone_state(window.reader.read(), None, "computer", window._projects,
                                                         window.doings)["projects"] for c in p["chats"]}
            self.assertEqual((chats["Voice bridge"]["place"], chats["Voice bridge"]["doing"]),
                             ("app", {"state": "waiting", "words": "Waiting for you"}))
            self.assertEqual((chats["In a terminal"]["place"], chats["In a terminal"]["doing"]["words"]),
                             ("terminal", "Thinking…"))
            self.assertIsNone(chats["Voice panel"]["doing"])
            window.quit()
            doings.doings["aaa"] = Doing("thinking")
            doings.doings["ttt"] = Doing("waiting")

    def test_with_no_chat_on_air_the_last_one_is_opened_and_then_gets_the_words(self):
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        self.record(app, "local_a2", "Old one", "/home/u/Claude/Voice", 120, bridge_id="bbb")
        opened = []
        window = MainWindow(self.folder, catalog=AppCatalog(app), open_chat=opened.append, activity=Doings())
        said = []
        window.dictation.say = lambda words, problem=False, keep=False: said.append((words, problem))
        self.assertEqual(window.send_to_claude("Good morning", window.dictation.say), "waiting")
        self.assertEqual(opened, ["local_a1"])  # none runs: the one used last opens in the Claude app
        self.assertIn("putting “Voice bridge” on air", said[-1][0])
        self.assertEqual(self.inbox("message"), [])  # not yet: no chat would take it
        self.assertEqual(window.send_to_claude("And another thing"), "waiting")  # waits with the first
        window.refresh()
        self.assertEqual(opened, ["local_a1"])  # asked once
        # The chat starts and takes the air: the words follow, in order.
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": True,
                           "lastUserAt": time.time() * 1000})
        window.refresh()
        self.assertEqual([r["text"] for r in self.inbox("message")], ["Good morning", "And another thing"])
        self.assertEqual({r["from"] for r in self.inbox("message")}, {"computer"})
        self.assertEqual(said[-1][0], "Sent to “Voice bridge”: “And another thing”")
        window.quit()

    def test_with_no_chat_on_air_a_running_one_is_put_on_air_first(self):
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": False})
        window = MainWindow(self.folder, catalog=AppCatalog(app), open_chat=lambda app_id: self.fail("opened"),
                            activity=Doings())
        self.assertEqual(window.send_to_claude("Hello"), "waiting")
        self.assertEqual([(r["kind"], r.get("chat")) for r in self.inbox()], [("air", "aaa")])
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": True,
                           "lastUserAt": time.time() * 1000})
        window.refresh()
        self.assertEqual([r["text"] for r in self.inbox("message")], ["Hello"])
        window.quit()

    def test_no_chat_comes_on_air_the_words_go_to_the_clipboard(self):
        from unittest import mock
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        window = MainWindow(self.folder, catalog=AppCatalog(app), open_chat=lambda app_id: True, activity=Doings())
        said = []
        self.assertEqual(window.send_to_claude("Lost words", lambda *a: said.append(a)), "waiting")
        with mock.patch.object(window_module, "WAKE_CHAT_SECONDS", -1.0):
            window._for_claude["until"] = time.monotonic() - 1
            window.refresh()
        self.assertIsNone(window._for_claude)
        self.assertEqual(QApplication.clipboard().text(), "Lost words")
        self.assertEqual(said[-1][:2], ("No chat came on air for your words. They are on the clipboard.", True))
        window.quit()

    def test_a_chat_on_air_gets_them_at_once(self):
        self.write("aaa", {"title": "Voice bridge", "onAir": True, "lastUserAt": time.time() * 1000})
        window = MainWindow(self.folder, open_chat=lambda app_id: self.fail("opened"), activity=Doings())
        self.assertEqual(window.send_to_claude("Straight in"), "sent")
        self.assertEqual([r["text"] for r in self.inbox("message")], ["Straight in"])
        window.quit()

    def test_spokenly_claude_mode_with_no_chat_on_air_is_sent_by_the_console(self):
        from unittest import mock
        from voice_console.dictations import Heard
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        spokenly = Spokenly()
        opened = []
        window = MainWindow(self.folder, catalog=AppCatalog(app), open_chat=opened.append, heard=spokenly,
                            activity=Doings())
        with mock.patch.object(window_module, "UNSENT_LOOK", 0.0):
            spokenly.waiting.append(Heard(time.time(), "Are you there?", True))
            window.refresh()
        self.assertEqual(opened, ["local_a1"])
        self.write("aaa", {"title": "Voice bridge", "onAir": True, "lastUserAt": time.time() * 1000})
        window.refresh()
        self.assertEqual([r["text"] for r in self.inbox("message")], ["Are you there?"])
        window.quit()

    def test_spokenly_claude_mode_a_bridge_sent_is_left_alone(self):
        from unittest import mock
        from voice_console.dictations import Heard
        spokenly = Spokenly()
        window = MainWindow(self.folder, heard=spokenly, open_chat=lambda app_id: self.fail("opened"),
                            activity=Doings())
        moment = time.time()
        # The bridge of the chat on air sent it: the chat was used after the words were written down.
        self.write("aaa", {"title": "Voice bridge", "onAir": True, "lastUserAt": (moment + 0.5) * 1000})
        with mock.patch.object(window_module, "UNSENT_LOOK", 0.0), mock.patch.object(window_module, "UNSENT_LAST", 0.0):
            spokenly.waiting.append(Heard(moment, "Hello", True))
            window.refresh()
        self.assertEqual(self.inbox(), [])
        # Its bridge did not send it (a chat on air, not used since): the console steps in, but only after a while.
        self.write("aaa", {"title": "Voice bridge", "onAir": True, "lastUserAt": (moment - 60) * 1000})
        with mock.patch.object(window_module, "UNSENT_LOOK", 0.0):
            spokenly.waiting.append(Heard(moment, "Still there?", True))
            window.refresh()
            self.assertEqual(self.inbox(), [])
            window._unsent = [(heard, first, time.monotonic() - 1) for heard, first, _ in window._unsent]
            window.refresh()
        self.assertEqual([r["text"] for r in self.inbox("message")], ["Still there?"])
        window.quit()

    def test_spokenly_claude_mode_already_in_the_chats_transcript_is_not_sent_again(self):
        from datetime import datetime, timezone
        from unittest import mock
        from voice_console.dictations import Heard
        spokenly = Spokenly()
        window = MainWindow(self.folder, heard=spokenly, open_chat=lambda app_id: self.fail("opened"),
                            activity=Doings())
        moment = time.time()
        # A bridge that does not tell it took them (0.12.1): the chat on air looks unused since, yet it has the words.
        self.write("said1", {"title": "Voice bridge", "onAir": True, "lastUserAt": (moment - 60) * 1000})
        stamp = datetime.fromtimestamp(moment + 0.7, timezone.utc).isoformat().replace("+00:00", "Z")
        folder = Path(_CLAUDE.name) / "projects" / "-home-u-Claude-Voice"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "said1.jsonl").write_text(json.dumps({
            "type": "user", "uuid": "v1", "timestamp": stamp, "origin": {"kind": "plugin", "name": "spokenly-bridge"},
            "message": {"content": "I want a monitor\n setting, please."}}) + "\n", encoding="utf-8")
        with mock.patch.object(window_module, "UNSENT_LOOK", 0.0), mock.patch.object(window_module, "UNSENT_LAST", 0.0):
            spokenly.waiting.append(Heard(moment, "I want a monitor setting,  please.", True))
            window.refresh()
            self.assertEqual(self.inbox(), [])
            # Words it does not have: the console sends them.
            spokenly.waiting.append(Heard(moment, "Something else", True))
            window.refresh()
        self.assertEqual([r["text"] for r in self.inbox("message")], ["Something else"])
        window.quit()

    def test_words_typed_where_nothing_took_them_are_offered_to_claude(self):
        from unittest import mock
        from voice_console.dictations import Heard
        self.write("aaa", {"title": "Voice bridge", "onAir": True, "lastUserAt": (time.time() - 60) * 1000})
        spokenly = Spokenly()
        window = MainWindow(self.folder, heard=spokenly, activity=Doings())
        with mock.patch.object(window_module, "LOST_LOOK", 0.0):
            spokenly.waiting.append(Heard(time.time(), "Can you see the list?", False))
            window.refresh()
        self.assertFalse(window.lost_box.isHidden())
        self.assertIn("“Can you see the list?”", window.lost_box.words.text())
        self.assertIn("Claude's own keys are Left Alt + Left Super.", window.lost_box.words.text())
        window.open(window.rows()[0].entry)
        self.assertFalse(window.conversation.lost_box.isHidden())
        # Sent: it goes to the chat on air, and the offer goes.
        window.conversation.lost_box.send.click()
        self.assertEqual([r["text"] for r in self.inbox("message")], ["Can you see the list?"])
        self.assertTrue(window.lost_box.isHidden())
        self.assertTrue(window.conversation.lost_box.isHidden())
        # Put aside.
        with mock.patch.object(window_module, "LOST_LOOK", 0.0):
            spokenly.waiting.append(Heard(time.time(), "Dear Maria", False))
            window.refresh()
        self.assertFalse(window.lost_box.isHidden())
        window.lost_box.put_aside.click()
        self.assertTrue(window.lost_box.isHidden())
        self.assertEqual(len(self.inbox("message")), 1)
        # Typed into the chat after all (the person pressed Enter later): the offer goes by itself.
        with mock.patch.object(window_module, "LOST_LOOK", 0.0):
            moment = time.time()
            spokenly.waiting.append(Heard(moment, "Typed into the chat", False))
            window.refresh()
        self.assertFalse(window.lost_box.isHidden())
        self.write("aaa", {"title": "Voice bridge", "onAir": True, "lastUserAt": (moment + 5) * 1000})
        window.refresh()
        self.assertTrue(window.lost_box.isHidden())
        window.quit()

    def test_words_that_reached_a_chat_or_without_a_claude_mode_are_not_offered(self):
        from unittest import mock
        from voice_console.dictations import Heard
        moment = time.time()
        self.write("aaa", {"title": "Voice bridge", "onAir": True, "lastUserAt": (moment + 2) * 1000})
        spokenly = Spokenly()
        window = MainWindow(self.folder, heard=spokenly, activity=Doings())
        with mock.patch.object(window_module, "LOST_LOOK", 0.0):
            spokenly.waiting.append(Heard(moment, "Typed and sent", False))
            window.refresh()
            self.assertTrue(window.lost_box.isHidden())
            spokenly.mode = None  # Spokenly without a Claude mode: its words are the person's own business
            spokenly.waiting.append(Heard(moment + 10, "An email", False))
            window.refresh()
            self.assertTrue(window.lost_box.isHidden())
        window.quit()

    def test_the_consoles_own_dictation_opens_a_chat_when_none_is_on_air(self):
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        opened = []
        window = MainWindow(self.folder, catalog=AppCatalog(app), open_chat=opened.append, activity=Doings())
        window.dictation.finished.emit("Hello from Google", "")
        self.assertEqual(opened, ["local_a1"])
        self.assertIn("putting “Voice bridge” on air", window.dictation.note.text())
        self.write("aaa", {"title": "Voice bridge", "onAir": True, "lastUserAt": time.time() * 1000})
        window.refresh()
        self.assertEqual([r["text"] for r in self.inbox("message")], ["Hello from Google"])
        self.assertEqual(window.dictation.note.text(), "Sent to “Voice bridge”: “Hello from Google”")
        window.quit()

    def test_the_conversation_window_follows_the_chat_on_air(self):
        app = self.folder / "app"
        self.record(app, "local_a1", "Voice bridge", "/home/u/Claude/Voice", 1, bridge_id="aaa")
        self.record(app, "local_b1", "Other one", "/home/u/Claude/Voice", 2, bridge_id="bbb")
        now = time.time() * 1000
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": True, "lastUserAt": now})
        self.write("bbb", {"title": "Other one", "cwd": "/home/u/Claude/Voice", "onAir": False, "lastUserAt": now - 60000})
        window = MainWindow(self.folder, catalog=AppCatalog(app), open_chat=lambda app_id: True, activity=Doings())
        window.refresh()
        entry = lambda title: next(e for p in window._projects for e in p.chats if e.title == title)
        window.open(entry("Voice bridge"))
        self.assertEqual(window.conversation.key, "local_a1")
        # The air moves to the other chat (a dictation, a tap on the phone): the window moves with it.
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": False, "lastUserAt": now})
        self.write("bbb", {"title": "Other one", "cwd": "/home/u/Claude/Voice", "onAir": True, "lastUserAt": now + 5000})
        window.refresh()
        self.assertEqual(window.conversation.key, "local_b1")
        self.assertEqual(window.conversation.title.text(), "Other one")
        # A click on a chat that is not on air yet: the window shows it, and does not turn back to the old air while it
        # is on its way; once the air is there, it stays.
        window.open(entry("Voice bridge"))
        self.assertEqual(window.conversation.key, "local_a1")
        window.refresh()
        self.assertEqual(window.conversation.key, "local_a1")
        self.write("aaa", {"title": "Voice bridge", "cwd": "/home/u/Claude/Voice", "onAir": True, "lastUserAt": now + 9000})
        self.write("bbb", {"title": "Other one", "cwd": "/home/u/Claude/Voice", "onAir": False, "lastUserAt": now + 5000})
        window.refresh()
        self.assertEqual(window.conversation.key, "local_a1")
        window.quit()


if __name__ == "__main__":
    unittest.main()
