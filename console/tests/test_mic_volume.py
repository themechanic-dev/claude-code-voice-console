"""The microphones' volumes, with a made-up wpctl and made-up PipeWire nodes: read, set, the default one, and a
microphone that is not there."""

import sys
import unittest

from voice_console import mic_volume
from voice_console.levels import Node

RAZER = "alsa_input.usb-Razer-00.mono-fallback"
NODES = [Node("35", {"node.name": RAZER, "media.class": "Audio/Source"}),
         Node("61", {"node.name": "alsa_output.hdmi", "media.class": "Audio/Sink"})]


class Wpctl:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def __call__(self, arguments):
        self.asked.append(arguments)
        return self.answers.get(arguments[0])


@unittest.skipUnless(sys.platform.startswith("linux"), "wpctl: Linux (Windows: OnWindows)")
class Volumes(unittest.TestCase):
    def test_read_on_the_desktops_scale(self):
        wpctl = Wpctl({"get-volume": "Volume: 0.71\n"})
        self.assertEqual(mic_volume.read_level(RAZER, wpctl=wpctl, nodes=lambda: NODES), mic_volume.Level(71, False))
        self.assertEqual(wpctl.asked, [["get-volume", "35"]])

    def test_muted_says_so(self):
        wpctl = Wpctl({"get-volume": "Volume: 1.00 [MUTED]\n"})
        self.assertEqual(mic_volume.read_level(RAZER, wpctl=wpctl, nodes=lambda: NODES), mic_volume.Level(100, True))

    def test_set_by_its_number_now(self):
        wpctl = Wpctl({"set-volume": ""})
        self.assertTrue(mic_volume.write_level(RAZER, 55, wpctl=wpctl, nodes=lambda: NODES))
        self.assertEqual(wpctl.asked, [["set-volume", "35", "0.55"]])
        self.assertTrue(mic_volume.write_level(RAZER, 140, wpctl=wpctl, nodes=lambda: NODES))
        self.assertEqual(wpctl.asked[-1], ["set-volume", "35", "1.00"])

    def test_a_microphone_not_there(self):
        wpctl = Wpctl({"get-volume": "Volume: 0.5\n", "set-volume": ""})
        self.assertIsNone(mic_volume.read_level("gone", wpctl=wpctl, nodes=lambda: NODES))
        self.assertFalse(mic_volume.write_level("gone", 50, wpctl=wpctl, nodes=lambda: NODES))
        self.assertEqual(wpctl.asked, [])
        self.assertIsNone(mic_volume.read_level("alsa_output.hdmi", wpctl=wpctl, nodes=lambda: NODES))  # a speaker

    def test_wpctl_saying_no(self):
        self.assertFalse(mic_volume.write_level(RAZER, 50, wpctl=Wpctl({}), nodes=lambda: NODES))
        self.assertIsNone(mic_volume.read_level(RAZER, wpctl=Wpctl({}), nodes=lambda: NODES))

    def test_the_default_microphone(self):
        inspect = 'id 35, type PipeWire:Interface:Node\n  * node.name = "%s"\n    media.class = "Audio/Source"\n' % RAZER
        self.assertEqual(mic_volume.default_microphone(wpctl=Wpctl({"inspect": inspect})), RAZER)
        self.assertIsNone(mic_volume.default_microphone(wpctl=Wpctl({})))



class OnWindows(unittest.TestCase):
    def test_windows_own_microphone_volumes_by_their_names(self):
        import sys
        from unittest import mock

        from voice_console import winaudio
        volumes = {"CABLE Output (VB-Audio Virtual Cable)": (70, False)}
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(winaudio, "microphone_volume", lambda name: volumes.get(name)), \
                mock.patch.object(winaudio, "set_microphone_volume",
                                  lambda name, percent: name in volumes and bool(volumes.update({name: (percent, False)})
                                                                                  or True)), \
                mock.patch.object(winaudio, "default_microphone", lambda: "CABLE Output (VB-Audio Virtual Cable)"):
            self.assertEqual(mic_volume.default_microphone(), "CABLE Output (VB-Audio Virtual Cable)")
            self.assertEqual(mic_volume.read_level("CABLE Output (VB-Audio Virtual Cable)"), mic_volume.Level(70, False))
            self.assertTrue(mic_volume.write_level("CABLE Output (VB-Audio Virtual Cable)", 45))
            self.assertEqual(mic_volume.read_level("CABLE Output (VB-Audio Virtual Cable)").percent, 45)
            self.assertIsNone(mic_volume.read_level("Gone"))
            self.assertFalse(mic_volume.write_level("Gone", 10))


if __name__ == "__main__":
    unittest.main()
