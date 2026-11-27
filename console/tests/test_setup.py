"""The setup: each part looked at and put in place (setup_steps.py), and the window that ticks them all and installs the
ticked ones one after the other (setup_window.py). Nothing of this computer's is touched: Claude Code's settings, the
downloads and the system's packages are the tests' own."""

import atexit
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
_CONFIG = tempfile.TemporaryDirectory()
atexit.register(_CONFIG.cleanup)  # gone with the tests, not left to the interpreter's end
os.environ["VOICE_CONSOLE_CONFIG"] = _CONFIG.name

from PySide6.QtWidgets import QApplication  # noqa: E402

from voice_console import setup_steps  # noqa: E402
from voice_console.setup_steps import DONE, MISSING, UNSUPPORTED, State  # noqa: E402

app = QApplication.instance() or QApplication([])


def bridge(folder: Path, name="omilia-local", plugin="spokenly-bridge") -> Path:
    (folder / ".claude-plugin").mkdir(parents=True)
    (folder / ".claude-plugin" / "marketplace.json").write_text(json.dumps(
        {"name": name, "owner": {"name": "local"}, "plugins": [{"name": plugin, "source": "./"}]}), encoding="utf-8")
    return folder


class Bridge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = bridge(Path(self.tmp.name) / "app" / "probe" / "spokenly-bridge")
        self.settings = Path(self.tmp.name) / "claude" / "settings.json"

    def test_named_in_claudes_settings_the_others_kept(self):
        self.assertEqual(setup_steps.bridge_state(self.folder, self.settings).status, MISSING)  # no settings yet
        self.settings.parent.mkdir()
        self.settings.write_text(json.dumps({"model": "opus", "enabledPlugins": {"other@x": False},
                                             "extraKnownMarketplaces": {"x": {"source": {"source": "github"}}}}))
        self.assertIsNone(setup_steps.install_bridge(self.folder, self.settings))
        data = json.loads(self.settings.read_text())
        self.assertEqual(data["model"], "opus")
        self.assertEqual(data["enabledPlugins"], {"other@x": False, "spokenly-bridge@omilia-local": True})
        self.assertEqual(data["extraKnownMarketplaces"]["omilia-local"],
                         {"source": {"source": "directory", "path": str(self.folder)}})
        self.assertIn("x", data["extraKnownMarketplaces"])
        self.assertEqual(setup_steps.bridge_state(self.folder, self.settings).status, DONE)
        # The settings as they were are kept once, beside them.
        kept = self.settings.with_name("settings.json" + setup_steps.SETTINGS_COPY)
        self.assertEqual(json.loads(kept.read_text())["model"], "opus")
        self.assertIsNone(setup_steps.install_bridge(self.folder, self.settings))  # again: the copy stays the first
        self.assertNotIn("omilia-local", json.loads(kept.read_text()).get("extraKnownMarketplaces", {}))

    def test_another_copy_of_the_bridge_or_switched_off_is_not_this_one(self):
        self.settings.parent.mkdir()
        self.settings.write_text(json.dumps({
            "extraKnownMarketplaces": {"omilia-local": {"source": {"source": "directory", "path": "/elsewhere"}}},
            "enabledPlugins": {"spokenly-bridge@omilia-local": True}}))
        self.assertEqual(setup_steps.bridge_state(self.folder, self.settings).status, MISSING)
        self.assertIsNone(setup_steps.install_bridge(self.folder, self.settings))
        data = json.loads(self.settings.read_text())
        data["enabledPlugins"]["spokenly-bridge@omilia-local"] = False
        self.settings.write_text(json.dumps(data))
        self.assertEqual(setup_steps.bridge_state(self.folder, self.settings).status, MISSING)

    def test_settings_that_cannot_be_read_are_never_written_over(self):
        self.settings.parent.mkdir()
        self.settings.write_text("{ not json")
        self.assertEqual(setup_steps.bridge_state(self.folder, self.settings).status, MISSING)
        self.assertIn("could not be read", setup_steps.install_bridge(self.folder, self.settings))
        self.assertEqual(self.settings.read_text(), "{ not json")
        self.settings.write_text("[1, 2]")
        self.assertIsNotNone(setup_steps.install_bridge(self.folder, self.settings))

    def test_a_copy_without_the_bridge(self):
        missing = Path(self.tmp.name) / "none"
        self.assertEqual(setup_steps.bridge_state(missing, self.settings).status, UNSUPPORTED)
        self.assertIsNotNone(setup_steps.install_bridge(missing, self.settings))

    def test_where_things_are(self):
        root = setup_steps.app_root()
        self.assertTrue((root / "console" / "voice_console" / "setup_steps.py").is_file())
        self.assertTrue((setup_steps.bridge_folder() / ".claude-plugin" / "marketplace.json").is_file())
        self.assertTrue((root / "voice" / "mouth.cjs").is_file())  # the bridge finds the voice two folders up
        self.assertEqual(setup_steps.claude_settings_file({"CLAUDE_CONFIG_DIR": "/c"}), Path("/c/settings.json"))


