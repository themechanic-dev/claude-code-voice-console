"""Dictation inside the console, with a made-up microphone and a made-up recognition: the recording cut at the
person's pauses into pieces of under a minute, silence never sent, the words joined in order, the settings."""

import array
import io
import json
import math
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from voice_console import dictation
from voice_console.dictation import RATE, Dictation, RecognitionError, best_transcript


def tone(seconds: float, loud: bool) -> bytes:
    """Speech (a loud tone) or silence, as the recorder gives it: 16 kHz mono 16-bit."""
    count = int(seconds * RATE)
    amplitude = 12000 if loud else 30
    return array.array("h", (int(amplitude * math.sin(i / 7)) for i in range(count))).tobytes()


class FakeRecorder:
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


class Record(unittest.TestCase):
    def dictate(self, data: bytes, hold=True, fail=()):
        heard, done, levels = [], threading.Event(), []
        recorder = FakeRecorder(data)

        def recognize(pcm, language):
            heard.append((len(pcm) / 2 / RATE, language))
            if len(heard) in fail:
                raise RecognitionError("Google's speech recognition could not be reached. Is the internet up?")
            return f"piece{len(heard)}"

        result = []
        d = Dictation(lambda text, problem: (result.append((text, problem)), done.set()), on_level=levels.append,
                      recognize=recognize, spawn=lambda command: recorder)
        self.assertIsNone(d.start("el-GR", hold=hold))
        self.assertTrue(done.wait(10))
        self.assertTrue(recorder.ended)
        self.assertFalse(d.recording)
        return result[0], heard, levels

    def test_a_short_dictation_is_one_piece(self):
        (text, problem), heard, levels = self.dictate(tone(3, True) + tone(1, False))
        self.assertEqual((text, problem), ("piece1", None))
        self.assertEqual([round(s, 1) for s, _ in heard], [4.0])
        self.assertEqual(heard[0][1], "el-GR")
        self.assertEqual(len(levels), 40)  # ten a second, for the graph
        self.assertGreater(max(levels), dictation.SPEECH_LEVEL)

    def test_a_long_one_is_cut_at_a_pause_and_the_words_joined_in_order(self):
        data = tone(14, True) + tone(0.6, False) + tone(10, True)
        (text, problem), heard, _ = self.dictate(data)
        self.assertEqual((text, problem), ("piece1 piece2", None))
        self.assertEqual([round(s, 1) for s, _ in heard], [14.5, 10.1])

    def test_speech_without_a_pause_is_cut_before_a_minute(self):
        (text, _), heard, _ = self.dictate(tone(70, True))
        self.assertEqual([round(s) for s, _ in heard], [50, 20])
        self.assertEqual(text, "piece1 piece2")

    def test_silence_is_never_sent(self):
        (text, problem), heard, _ = self.dictate(tone(5, False))
        self.assertEqual((text, problem, heard), ("", None, []))
        data = tone(13, True) + tone(0.6, False) + tone(20, False)  # a piece of speech, then only silence
        (text, _), heard, _ = self.dictate(data)
        self.assertEqual((text, len(heard)), ("piece1", 1))

    def test_press_to_start_ends_after_a_silence_once_the_person_spoke(self):
        data = tone(1, False) + tone(2, True) + tone(dictation.END_SILENCE + 0.2, False) + tone(5, True)
        (text, _), heard, _ = self.dictate(data, hold=False)
        self.assertEqual(text, "piece1")
        self.assertLess(heard[0][0], 3 + dictation.END_SILENCE + 0.2)  # the speech after the silence was never read
        # Held, the same silence goes on recording.
        (text, _), heard, _ = self.dictate(data, hold=True)
        self.assertGreater(heard[0][0], 9)

    def test_a_piece_that_could_not_be_written_out_is_said_and_the_rest_kept(self):
        data = tone(14, True) + tone(0.6, False) + tone(5, True)
        (text, problem), _, _ = self.dictate(data, fail=(1,))
        self.assertEqual(text, "piece2")
        self.assertEqual(problem, "Google's speech recognition could not be reached. Is the internet up?")

    def test_a_microphone_that_cannot_be_opened_is_said(self):
        def refuse(command):
            raise FileNotFoundError(2, "No such file or directory")
        d = Dictation(lambda *a: None, spawn=refuse)
        self.assertEqual(d.start("el-GR"), "The microphone could not be opened: No such file or directory")
        self.assertFalse(d.recording)

    @unittest.skipUnless(sys.platform.startswith("linux"), "pw-record and its PipeWire node name: Linux (Windows: test_on_windows_the_consoles_own_recorder_gives_the_same_sound)")
    def test_the_recorder_is_named_so_the_voice_falls_silent(self):
        command = dictation.recorder_command()
        self.assertEqual(command[:9], ["pw-record", "--raw", "--format", "s16", "--rate", "16000", "--channels", "1",
                                       "-P"])
        self.assertIn('application.name = "Voice Console dictation"', command[9])

    def test_on_windows_the_consoles_own_recorder_gives_the_same_sound(self):
        import sys
        from unittest import mock

        from voice_console import capture, levels, wake
        with mock.patch.object(sys, "platform", "win32"):
            for command in (dictation.recorder_command("CABLE Output (VB-Audio Virtual Cable)"),
                            wake.recorder_command("CABLE Output (VB-Audio Virtual Cable)")):
                self.assertEqual(command, [sys.executable, capture.__file__, "--rate", "16000", "--device",
                                           "CABLE Output (VB-Audio Virtual Cable)"])
            self.assertEqual(dictation.recorder_command(), [sys.executable, capture.__file__, "--rate", "16000"])
            with mock.patch.object(capture, "microphones", lambda: ["Microphone (Razer)", "CABLE Output"]):
                self.assertEqual([(m.name, m.description) for m in levels.microphones()],
                                 [("Microphone (Razer)", "Microphone (Razer)"), ("CABLE Output", "CABLE Output")])
                self.assertTrue(dictation.available())
            with mock.patch.object(capture, "microphones", lambda: []):
                self.assertFalse(dictation.available())  # PortAudio missing, or no microphone: said in Settings


