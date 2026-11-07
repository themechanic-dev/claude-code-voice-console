"""Reading the bridge's session files: which chats run, what they are called, which one is on air."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from voice_console.sessions import ALIVE_SECONDS, Chat, ChatReader, on_air, state_folder


class SessionFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        (self.folder / "sessions").mkdir()
        self.now = time.time()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, session_id, data, age=1.0, raw=None):
        path = self.folder / "sessions" / f"{session_id}.json"
        path.write_text(raw if raw is not None else json.dumps(data), encoding="utf-8")
        os.utime(path, (self.now - age, self.now - age))
        return path

    def test_running_chats_with_names_and_air(self):
        self.write("aaa", {"title": "Continue MD", "cwd": "/home/u/Claude/Voice", "onAir": True,
                           "lastUserAt": (self.now - 60) * 1000})
        self.write("bbb", {"title": "Trance AutoDJ project", "cwd": "/home/u/Claude/DJ", "onAir": False,
                           "lastUserAt": (self.now - 30) * 1000})
        self.write("ccc", {"cwd": "/home/u/Claude/Terminal job", "onAir": False})
        chats = ChatReader(self.folder).read(self.now)
        self.assertEqual([c.name for c in chats], ["Continue MD", "Trance AutoDJ project", "Terminal job"])
        self.assertEqual(on_air(chats).session_id, "aaa")
        self.assertAlmostEqual(chats[0].last_used, self.now - 60, places=2)
        self.assertEqual(chats[2].last_used, 0.0)

    def test_a_file_not_rewritten_lately_is_a_session_gone(self):
        self.write("old", {"title": "Gone", "onAir": True, "lastUserAt": self.now * 1000}, age=ALIVE_SECONDS + 1)
        self.write("new", {"title": "Here", "onAir": False}, age=2)
        self.assertEqual([c.name for c in ChatReader(self.folder).read(self.now)], ["Here"])

    def test_nobody_on_air_when_every_bridge_says_no(self):
        self.write("aaa", {"title": "A", "onAir": False, "lastUserAt": (self.now - 5) * 1000})
        self.write("bbb", {"title": "B", "onAir": False})
        self.assertIsNone(on_air(ChatReader(self.folder).read(self.now)))

    def test_bridges_older_than_0_6_follow_their_own_rule(self):
        # 0.5.0 writes no title, folder or onAir: the chat used last is on air, named by the start of its id.
        self.write("11111111-old", {"lastUserAt": (self.now - 100) * 1000})
        self.write("22222222-old", {"lastUserAt": (self.now - 10) * 1000})
        chats = ChatReader(self.folder).read(self.now)
        self.assertEqual(on_air(chats).session_id, "22222222-old")
        self.assertEqual(chats[0].name, "22222222")

    def test_while_the_air_moves_the_latest_used_wins(self):
        self.write("aaa", {"title": "A", "onAir": True, "lastUserAt": (self.now - 50) * 1000})
        self.write("bbb", {"title": "B", "onAir": True, "lastUserAt": (self.now - 1) * 1000})
        self.assertEqual(on_air(ChatReader(self.folder).read(self.now)).name, "B")

    def test_a_file_being_rewritten_keeps_what_was_read_before(self):
        reader = ChatReader(self.folder)
        self.write("aaa", {"title": "A", "onAir": True, "lastUserAt": self.now * 1000})
        self.assertEqual([c.name for c in reader.read(self.now)], ["A"])
        self.write("aaa", None, raw='{"title": "A", "onA')
        chats = reader.read(self.now)
        self.assertEqual([c.name for c in chats], ["A"])
        self.assertTrue(chats[0].claims_air)
        # Never read whole: not shown.
        self.write("zzz", None, raw="{")
        self.assertEqual([c.name for c in reader.read(self.now)], ["A"])

    def test_no_folder_yet(self):
        self.assertEqual(ChatReader(self.folder / "missing").read(self.now), [])

    def test_names_fall_back_to_folder_then_id(self):
        self.assertEqual(Chat("abcdef123456", "  ", "/x/Project", None, 0).name, "Project")
        self.assertEqual(Chat("abcdef123456", None, None, None, 0).name, "abcdef12")

    def test_state_folder_can_be_set(self):
        old = os.environ.get("VOICE_BRIDGE_STATE")
        try:
            os.environ["VOICE_BRIDGE_STATE"] = "/tmp/elsewhere"
            self.assertEqual(state_folder(), Path("/tmp/elsewhere"))
            del os.environ["VOICE_BRIDGE_STATE"]
            self.assertEqual(state_folder(), Path.home() / ".local" / "state" / "voice-bridge")
        finally:
            if old is not None:
                os.environ["VOICE_BRIDGE_STATE"] = old


if __name__ == "__main__":
    unittest.main()