class Parts(unittest.TestCase):
    def test_the_windows_setup_is_signed_on_every_page(self):
        script = (Path(__file__).resolve().parents[2] / "installer" / "windows" / "voice-console.iss").read_bytes()
        self.assertTrue(script.startswith(b"\xef\xbb\xbf"))  # without it Inno Setup misreads the dot in the signature
        self.assertIn("BeveledLabel=HOME LAB · by the mechanic", script.decode("utf-8-sig"))

    def test_the_voice_needs_node(self):
        self.assertEqual(setup_steps.voice_state(lambda: "/usr/bin/node").status, DONE)
        self.assertEqual(setup_steps.voice_state(lambda: None).status, MISSING)
        ran = []
        self.assertIsNone(setup_steps.install_voice("linux", run=lambda argv, **k: ran.append(argv) or Done(0)))
        self.assertEqual(ran[0][:3], ["pkexec", "sh", "-c"])
        self.assertIn("nodejs", ran[0][3])
        self.assertIn("nodejs.org", setup_steps.install_voice("win32"))
        with tempfile.TemporaryDirectory() as root:
            node = Path(root) / "node" / "node.exe"
            node.parent.mkdir()
            node.write_bytes(b"")
            from unittest import mock
            with mock.patch.object(setup_steps.shutil, "which", lambda name: None):
                self.assertEqual(setup_steps.node_path({}, "win32", Path(root)), str(node))  # the installer's copy
                self.assertIsNone(setup_steps.node_path({}, "linux", Path(root)))

    def test_the_video_needs_gstreamer_with_an_h264_decoder(self):
        self.assertEqual(setup_steps.video_state(lambda: False, lambda n: True).status, MISSING)
        self.assertEqual(setup_steps.video_state(lambda: True, lambda n: n == "h264parse").status, MISSING)
        self.assertEqual(setup_steps.video_state(lambda: True, lambda n: n in ("h264parse", "avdec_h264")).status, DONE)

    def test_linux_packages_through_the_systems_password_window(self):
        ran = []
        self.assertIsNone(setup_steps.install_video(platform="linux",
                                                    run=lambda argv, **k: ran.append(argv) or Done(0)))
        script = ran[0][3]
        for package in setup_steps.LINUX_VIDEO_PACKAGES:
            self.assertIn(package, script)
        self.assertIn("apt-get update", script)  # only when a package is not found
        self.assertIn("password", setup_steps.apt_install(["x"], run=lambda argv, **k: Done(126)))
        self.assertIn("E: broken", setup_steps.apt_install(["x"], run=lambda argv, **k: Done(100, "E: broken\n")))

    def test_windows_downloads_checks_and_runs_gstreamers_installer_for_this_person(self):
        payload = b"installer bytes" * 1000
        said, ran = [], []

        class Answer(io.BytesIO):
            headers = {"Content-Length": str(len(payload))}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        from unittest import mock
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(setup_steps, "GSTREAMER_SHA256", hashlib.sha256(payload).hexdigest()):
            def run(argv, **k):
                ran.append((argv, Path(argv[0]).read_bytes() == payload))
                return Done(0)
            looked = []
            problem = setup_steps.install_video(said.append, platform="win32", run=run,
                                                fetch=lambda url, timeout: Answer(payload), folder=Path(folder),
                                                look=lambda name, timeout: looked.append((name, timeout)) or True)
            self.assertIsNone(problem)
            # Its first look over its plugins is done here, with minutes to take, not by the window's quick check.
            self.assertEqual(looked, [("h264parse", setup_steps.GSTREAMER_FIRST_LOOK)])
            self.assertTrue(said[-1].startswith("GStreamer looks over its plugins"))
            self.assertEqual(ran[0][0][1:], setup_steps.GSTREAMER_SWITCHES)
            self.assertTrue(ran[0][1])
            self.assertIn("/CURRENTUSER", ran[0][0])  # no administrator's password
            self.assertTrue(said[0].startswith("Downloading GStreamer…"))
            self.assertEqual(os.listdir(folder), [])  # the download is gone once used
            # Another file than the one expected: nothing is run.
            ran.clear()

            class Other(Answer):
                headers = {"Content-Length": str(len(b"something else"))}
            problem = setup_steps.install_video(said.append, platform="win32", run=run,
                                                fetch=lambda url, timeout: Other(b"something else"),
                                                folder=Path(folder))
            self.assertIn("not the file expected", problem)
            self.assertEqual(ran, [])
            # No network.
            def offline(url, timeout):
                raise OSError("no route")
            with mock.patch.object(setup_steps, "DOWNLOAD_WAIT", 0):
                self.assertIn("could not be downloaded",
                              setup_steps.install_video(said.append, platform="win32", run=run, fetch=offline,
                                                        folder=Path(folder)))

    def download(self, fetch, payload):
        """What download() answers with this fetch, and what it left, with no waits between tries."""
        waits = []
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "installer.exe"
            problem = setup_steps.download("https://x/installer.exe", path, hashlib.sha256(payload).hexdigest(),
                                           fetch=fetch, wait=waits.append)
            return problem, path.read_bytes() if path.exists() else None, waits

    @staticmethod
    def answer(data, status, length):
        class Answer(io.BytesIO):
            headers = {"Content-Length": str(length)}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        result = Answer(data)
        result.status = status
        return result

    def test_a_download_that_breaks_silently_goes_on_from_where_it_stopped(self):
        """The server closed early, urllib said nothing, and a whole file's wait ended in "not the file expected"
        (a clean Windows, 523 MB, 2026-11-05)."""
        payload = bytes(range(256)) * 4000
        cuts = [300_000, 700_000]
        asked = []

        def fetch(target, timeout):
            start = int(target.get_header("Range").split("=")[1].rstrip("-")) if not isinstance(target, str) else 0
            asked.append(start)
            end = cuts.pop(0) if cuts else len(payload)
            return self.answer(payload[start:end], 206 if start else 200, len(payload) - start)

        problem, kept, waits = self.download(fetch, payload)
        self.assertIsNone(problem)
        self.assertEqual(kept, payload)
        self.assertEqual(asked, [0, 300_000, 700_000])
        self.assertEqual(len(waits), 2)

    def test_a_download_that_errors_goes_on_too_and_a_server_that_starts_over_is_taken_from_the_top(self):
        payload = bytes(range(256)) * 1000
        calls = []

        class Breaking(io.BytesIO):
            headers = {"Content-Length": str(len(payload))}
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, *a):
                data = super().read(*a)
                if not data:
                    raise ConnectionResetError("reset")
                return data

        def fetch(target, timeout):
            calls.append(target)
            if len(calls) == 1:
                return Breaking(payload[:1000])
            return self.answer(payload, 200, len(payload))  # asked to go on, it sends all of it

        problem, kept, _ = self.download(fetch, payload)
        self.assertIsNone(problem)
        self.assertEqual(kept, payload)

    def test_a_download_that_never_finishes_says_so_and_keeps_nothing(self):
        payload = bytes(range(256)) * 1000

        def fetch(target, timeout):
            start = int(target.get_header("Range").split("=")[1].rstrip("-")) if not isinstance(target, str) else 0
            return self.answer(payload[start:start + 1000], 206 if start else 200, len(payload) - start)

        problem, kept, waits = self.download(fetch, payload)
        self.assertIn("kept breaking", problem)
        self.assertIn("press Install again", problem)
        self.assertNotIn("not the file expected", problem)
        self.assertIsNone(kept)
        self.assertEqual(len(waits), setup_steps.DOWNLOAD_TRIES - 1)

    def test_the_desk_where_the_desktop_has_it(self):
        from voice_console import windows_helper
        with tempfile.TemporaryDirectory() as folder:
            desk = Path(folder) / "desk"
            here = lambda: desk  # noqa: E731
            self.assertEqual(setup_steps.desk_state(lambda: False, lambda: "x", here).status, UNSUPPORTED)
            # No desk command: Claude cannot use it, whatever the extension does.
            self.assertEqual(setup_steps.desk_state(lambda: True, lambda: windows_helper.RUNNING, here).status,
                             MISSING)
            desk.write_text("#!/bin/sh\n")
            self.assertEqual(setup_steps.desk_state(lambda: True, lambda: windows_helper.RUNNING, here).status, DONE)
            self.assertEqual(setup_steps.desk_state(lambda: True, lambda: windows_helper.WAITING, here).status, DONE)
            self.assertEqual(setup_steps.desk_state(lambda: True, lambda: windows_helper.OUTDATED, here).status,
                             MISSING)

    def test_seen_once_gone_through(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(setup_steps.seen(Path(folder)))
            setup_steps.mark_seen(Path(folder))
            self.assertTrue(setup_steps.seen(Path(folder)))


class Done:
    def __init__(self, code, stderr=""):
        self.returncode, self.stderr, self.stdout = code, stderr, ""


class Window(unittest.TestCase):
    def window(self, steps, after=None):
        from voice_console.setup_window import SetupWindow
        from PySide6.QtWidgets import QWidget
        parent = QWidget()
        self.addCleanup(parent.close)
        window = SetupWindow(parent, steps, after=after)
        self.addCleanup(window.close)
        return window

    def step(self, key, status, install=None, background=False, after=""):
        from voice_console.setup_window import Step
        box = {"status": status}

        def state():
            return State(box["status"], key)

        def put(say):
            say(f"{key} going")
            problem = install(say) if install else None
            if problem is None:
                box["status"] = DONE
            return problem
        return Step(key, key.title(), f"{key} words", state, put, background, after)

    def wait(self, check, seconds=5.0):
        import time
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if check():
                return True
            time.sleep(0.01)
        return False

    def test_everything_missing_is_ticked_and_installed_in_order(self):
        done_order = []
        steps = [self.step("bridge", MISSING, lambda say: done_order.append("bridge"), after="Restart the app."),
                 self.step("voice", DONE),
                 self.step("video", MISSING, lambda say: done_order.append("video"), background=True),
                 self.step("desk", UNSUPPORTED),
                 self.step("wake", MISSING, lambda say: "No microphone.")]
        window = self.window(steps)
        rows = {row.step.key: row for row in window.rows}
        self.assertEqual({k: (r.tick.isChecked(), r.tick.isEnabled()) for k, r in rows.items()},
                         {"bridge": (True, True), "voice": (False, False), "video": (True, True),
                          "desk": (False, False), "wake": (True, True)})
        self.assertTrue(rows["voice"].status.text().startswith("✓"))
        self.assertTrue(window.install.isEnabled())
        window.install.click()
        self.assertTrue(self.wait(lambda: not window.busy))
        self.assertEqual(done_order, ["bridge", "video"])
        self.assertTrue(rows["bridge"].status.text().startswith("✓"))
        self.assertTrue(rows["video"].status.text().startswith("✓"))
        self.assertEqual((rows["wake"].status.text(), rows["wake"].problem_label.text()), ("Problem", "No microphone."))
        self.assertFalse(rows["wake"].problem_label.isHidden())
        self.assertFalse(window.note.isHidden())
        self.assertIn("1 part could not be put in place", window.note.text())
        self.assertIn("Restart the app.", window.note.text())
        self.assertEqual(window.later.text(), "Close")  # the install went through, even with one left
        self.assertTrue(rows["wake"].tick.isEnabled())  # it can be tried again

    def test_an_unticked_part_is_left_and_closing_says_it_was_seen(self):
        from voice_console.phone import config_folder
        after = []
        steps = [self.step("bridge", MISSING), self.step("wake", MISSING, lambda say: self.fail("installed"))]
        window = self.window(steps, after=lambda: after.append(1))
        window.rows[1].tick.setChecked(False)
        window.install.click()
        self.assertTrue(self.wait(lambda: not window.busy))
        self.assertTrue(window.rows[0].status.text().startswith("✓"))
        self.assertFalse(window.rows[1].status.text().startswith("✓"))
        window.close()
        self.assertEqual(after, [1])
        self.assertTrue(setup_steps.seen(config_folder()))

    def test_a_part_that_breaks_says_so_on_its_line_and_the_others_go_on(self):
        def broken(say):
            raise RuntimeError("it broke")
        steps = [self.step("bridge", MISSING, broken), self.step("wake", MISSING)]
        window = self.window(steps)
        window.install.click()
        self.assertTrue(self.wait(lambda: not window.busy))
        self.assertEqual((window.rows[0].status.text(), window.rows[0].problem_label.text()), ("Problem", "it broke"))
        self.assertTrue(window.rows[1].status.text().startswith("✓"))

    def test_nothing_to_do(self):
        window = self.window([self.step("bridge", DONE), self.step("desk", UNSUPPORTED)])
        self.assertFalse(window.install.isEnabled())
        self.assertEqual(window.later.text(), "Close")

    def test_a_screen_too_short_scrolls_the_parts_and_keeps_the_buttons_on_it(self):
        from PySide6.QtGui import QGuiApplication
        steps = [self.step(f"part {n}", MISSING) for n in range(12)]
        for step in steps:
            step.words = "What it gives, told at some length so that it takes two lines or more. " * 3
        window = self.window(steps)
        window.show()
        self.wait(lambda: False, 0.3)
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.assertLessEqual(window.frameGeometry().height(), screen.height())
        self.assertGreater(window.scroll.verticalScrollBar().maximum(), 0)

    def test_the_consoles_own_parts(self):
        from unittest import mock
        from voice_console import window as window_module, windows_helper
        from voice_console.setup_window import steps_for
        folder = tempfile.mkdtemp()
        (Path(folder) / "sessions").mkdir()
        with mock.patch.object(window_module.mic_volume, "available", lambda: False), \
                mock.patch.object(windows_helper, "state", lambda *a, **k: windows_helper.UNSUPPORTED):
            main = window_module.MainWindow(Path(folder))
            self.addCleanup(main.close)
            keys = [step.key for step in steps_for(main)]
            self.assertEqual(keys, ["bridge", "voice", "video", "desk", "dictation", "wake", "phone", "autostart"])
            phone = next(step for step in steps_for(main) if step.key == "phone")
            self.assertEqual(phone.state().status, UNSUPPORTED)  # no phone link in this window
            class Link:
                enabled = True
            main.link = Link()
            phone = next(step for step in steps_for(main) if step.key == "phone")
            self.assertEqual(phone.state().status, DONE)  # its switch, as the phone link keeps it (a property)
            self.assertIn("Set up…", [action.text() for action in main.menu.actions()])


if __name__ == "__main__":
    unittest.main()
