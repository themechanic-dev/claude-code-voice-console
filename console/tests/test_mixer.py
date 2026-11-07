"""The mixer's file, as the console writes it and the mouth reads it."""

import json
import tempfile
import unittest
from pathlib import Path

from voice_console.mixer import (DEFAULT_OTHERS_PERCENT, MIXER_FILE, read_mute_others, read_others_percent,
                                  read_voice_percent, write_mixer, write_voice_percent)


class MixerFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_volume_until_something_is_set(self):
        self.assertEqual(read_voice_percent(self.folder), 100)

    def test_written_value_is_read_back_and_kept_in_range(self):
        write_voice_percent(self.folder, 35)
        self.assertEqual(read_voice_percent(self.folder), 35)
        self.assertEqual(json.loads((self.folder / MIXER_FILE).read_text()), {"claudeVoice": 35})
        write_voice_percent(self.folder, 140)
        self.assertEqual(read_voice_percent(self.folder), 100)
        write_voice_percent(self.folder, -5)
        self.assertEqual(read_voice_percent(self.folder), 0)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), [MIXER_FILE])  # no temporary left behind

    def test_the_other_sounds_settings_until_something_is_set(self):
        self.assertEqual(read_others_percent(self.folder), DEFAULT_OTHERS_PERCENT)
        self.assertTrue(read_mute_others(self.folder))
        (self.folder / MIXER_FILE).write_text('{"othersWhileClaude": "half", "muteOthersWhileTalking": 1}')
        self.assertEqual(read_others_percent(self.folder), DEFAULT_OTHERS_PERCENT)
        self.assertTrue(read_mute_others(self.folder))

    def test_each_setting_is_written_without_losing_the_others(self):
        write_voice_percent(self.folder, 70)
        write_mixer(self.folder, othersWhileClaude=20)
        write_mixer(self.folder, muteOthersWhileTalking=False)
        write_voice_percent(self.folder, 60)
        self.assertEqual(json.loads((self.folder / MIXER_FILE).read_text()),
                         {"claudeVoice": 60, "othersWhileClaude": 20, "muteOthersWhileTalking": False})
        self.assertEqual((read_voice_percent(self.folder), read_others_percent(self.folder),
                          read_mute_others(self.folder)), (60, 20, False))

    def test_a_folder_not_made_yet_is_made(self):
        write_voice_percent(self.folder / "state", 50)
        self.assertEqual(read_voice_percent(self.folder / "state"), 50)

    def test_unreadable_files_mean_full_volume(self):
        for text in ("{", "[]", '{"claudeVoice": "loud"}', '{"claudeVoice": true}', "{}"):
            (self.folder / MIXER_FILE).write_text(text)
            self.assertEqual(read_voice_percent(self.folder), 100, text)
        (self.folder / MIXER_FILE).write_text('{"claudeVoice": 42.6}')
        self.assertEqual(read_voice_percent(self.folder), 43)


if __name__ == "__main__":
    unittest.main()
