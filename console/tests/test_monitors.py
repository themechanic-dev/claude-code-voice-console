"""The monitors Settings lists for the full screen: each by its make, its size and where it stands; the make from the
system's copy of the monitor's EDID (Linux: the kernel's, Windows: the registry's), never Qt's looked-up name; two of
one model told apart; the chosen one found again."""

import os
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a real window, whatever the desktop says

from PySide6.QtCore import QRect  # noqa: E402

from voice_console import monitors  # noqa: E402


class Screen:
    def __init__(self, name, x, y, width, height, manufacturer="", model="", ratio=1.0):
        self._name, self._rect, self._made, self._model, self._ratio = (name, QRect(x, y, width, height), manufacturer,
                                                                         model, ratio)

    def name(self):
        return self._name

    def geometry(self):
        return self._rect

    def manufacturer(self):
        return self._made

    def model(self):
        return self._model

    def devicePixelRatio(self):
        return self._ratio


class Registry:
    """winreg's few calls, over {kind: {instance: EDID bytes, or None for none kept}}."""
    HKEY_LOCAL_MACHINE = "HKLM"

    class Key:
        def __init__(self, names, value=None):
            self.names, self.value = names, value

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def __init__(self, monitors):
        self.monitors = monitors

    def OpenKey(self, key, path):
        if key == self.HKEY_LOCAL_MACHINE:
            if self.monitors is None or path != monitors.WINDOWS_MONITORS:
                raise OSError("no such key")
            return self.Key(sorted(self.monitors), self.monitors)
        if path in key.value:  # a kind: its instances
            return self.Key(sorted(key.value[path]), key.value[path])
        instance = path.split("\\")[0]
        if key.value.get(instance) is None:
            raise OSError("no Device Parameters")
        return self.Key([], key.value[instance])

    def EnumKey(self, key, index):
        if index >= len(key.names):
            raise OSError("no more")
        return key.names[index]

    def QueryValueEx(self, key, name):
        return key.value, 3


