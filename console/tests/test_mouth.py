"""The mouth (voice/mouth.cjs) with a stand-in for edge-tts and for pw-play: a sentence the voice service answers
"No audio" for, four times running, is still said (it gave up after three tries within a second until 07/12/2026: 95
sentences lost in five weeks); and a stop while it tries again ends the trying."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MOUTH = ROOT / "voice" / "mouth.cjs"
NODE = shutil.which("node")

FAKE_TTS = r"""
const fs = require('fs');
const COUNT = process.env.FAKE_TTS_COUNT;
const FAILS = Number(process.env.FAKE_TTS_FAILS || 0);
module.exports = {
  voiceFor: () => 'fake',
  speak: async () => {
    const n = (fs.existsSync(COUNT) ? Number(fs.readFileSync(COUNT, 'utf8')) : 0) + 1;
    fs.writeFileSync(COUNT, String(n));
    if (n <= FAILS) throw new Error('No audio was received');
    return Buffer.alloc(600, 1);
  },
};
"""

FAKE_PLAYER = """#!/bin/sh
for last; do :; done
echo "$last" >> "$FAKE_PLAYED"
"""


@unittest.skipUnless(sys.platform.startswith("linux") and NODE, "the mouth plays through pw-play on Linux, with node")
class TriesAgain(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.spool = self.tmp / "state" / "speak"
        self.spool.mkdir(parents=True)
        (self.tmp / "fake-tts.cjs").write_text(FAKE_TTS, encoding="utf-8")
        player = self.tmp / "fake-pw-play"
        player.write_text(FAKE_PLAYER, encoding="utf-8")
        player.chmod(0o755)
        self.played = self.tmp / "played.txt"
        self.count = self.tmp / "count.txt"
        self.log = self.tmp / "state" / "mouth.log"

    def start(self, fails: int) -> subprocess.Popen:
        env = dict(os.environ, MOUTH_TTS=str(self.tmp / "fake-tts.cjs"), MOUTH_PLAYER=str(self.tmp / "fake-pw-play"),
                   FAKE_TTS_COUNT=str(self.count), FAKE_TTS_FAILS=str(fails), FAKE_PLAYED=str(self.played))
        mouth = subprocess.Popen([NODE, str(MOUTH), str(self.spool)], env=env, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        self.addCleanup(self._end, mouth)
        # It empties the spool as it starts (what waited while no mouth ran is old news): texts come after that.
        self.assertTrue(self.wait_for(lambda: "started" in self.log_text(), 10), self.log_text())
        return mouth

    @staticmethod
    def _end(mouth: subprocess.Popen) -> None:
        if mouth.poll() is None:
            mouth.terminate()
            mouth.wait(10)

    def say(self, text: str) -> None:
        (self.spool / f"{int(time.time() * 1000)}-00001.txt").write_text(text, encoding="utf-8")

    def wait_for(self, until, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end and not until():
            time.sleep(0.1)
        return until()

    def log_text(self) -> str:
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    def test_a_sentence_the_service_refuses_four_times_is_still_said(self):
        self.start(fails=4)  # tries again after 0.5, 1, 2 and 4 s: said on the fifth, some 8 s on
        self.say("Μια πρόταση που η υπηρεσία αρνείται τέσσερις φορές.")
        self.assertTrue(self.wait_for(self.played.exists, 20), self.log_text())
        self.assertEqual(len(self.played.read_text(encoding="utf-8").splitlines()), 1)
        self.assertIn("synth attempt 4 failed: No audio was received", self.log_text())
        self.assertNotIn("was not said", self.log_text())

    def test_a_stop_ends_the_trying(self):
        self.start(fails=100)
        self.say("Μια πρόταση που δεν θα ειπωθεί ποτέ.")
        self.assertTrue(self.wait_for(lambda: "synth attempt 2 failed" in self.log_text(), 10), self.log_text())
        (self.spool / "STOP").write_text("", encoding="utf-8")
        self.assertTrue(self.wait_for(lambda: "stopped: STOP file" in self.log_text(), 5), self.log_text())
        time.sleep(5)  # the wait after the second try (1 s) and more: no third try after the stop
        tries = self.log_text().count("synth attempt")
        self.assertLessEqual(tries, 3, self.log_text())
        self.assertFalse(self.played.exists())


if __name__ == "__main__":
    unittest.main()
