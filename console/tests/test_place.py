"""Where the window opens again: its file, and the Qt platform that lets it go back there. No screen needed."""

import os
import tempfile
import unittest
from pathlib import Path

from voice_console import place


class Place(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "config" / "window.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_on_until_switched_off_and_kept_with_the_geometry(self):
        self.assertTrue(place.remember_place(self.file))
        place.write(self.file, geometry="AAAA")
        place.write(self.file, rememberPlace=False)
        self.assertEqual(place.read(self.file), {"geometry": "AAAA", "rememberPlace": False})
        self.assertFalse(place.remember_place(self.file))
        self.file.write_text("not json")
        self.assertEqual(place.read(self.file), {})
        self.assertTrue(place.remember_place(self.file))

    def test_xwayland_only_on_a_linux_wayland_desktop_left_to_itself(self):
        wayland = {"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}
        self.assertEqual(place.choose_platform(True, wayland, "linux"), "xcb;wayland")
        self.assertIsNone(place.choose_platform(False, wayland, "linux"))  # switched off: Wayland itself
        self.assertIsNone(place.choose_platform(True, {**wayland, "QT_QPA_PLATFORM": "wayland"}, "linux"))
        self.assertIsNone(place.choose_platform(True, {"XDG_SESSION_TYPE": "wayland"}, "linux"))  # no XWayland
        self.assertIsNone(place.choose_platform(True, {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}, "linux"))
        self.assertIsNone(place.choose_platform(True, wayland, "win32"))

    def test_the_launch_id_is_escaped_for_x11_only(self):
        env = {"DESKTOP_STARTUP_ID": "gnome-shell/Voice Console/3110-18", "QT_QPA_PLATFORM": "xcb;wayland"}
        place.escape_startup_id(env)
        self.assertEqual(env["DESKTOP_STARTUP_ID"], "gnome-shell/Voice\\ Console/3110-18")
        native = {"DESKTOP_STARTUP_ID": "gnome-shell/Voice Console/1", "XDG_SESSION_TYPE": "wayland"}
        place.escape_startup_id(native)
        self.assertEqual(native["DESKTOP_STARTUP_ID"], "gnome-shell/Voice Console/1")


if __name__ == "__main__":
    unittest.main()
