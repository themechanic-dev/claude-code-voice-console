"""The wake word: the real models over recorded speech (the phrase in a synthetic English voice, and other speech), the
listening with a made-up microphone and made-up scores (when it wakes, and when it stays deaf), the microphones, the
settings, and the dictation it starts on the dictation's own microphone."""

import array
import io
import json
import math
import os
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path

from voice_console import dictation, wake
from voice_console.dictation import RATE, Dictation
from voice_console.levels import Microphone, microphones, parse_nodes

DATA = Path(__file__).with_name("data")
RAZER = "alsa_input.usb-Razer_Inc._Razer_Seiren_V3_Mini-00.mono-fallback"
CAMERA = "alsa_input.usb-Creative_Live_Cam-02.analog-stereo"


def records_on(command: list[str]) -> str | None:
    """The microphone a recorder's command records, whichever system's recorder it is: pw-record on Linux, the
    console's own capture.py on Windows; None for the default microphone."""
    if command[0] == "pw-record":
        return command[command.index("--target") + 1] if "--target" in command else None
    return command[command.index("--device") + 1] if "--device" in command else None


def scores_over(path: Path) -> list[float]:
    detector = wake.Detector()
    pad = bytes(int(RATE * 1.5) * 2)
    audio = pad + path.read_bytes() + pad
    step = wake.CHUNK * 2
    return [detector.step(audio[i:i + step]) for i in range(0, len(audio) - step + 1, step)]


@unittest.skipUnless(wake.available(), "no PipeWire recorder, models or runtime here")
class Models(unittest.TestCase):
    def test_the_phrase_wakes_it(self):
        self.assertGreater(max(scores_over(DATA / "wake-phrase.raw")), 0.9)

    def test_other_speech_does_not(self):
        self.assertLess(max(scores_over(DATA / "wake-other-speech.raw")), wake.THRESHOLDS["high"])

    def test_after_a_reset_it_starts_over(self):
        detector = wake.Detector()
        silence = bytes(wake.CHUNK * 2)
        self.assertEqual([detector.step(silence) for _ in range(wake.WARM_UP - 1)], [0.0] * (wake.WARM_UP - 1))
        detector.reset()
        self.assertEqual(detector.steps, 0)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Microphone_:
    """A recorder whose sound the test hands it, 80 ms at a time; ended, it says so (end of file)."""

    def __init__(self, command):
        self.command = command
        self.pieces = queue.Queue()
        self.ended = False
        self.stdout = self

    def read(self, size):
        piece = self.pieces.get()
        return b"" if piece is None else piece

    def close(self):
        pass

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        if not self.ended:
            self.ended = True
            self.pieces.put(None)

    def wait(self, timeout=None):
        return 0

    kill = terminate


class ScriptedDetector:
    """Gives the scores the test puts in, one for each piece of sound."""

    def __init__(self):
        self.scores = queue.Queue()
        self.resets = 0

    def reset(self):
        self.resets += 1

    def step(self, data):
        return self.scores.get(timeout=5)


