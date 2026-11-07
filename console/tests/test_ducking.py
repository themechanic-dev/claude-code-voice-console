"""The other sounds around the two voices, with made-up streams: muted while the person dictates, lowered while Claude
speaks, put back as they were, and what is kept on disk so they are put back even after a crash."""

import json
import tempfile
import unittest
from pathlib import Path

from voice_console.ducking import (HOLD_SECONDS, LOWERED, MUTED, NORMAL, PENDING_DAYS, Ducker, OtherSounds, Stream,
                                   Volume, playing_streams, share)
from voice_console.levels import parse_nodes
from voice_console.mixer import write_mixer

VIDEO = Stream(110, "191737", "Firefox")
MUSIC = Stream(120, "191800", "Rhythmbox")


class FakeSound:
    """The sound server: each stream's volume by serial. Counts what is asked, and can say what the file held at the
    moment of each change."""

    def __init__(self, file: Path | None = None):
        self.volumes: dict[str, Volume] = {}
        self.reads = 0
        self.writes: list[tuple[str, Volume]] = []
        self.file = file
        self.file_at_write: list[dict] = []

    def read(self, stream: Stream):
        self.reads += 1
        return self.volumes.get(stream.serial)

    def write(self, stream: Stream, volume: Volume) -> bool:
        if stream.serial not in self.volumes:
            return False
        if self.file is not None:
            self.file_at_write.append(json.loads(self.file.read_text()))
        self.volumes[stream.serial] = volume
        self.writes.append((stream.serial, volume))
        return True


FULL = Volume((1.0, 1.0), False)


