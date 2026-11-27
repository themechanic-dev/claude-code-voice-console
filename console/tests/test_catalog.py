"""Every chat the Claude app keeps, from made-up records in a temporary folder: what is read, what is left out, how
they are grouped by project, and that an unchanged file is not read again."""

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from voice_console import catalog
from voice_console.catalog import AppCatalog, CatalogWatch, Record, group
from voice_console.sessions import Chat


class Catalog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = Path(self.tmp.name)
        self.records = self.app / "claude-code-sessions" / "account" / "org"
        self.records.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, app_id, **data):
        path = self.records / f"{app_id}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_records_are_read_and_archived_or_strange_ones_left_out(self):
        self.write("local_a1", title=" Voice bridge ", cwd="/w/tree", originCwd="/p/Voice", cliSessionId="aaa",
                   lastActivityAt=2_000_000, createdAt=1_000_000)
        self.write("local_a2", title="", cwd="/p/Voice", createdAt=5_000)
        self.write("local_x1", title="Archived", cwd="/p/Voice", isArchived=True)
        self.write("local_bad id", title="Not an id the links take", cwd="/p/Voice")
        (self.records / "local_broken.json").write_text("{", encoding="utf-8")
        (self.records / "other.json").write_text("{}", encoding="utf-8")
        records = sorted(AppCatalog(self.app).read(), key=lambda r: r.app_id)
        self.assertEqual([(r.app_id, r.bridge_id, r.title, r.folder, r.last_used) for r in records],
                         [("local_a1", "aaa", "Voice bridge", "/p/Voice", 2000.0),  # the project, not the worktree
                          ("local_a2", None, "Voice", "/p/Voice", 5.0)])  # no title: the folder's name

    def test_an_unchanged_file_is_not_read_again_and_one_met_mid_write_keeps_what_it_held(self):
        path = self.write("local_a1", title="First", cwd="/p/Voice")
        reader = AppCatalog(self.app)
        self.assertEqual([r.title for r in reader.read()], ["First"])
        with mock.patch.object(catalog, "_parse", side_effect=AssertionError("read again")):
            self.assertEqual([r.title for r in reader.read()], ["First"])
        path.write_text('{"title": "Sec', encoding="utf-8")  # the app is writing it
        self.assertEqual([r.title for r in reader.read()], ["First"])
        path.write_text(json.dumps({"title": "Second", "cwd": "/p/Voice"}), encoding="utf-8")
        os.utime(path, ns=(time.time_ns(), time.time_ns() + 1_000_000))
        self.assertEqual([r.title for r in reader.read()], ["Second"])
        path.unlink()
        self.assertEqual(reader.read(), [])

    def test_no_app_folder_means_no_chats(self):
        self.assertEqual(AppCatalog(self.app / "missing").read(), [])

    def test_grouped_by_project_latest_first_and_running_ones_marked(self):
        self.write("local_a1", title="Voice bridge", cwd="/p/Voice", cliSessionId="aaa", lastActivityAt=1_000)
        self.write("local_a2", title="Voice panel", cwd="/p/Voice", lastActivityAt=9_000)
        self.write("local_b1", title="Proxmox", cwd="/p/Server", lastActivityAt=5_000)
        running = [Chat("aaa", "Voice bridge", "/p/Voice", True, 20.0),  # used later than its record says
                   Chat("ttt", "In a terminal", "/p/Server", False, 0.0)]
        projects = group(AppCatalog(self.app).read(), running, running[0])
        self.assertEqual([p.name for p in projects], ["Voice", "Server"])
        voice, server = projects
        self.assertEqual([(e.title, e.running, e.on_air, e.last_used) for e in voice.chats],
                         [("Voice bridge", True, True, 20.0), ("Voice panel", False, False, 9.0)])
        self.assertEqual([(e.title, e.app_id, e.running) for e in server.chats],
                         [("Proxmox", "local_b1", False), ("In a terminal", None, True)])

    def test_projects_with_the_same_name_say_where_each_is(self):
        home = str(Path.home())
        self.assertEqual(catalog._hints([f"{home}/Claude/setup", "/run/media/me/BACKUP/Claude/setup", "/x/Other"]),
                         {f"{home}/Claude/setup": "~/Claude", "/run/media/me/BACKUP/Claude/setup": "BACKUP/Claude"})
        self.assertEqual(catalog._hints(["/a/b/x", "/c/b/x"]), {"/a/b/x": "a/b", "/c/b/x": "c/b"})
        self.assertEqual(catalog.project_name(""), "No folder")


class Watching(unittest.TestCase):
    def test_reads_on_its_own_thread_keeps_the_latest_and_outlives_a_failed_reading(self):
        threads = []

        class Catalog:
            def read(self):
                threads.append(threading.current_thread())
                if len(threads) == 2:
                    raise OSError("met while the app rewrites it")
                return [Record(f"local_{len(threads)}", None, "Chat", "/p/Voice", 0.0)]

        watch = CatalogWatch(Catalog(), every=0.01)
        self.assertIsNone(watch.latest())
        self.assertEqual([r.app_id for r in watch.look()], ["local_1"])  # on the caller's thread
        self.assertEqual(threads, [threading.current_thread()])
        with self.assertLogs("voice_console.catalog", "WARNING"):
            watch.start()
            try:
                for _ in range(300):
                    if len(threads) >= 4:
                        break
                    time.sleep(0.01)
            finally:
                watch.stop()
        self.assertGreaterEqual(len(threads), 4)
        self.assertNotIn(threading.current_thread(), threads[1:])  # the rest on its own
        self.assertNotEqual(watch.latest()[0].app_id, "local_1")  # read again after the failed one

if __name__ == "__main__":
    unittest.main()