class Listening(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.detector = ScriptedDetector()
        self.recorders: list[Microphone_] = []
        self.present = [Microphone(RAZER, "Razer Seiren V3 Mini Mono"), Microphone(CAMERA, "Creative Live! Cam")]
        self.woke = threading.Event()
        self.wakes = 0

        def woke():
            self.wakes += 1
            self.woke.set()

        def spawn(command):
            recorder = Microphone_(command)
            self.recorders.append(recorder)
            return recorder

        self.listener = wake.WakeListener(woke, detector=lambda: self.detector, spawn=spawn,
                                          list_microphones=lambda: list(self.present), clock=self.clock)
        self.addCleanup(self.listener.stop)

    def wait_for_recorders(self, count: int) -> Microphone_:
        deadline = time.time() + 5
        while len(self.recorders) < count and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(self.recorders), count)
        return self.recorders[-1]

    def hear(self, recorder: Microphone_, score: float) -> bool:
        """One piece of sound with that score: whether it woke."""
        self.woke.clear()
        self.detector.scores.put(score)
        recorder.pieces.put(bytes(wake.CHUNK * 2))
        return self.woke.wait(0.3)

    def test_it_wakes_at_the_threshold_and_not_again_at_once(self):
        self.listener.start(CAMERA, "normal")
        recorder = self.wait_for_recorders(1)
        self.assertEqual(records_on(recorder.command), CAMERA)
        self.assertFalse(self.hear(recorder, 0.29))
        self.assertTrue(self.hear(recorder, 0.31))
        self.assertFalse(self.hear(recorder, 0.9))  # the same phrase, still heard a moment later
        self.clock.now += wake.REFRACTORY + 0.1
        self.assertTrue(self.hear(recorder, 0.9))
        self.assertEqual(self.wakes, 2)

    def test_deaf_while_the_person_dictates(self):
        self.listener.start(CAMERA, "normal")
        recorder = self.wait_for_recorders(1)
        self.listener.look(dictating=True, claude_speaking=False)
        self.assertFalse(self.hear(recorder, 0.8))
        self.listener.look(dictating=False, claude_speaking=False)
        self.assertTrue(self.hear(recorder, 0.8))

    def test_deaf_while_claude_speaks_and_a_moment_after(self):
        self.listener.start(CAMERA, "normal")
        recorder = self.wait_for_recorders(1)
        self.listener.look(dictating=False, claude_speaking=True)
        self.assertFalse(self.hear(recorder, 0.8))
        self.listener.look(dictating=False, claude_speaking=False)
        self.clock.now += wake.QUIET_AFTER_VOICE - 0.2
        self.assertFalse(self.hear(recorder, 0.8))
        self.clock.now += 0.3
        self.assertTrue(self.hear(recorder, 0.8))

    def test_the_sensitivity_moves_the_threshold(self):
        self.listener.start(CAMERA, "low")
        recorder = self.wait_for_recorders(1)
        self.assertFalse(self.hear(recorder, 0.4))
        self.listener.set_sensitivity("high")
        self.assertTrue(self.hear(recorder, 0.25))

    def test_an_unplugged_microphone_is_replaced_by_the_default_until_it_is_back(self):
        self.present = [m for m in self.present if m.name != CAMERA]
        self.listener.start(CAMERA, "normal")
        recorder = self.wait_for_recorders(1)
        self.assertIsNone(records_on(recorder.command))  # no target: the default microphone
        self.assertTrue(self.listener.missing)
        self.present.append(Microphone(CAMERA, "Creative Live! Cam"))
        self.clock.now += wake.LOOK_FOR_MICROPHONE + 1
        self.hear(recorder, 0.0)
        again = self.wait_for_recorders(2)
        self.assertEqual(records_on(again.command), CAMERA)
        self.assertFalse(self.listener.missing)
        self.assertTrue(recorder.ended)

    def test_another_microphone_chosen_is_listened_to_at_once(self):
        self.listener.start(CAMERA, "normal")
        first = self.wait_for_recorders(1)
        self.listener.start(RAZER, "normal")
        second = self.wait_for_recorders(2)
        self.assertTrue(first.ended)
        self.assertEqual(records_on(second.command), RAZER)

    def test_stopping_ends_the_recorder(self):
        self.listener.start(None, "normal")
        recorder = self.wait_for_recorders(1)
        self.listener.stop()
        self.assertTrue(recorder.ended)
        self.assertIsNone(self.listener.listening_on())


NODES = """\tid 35, type PipeWire:Interface:Node/3
 \t\tnode.description = "Razer Seiren V3 Mini Mono"
 \t\tnode.name = "alsa_input.usb-Razer_Inc._Razer_Seiren_V3_Mini-00.mono-fallback"
 \t\tmedia.class = "Audio/Source"
\tid 46, type PipeWire:Interface:Node/3
 \t\tnode.nick = "Creative Live! Cam"
 \t\tnode.name = "alsa_input.usb-Creative_Live_Cam-02.analog-stereo"
 \t\tmedia.class = "Audio/Source"
\tid 61, type PipeWire:Interface:Node/3
 \t\tnode.description = "HDMI"
 \t\tnode.name = "alsa_output.hdmi-stereo"
 \t\tmedia.class = "Audio/Sink"
\tid 87, type PipeWire:Interface:Node/3
 \t\tapplication.name = "Voice Console wake word"
 \t\tnode.name = "voice-console-wake"
 \t\tmedia.class = "Stream/Input/Audio"
"""