def edid(letters: str, model: str) -> bytes:
    """A monitor's EDID as the kernel gives it, with its maker's letters and its name."""
    data = bytearray(128)
    data[:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
    code = 0
    for letter in letters:
        code = (code << 5) | (ord(letter) - 64)
    data[8], data[9] = code >> 8, code & 255
    data[54 + 18 * 3:54 + 18 * 3 + 5] = b"\0\0\0\xfc\0"
    data[54 + 18 * 3 + 5:54 + 18 * 4] = (model.encode() + b"\n").ljust(13, b" ")
    return bytes(data)


# Four monitors as on a desk measured 2026-11-04 (through XWayland: no make from Qt): a 4K one in the middle, two to its
# left one above the other, one at the bottom right.
DESK = [Screen("HDMI-2", 1920, 0, 3840, 2160), Screen("DP-4", 0, 1080, 1920, 1080),
        Screen("DP-5", 5760, 1080, 1920, 1080), Screen("DP-6", 0, 0, 1920, 1080)]
KERNEL = {"HDMI-2": ("SAM", "SAMSUNG"), "DP-4": ("XMI", "P27FBA-RAGL"), "DP-5": ("XMI", "P27FBA-RAGL"),
          "DP-6": ("GSM", "M2250D")}


class Monitors(unittest.TestCase):
    def test_each_by_its_make_size_and_place_the_primary_said(self):
        self.assertEqual(monitors.describe(DESK, DESK[0], KERNEL), [
            ("HDMI-2", "Samsung — 3840×2160, middle, primary"),
            ("DP-4", "Xiaomi P27FBA-RAGL — 1920×1080, bottom left"),
            ("DP-5", "Xiaomi P27FBA-RAGL — 1920×1080, bottom right"),
            ("DP-6", "LG M2250D — 1920×1080, top left")])

    def test_windows_makers_from_the_registry_never_qt_s_looked_up_name(self):
        # Qt 6.11 on Windows names a monitor by its model and gets its maker wrong (a VM's, measured 2026-11-04).
        windows = [Screen("QEMU Monitor", 0, 0, 1920, 1080, "y Ltd", "QEMU Monitor"),
                   Screen("S27R65x", 1920, 0, 2560, 1440, "Samsung Electric Company", "S27R65x"),
                   Screen("\\\\.\\DISPLAY3", -1920, 0, 1920, 1080)]
        known = {"QEMU Monitor": ("RHT", "QEMU Monitor"), "S27R65x": ("SAM", "S27R65x")}
        self.assertEqual([words for _, words in monitors.describe(windows, windows[0], known)],
                         ["Red Hat QEMU Monitor — 1920×1080, middle, primary", "Samsung S27R65x — 2560×1440, right",
                          "Display 3 — 1920×1080, left"])
        self.assertEqual(monitors.describe(windows[:1], None, {})[0][1], "QEMU Monitor — 1920×1080")  # no maker

    def test_one_monitor_alone_has_no_place_and_its_size_is_in_real_pixels(self):
        alone = [Screen("eDP-1", 0, 0, 1280, 800, "BOE", "", ratio=2.0)]
        self.assertEqual(monitors.describe(alone, alone[0], {}), [("eDP-1", "BOE — 2560×1600")])

    def test_two_of_one_name_are_kept_by_where_they_stand_and_found_again(self):
        twins = [Screen("P27FBA-RAGL", 0, 0, 1920, 1080), Screen("P27FBA-RAGL", 1920, 0, 1920, 1080),
                 Screen("SAMSUNG", 3840, 0, 1920, 1080)]
        keys = monitors.keys(twins)
        self.assertEqual(keys, ["P27FBA-RAGL @ 0,0", "P27FBA-RAGL @ 1920,0", "SAMSUNG"])
        self.assertIs(monitors.find(keys[1], twins), twins[1])
        self.assertIs(monitors.find("SAMSUNG", twins), twins[2])
        self.assertIs(monitors.find("P27FBA-RAGL", twins), twins[0])  # kept before, by its name alone
        self.assertIs(monitors.find("P27FBA-RAGL @ 5,5", twins), twins[0])  # moved since: still that model
        self.assertIsNone(monitors.find("DP-9", twins))
        self.assertIsNone(monitors.find("", twins))

    def test_makers_by_their_letters(self):
        self.assertEqual([monitors.maker(w) for w in ("SAM", "GSM", "RHT", "QQQ")], ["Samsung", "LG", "Red Hat", "QQQ"])
        wayland = [Screen("DP-6", 0, 0, 1920, 1080, "GSM", "M2250D")]  # Qt's own three letters, where it has them
        self.assertEqual(monitors.describe(wayland, None, {})[0][1], "LG M2250D — 1920×1080")

    def test_windows_monitors_from_the_edid_the_registry_keeps(self):
        self.assertEqual(monitors.windows_monitors(Registry({
            "RHT1234": {"4&1b0e&0&UID0_0": edid("RHT", "QEMU Monitor")},
            "SAM0F9A": {"5&aa&0&UID1": edid("SAM", "S27R65x"), "5&bb&0&UID2": b"not one"},
            "GSM5B7F": {"6&cc&0&UID3": edid("GSM", "MONITOR")},
            "DEL40F4": {"7&dd&0&UID4": edid("DEL", "MONITOR")},  # two makers' "MONITOR": which one, unknown
            "ACR0000": {"8&ee&0&UID5": None}})),  # no EDID kept
            {"QEMU Monitor": ("RHT", "QEMU Monitor"), "S27R65x": ("SAM", "S27R65x")})
        self.assertEqual(monitors.windows_monitors(Registry(None)), {})  # no monitors' key at all

    def test_the_kernel_s_monitors_connected_by_their_connectors_names(self):
        with tempfile.TemporaryDirectory() as folder:
            for connector, status, data in (("card2-HDMI-A-2", "connected", edid("SAM", "SAMSUNG")),
                                            ("card2-DP-6", "connected", edid("GSM", "M2250D")),
                                            ("card2-DP-7", "disconnected", edid("DEL", "U2415")),
                                            ("card2-DP-8", "connected", b"")):
                place = Path(folder) / connector
                place.mkdir()
                (place / "status").write_text(status + "\n")
                (place / "edid").write_bytes(data)
            self.assertEqual(monitors.kernel_monitors(folder), {"HDMI-A-2": ("SAM", "SAMSUNG"),
                                                                "HDMI-2": ("SAM", "SAMSUNG"),
                                                                "DP-6": ("GSM", "M2250D")})
        self.assertEqual(monitors.read_edid(b"not one"), ("", ""))


if __name__ == "__main__":
    unittest.main()
