"""What each running chat is doing, from the end of its record. No Qt."""

import os
import tempfile
import unittest
from pathlib import Path

from voice_console import chat_status, instruments
from voice_console.chat_status import ActivityWatch, Doing, words


class Words(unittest.TestCase):
    def test_for_people(self):
        self.assertEqual(words(Doing("thinking")), "Thinking…")
        self.assertEqual(words(Doing("working", "Reading window.py")), "Working: Reading window.py")
        self.assertEqual(words(Doing("working")), "Working…")
        self.assertEqual(words(Doing("waiting")), "Waiting for you")
        self.assertEqual(words(None), "")


class Watch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.record = Path(self.tmp.name) / "a.jsonl"
        self.record.write_text("x\n", encoding="utf-8")
        self.found, self.reads = [], []
        self.now = [0.0]

    def watch(self, records, said):
        def find(session_id):
            self.found.append(session_id)
            return records.get(session_id)

        def read(path, tail=instruments.TAIL_BYTES):
            self.reads.append((path, tail))
            return said[0]
        return ActivityWatch(find=find, read=read, clock=lambda: self.now[0])

    def test_read_again_only_when_the_record_changed(self):
        said = [instruments.Activity("working", "Reading x.py", [])]
        watch = self.watch({"a": self.record}, said)
        self.assertEqual(watch.look(["a"]), {"a": Doing("working", "Reading x.py")})
        self.assertEqual(watch.look(["a"]), {"a": Doing("working", "Reading x.py")})
        self.assertEqual(len(self.reads), 1)  # the same size and time: what it said stands
        said[0] = instruments.Activity("waiting", None, [])
        self.record.write_text("x\ny\n", encoding="utf-8")
        self.assertEqual(watch.look(["a"]), {"a": Doing("waiting")})
        self.assertEqual(len(self.reads), 2)
        self.assertEqual(self.found, ["a"])  # found once

    def test_a_thinking_chat_says_nothing_of_tools(self):
        watch = self.watch({"a": self.record}, [instruments.Activity("thinking", "Reading x.py", [])])
        self.assertEqual(watch.look(["a"]), {"a": Doing("thinking", None)})

    def test_a_chat_without_a_record_is_looked_for_again_after_a_while(self):
        watch = self.watch({}, [None])
        self.assertEqual(watch.look(["b"]), {})
        self.assertEqual(watch.look(["b"]), {})
        self.assertEqual(self.found, ["b"])
        self.now[0] += chat_status.LOOK_AGAIN_SECONDS + 1
        watch.look(["b"])
        self.assertEqual(self.found, ["b", "b"])

    def test_a_big_last_line_is_read_from_further_back(self):
        big = Path(self.tmp.name) / "big.jsonl"
        with open(big, "wb") as file:
            file.truncate(instruments.TAIL_BYTES + 10)
        said = [None]
        watch = self.watch({"c": big}, said)
        self.assertEqual(watch.look(["c"]), {})
        self.assertEqual([tail for _, tail in self.reads], [instruments.TAIL_BYTES, chat_status.LONG_TAIL])

    def test_chats_that_stopped_running_are_forgotten(self):
        watch = self.watch({"a": self.record}, [instruments.Activity("thinking", None, [])])
        watch.look(["a"])
        self.assertEqual(watch.look([]), {})
        watch.look(["a"])
        self.assertEqual(self.found, ["a", "a"])

    def test_a_record_that_went_is_looked_for_again(self):
        watch = self.watch({"a": self.record}, [instruments.Activity("thinking", None, [])])
        watch.look(["a"])
        os.unlink(self.record)
        self.assertEqual(watch.look(["a"]), {})
        watch.look(["a"])
        self.assertEqual(self.found, ["a", "a"])


if __name__ == "__main__":
    unittest.main()