class Answers(unittest.TestCase):
    def test_the_first_alternative_of_the_final_result(self):
        answer = ('{"result":[]}\n{"result":[{"alternative":[{"transcript":"good evening I want to try",'
                  '"confidence":0.9},{"transcript":"good evening I want to tri"}],"final":true}],"result_index":0}\n')
        self.assertEqual(best_transcript(answer), "good evening I want to try")
        for nothing in ("", '{"result":[]}', "not json", '{"result":[{"alternative":[]}]}', '{"result":["x"]}'):
            self.assertEqual(best_transcript(nothing), "", nothing)


class Connect(unittest.TestCase):
    def test_ipv4_first_and_an_address_that_does_not_answer_is_passed_over(self):
        import socket
        from unittest import mock
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        addresses = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", port, 0, 0)),
                     (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
        tried = []
        real_socket = socket.socket

        def recording(family, kind, protocol):
            tried.append(family)
            return real_socket(family, kind, protocol)
        with mock.patch("socket.getaddrinfo", lambda *a, **k: addresses), mock.patch("socket.socket", recording):
            sock = dictation.open_connection("www.example.com", port, seconds=0.5)
        self.assertEqual(tried, [socket.AF_INET])  # IPv4 first: the IPv6 address was never needed
        self.assertEqual(sock.getpeername(), ("127.0.0.1", port))
        sock.close()
        server.close()


class Settings(unittest.TestCase):
    def test_off_hold_and_the_computers_language_until_set(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            settings = dictation.read_settings(folder)
            self.assertEqual((settings["on"], settings["hold"]), (False, True))
            self.assertIn(settings["language"], dict(dictation.LANGUAGES))
            dictation.write_settings(folder, on=True, language="en-GB")
            self.assertEqual(dictation.read_settings(folder), {"on": True, "language": "en-GB", "hold": True,
                                                               "keyChosen": False, "keyId": None,
                                                               "microphone": None})
            dictation.write_settings(folder, keyChosen=True, keyId="dictate-1793557000")
            dictation.write_settings(folder, hold=False)  # the key chosen is kept through other changes
            self.assertEqual(dictation.read_settings(folder), {"on": True, "language": "en-GB", "hold": False,
                                                               "keyChosen": True, "keyId": "dictate-1793557000",
                                                               "microphone": None})
            (folder / dictation.SETTINGS_FILE).write_text(json.dumps({"on": "yes", "language": "xx-XX", "hold": 0}))
            settings = dictation.read_settings(folder)
            self.assertEqual((settings["on"], settings["hold"]), (False, True))
            self.assertIn(settings["language"], dict(dictation.LANGUAGES))

    def test_the_keys_id_as_each_system_keeps_it(self):
        with tempfile.TemporaryDirectory() as folder:
            for key_id in ("dictate-1730000000", "Ctrl+Alt+D", "Meta+F9"):  # the portal's id; Windows' key itself
                dictation.write_settings(Path(folder), keyId=key_id)
                self.assertEqual(dictation.read_settings(Path(folder))["keyId"], key_id)
            dictation.write_settings(Path(folder), keyId="Ctrl+Alt+\nD")
            self.assertIsNone(dictation.read_settings(Path(folder))["keyId"])

    def test_the_computers_language(self):
        import os
        old = {name: os.environ.get(name) for name in ("LC_ALL", "LC_MESSAGES", "LANG")}
        try:
            for name in old:
                os.environ.pop(name, None)
            os.environ["LANG"] = "el_GR.UTF-8"
            self.assertEqual(dictation.system_language(), "el-GR")
            os.environ["LANG"] = "de_AT.UTF-8"
            self.assertEqual(dictation.system_language(), "de-DE")  # the language, where the country is not listed
        finally:
            for name, value in old.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


if __name__ == "__main__":
    unittest.main()
