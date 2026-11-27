"""The windows helper without touching this desktop: where the extension goes, how it is switched on, what state it is
in, and the `desk` command it puts in place."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

from voice_console import desk, windows_helper


class Answer:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


class Helper(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # HOME too: install() puts the desk command under it, never in the real one.
        self.env = {"XDG_DATA_HOME": self.tmp.name, "XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "HOME": self.tmp.name}
        self.ran = []

    def run_ok(self, argv, **kwargs):
        self.ran.append(argv)
        return Answer()

    def test_on_gnome_on_linux_and_on_windows(self):
        self.assertTrue(windows_helper.supported(self.env, "linux"))
        self.assertFalse(windows_helper.supported({"XDG_CURRENT_DESKTOP": "KDE"}, "linux"))
        self.assertTrue(windows_helper.supported({}, "win32"))  # Windows' own window functions (windesk.py)
        self.assertEqual(windows_helper.state({"XDG_CURRENT_DESKTOP": "KDE"}, "linux"), windows_helper.UNSUPPORTED)

    @unittest.skipUnless(sys.platform.startswith("linux"), "GNOME's extension and the sh desk command: Linux (Windows' vcdesk.cmd: test_windesk)")
    def test_install_copies_the_extension_and_switches_it_on(self):
        def missing(method):
            raise desk.DeskError(desk.MISSING)

        self.assertEqual(windows_helper.state(self.env, "linux", caller=missing), windows_helper.MISSING)
        self.assertIsNone(windows_helper.install(self.env, run=self.run_ok))
        target = Path(self.tmp.name) / "gnome-shell" / "extensions" / windows_helper.UUID
        self.assertTrue((target / "extension.js").is_file() and (target / "metadata.json").is_file())
        # The desk command too, under the HOME it was given (a clean Ubuntu had the extension and no command).
        command = Path(self.tmp.name) / ".local" / "bin" / "desk"
        self.assertEqual(windows_helper.default_launcher(self.env, "linux"), command)
        self.assertIn("desk.py", command.read_text(encoding="utf-8"))
        self.assertEqual(self.ran, [["gnome-extensions", "enable", windows_helper.UUID]])
        self.assertTrue(windows_helper.installed(self.env))
        self.assertEqual(windows_helper.state(self.env, "linux", caller=missing), windows_helper.WAITING)
        latest = windows_helper.source_version()
        self.assertGreaterEqual(latest, 2)
        self.assertEqual(windows_helper.state(self.env, "linux", caller=lambda method: {"version": latest}),
                         windows_helper.RUNNING)
        self.assertEqual(windows_helper.state(self.env, "linux", caller=lambda method: {"version": latest - 1}),
                         windows_helper.WAITING)  # in place, an older one still runs: the new one waits for a login
        (target / "extension.js").write_text("// an older one")
        self.assertEqual(windows_helper.state(self.env, "linux", caller=lambda method: {"version": 1}),
                         windows_helper.OUTDATED)  # an older one runs, and this console's is not in place
        self.assertIsNone(windows_helper.install(self.env, run=self.run_ok))  # again: replaced whole
        self.assertTrue(windows_helper.installed(self.env))

    @unittest.skipUnless(sys.platform.startswith("linux"), "GNOME's extension and the sh desk command: Linux (Windows' vcdesk.cmd: test_windesk)")
    def test_before_a_login_gnome_may_not_know_it_yet_then_its_list_is_set(self):
        def run(argv, **kwargs):
            self.ran.append(argv)
            if argv[0] == "gnome-extensions":
                return Answer(stderr="Extension does not exist", returncode=2)
            if argv[:2] == ["gsettings", "get"]:
                return Answer(stdout="['other@example.com']\n")
            return Answer()

        self.assertIsNone(windows_helper.install(self.env, run=run))
        self.assertEqual(self.ran[-1], ["gsettings", "set", "org.gnome.shell", "enabled-extensions",
                                        f"['other@example.com', '{windows_helper.UUID}']"])

    @unittest.skipUnless(sys.platform.startswith("linux"), "GNOME's extension and the sh desk command: Linux (Windows' vcdesk.cmd: test_windesk)")
    def test_the_desk_command_runs_this_consoles_copy(self):
        path = Path(self.tmp.name) / "bin" / "desk"
        windows_helper.put_launcher(path)
        text = path.read_text()
        self.assertTrue(text.startswith("#!/bin/sh\n"))
        self.assertIn(str(Path(windows_helper.__file__).with_name("desk.py").resolve()), text)
        self.assertTrue(os.access(path, os.X_OK))


if __name__ == "__main__":
    unittest.main()
