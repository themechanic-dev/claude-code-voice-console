"""The voice meters: levels from samples, which streams are measured, and recorders started and ended."""

import array
import io
import math
import os
import tempfile
import time
import unittest
from pathlib import Path

from voice_console.levels import (CLAUDE, IDLE, MEASURED, PERSON, RECORDING, WINDOW, Meters, SpokenlyWatch,
                                  level, parse_nodes, recorder_command, wanted)

PW_CLI_LS = """\tid 30, type PipeWire:Interface:Node/3
 \t\tobject.serial = "30"
 \t\tnode.name = "Dummy-Driver"
\tid 35, type PipeWire:Interface:Node/3
 \t\tnode.name = "alsa_input.usb-Razer_Inc._Razer_Seiren_V3_Mini-00.mono-fallback"
 \t\tmedia.class = "Audio/Source"
\tid 84, type PipeWire:Interface:Node/3
 \t\tclient.id = "87"
 \t\tapplication.name = "Claude voice"
 \t\tnode.name = "claude-voice-20915"
 \t\tmedia.class = "Stream/Output/Audio"
\tid 90, type PipeWire:Interface:Node/3
 \t\tapplication.name = "PipeWire ALSA [spokenly]"
 \t\tnode.name = "alsa_capture.spokenly"
 \t\tmedia.class = "Stream/Input/Audio"
\tid 91, type PipeWire:Interface:Node/3
 \t\tapplication.name = "Voice Console meter"
 \t\tnode.name = "voice-console-meter-claude-3"
 \t\tmedia.class = "Stream/Input/Audio"
"""


def sine(amplitude, count=WINDOW):
    return array.array("f", (amplitude * math.sin(2 * math.pi * 440 * i / 24000) for i in range(count)))


class FakeProcess:
    def __init__(self, data: bytes):
        self.stdout = io.BytesIO(data)
        self.code = None

    def poll(self):
        return self.code

    def terminate(self):
        self.code = -15

    def kill(self):
        self.code = -9

    def wait(self, timeout=None):
        return self.code


class Levels(unittest.TestCase):
    def test_level_scale(self):
        self.assertEqual(level(array.array("f")), 0.0)
        self.assertEqual(level(array.array("f", [0.0] * 100)), 0.0)
        self.assertAlmostEqual(level(sine(1.0)), 1 - 3.0103 / 60, places=2)  # full scale sine: -3 dB
        self.assertAlmostEqual(level(sine(0.1)), 1 - 23.0103 / 60, places=2)
        self.assertEqual(level(sine(0.0005)), 0.0)  # below -60 dB

    def test_nodes_from_pw_cli(self):
        nodes = parse_nodes(PW_CLI_LS)
        self.assertEqual([n.node_id for n in nodes], ["30", "35", "84", "90", "91"])
        self.assertEqual(nodes[2].app, "Claude voice")
        self.assertEqual(nodes[2].name, "claude-voice-20915")
        self.assertEqual(nodes[3].kind, "Stream/Input/Audio")

    def test_what_is_measured(self):
        self.assertEqual(wanted(parse_nodes(PW_CLI_LS)), {CLAUDE: "claude-voice-20915", PERSON: None})
        quiet = "\n".join(PW_CLI_LS.splitlines()[:6])  # no voice playing, Spokenly not recording
        self.assertEqual(wanted(parse_nodes(quiet)), {})
        # Spokenly playing a sound is not Spokenly recording.
        playing = '\tid 7, type x\n \t\tapplication.name = "PipeWire ALSA [spokenly]"\n \t\tmedia.class = "Stream/Output/Audio"\n'
        self.assertEqual(wanted(parse_nodes(playing)), {})

    def test_recorders_never_fall_back_and_keep_nothing(self):
        claude = recorder_command(CLAUDE, "claude-voice-20915", 4)
        self.assertEqual(claude[:3], ["pw-record", "--target", "claude-voice-20915"])
        person = recorder_command(PERSON, None, 5)
        self.assertNotIn("--target", person)
        for command in (claude, person):
            props = command[command.index("-P") + 1]
            self.assertIn("node.dont-fallback = true", props)
            self.assertIn("state.restore-props = false", props)
            self.assertEqual(command[-1], "-")


