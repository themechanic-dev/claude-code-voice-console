"""The login entry that starts the console, written to a folder of the tests only."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from voice_console import autostart


class LoginEntry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "autostart" / f"{autostart.APP_ID}.desktop"

    def tearDown(self):
        self.tmp.cleanup()

    def test_off_until_switched_on_and_off_again(self):
        self.assertFalse(autostart.is_on(self.file))
        autostart.set_on(True, self.file)
        self.assertTrue(autostart.is_on(self.file))
        autostart.set_on(False, self.file)
        self.assertFalse(self.file.exists())
        autostart.set_on(False, self.file)  # already off: nothing to do

    def test_the_entry_starts_this_console_from_its_folder(self):
        autostart.set_on(True, self.file)
        text = self.file.read_text(encoding="utf-8")
        argv, folder = autostart.command()
        exec_line = " ".join(autostart._quote(a) for a in (sys.executable, "-m", "voice_console"))  # \\ on Windows
        self.assertIn(f"Exec={exec_line}", text)
        self.assertIn(f"Path={folder}", text)
        self.assertTrue((folder / "voice_console" / "__init__.py").exists())
        self.assertIn("X-GNOME-Autostart-enabled=true", text)
        self.assertEqual(sorted(p.name for p in self.file.parent.iterdir()), [self.file.name])

    def test_paths_with_spaces_and_odd_signs_are_quoted(self):
        text = autostart.entry_text(['/home/u/Voix et écoute/py$"x', "-m", "100%"], None)
        self.assertIn('Exec="/home/u/Voix et écoute/py\\$\\"x" "-m" "100%%"', text)
        self.assertNotIn("Path=", text)

    def test_a_built_program_starts_alone(self):
        with mock.patch.object(sys, "frozen", True, create=True):
            argv, folder = autostart.command()
        self.assertEqual((argv, folder), ([sys.executable], None))

    def test_an_entry_switched_off_by_the_desktop_counts_as_off(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("[Desktop Entry]\nHidden=true\n")
        self.assertFalse(autostart.is_on(self.file))


    def test_on_windows_a_script_in_the_startup_folder_starts_it_without_a_window(self):
        import sys
        from unittest import mock
        with mock.patch.object(sys, "platform", "win32"), mock.patch.dict(os.environ, {"APPDATA": self.tmp.name}):
            file = autostart.entry_file()
            self.assertEqual(file, Path(self.tmp.name, "Microsoft", "Windows", "Start Menu", "Programs", "Startup",
                                        "Voice Console.vbs"))
            self.assertTrue(autostart.supported())
            self.assertFalse(autostart.is_on(file))
            python = Path(self.tmp.name, "Python 3", "python.exe")
            python.parent.mkdir()
            python.touch()
            python.with_name("pythonw.exe").touch()
            folder = Path("C:/dm/Φωνή/console")  # written as the system writes paths (\\ on Windows)
            with mock.patch.object(autostart, "command", lambda: ([str(python), "-m", "voice_console"], folder)):
                autostart.set_on(True, file)
            self.assertTrue(autostart.is_on(file))
            text = file.read_text(encoding="utf-16")
            self.assertIn(f'shell.CurrentDirectory = "{folder}"', text)
            self.assertIn(f'shell.Run """{python.with_name("pythonw.exe")}"" ""-m"" ""voice_console""", 0, False',
                          text)
            autostart.set_on(False, file)
            self.assertFalse(autostart.is_on(file))


class EarlierEntries(unittest.TestCase):
    """The console's own entries that an earlier console wrote, written again as this one writes them."""

    def setUp(self):
        import os
        self.home = tempfile.TemporaryDirectory()
        self.old = {name: os.environ.get(name) for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME")}
        os.environ["XDG_DATA_HOME"] = str(Path(self.home.name) / "data")
        os.environ["XDG_CONFIG_HOME"] = str(Path(self.home.name) / "config")
        self.app = autostart.app_entry_file()
        self.login = Path(self.home.name) / "config" / "autostart" / f"{autostart.APP_ID}.desktop"
        for file in (self.app, self.login):
            file.parent.mkdir(parents=True)

    def tearDown(self):
        import os
        for name, value in self.old.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.home.cleanup()

    def refresh(self):
        with mock.patch.object(autostart.sys, "platform", "linux"), \
                mock.patch.object(autostart, "entry_file", return_value=self.login):
            return autostart.refresh_entries()

    # As 0.4x wrote them on 01/11: no icon, no window class (a cog in the dock), two main categories.
    OLD_APP = ("[Desktop Entry]\nType=Application\nName=Voice Console\nExec=\"/usr/bin/python3\" \"-m\" "
               "\"voice_console\"\nTerminal=false\nCategories=Utility;AudioVideo;\n")
    OLD_LOGIN = ("[Desktop Entry]\nType=Application\nName=Voice Console\nExec=\"/usr/bin/python3\" \"-m\" "
                 "\"voice_console\"\nX-GNOME-Autostart-enabled=true\n")

    def test_an_earlier_consoles_entries_are_written_again(self):
        self.app.write_text(self.OLD_APP, encoding="utf-8")
        self.login.write_text(self.OLD_LOGIN, encoding="utf-8")
        self.assertEqual(self.refresh(), [self.app, self.login])
        text = self.app.read_text(encoding="utf-8")
        self.assertIn("StartupWMClass=Voice Console", text)
        self.assertIn("Categories=Utility;Accessibility;", text)
        self.assertIn("Icon=", text)
        self.assertIn("X-GNOME-Autostart-Delay=", self.login.read_text(encoding="utf-8"))
        self.assertEqual(self.refresh(), [])  # as this console writes them now: left alone

    def test_an_entry_switched_off_or_not_the_consoles_is_left_alone(self):
        off = self.OLD_LOGIN.replace("enabled=true", "enabled=false")
        self.login.write_text(off, encoding="utf-8")
        someone_elses = "[Desktop Entry]\nType=Application\nName=Voice Console\nExec=my-own-launcher\n"
        self.app.write_text(someone_elses, encoding="utf-8")
        self.assertEqual(self.refresh(), [])
        self.assertEqual(self.login.read_text(encoding="utf-8"), off)
        self.assertEqual(self.app.read_text(encoding="utf-8"), someone_elses)

    def test_no_entries_none_written(self):
        self.assertEqual(self.refresh(), [])
        self.assertFalse(self.app.exists())

    def test_the_entry_is_valid_for_the_desktop(self):
        import shutil
        import subprocess
        if shutil.which("desktop-file-validate") is None:
            self.skipTest("desktop-file-validate is not here")
        self.app.write_text(autostart.entry_text(["/usr/bin/python3", "-m", "voice_console"], Path("/opt/vc"),
                                                 autostart=False), encoding="utf-8")
        result = subprocess.run(["desktop-file-validate", str(self.app)], capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout + result.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()


class AppEntry(unittest.TestCase):
    def test_written_only_where_none_is_installed_and_without_autostart_keys(self):
        import os
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as system:
            old = {name: os.environ.get(name) for name in ("XDG_DATA_HOME", "XDG_DATA_DIRS")}
            os.environ["XDG_DATA_HOME"], os.environ["XDG_DATA_DIRS"] = home, system
            try:
                self.assertFalse(autostart.has_app_entry())
                autostart.write_app_entry()
                self.assertTrue(autostart.has_app_entry())
                text = (Path(home) / "applications" / f"{autostart.APP_ID}.desktop").read_text(encoding="utf-8")
                self.assertIn("Name=Voice Console", text)
                self.assertIn("Exec=", text)
                self.assertNotIn("Autostart", text)
                (Path(home) / "applications" / f"{autostart.APP_ID}.desktop").unlink()
                (Path(system) / "applications").mkdir()
                (Path(system) / "applications" / f"{autostart.APP_ID}.desktop").write_text("[Desktop Entry]\n")
                self.assertTrue(autostart.has_app_entry())  # installed with it: nothing to write
            finally:
                for name, value in old.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value
