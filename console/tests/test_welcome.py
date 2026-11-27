"""The welcome tour without a screen: shown once, its six steps, what it checks (the Claude app, the bridge, the chats),
and that each choice lands where Settings keeps it. Needs PySide6 (.venv)."""

import atexit
import io
import json
import os
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a real window, whatever the desktop says
_CONFIG = tempfile.TemporaryDirectory()  # the console's own settings: never the real ones
atexit.register(_CONFIG.cleanup)  # gone with the tests, not left to the interpreter's end
os.environ["VOICE_CONSOLE_CONFIG"] = _CONFIG.name
_APP = tempfile.TemporaryDirectory()  # the Claude app's chat records: an empty folder of the tests
atexit.register(_APP.cleanup)  # gone with the tests, not left to the interpreter's end
os.environ["XDG_CONFIG_HOME"] = _APP.name
os.environ["APPDATA"] = _APP.name

from PySide6.QtWidgets import QApplication  # noqa: E402
from tests.test_wake import records_on  # noqa: E402

from voice_console import welcome as welcome_module  # noqa: E402
from voice_console import window as window_module  # noqa: E402
from voice_console.welcome import MicCheck, WelcomeWindow, mark_seen, seen  # noqa: E402
from voice_console.window import MainWindow  # noqa: E402

app = QApplication.instance() or QApplication([])
window_module.open_link = lambda url: True  # never the real Claude app


class FakeMic:
    def __init__(self):
        self.listening, self.started = None, []

    def start(self, target):
        self.listening = True
        self.started.append(target)

    def stop(self):
        self.listening = False

    def take(self):
        return 0.5


class FakeRecorder:
    """Stands for the dictation's recorder: never the real microphone."""

    recording = False

    def __init__(self):
        self.started = []

    def start(self, language, hold=True, microphone=None, wait_for_speech=None, ignore_first=0.0):
        self.started.append(language)
        return None

    def stop(self):
        pass

    def cancel(self):
        pass


class FakeStage:
    def __init__(self, leave, state, settings, background):
        self.leave = leave

    def open_on(self, screen):
        pass

    def say(self, text, ms):
        pass

    def leave_desktop(self):
        pass

    def shut(self):
        pass