class MetersRun(unittest.TestCase):
    def wait_for(self, meters, voice, timeout=2.0):
        deadline = time.time() + timeout
        values = []
        while time.time() < deadline:
            values += meters.take(voice)
            if values:
                return values
            time.sleep(0.02)
        return values

    def test_levels_come_from_the_recorders_started(self):
        spawned = []

        def spawn(command):
            process = FakeProcess(sine(0.5, WINDOW * 3).tobytes())
            spawned.append((command, process))
            return process

        meters = Meters(nodes=lambda: [], spawn=spawn)
        meters.update({CLAUDE: "claude-voice-1"})
        values = self.wait_for(meters, CLAUDE)
        self.assertTrue(values)
        self.assertGreater(max(values), 0.8)
        self.assertIn("claude-voice-1", spawned[0][0])
        self.assertEqual(meters.take(PERSON), [])

        meters.update({PERSON: None})  # Claude done, Spokenly recording
        self.assertEqual(spawned[1][0][:2], ["pw-record", "--raw"])
        self.assertTrue(self.wait_for(meters, PERSON))
        meters.update({})
        for _, process in spawned:
            self.assertIsNotNone(process.poll())  # every recorder ended
        meters.stop()

    def test_a_new_sentence_gets_its_own_recorder(self):
        processes = []

        def spawn(command):
            process = FakeProcess(b"")
            process.code = None
            processes.append((command, process))
            return process

        meters = Meters(nodes=lambda: [], spawn=spawn)
        meters.update({CLAUDE: "claude-voice-1"})
        meters.update({CLAUDE: "claude-voice-1"})
        meters.update({CLAUDE: "claude-voice-2"})
        targets = [command[2] for command, _ in processes]
        self.assertEqual(targets[0], "claude-voice-1")
        self.assertEqual(targets[-1], "claude-voice-2")
        meters.stop()


