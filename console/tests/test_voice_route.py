"""Where Claude's voice goes, and what the mouth leaves for the phone: read from files as the bridge and the mouth write
them, in a made-up folder."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from voice_console.voice_route import COMPUTER, FINISH, KEEP_SECONDS, PHONE, STOP, collect, heard_from


def clip(folder: Path, name: str, text: str = "Good morning.", age: float = 0.0) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.clip"
    path.write_bytes(json.dumps({"v": 1, "text": text, "at": 0}).encode() + b"\n" + b"ID3 sound")
    if age:
        moment = time.time() - age
        os.utime(path, (moment, moment))
    return path


class HeardFrom(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_computer_until_the_bridge_says_otherwise(self):
        self.assertEqual(heard_from(self.folder), COMPUTER)

    def test_what_the_bridge_says(self):
        (self.folder / "heard-from.json").write_text('{"from": "phone", "at": 1}')
        self.assertEqual(heard_from(self.folder), PHONE)
        (self.folder / "heard-from.json").write_text('{"from": "computer", "at": 2}')
        self.assertEqual(heard_from(self.folder), COMPUTER)

    def test_anything_else_is_the_computer(self):
        for text in ("", "{", "[]", '{"from": "tablet"}', '{"from": 1}'):
            (self.folder / "heard-from.json").write_text(text)
            self.assertEqual(heard_from(self.folder), COMPUTER, text)


class Collect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.voice = Path(self.tmp.name) / "phone-voice"

    def tearDown(self):
        self.tmp.cleanup()

    def names(self) -> list[str]:
        return sorted(p.name for p in self.voice.iterdir())

    def test_no_folder_is_nothing_to_send(self):
        self.assertEqual(collect(self.voice, time.time()), (None, []))

    def test_clips_in_the_order_they_were_said(self):
        b = clip(self.voice, "1793429000200-42-000002")
        a = clip(self.voice, "1793429000100-42-000001")
        self.assertEqual(collect(self.voice, time.time()), (None, [a, b]))
        self.assertEqual(self.names(), [a.name, b.name])  # still there: they go once sent

    def test_a_clip_being_written_is_left_alone(self):
        self.voice.mkdir()
        (self.voice / "1793429000100-42-000001.tmp").write_bytes(b"half")
        self.assertEqual(collect(self.voice, time.time()), (None, []))
        self.assertEqual(self.names(), ["1793429000100-42-000001.tmp"])

    def test_a_stop_drops_what_was_said_before_it_and_keeps_what_came_after(self):
        clip(self.voice, "1793429000100-42-000001")
        clip(self.voice, "1793429000200-42-000002")
        (self.voice / "1793429000300-42-000003.stop").write_bytes(b"")
        after = clip(self.voice, "1793429000400-43-000001")
        self.assertEqual(collect(self.voice, time.time()), (STOP, [after]))
        self.assertEqual(self.names(), [after.name])
        self.assertEqual(collect(self.voice, time.time()), (None, [after]))  # a stop is said once

    def test_a_finish_drops_what_was_sent_before_it_too(self):
        clip(self.voice, "1793429000100-42-000001")
        (self.voice / "1793429000300-42-000002.finish").write_bytes(b"")
        after = clip(self.voice, "1793429000400-43-000001")
        self.assertEqual(collect(self.voice, time.time()), (FINISH, [after]))
        self.assertEqual(self.names(), [after.name])
        self.assertEqual(collect(self.voice, time.time()), (None, [after]))  # a finish is said once

    def test_a_stop_outweighs_a_finish(self):
        self.voice.mkdir()
        (self.voice / "1793429000100-42-000001.finish").write_bytes(b"")
        (self.voice / "1793429000200-43-000001.stop").write_bytes(b"")
        self.assertEqual(collect(self.voice, time.time()), (STOP, []))
        self.voice.joinpath("1793429000300-43-000002.stop").write_bytes(b"")
        self.voice.joinpath("1793429000400-43-000003.finish").write_bytes(b"")
        self.assertEqual(collect(self.voice, time.time()), (STOP, []))
        self.assertEqual(self.names(), [])

    def test_clips_nobody_took_for_two_minutes_are_dropped(self):
        clip(self.voice, "1793429000100-42-000001", age=KEEP_SECONDS + 5)
        fresh = clip(self.voice, "1793429000200-42-000002", age=KEEP_SECONDS - 5)
        self.assertEqual(collect(self.voice, time.time()), (None, [fresh]))
        self.assertEqual(self.names(), [fresh.name])

    def test_other_files_are_not_touched(self):
        clip(self.voice, "1793429000100-42-000001")
        (self.voice / "notes.txt").write_text("not ours")
        (self.voice / "1793429000300-42-000003.stop").write_bytes(b"")
        self.assertEqual(collect(self.voice, time.time()), (STOP, []))
        self.assertEqual(self.names(), ["notes.txt"])


if __name__ == "__main__":
    unittest.main()