class Welcome(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "state"
        (self.folder / "sessions").mkdir(parents=True)
        self.settings = Path(self.tmp.name) / "settings"
        # Never this computer's speakers or microphones: no beep, no recording, no wake word listened for.
        from voice_console import dictation_ui
        for patch in (mock.patch.object(window_module.mic_volume, "available", lambda: False),
                      mock.patch.object(welcome_module.MicCheck, "available", staticmethod(lambda: True)),
                      mock.patch.object(welcome_module, "microphones", lambda: []),
                      mock.patch.object(dictation_ui.wake, "play_beep", lambda folder: None)):
            patch.start()
            self.addCleanup(patch.stop)

    def chat(self, session_id, title, on_air):
        (self.folder / "sessions" / f"{session_id}.json").write_text(json.dumps(
            {"title": title, "cwd": f"/home/u/Claude/{title}", "onAir": on_air, "lastUserAt": time.time() * 1000}),
            encoding="utf-8")

    def open(self, pids=frozenset({"1"}), **window_options):
        self.recorder = FakeRecorder()
        window = MainWindow(self.folder, look=Path(self.tmp.name) / "look.json", dictation_recorder=self.recorder,
                            **window_options)
        window.refresh(force=True)
        self.mic = FakeMic()
        self.pids = [pids]
        welcome = WelcomeWindow(window, self.settings, mic_check=self.mic, app_pids=lambda: self.pids[0], hd=None)
        window.welcome = welcome
        welcome.show()
        self.addCleanup(window.close)
        return window, welcome

    def mixer(self):
        return json.loads((self.folder / "mixer.json").read_text(encoding="utf-8"))

    def test_shown_once_finished_or_skipped(self):
        self.assertFalse(seen(self.settings))
        window, welcome = self.open()
        self.assertEqual(welcome.next_button.text(), "Start")
        self.assertFalse(welcome.back_button.isVisible())
        for step in range(1, 6):
            welcome.next()
            self.assertEqual(welcome.pages.currentIndex(), step)
            self.assertTrue(welcome.back_button.isVisible())
        self.assertEqual(welcome.next_button.text(), "Finish")
        self.assertFalse(welcome.skip_button.isVisible())
        self.assertEqual(welcome.counter.text(), "Step 6 of 6")
        welcome.next()
        self.assertTrue(seen(self.settings))
        self.assertIsNone(window.welcome)
        mark_seen(self.settings)  # again: still a file it reads
        self.assertTrue(seen(self.settings))
        _, again = self.open()
        again.skip_button.click()
        self.assertFalse(again.isVisible())

    def test_it_says_what_is_ready_and_puts_the_chosen_chat_on_air(self):
        window, welcome = self.open(pids=frozenset())
        welcome.go(1)
        self.assertEqual(welcome.app_pill.text(), "Not yet")
        self.assertIn("open the Claude app", welcome.app_words.text())
        self.assertIn("Waiting", welcome.bridge_words.text())
        self.assertFalse(welcome.chats.isEnabled())
        self.chat("aaa", "Voice", True)
        self.chat("bbb", "DJ", False)
        self.pids[0] = frozenset({"42"})
        window.refresh(force=True)
        welcome.update_view()
        self.assertEqual(welcome.app_pill.text(), "✓ Ready")
        self.assertIn("2 chats can go on air", welcome.bridge_words.text())
        self.assertEqual(welcome.chats.count(), 2)
        self.assertTrue(welcome.chats.currentText().startswith("Voice"))
        asked = []
        window.put_on_air = asked.append
        welcome._chat_chosen(welcome.chats.findText("DJ", flags=welcome_module.Qt.MatchFlag.MatchStartsWith))
        self.assertEqual([entry.title for entry in asked], ["DJ"])
        self.pids[0] = None  # where the app's processes cannot be seen: no line about it
        welcome.update_view()
        self.assertFalse(welcome.app_pill.isVisibleTo(welcome))

    def test_no_bridge_folder_says_it_is_not_set_up(self):
        import shutil
        shutil.rmtree(self.folder)
        _, welcome = self.open()
        self.assertIn("Not set up", welcome.bridge_words.text())

    def test_the_microphone_is_heard_only_on_the_voice_step(self):
        window, welcome = self.open()
        self.assertFalse(self.mic.listening)
        welcome.go(2)
        self.assertTrue(self.mic.listening)
        welcome._show_level()
        self.assertEqual(welcome.level.value(), 50)
        welcome.go(3)
        self.assertFalse(self.mic.listening)
        welcome.close()
        self.assertFalse(self.mic.listening)

    def test_the_language_you_talk_in_is_claudes_too_and_each_choice_is_kept(self):
        window, welcome = self.open()
        welcome.go(2)
        welcome.language.setCurrentIndex(welcome.language.findData("de-DE"))
        self.assertEqual(window.dictation.settings["language"], "de-DE")
        self.assertEqual(self.mixer()["voiceLanguage"], "de-DE")
        welcome.go(3)
        self.assertEqual(welcome.voice_language.currentData(), "de-DE")
        welcome.voice_language.setCurrentIndex(welcome.voice_language.findData("fr-FR"))
        welcome.voice_gender.setCurrentIndex(welcome.voice_gender.findData("female"))
        self.assertEqual((self.mixer()["voiceLanguage"], self.mixer()["voiceGender"]), ("fr-FR", "female"))
        self.assertEqual(window.dictation.settings["language"], "de-DE")  # the voice apart from the dictation
        welcome.volume.setValue(35)
        self.assertEqual(window.voice_slider.value(), 35)

    def test_the_wake_word_heard_shows_it(self):
        window, welcome = self.open()
        welcome.go(2)
        self.assertFalse(welcome.heard.isVisibleTo(welcome))
        window.dictation.woke.emit()
        app.processEvents()
        self.assertTrue(welcome.heard.isVisibleTo(welcome))

    def test_a_background_chosen_shows_at_once_everywhere(self):
        window, welcome = self.open()
        welcome.go(4)
        network = next(b for b in welcome.tiles.buttons() if b.property("kind") == "network")
        network.click()
        self.assertEqual(window.backdrop.kind, "network")
        self.assertEqual(welcome.backdrop.kind, "network")
        self.assertEqual(json.loads((Path(self.tmp.name) / "look.json").read_text())["background"], "network")

    def test_a_go_at_full_screen_comes_back_to_the_tour(self):
        window, welcome = self.open(scene_factory=FakeStage)
        window.show()
        welcome.go(4)
        welcome.try_full_screen()
        self.assertIsNotNone(window.scene)
        self.assertFalse(welcome.isVisible())
        window.leave_scene()
        self.assertTrue(welcome.isVisible())
        self.assertFalse(welcome.in_scene)


class Microphone(unittest.TestCase):
    def test_its_loudness_and_nothing_else(self):
        loud = struct.pack("<1200h", *([16000, -16000] * 600))

        class Recorder:
            def __init__(self):
                self.stdout = io.BytesIO(loud * 3)
                self.ended = False

            def poll(self):
                return 0 if self.ended else None

            def terminate(self):
                self.ended = True

            def wait(self, timeout=None):
                return 0

        commands = []
        check = MicCheck(spawn=lambda command: commands.append(command) or Recorder())
        check.start("alsa_input.usb-mic")
        deadline = time.monotonic() + 3
        loudest = 0.0
        while loudest == 0.0 and time.monotonic() < deadline:
            loudest = check.take()
            time.sleep(0.01)
        self.assertGreater(loudest, 0.8)
        self.assertEqual(records_on(commands[0]), "alsa_input.usb-mic")  # pw-record on Linux, capture.py on Windows
        check.stop()
        self.assertEqual(check.take(), 0.0)

    def test_a_reading_finished_after_stop_never_counts(self):
        """Another microphone chosen in the voice step stops the check on the one before; a reading of it still under
        way then (a slow computer) must not show as the new one's loudness. Before 0.46.1 it did, once (measured
        2026-11-27 with the tests run slowly: 0.90 instead of 0)."""
        loud = struct.pack("<1200h", *([16000, -16000] * 600))
        reading, stopped = threading.Event(), threading.Event()

        class Late:
            def read(self, size):
                reading.set()
                stopped.wait(5)  # the reading is still under way when the check stops
                return loud

        class Recorder:
            stdout = Late()

            def poll(self):
                return 0

        check = MicCheck(spawn=lambda command: Recorder())
        check.start("alsa_input.usb-mic")
        self.assertTrue(reading.wait(5))
        check.stop()
        stopped.set()
        time.sleep(0.2)  # the reader ends its reading, and goes
        self.assertEqual(check.take(), 0.0)


if __name__ == "__main__":
    unittest.main()