class Ducking(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "ducked.json"
        self.now = [1000.0]
        self.sound = FakeSound(self.file)
        self.sound.volumes = {VIDEO.serial: FULL, MUSIC.serial: Volume((0.5, 0.25), False)}
        self.ducker = self.make()

    def tearDown(self):
        self.tmp.cleanup()

    def make(self):
        return Ducker(self.sound, self.file, clock=lambda: self.now[0])

    def look(self, streams=(VIDEO, MUSIC), dictating=False, claude=False, mute=True, others=33, ducker=None):
        (ducker or self.ducker).update(list(streams), dictating, claude, mute, others)

    def test_nothing_is_touched_while_nobody_speaks(self):
        for _ in range(5):
            self.look()
        self.assertEqual((self.sound.reads, self.sound.writes), (0, []))
        self.assertEqual(self.ducker.mode, NORMAL)

    def test_dictating_mutes_every_sound_and_letting_go_puts_each_back_exactly(self):
        self.look(dictating=True)
        self.assertEqual(self.ducker.mode, MUTED)
        self.assertEqual(self.sound.volumes[VIDEO.serial], Volume((1.0, 1.0), True))
        self.assertEqual(self.sound.volumes[MUSIC.serial], Volume((0.5, 0.25), True))
        for _ in range(5):  # still dictating: nothing more is asked of the sound server
            self.look(dictating=True)
        self.assertEqual(len(self.sound.writes), 2)
        self.look()
        self.assertEqual(self.sound.volumes[VIDEO.serial], FULL)
        self.assertEqual(self.sound.volumes[MUSIC.serial], Volume((0.5, 0.25), False))
        self.assertEqual(json.loads(self.file.read_text()), {"changed": {}, "pending": {}})

    def test_the_own_volume_is_on_disk_before_anything_changes(self):
        self.look(dictating=True)
        for written in self.sound.file_at_write:
            self.assertTrue(written["changed"])
        first = self.sound.file_at_write[0]["changed"][VIDEO.serial]
        self.assertEqual(first["own"], {"volumes": [1.0, 1.0], "mute": False})

    def test_with_muting_off_dictating_changes_nothing(self):
        self.look(dictating=True, mute=False)
        self.assertEqual(self.sound.writes, [])

    def test_claude_speaking_lowers_to_the_share_and_holds_between_sentences(self):
        self.look(claude=True)
        self.assertEqual(self.ducker.mode, LOWERED)
        lowered = self.sound.volumes[VIDEO.serial]
        self.assertAlmostEqual(lowered.volumes[0], share(33))
        self.assertAlmostEqual(self.sound.volumes[MUSIC.serial].volumes[1], 0.25 * share(33))
        self.assertFalse(lowered.mute)
        self.now[0] += HOLD_SECONDS - 0.2  # the gap between two sentences
        self.look()
        self.assertEqual(self.ducker.mode, LOWERED)
        self.look(claude=True)
        self.now[0] += HOLD_SECONDS + 0.1  # the last sentence ended
        self.look()
        self.assertEqual(self.ducker.mode, NORMAL)
        self.assertEqual(self.sound.volumes[VIDEO.serial], FULL)

    def test_a_third_on_the_slider_is_its_cube(self):
        self.assertAlmostEqual(share(33), 0.035937)
        self.assertEqual((share(100), share(0)), (1.0, 0.0))

    def test_at_full_share_nothing_is_lowered(self):
        self.look(claude=True, others=100)
        self.assertEqual(self.sound.writes, [])

    def test_from_lowered_to_muted_and_back_counts_from_the_own_volume(self):
        self.look(claude=True)
        self.look(dictating=True)  # the person talks over Claude
        self.assertEqual(self.sound.volumes[VIDEO.serial], Volume((1.0, 1.0), True))
        self.now[0] += HOLD_SECONDS + 1
        self.look()
        self.assertEqual(self.sound.volumes[VIDEO.serial], FULL)

    def test_a_volume_the_person_changed_meanwhile_is_theirs(self):
        self.look(claude=True)
        self.sound.volumes[VIDEO.serial] = Volume((0.7, 0.7), False)  # they turned the video up
        self.look(dictating=True)  # it is not muted any more…
        self.assertEqual(self.sound.volumes[VIDEO.serial], Volume((0.7, 0.7), False))
        self.now[0] += HOLD_SECONDS + 1
        self.look()  # …and not put back over their change
        self.assertEqual(self.sound.volumes[VIDEO.serial], Volume((0.7, 0.7), False))
        self.assertEqual(self.sound.volumes[MUSIC.serial], Volume((0.5, 0.25), False))

    def test_a_program_closed_while_lowered_is_put_back_when_it_plays_again(self):
        self.look(claude=True)
        lowered = self.sound.volumes[VIDEO.serial]
        self.look(streams=[MUSIC], claude=True)  # the video's tab closed
        self.assertIn("Firefox", json.loads(self.file.read_text())["pending"])
        again = Stream(140, "192000", "Firefox")
        self.sound.volumes[again.serial] = lowered  # the sound server gave it the volume it remembered
        self.now[0] += HOLD_SECONDS + 1
        self.look(streams=[MUSIC, again])
        self.assertEqual(self.sound.volumes[again.serial], FULL)
        self.assertEqual(json.loads(self.file.read_text())["pending"], {})

    def test_a_program_back_at_another_volume_is_left_alone(self):
        self.look(claude=True)
        self.look(streams=[MUSIC], claude=True)
        again = Stream(140, "192000", "Firefox")
        self.sound.volumes[again.serial] = Volume((0.4, 0.4), False)
        self.now[0] += HOLD_SECONDS + 1
        self.look(streams=[MUSIC, again])
        self.assertEqual(self.sound.volumes[again.serial], Volume((0.4, 0.4), False))

    def test_a_program_back_while_claude_still_speaks_is_lowered_from_its_own_volume(self):
        self.look(claude=True)
        lowered = self.sound.volumes[VIDEO.serial]
        self.look(streams=[MUSIC], claude=True)
        again = Stream(140, "192000", "Firefox")
        self.sound.volumes[again.serial] = lowered
        self.look(streams=[MUSIC, again], claude=True)
        self.assertTrue(self.sound.volumes[again.serial].same_as(lowered))  # not lowered twice
        self.now[0] += HOLD_SECONDS + 1
        self.look(streams=[MUSIC, again])
        self.assertEqual(self.sound.volumes[again.serial], FULL)

    def test_a_console_that_closed_while_lowering_is_made_good_at_the_next_start(self):
        self.look(claude=True)
        self.look(streams=[VIDEO], claude=True)  # the music player closed meanwhile
        restarted = self.make()  # the console crashed, and started again
        self.look(streams=[VIDEO], ducker=restarted)
        self.assertEqual(self.sound.volumes[VIDEO.serial], FULL)
        later = Stream(150, "193000", "Rhythmbox")
        self.sound.volumes[later.serial] = Volume((0.5 * share(33), 0.25 * share(33)), False)
        self.look(streams=[VIDEO, later], ducker=restarted)
        self.assertEqual(self.sound.volumes[later.serial], Volume((0.5, 0.25), False))

    def test_closing_the_console_puts_everything_back(self):
        self.look(dictating=True)
        self.ducker.release()
        self.assertEqual(self.sound.volumes[VIDEO.serial], FULL)
        self.assertEqual(self.sound.volumes[MUSIC.serial], Volume((0.5, 0.25), False))

    def test_a_program_closed_long_ago_is_forgotten(self):
        self.look(claude=True)
        self.look(streams=[], claude=True)
        self.now[0] += PENDING_DAYS * 86400 + 10
        self.look(streams=[])
        self.assertEqual(json.loads(self.file.read_text())["pending"], {})

    def test_a_stream_that_went_away_at_the_moment_of_a_look_is_no_trouble(self):
        gone = Stream(160, "194000", "Ghost")
        self.look(streams=[gone], dictating=True)
        self.assertEqual(self.sound.writes, [])

    def test_a_damaged_file_is_ignored(self):
        self.file.write_text("{")
        self.look(ducker=self.make())
        self.file.write_text('{"changed": {"1": {"id": "x"}}, "pending": {"a": {"own": 3}}}')
        self.look(ducker=self.make())
        self.assertEqual(self.sound.writes, [])


NODES = """\tid 84, type PipeWire:Interface:Node/3
 \t\tobject.serial = "84"
 \t\tapplication.name = "Claude voice"
 \t\tmedia.class = "Stream/Output/Audio"
\tid 85, type PipeWire:Interface:Node/3
 \t\tobject.serial = "500"
 \t\tapplication.name = "PipeWire ALSA [spokenly]"
 \t\tmedia.class = "Stream/Output/Audio"
\tid 90, type PipeWire:Interface:Node/3
 \t\tobject.serial = "501"
 \t\tapplication.name = "PipeWire ALSA [spokenly]"
 \t\tmedia.class = "Stream/Input/Audio"
\tid 110, type PipeWire:Interface:Node/3
 \t\tobject.serial = "191737"
 \t\tapplication.name = "Firefox"
 \t\tnode.name = "Firefox"
 \t\tmedia.class = "Stream/Output/Audio"
\tid 111, type PipeWire:Interface:Node/3
 \t\tobject.serial = "191738"
 \t\tnode.name = "mpv"
 \t\tmedia.class = "Stream/Output/Audio"
\tid 61, type PipeWire:Interface:Node/3
 \t\tobject.serial = "61"
 \t\tmedia.class = "Audio/Sink"
"""


class Streams(unittest.TestCase):
    def test_every_program_playing_but_claudes_voice_and_the_dictation_app(self):
        self.assertEqual(playing_streams(parse_nodes(NODES)),
                         [Stream(110, "191737", "Firefox"), Stream(111, "191738", "mpv")])

    def test_the_mixers_settings_reach_the_ducker(self):
        with tempfile.TemporaryDirectory() as folder:
            sound = FakeSound()
            sound.volumes = {"191737": FULL, "191738": FULL}
            sounds = OtherSounds(Path(folder), Ducker(sound, Path(folder) / "ducked.json"))
            write_mixer(Path(folder), claudeVoice=80, othersWhileClaude=50, muteOthersWhileTalking=False)
            sounds.look(parse_nodes(NODES), dictating=True, claude_speaking=False)
            self.assertEqual(sound.writes, [])  # muting is off
            sounds.look(parse_nodes(NODES), dictating=False, claude_speaking=True)
            self.assertAlmostEqual(sound.volumes["191737"].volumes[0], 0.125)
            sounds.release()
            self.assertEqual(sound.volumes["191737"], FULL)

    def test_on_windows_the_streams_come_from_its_sessions(self):
        from voice_console.winaudio import playing_streams as windows_streams

        class Session:
            def __init__(self, pid, app, claude=False):
                self.pid, self.app, self.active, self.claude, self.instance = pid, app, True, claude, f"{app}|{pid}"

        with tempfile.TemporaryDirectory() as folder:
            sound = FakeSound()
            sound.volumes = {"chrome.exe|7": Volume((1.0,), False), "powershell.exe|8": Volume((1.0,), False)}
            sounds = OtherSounds(Path(folder), Ducker(sound, Path(folder) / "ducked.json"), streams=windows_streams)
            write_mixer(Path(folder), claudeVoice=80, othersWhileClaude=50, muteOthersWhileTalking=True)
            sessions = [Session(7, "chrome.exe"), Session(8, "powershell.exe", claude=True)]
            sounds.look(sessions, dictating=False, claude_speaking=True)
            self.assertAlmostEqual(sound.volumes["chrome.exe|7"].volumes[0], 0.125)  # lowered while Claude speaks
            self.assertEqual(sound.volumes["powershell.exe|8"], Volume((1.0,), False))  # Claude's voice untouched
            sounds.release()
            self.assertEqual(sound.volumes["chrome.exe|7"], Volume((1.0,), False))


# What `pw-dump 83` answered on 02/11: GNOME's volume control, a client whose object.serial is 83, comes first; the
# stream with id 83 after it.
DUMP_83 = json.dumps([
    {"id": 78, "type": "PipeWire:Interface:Client",
     "info": {"props": {"application.name": "GNOME Shell Volume Control", "object.serial": 83}}},
    {"id": 83, "type": "PipeWire:Interface:Node",
     "info": {"props": {"application.name": "Firefox", "object.serial": 229380},
              "params": {"Props": [{"channelVolumes": [0.5, 0.5], "mute": False}]}}},
])


class PipeWireRead(unittest.TestCase):
    def read(self, stdout: str, stream: Stream):
        from unittest import mock
        from voice_console import ducking
        with mock.patch.object(ducking.subprocess, "run", return_value=mock.Mock(stdout=stdout)):
            return ducking.PipeWire().read(stream)

    def test_the_stream_is_the_object_with_its_id_not_the_first_that_mentions_the_number(self):
        self.assertEqual(self.read(DUMP_83, Stream(83, "229380", "Firefox")), Volume((0.5, 0.5), False))

    def test_a_stream_that_is_not_there_reads_as_gone(self):
        self.assertIsNone(self.read(DUMP_83, Stream(84, "229380", "Firefox")))
        self.assertIsNone(self.read(DUMP_83, Stream(83, "1", "Firefox")))  # its id now belongs to another stream


if __name__ == "__main__":
    unittest.main()
