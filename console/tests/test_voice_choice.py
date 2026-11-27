"""Claude's voice as the person chooses it: kept in mixer.json beside the volume, the dictation's language until
chosen, and "Hear Claude" started with the right words and stopped before the next."""

import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from voice_console import voice_choice
from voice_console.mixer import write_mixer


class FakeProcess:
    pids = iter(range(990001, 999999))

    def __init__(self, command):
        self.command = command
        self.ended = False
        self.pid = next(self.pids)

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.ended = True


class Choice(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def mixer(self):
        return json.loads((self.folder / "mixer.json").read_text(encoding="utf-8"))

    def test_the_dictations_language_until_chosen_and_the_volume_kept(self):
        self.assertEqual(voice_choice.read_voice(self.folder, "de-DE"), ("de-DE", "male"))
        write_mixer(self.folder, claudeVoice=40)
        voice_choice.settle(self.folder, "fr-FR")
        self.assertEqual(self.mixer(), {"claudeVoice": 40, "voiceLanguage": "fr-FR"})
        voice_choice.settle(self.folder, "de-DE")  # chosen already: left as it is
        self.assertEqual(self.mixer()["voiceLanguage"], "fr-FR")
        voice_choice.write_voice(self.folder, gender="female")
        voice_choice.write_voice(self.folder, language="xx-XX", gender="robot")  # nothing it knows: nothing written
        self.assertEqual(voice_choice.read_voice(self.folder, "de-DE"), ("fr-FR", "female"))
        self.assertEqual(self.mixer()["claudeVoice"], 40)

    def test_a_sentence_for_every_language_offered(self):
        from voice_console.dictation import LANGUAGES
        self.assertEqual(set(voice_choice.SAMPLES), {code for code, _ in LANGUAGES})

    def test_the_sample_is_said_in_the_voice_chosen_and_the_one_before_stopped(self):
        voice = self.folder / "voice"
        voice.mkdir()
        self.assertIsNone(voice_choice.sample_command("de-DE", "male", 50, voice, node="/usr/bin/node"))  # no script
        (voice / "sample.cjs").write_text("", encoding="utf-8")
        self.assertIsNone(voice_choice.sample_command("xx-XX", "male", 50, voice, node="/usr/bin/node"))
        started = []
        sampler = voice_choice.Sampler(self.folder, spawn=lambda command: started.append(FakeProcess(command))
                                       or started[-1], voice_folder=voice)
        if not sampler.available():
            self.skipTest("no node here")
        write_mixer(self.folder, claudeVoice=70, voiceLanguage="de-DE", voiceGender="female")
        ran = []
        with mock.patch.object(voice_choice.subprocess, "run", lambda argv, **kwargs: ran.append(argv)):
            self.assertIsNone(sampler.play("en-US"))
            self.assertEqual(started[0].command[2:], ["de-DE", "female", "70", voice_choice.SAMPLES["de-DE"]])
            self.assertTrue(sampler.playing)
            sampler.play("en-US")
            self.assertTrue(started[0].ended)  # one sentence at a time
            sampler.stop()
        self.assertTrue(started[1].ended)
        self.assertFalse(sampler.playing)
        # Windows ends a program without the ones it started: the sample's player is ended with it, by its tree.
        self.assertEqual(ran, [["taskkill", "/T", "/F", "/PID", str(p.pid)] for p in started]
                         if sys.platform.startswith("win") else [])

    def test_without_its_voice_folder_it_says_so(self):
        sampler = voice_choice.Sampler(self.folder, spawn=lambda command: self.fail("started"),
                                       voice_folder=self.folder / "nowhere")
        self.assertFalse(sampler.available())
        self.assertEqual(sampler.play("en-US"), "Claude's voice cannot be played here.")


if __name__ == "__main__":
    unittest.main()
