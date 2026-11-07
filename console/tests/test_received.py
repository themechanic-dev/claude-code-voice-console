"""The files the person sends Claude: their names made safe, the [Attached: …] lines, and a file coming in pieces from
a phone, kept once whole, going on after a dropped connection, and never one phone's file for another."""

import os
import tempfile
import unittest
from pathlib import Path

from voice_console import received
from voice_console.received import Incoming, attached_text, safe_name, split_attached, unique


class Names(unittest.TestCase):
    def test_a_name_is_made_safe_to_keep(self):
        self.assertEqual(safe_name("IMG_20261101_143205.jpg"), "IMG_20261101_143205.jpg")
        self.assertEqual(safe_name("Été à la maison.jpg"), "Été à la maison.jpg")
        self.assertEqual(safe_name("../../.ssh/authorized_keys"), "authorized_keys")
        self.assertEqual(safe_name("C:\\Users\\x\\report [final].pdf"), "report final.pdf")
        self.assertEqual(safe_name(".bashrc"), "bashrc")
        self.assertEqual(safe_name("a\nb\tc.txt"), "abc.txt")
        self.assertEqual(safe_name(""), "file")
        self.assertEqual(safe_name(None), "file")
        self.assertEqual(safe_name("..."), "file")
        long = safe_name("é" * 300 + ".jpeg")
        self.assertEqual((len(long), long[-5:]), (received.NAME_LENGTH, ".jpeg"))

    def test_a_taken_name_gets_a_number(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self.assertEqual(unique(folder, "a.jpg"), folder / "a.jpg")
            (folder / "a.jpg").write_bytes(b"1")
            self.assertEqual(unique(folder, "a.jpg"), folder / "a (2).jpg")
            (folder / "a (2).jpg").write_bytes(b"2")
            self.assertEqual(unique(folder, "a.jpg"), folder / "a (3).jpg")
            (folder / "notes").write_bytes(b"3")
            self.assertEqual(unique(folder, "notes"), folder / "notes (2)")

    def test_the_attached_lines_come_back_apart(self):
        text = attached_text("What do you see here?", ["/home/u/Voice Console/Received/2026-11-01/a b.jpg", "/x/doc.pdf"])
        self.assertEqual(text, "What do you see here?\n\n[Attached: /home/u/Voice Console/Received/2026-11-01/a b.jpg]\n"
                               "[Attached: /x/doc.pdf]")
        self.assertEqual(split_attached(text), ("What do you see here?", ["/home/u/Voice Console/Received/2026-11-01/a b.jpg",
                                                                   "/x/doc.pdf"]))
        self.assertEqual(attached_text("", ["/x/a.png"]), "[Attached: /x/a.png]")
        self.assertEqual(split_attached("[Attached: /x/a.png]"), ("", ["/x/a.png"]))
        self.assertEqual(attached_text("hello", []), "hello")
        # Only lines of their own at the end, naming a whole path: words that only look like one stay words.
        for words in ("hello", "see [Attached: a.png]", "[Attached: /x/a.png] and more", "[Attached: /x/a.png]\nthen"):
            self.assertEqual(split_attached(words), (words, []))


class Pieces(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "Received"
        self.now = [1793520000.0]
        self.incoming = Incoming(self.folder, clock=lambda: self.now[0])

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, device, upload_id, data, piece=4):
        here = 0
        path = None
        while here < len(data):
            here, path, reason = self.incoming.write(device, upload_id, here, data[here:here + piece])
            self.assertIsNone(reason)
        return path

    def test_a_file_in_pieces_is_kept_whole_in_the_days_folder(self):
        data = b"0123456789abcdef!"
        self.assertEqual(self.incoming.begin("p1", "f1", "Café.jpg", len(data)), (0, None))
        path = self.send("p1", "f1", data)
        day = self.folder / Path(path).parent.name
        self.assertEqual(path, day / "Café.jpg")
        self.assertRegex(day.name, r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(list((self.folder / received.INCOMING).iterdir()), [])
        self.assertEqual(self.incoming.finished("p1", ["f1"]), ([path], None))
        self.assertEqual(self.incoming.finished("p1", ["f1"]), ([path], None))  # again, for a message sent again
        self.assertEqual(self.incoming.begin("p1", "f1", "Café.jpg", len(data)), (len(data), None))  # here already

    def test_the_same_name_twice_is_kept_twice(self):
        for upload_id, data in (("f1", b"first"), ("f2", b"second")):
            self.incoming.begin("p1", upload_id, "photo.jpg", len(data))
            self.send("p1", upload_id, data)
        paths, _ = self.incoming.finished("p1", ["f1", "f2"])
        self.assertEqual([p.name for p in paths], ["photo.jpg", "photo (2).jpg"])
        self.assertEqual([p.read_bytes() for p in paths], [b"first", b"second"])

    def test_after_a_dropped_connection_it_goes_on_where_it_was(self):
        data = bytes(range(200))
        self.incoming.begin("p1", "f1", "x.bin", len(data))
        self.assertEqual(self.incoming.write("p1", "f1", 0, data[:120])[0], 120)
        self.assertEqual(self.incoming.begin("p1", "f1", "x.bin", len(data)), (120, None))
        # A piece from elsewhere (one sent before the drop, say) is not kept: the phone hears where to go on from.
        self.assertEqual(self.incoming.write("p1", "f1", 60, data[60:120]), (120, None, None))
        here, path, reason = self.incoming.write("p1", "f1", 120, data[120:])
        self.assertEqual((here, reason), (200, None))
        self.assertEqual(path.read_bytes(), data)

    def test_one_phone_can_neither_add_to_nor_name_anothers_file(self):
        self.incoming.begin("p1", "f1", "a.txt", 3)
        self.assertEqual(self.incoming.write("p2", "f1", 0, b"abc")[2],
                         "The computer has no such file on its way. Send it again.")
        self.send("p1", "f1", b"abc")
        self.assertEqual(self.incoming.finished("p2", ["f1"]), (None, "A file did not reach the computer. Send it again."))

    def test_what_cannot_be_taken_is_said(self):
        cases = [("../x", 3, "The file could not be named."), ("", 3, "The file could not be named."),
                 (7, 3, "The file could not be named."), ("f", 0, "The file is empty."),
                 ("f", "3", "The file is empty."), ("f", True, "The file is empty."),
                 ("f", received.MAX_FILE + 1, "The file is too large: 100 MB at most.")]
        for upload_id, size, reason in cases:
            self.assertEqual(self.incoming.begin("p1", upload_id, "a", size), (0, reason), (upload_id, size))
        self.assertEqual(self.incoming.write("p1", "f", 0, b"x")[2],
                         "The computer has no such file on its way. Send it again.")
        self.incoming.begin("p1", "g", "a", 2)
        self.assertEqual(self.incoming.write("p1", "g", 0, b"toolong"), (0, None, None))  # past its end: not kept
        self.assertEqual(self.incoming.finished("p1", "g"), (None, "The files could not be named."))
        self.assertEqual(self.incoming.finished("p1", ["g"] * (received.MAX_FILES + 1))[1],
                         "Too many files: 10 in one message at most.")

    def test_a_file_the_disk_has_no_room_for_is_refused(self):
        old = received.ROOM_LEFT
        received.ROOM_LEFT = 1 << 62
        try:
            self.assertEqual(self.incoming.begin("p1", "f1", "a", 10),
                             (0, "There is not enough room for it on the computer."))
        finally:
            received.ROOM_LEFT = old

    def test_a_file_let_go_of_or_left_unfinished_is_removed(self):
        self.incoming.begin("p1", "f1", "a", 10)
        self.incoming.write("p1", "f1", 0, b"12345")
        part = self.folder / received.INCOMING / "p1-f1.part"
        self.assertTrue(part.exists())
        self.incoming.cancel("p1", "f1")
        self.assertFalse(part.exists())
        self.incoming.begin("p1", "f2", "b", 10)
        self.incoming.write("p1", "f2", 0, b"123")
        self.incoming.begin("p1", "f3", "c", 1)
        done = self.send("p1", "f3", b"z")
        self.now[0] += received.KEEP_SECONDS + 1
        self.incoming.begin("p1", "f4", "d", 1)  # every begin looks for what was left
        self.assertFalse((self.folder / received.INCOMING / "p1-f2.part").exists())
        self.assertTrue(done.exists())  # a finished file stays where it was put; only its note goes
        self.assertEqual(self.incoming.finished("p1", ["f3"])[1], "A file did not reach the computer. Send it again.")

    def test_parts_an_earlier_console_left_are_cleared(self):
        incoming = self.folder / received.INCOMING
        incoming.mkdir(parents=True)
        (incoming / "p1-old.part").write_bytes(b"x")
        (incoming / "keep.txt").write_bytes(b"y")
        self.incoming.clear_incoming()
        self.assertEqual([p.name for p in incoming.iterdir()], ["keep.txt"])
        Incoming(Path(self.tmp.name) / "none").clear_incoming()  # no folder yet: nothing to do

    def test_the_folder_is_in_the_home_unless_set(self):
        old = os.environ.pop("VOICE_CONSOLE_RECEIVED", None)
        try:
            self.assertEqual(received.received_folder(), Path.home() / "Voice Console" / "Received")
            os.environ["VOICE_CONSOLE_RECEIVED"] = "/tmp/elsewhere"
            self.assertEqual(received.received_folder(), Path("/tmp/elsewhere"))
        finally:
            if old is None:
                os.environ.pop("VOICE_CONSOLE_RECEIVED", None)
            else:
                os.environ["VOICE_CONSOLE_RECEIVED"] = old


if __name__ == "__main__":
    unittest.main()