class FakeProc:
    """A folder laid out like /proc: processes with a name (comm) and open files (fd/<n> links)."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def process(self, pid, name, files=()):
        folder = self.root / str(pid)
        (folder / "fd").mkdir(parents=True, exist_ok=True)
        (folder / "comm").write_text(name + "\n")
        for link in (folder / "fd").iterdir():
            link.unlink()
        for number, target in enumerate(files):
            os.symlink(target, folder / "fd" / str(number))


class SpokenlyRecording(unittest.TestCase):
    def setUp(self):
        self.proc = FakeProc()
        self.now = [100.0]
        self.watch = SpokenlyWatch(self.proc.root, clock=lambda: self.now[0])

    def tearDown(self):
        self.proc.tmp.cleanup()

    def test_a_capture_device_open_by_spokenly_means_recording(self):
        self.proc.process(8016, "spokenly", ["/dev/null", "socket:[123]"])
        self.proc.process(8240, "spokenly")  # its crash monitor
        self.proc.process(500, "arecord", ["/dev/snd/pcmC1D0c"])  # someone else's recording is not Spokenly's
        self.proc.process("self", "x")  # not a process number
        self.assertFalse(self.watch.holds_mic())
        self.proc.process(8016, "spokenly", ["/dev/null", "/dev/snd/pcmC1D0c"])
        self.assertTrue(self.watch.holds_mic())
        self.proc.process(8016, "spokenly", ["/dev/snd/pcmC0D3p", "/dev/snd/controlC1"])  # playing, not recording
        self.assertFalse(self.watch.holds_mic())

    def test_process_ids_are_looked_up_again_every_few_seconds(self):
        self.assertFalse(self.watch.holds_mic())  # Spokenly not running yet
        self.proc.process(9000, "spokenly", ["/dev/snd/pcmC1D0c"])
        self.assertFalse(self.watch.holds_mic())  # not looked up again yet
        self.now[0] += 5
        self.assertTrue(self.watch.holds_mic())


class PersonSafety(unittest.TestCase):
    class Watch:
        def __init__(self):
            self.holds = False

        def holds_mic(self):
            return self.holds

    def test_the_microphone_is_opened_only_when_spokenly_shares_it(self):
        spawned = []

        def spawn(command):
            process = FakeProcess(b"")
            spawned.append(command)
            return process

        watch = self.Watch()
        streams = ['']

        def nodes():
            return parse_nodes(streams[0])

        meters = Meters(nodes=nodes, spawn=spawn, spokenly=watch)
        meters.tick()
        self.assertEqual(meters.person_state(), IDLE)
        self.assertEqual(spawned, [])

        watch.holds = True  # Spokenly records straight from ALSA: never open a microphone
        meters.tick()
        self.assertEqual(meters.person_state(), RECORDING)
        self.assertEqual(spawned, [])
        streams[0] = PW_CLI_LS  # even with a Spokenly stream listed
        meters.tick()
        self.assertEqual(meters.person_state(), RECORDING)
        self.assertFalse(any("--target" not in command and "pw-record" in command for command in spawned))

        watch.holds = False  # Spokenly records through PipeWire: the microphone is shared, measure it
        meters.tick()
        self.assertEqual(meters.person_state(), MEASURED)
        self.assertTrue(any("--target" not in command for command in spawned))
        meters.stop()


class Looks(unittest.TestCase):
    def test_each_look_is_told_who_speaks(self):
        heard = []
        watch = PersonSafety.Watch()
        streams = [""]
        meters = Meters(nodes=lambda: parse_nodes(streams[0]), spawn=lambda command: FakeProcess(b""), spokenly=watch,
                        on_look=lambda nodes, dictating, claude: heard.append((len(nodes), dictating, claude)))
        meters.tick()
        streams[0] = PW_CLI_LS  # Claude's voice plays and Spokenly records through PipeWire
        meters.tick()
        streams[0] = ""
        watch.holds = True  # Spokenly records straight from ALSA
        meters.tick()
        self.assertEqual(heard, [(0, False, False), (5, True, True), (0, True, False)])
        meters.stop()

    def test_trouble_looking_after_the_other_sounds_never_stops_the_meters(self):
        def broken(*_):
            raise RuntimeError("no sound server")

        meters = Meters(nodes=lambda: [], spawn=lambda command: FakeProcess(b""), spokenly=PersonSafety.Watch(),
                        on_look=broken)
        with self.assertLogs("voice_console.levels", "WARNING"):
            meters.tick()
        meters.stop()


if __name__ == "__main__":
    unittest.main()


class FakeSession:
    """A Windows audio session as winaudio.Sessions gives it, with a peak the test sets."""

    def __init__(self, pid, app, active=True, claude=False, peak=0.0):
        self.pid, self.app, self.active, self.claude, self._peak = pid, app, active, claude, peak
        self.instance = f"{app}|{pid}"

    def peak(self):
        return self._peak


class WindowsMetering(unittest.TestCase):
    """The meters on Windows: Claude's voice from its player's session, the person's from the console's dictation."""

    def test_claudes_voice_is_its_players_session_and_the_person_is_the_dictation(self):
        from voice_console.levels import WindowsMeters
        from voice_console.winaudio import peak_level, playing_streams

        player = FakeSession(4100, "powershell.exe", claude=True, peak=0.5)
        music = FakeSession(4200, "spotify.exe", peak=0.9)
        idle = FakeSession(4300, "chrome.exe", active=False)
        looks = []
        meters = WindowsMeters(sessions=lambda: [player, music, idle],
                               on_look=lambda sessions, dictating, speaking: looks.append((dictating, speaking)))
        self.assertEqual(meters.person_state(), IDLE)
        meters.tick()
        meters.step()
        self.assertEqual(looks, [(False, True)])  # the player plays: Claude speaks
        self.assertEqual(meters.take(CLAUDE), [peak_level(0.5)])  # the player's peak, never the music's
        self.assertEqual(meters.take(CLAUDE), [])
        meters.dictating = lambda: True
        meters.hear(PERSON, 0.4)
        self.assertEqual(meters.person_state(), MEASURED)
        self.assertEqual(meters.take(PERSON), [0.4])
        player.active = False
        meters.tick()
        self.assertEqual(looks[-1], (True, False))
        # The ducking's streams: every program playing but Claude's voice.
        self.assertEqual([s.app for s in playing_streams([player, music, idle])], ["spotify.exe"])

    def test_a_peak_reads_on_the_graphs_scale(self):
        from voice_console.winaudio import peak_level
        self.assertEqual(peak_level(0.0), 0.0)
        self.assertEqual(peak_level(1.0), 0.85)  # a full peak is about -9 dB of RMS
        self.assertTrue(0 < peak_level(0.05) < peak_level(0.3) < peak_level(1.0))
        self.assertEqual(peak_level(1e-6), 0.0)
