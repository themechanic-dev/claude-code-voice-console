"""One console at a time: the lock, the later start that asks the first to come to the front, and a lock left behind."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a real window, whatever the desktop says

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from voice_console import window as window_module  # noqa: E402
from voice_console.one_copy import OneCopy  # noqa: E402

app = QApplication.instance() or QApplication([])


def settle(until, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        QCoreApplication.processEvents()
        time.sleep(0.01)
    return until()


class Copies(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "settings"

    def test_the_first_holds_it_and_a_later_start_asks_it_to_come_to_the_front(self):
        first = OneCopy(self.folder)
        self.assertTrue(first.take())
        shown = []
        self.assertTrue(first.listen(lambda: shown.append(1)))
        later = OneCopy(self.folder)
        self.assertFalse(later.take())
        self.assertTrue(later.ask_first())
        self.assertTrue(settle(lambda: shown))
        self.assertEqual(shown, [1])
        first.lock.unlock()
        first.server.close()

    def test_a_first_one_not_listening_yet_is_no_error(self):
        """It still loads (a first start on a clean Windows takes half a minute): the later one just ends."""
        first = OneCopy(self.folder)
        self.assertTrue(first.take())
        later = OneCopy(self.folder)
        self.assertFalse(later.take())
        with mock.patch("voice_console.one_copy.ANSWER_MS", 50):
            self.assertFalse(later.ask_first())
        first.lock.unlock()

    def test_another_settings_folder_is_another_person(self):
        first = OneCopy(self.folder)
        other = OneCopy(Path(self.tmp.name) / "someone else")
        self.assertTrue(first.take())
        self.assertTrue(other.take())
        self.assertNotEqual(first.name, other.name)
        first.lock.unlock()
        other.lock.unlock()

    def test_a_console_that_was_killed_leaves_nothing_in_the_way(self):
        code = ("import sys, time\n"
                "from pathlib import Path\n"
                "from PySide6.QtCore import QCoreApplication\n"
                "from voice_console.one_copy import OneCopy\n"
                "app = QCoreApplication([])\n"
                "copy = OneCopy(Path(sys.argv[1]))\n"
                "copy.take()\n"
                "copy.listen(lambda: None)\n"
                "print('held', flush=True)\n"
                "time.sleep(60)\n")
        child = subprocess.Popen([sys.executable, "-c", code, str(self.folder)], stdout=subprocess.PIPE, text=True,
                                 env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        self.addCleanup(child.stdout.close)
        self.assertEqual(child.stdout.readline().strip(), "held")
        later = OneCopy(self.folder)
        self.assertFalse(later.take())
        child.kill()
        child.wait()
        again = OneCopy(self.folder)
        self.assertTrue(again.take())
        self.assertTrue(again.listen(lambda: None))  # the socket it left is taken over too
        again.lock.unlock()
        again.server.close()


class BringForward(unittest.TestCase):
    def test_the_window_in_front_or_the_stage_while_it_is_up(self):
        class Stage:
            asked = 0

            def requestActivate(self):  # noqa: N802
                self.asked += 1

        class Window:
            scene = None
            shown = raised = active = 0

            def windowState(self):  # noqa: N802
                return window_module.Qt.WindowState.WindowMinimized

            def setWindowState(self, state):  # noqa: N802
                self.state = state

            def show(self):
                self.shown += 1

            def raise_(self):
                self.raised += 1

            def activateWindow(self):  # noqa: N802
                self.active += 1

        window = Window()
        window_module.MainWindow.bring_forward(window)
        self.assertEqual((window.shown, window.raised, window.active), (1, 1, 1))
        self.assertEqual(window.state, window_module.Qt.WindowState.WindowNoState)
        window.scene = Stage()
        window_module.MainWindow.bring_forward(window)
        self.assertEqual(window.scene.asked, 1)
        self.assertEqual(window.shown, 1)  # hidden behind the stage it stays


if __name__ == "__main__":
    unittest.main()
