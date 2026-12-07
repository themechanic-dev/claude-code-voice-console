"""Garbage collection on the main thread only (collector.py): when a collection is due, which one, that no thread of
the console starts one, and the crash of 28/11–05/12/2026 made again (a paint letting go of a PySide6 pen while the
chat records are read), which goes on with it. (Without it the same script ended with SIGSEGV in 1–2 s, four runs out
of four, 07/12/2026: that run is not kept here, as a test that must crash.)"""

import gc
import os
import subprocess
import sys
import textwrap
import threading
import time
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a real window, whatever the desktop says

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from voice_console import collector  # noqa: E402
from voice_console.collector import MainThreadCollector, due  # noqa: E402

app = QApplication.instance() or QApplication([])
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


class Due(unittest.TestCase):
    def test_python_3_14_a_step_once_the_young_count_passed_the_first_threshold(self):
        self.assertIsNone(due((2000, 0, 0), (2000, 10, 0), (3, 14)))
        self.assertEqual(due((2001, 0, 0), (2000, 10, 0), (3, 14)), 1)
        self.assertEqual(due((50000, 99, 99), (2000, 10, 0), (3, 15)), 1)

    def test_earlier_pythons_the_oldest_generation_whose_count_passed_its_threshold(self):
        self.assertIsNone(due((700, 11, 11), (700, 10, 10), (3, 12)))
        self.assertEqual(due((701, 3, 0), (700, 10, 10), (3, 12)), 0)
        self.assertEqual(due((701, 11, 3), (700, 10, 10), (3, 12)), 1)
        self.assertEqual(due((701, 11, 11), (700, 10, 10), (3, 12)), 2)
        self.assertEqual(due((701, 3, 11), (700, 10, 10), (3, 12)), 2)

    def test_a_threshold_of_nought_never_asks_for_its_generation(self):
        self.assertEqual(due((701, 50, 50), (700, 10, 0), (3, 12)), 1)


class OnTheMainThread(unittest.TestCase):
    def setUp(self):
        self.was_enabled = gc.isenabled()
        self.started_on = []
        gc.callbacks.append(self._started)
        self.addCleanup(gc.callbacks.remove, self._started)

    def tearDown(self):
        (gc.enable if self.was_enabled else gc.disable)()

    def _started(self, phase, info):
        if phase == "start":
            self.started_on.append(threading.current_thread().name)

    def test_a_thread_that_makes_many_objects_starts_no_collection_and_the_main_thread_collects(self):
        made = MainThreadCollector(every_ms=10)
        self.addCleanup(made.stop)
        self.assertFalse(gc.isenabled())
        done = threading.Event()

        def records():  # like the chat records' thread: many new containers, some in cycles
            kept = []
            for i in range(60000):
                item = {"n": i, "list": [i]}
                item["self"] = item
                kept.append(item)
                if len(kept) > 500:
                    kept.clear()
            done.set()

        reader = threading.Thread(target=records, name="chat records", daemon=True)
        reader.start()
        end = time.monotonic() + 10
        while time.monotonic() < end and not (done.is_set() and made.collections):
            QCoreApplication.processEvents()
            time.sleep(0.005)
        reader.join(5)
        QCoreApplication.processEvents()
        made.look()
        self.assertTrue(done.is_set())
        self.assertGreater(made.collections, 0)
        self.assertTrue(self.started_on)
        self.assertEqual(set(self.started_on), {"MainThread"})

    def test_stop_gives_the_collection_back_to_python(self):
        made = MainThreadCollector(every_ms=10)
        made.stop()
        self.assertTrue(gc.isenabled())


# The crash itself: graph.py's paint (painter.setPen(QPen(QColor(...), 1))) on the main thread while a thread parses
# chat records. The collection is made to start very often so that the rare moment comes in a second or two.
SCRIPT = textwrap.dedent("""
    import ctypes, gc, json, os, signal, sys, threading, time
    if sys.platform.startswith("linux"):
        ctypes.CDLL("libc.so.6").prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE 0: a crash leaves no Ubuntu crash window
    signal.alarm(60) if hasattr(signal, "alarm") else None  # a time limit that ends it with no core
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, sys.argv[1])
    from PySide6.QtGui import QColor, QImage, QPainter, QPen
    from PySide6.QtWidgets import QApplication
    from voice_console.collector import MainThreadCollector
    app = QApplication([])
    sys.setswitchinterval(0.0002)
    gc.set_threshold(20)
    if sys.argv[2] == "main":
        MainThreadCollector(every_ms=0, parent=app)
    record = json.dumps({"turns": [{"a": [1, 2], "b": {"c": "originCwd"}} for _ in range(60)],
                         "originCwd": "/home/user/Claude/x", "title": "A chat", "createdAt": 1764000000000})
    stop = False
    def reader():
        while not stop:
            json.loads(record)
    threading.Thread(target=reader, name="chat records", daemon=True).start()
    class Colors:
        border = "#334455"
        view = "#112233"
    def paint(img, c):
        painter = QPainter(img)
        for _ in range(100):
            painter.setPen(QPen(QColor(c.border), 1))
            painter.setBrush(QColor(c.view))
        painter.end()
    img = QImage(100, 100, QImage.Format.Format_ARGB32)
    end = time.monotonic() + float(sys.argv[3])
    while time.monotonic() < end:
        paint(img, Colors())
        app.processEvents()
    stop = True
    print("survived", flush=True)
""")


@unittest.skipUnless(sys.version_info >= (3, 14), "the collection walks other threads' stacks from Python 3.14")
class TheCrashOf28November(unittest.TestCase):
    def run_paint(self, mode: str, seconds: float) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-I", "-c", SCRIPT, ROOT, mode, str(seconds)], capture_output=True,
                              text=True, timeout=120)

    def test_with_the_collection_on_the_main_thread_the_paint_and_the_reading_go_on(self):
        done = self.run_paint("main", 6)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertIn("survived", done.stdout)


if __name__ == "__main__":
    unittest.main()