class Microphones(unittest.TestCase):
    def test_the_sources_by_their_names(self):
        self.assertEqual(microphones(parse_nodes(NODES)),
                         [Microphone(RAZER, "Razer Seiren V3 Mini Mono"), Microphone(CAMERA, "Creative Live! Cam")])


class Settings(unittest.TestCase):
    def test_off_the_dictations_microphone_and_normal_until_set(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(wake.read_settings(Path(folder)), {"on": False, "microphone": None,
                                                                "sensitivity": "normal"})
            wake.write_settings(Path(folder), on=True, microphone=CAMERA, sensitivity="high")
            self.assertEqual(wake.read_settings(Path(folder)), {"on": True, "microphone": CAMERA,
                                                                "sensitivity": "high"})

    def test_nonsense_reads_as_the_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / wake.SETTINGS_FILE).write_text(json.dumps({"on": "yes", "microphone": 7,
                                                                       "sensitivity": "loud"}))
            self.assertEqual(wake.read_settings(Path(folder)), {"on": False, "microphone": None,
                                                                "sensitivity": "normal"})

    def test_the_dictation_keeps_its_microphone(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(dictation.read_settings(Path(folder))["microphone"])
            dictation.write_settings(Path(folder), microphone=RAZER)
            self.assertEqual(dictation.read_settings(Path(folder))["microphone"], RAZER)

    def test_the_beep_is_made_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = wake.beep_file(Path(folder))
            made = path.stat().st_mtime_ns
            self.assertGreater(path.stat().st_size, 1000)
            self.assertEqual(wake.beep_file(Path(folder)).stat().st_mtime_ns, made)


def speech(seconds: float, loud: bool) -> bytes:
    count = int(seconds * RATE)
    return array.array("h", (int((12000 if loud else 30) * math.sin(i / 7)) for i in range(count))).tobytes()


class Recorder:
    def __init__(self, data: bytes):
        self.stdout = io.BytesIO(data)
        self.ended = False

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True

    def wait(self, timeout=None):
        return 0

    kill = terminate


class AfterTheWake(unittest.TestCase):
    def record(self, data: bytes, **start):
        commands, done, result = [], threading.Event(), []
        recorder = Recorder(data)
        d = Dictation(lambda text, problem: (result.append((text, problem)), done.set()),
                      recognize=lambda pcm, language: f"{len(pcm) / 2 / RATE:.1f}s",
                      spawn=lambda command: commands.append(command) or recorder)
        self.assertIsNone(d.start("el-GR", hold=False, **start))
        self.assertTrue(done.wait(10))
        return commands[0], result[0]

    def test_it_records_on_the_dictations_microphone(self):
        command, _ = self.record(speech(1, True) + speech(4, False), microphone=RAZER)
        self.assertEqual(records_on(command), RAZER)

    def test_three_seconds_of_silence_send_it(self):
        self.assertEqual(dictation.END_SILENCE, 3.0)
        _, (text, problem) = self.record(speech(1, True) + speech(2.5, False) + speech(1, True) + speech(10, False))
        recorded = float(text.rstrip("s"))  # the pause of 2.5 s did not end it; 3 s after the second word did
        self.assertGreaterEqual(recorded, 7.4)
        self.assertLessEqual(recorded, 7.7)
        self.assertIsNone(problem)

    def test_the_beep_at_the_start_is_not_taken_for_speech(self):
        _, (text, problem) = self.record(speech(0.3, True) + speech(20, False), wait_for_speech=8.0,
                                         ignore_first=0.6)
        self.assertEqual((text, problem), ("", None))  # it waited for the person, who said nothing: nothing sent

    def test_a_wake_nobody_meant_sends_nothing(self):
        _, (text, problem) = self.record(speech(20, False), wait_for_speech=8.0)
        self.assertEqual((text, problem), ("", None))


if __name__ == "__main__":
    unittest.main()
