"""Claude Mechanic with a made-up phone and a made-up helper on this computer: the helper speaks TLS to the console
through the phone's link, byte for byte, as the real one does through the real phone; Claude's `mechanic` command
talks to the console on its socket. Nothing reaches the real Claude Mechanic folder or the real console."""

import base64
import hashlib
import json
import os
import socket
import ssl
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.test_phone import FakePhone, receive
from voice_console import mechanic, mechanic_cli
from voice_console.mechanic import (CABLE_PORT, HELPER_NAME, LINUX_HELPER_NAME, describe, helper_text,
                                    linux_helper_text, piece_message, prepare_home, stream_piece)
from voice_console.phone import PhoneLink

mechanic.REFUSED_DELAY = 0.05


def receive_kind(ws, kind: str, timeout=5.0) -> dict:
    """The next text message of that type; the rest (and every binary message) passed over."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        raw = ws.recv(timeout=max(0.01, deadline - time.time()))
        if isinstance(raw, str):
            message = json.loads(raw)
            if message.get("type") == kind:
                return message
    raise AssertionError(f"no {kind} came")


class FakeHelper:
    """The helper on the friend's computer, as the console meets it: TLS inside the phone's connection (`stream`),
    trusting only the console's certificate. Every binary message of another stream, and every text message, is kept
    aside in `seen`."""

    def __init__(self, ws, stream: int, fingerprint: str):
        self.ws, self.stream, self.fingerprint = ws, stream, fingerprint
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # the fingerprint is the check, as in the helper
        self.incoming, self.outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.tls = context.wrap_bio(self.incoming, self.outgoing)
        self.seen: list[dict] = []
        self.buffer = b""
        self.closed = False
        ws.send(json.dumps({"type": "mech", "op": "open", "stream": stream}))

    def flush(self):
        data = self.outgoing.read()
        for at in range(0, len(data), 32 * 1024):  # as the phone sends them: a message is 64 KB at most
            self.ws.send(piece_message(self.stream, data[at:at + 32 * 1024]))

    def pump(self, timeout=5.0):
        raw = self.ws.recv(timeout=timeout)
        if isinstance(raw, bytes):
            stream, data = stream_piece(raw)
            if stream == self.stream:
                self.incoming.write(data)
            return
        message = json.loads(raw)
        if message.get("type") == "mech" and message.get("op") == "close" and message.get("stream") == self.stream:
            self.closed = True
            self.incoming.write_eof()
        self.seen.append(message)

    def handshake(self):
        while True:
            try:
                self.tls.do_handshake()
                break
            except ssl.SSLWantReadError:
                self.flush()
                self.pump()
        self.flush()
        der = self.tls.getpeercert(binary_form=True)
        if hashlib.sha256(der).hexdigest() != self.fingerprint:
            raise AssertionError("not the console's certificate")

    def send(self, message: dict):
        self.tls.write((json.dumps(message) + "\n").encode("utf-8"))
        self.flush()

    def wait_for(self, kind: str, check=lambda message: True) -> dict:
        """A text message the phone got, of that type (and passing the check), once it is here."""
        while True:
            found = next((m for m in self.seen if m.get("type") == kind and check(m)), None)
            if found is not None:
                return found
            self.pump()

    def read(self, timeout=5.0) -> dict | None:
        deadline = time.time() + timeout
        while b"\n" not in self.buffer:
            try:
                data = self.tls.read(1 << 16)
                if not data:
                    return None
                self.buffer += data
            except ssl.SSLWantReadError:
                if self.closed or time.time() > deadline:
                    return None
                self.flush()
                self.pump(max(0.05, deadline - time.time()))
            except (ssl.SSLZeroReturnError, ssl.SSLEOFError):
                return None
        line, self.buffer = self.buffer.split(b"\n", 1)
        return json.loads(line)


def hello(key: str, **more) -> dict:
    return {"hello": 1, "key": key, "computer": "DESKTOP-FRIEND", "system": "Windows 11 Pro 25H2 (10.0.26200)",
            "user": "friend", "admin": True, "internet": False, "helper": "test", **more}


class Visit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.folder = base / "config"
        self.folder.mkdir()
        (self.folder / "phone.json").write_text('{"port": 0}')
        self.home = base / "Claude Mechanic"
        self.opened = []
        self.link = PhoneLink(self.folder, host="127.0.0.1", inbox=base / "inbox", voice=base / "phone-voice",
                              open_chat=lambda app_id: self.opened.append(app_id) or True,
                              received_folder=base / "Received", mechanic_home=self.home)
        self.old_config = os.environ.get("VOICE_CONSOLE_CONFIG")
        os.environ["VOICE_CONSOLE_CONFIG"] = str(self.folder)  # the mechanic command finds this console
        self.assertIsNone(self.link.start())
        fake = FakePhone(self.link.start_pairing(["127.0.0.1"], "desk"))
        self.ws = fake.open()
        self.ws.send(json.dumps({"type": "pair", "secret": fake.secret, "device": "S22"}))
        self.assertEqual(receive(self.ws)["type"], "paired")
        self.fingerprint = fake.fingerprint
        self.files = receive_kind(self.ws, "mechFiles")["files"]

    def tearDown(self):
        self.ws.close()
        self.link.shutdown()
        if self.old_config is None:
            os.environ.pop("VOICE_CONSOLE_CONFIG", None)
        else:
            os.environ["VOICE_CONSOLE_CONFIG"] = self.old_config
        self.tmp.cleanup()

    def key_of(self, files) -> str:
        text = files[0]["text"]
        start = text.index("$MechKey = '") + len("$MechKey = '")
        return text[start:text.index("'", start)]

    def connect(self, stream=1, key=None, **more) -> FakeHelper:
        helper = FakeHelper(self.ws, stream, self.fingerprint)
        helper.handshake()
        helper.send(hello(key or self.key_of(self.files), **more))
        return helper

    def command(self, request: dict, seconds=10.0) -> tuple[threading.Thread, dict]:
        """The mechanic command in a thread of its own (the test plays the helper meanwhile); its answer lands in
        the dict returned."""
        result = {}
        thread = threading.Thread(target=lambda: result.update(mechanic_cli.call(request, seconds)), daemon=True)
        thread.start()
        return thread, result

    def test_a_phone_gets_the_helper_with_the_key_and_the_console_s_fingerprint(self):
        self.assertEqual([f["name"] for f in self.files], [HELPER_NAME, LINUX_HELPER_NAME])
        text = self.files[0]["text"]
        self.assertIn(f"$MechPin = '{self.fingerprint}'", text)
        self.assertIn(f"$MechPort = {CABLE_PORT}", text)
        self.assertGreaterEqual(len(self.key_of(self.files)), 32)

    def test_a_helper_with_the_key_is_welcomed_and_the_visit_begins_once(self):
        helper = self.connect()
        self.assertEqual(helper.read(), {"welcome": 1})
        state = helper.wait_for("mechState")
        self.assertEqual((state["state"], state["computer"], state["admin"], state["internet"]),
                         ("connected", "DESKTOP-FRIEND", True, False))
        greeting = self.link.mechanic.take_greeting()
        self.assertIn("connected to DESKTOP-FRIEND", greeting)
        self.assertIsNone(self.link.mechanic.take_greeting())  # once
        visits = list((self.home / "visits").iterdir())
        self.assertEqual(len(visits), 1)
        self.assertIn("# Visit to DESKTOP-FRIEND", (visits[0] / "log.md").read_text(encoding="utf-8"))
        self.assertTrue((self.home / "CLAUDE.md").exists())

    def test_a_helper_from_an_earlier_visit_is_refused(self):
        helper = self.connect(key="x" * 43)
        answer = helper.read()
        self.assertIn("earlier visit", answer["refused"])
        self.assertIsNone(self.link.mechanic.take_greeting())

    def test_claude_runs_a_command_and_hears_its_output(self):
        helper = self.connect()
        helper.read()
        thread, result = self.command({"op": "run", "command": "ipconfig", "timeout": 30})
        asked = helper.read()
        self.assertEqual((asked["op"], asked["command"], asked["timeout"]), ("run", "ipconfig", 30))
        helper.send({"id": asked["id"], "ok": True, "output": "Windows IP Configuration\n", "errors": "", "exit": 0,
                     "timedOut": False})
        thread.join(5)
        self.assertEqual(result["output"], "Windows IP Configuration\n")
        self.assertEqual(result["exit"], 0)
        notes = next((self.home / "visits").iterdir()) / "log.md"
        self.assertIn("Run: ipconfig — exit 0", notes.read_text(encoding="utf-8"))

    def test_the_phone_sees_what_claude_is_doing(self):
        helper = self.connect()
        helper.read()
        helper.wait_for("mechState", lambda m: m["state"] == "connected")
        thread, result = self.command({"op": "info"})
        asked = helper.read()
        self.assertEqual(asked["op"], "info")
        seen = [m for m in helper.seen if m.get("type") == "mechState"]
        self.assertTrue(any(m["state"] == "working" and m["last"] == "Read the computer's details" for m in seen))
        helper.send({"id": asked["id"], "ok": True, "computer": "DESKTOP-FRIEND"})
        thread.join(5)
        self.assertTrue(result["ok"])

    def test_a_screenshot_is_kept_in_the_visit_s_folder(self):
        helper = self.connect()
        helper.read()
        thread, result = self.command({"op": "shot"})
        asked = helper.read()
        picture = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 400  # larger than one piece through the phone
        helper.send({"id": asked["id"], "ok": True, "width": 1920, "height": 1080, "left": 0, "top": 0,
                     "png": base64.b64encode(picture).decode("ascii")})
        thread.join(10)
        self.assertTrue(result["ok"], result)
        self.assertEqual(Path(result["path"]).read_bytes(), picture)
        self.assertEqual(Path(result["path"]).parent.name, "shots")

    def test_files_go_both_ways_in_pieces(self):
        mechanic.PUT_PIECE, mechanic.GET_PIECE = 1000, 700
        self.addCleanup(lambda: (setattr(mechanic, "PUT_PIECE", 256 * 1024), setattr(mechanic, "GET_PIECE", 512 * 1024)))
        local = Path(self.tmp.name) / "driver.bin"
        content = os.urandom(2500)
        local.write_bytes(content)
        helper = self.connect()
        helper.read()
        thread, result = self.command({"op": "put", "local": str(local), "remote": "C:\\Temp\\driver.bin"})
        there = b""
        while True:
            asked = helper.read()
            self.assertEqual((asked["op"], asked["at"]), ("put", len(there)))
            there += base64.b64decode(asked["data"])
            helper.send({"id": asked["id"], "ok": True, "path": "C:\\Temp\\driver.bin"})
            if asked["last"]:
                break
        thread.join(5)
        self.assertEqual(there, content)
        self.assertEqual(result["bytes"], 2500)

        back = Path(self.tmp.name) / "back.bin"
        thread, result = self.command({"op": "get", "remote": "C:\\Temp\\driver.bin", "local": str(back)})
        while thread.is_alive():
            asked = helper.read(2)
            if asked is None:
                continue
            piece = content[asked["at"]:asked["at"] + asked["size"]]
            helper.send({"id": asked["id"], "ok": True, "total": len(content),
                         "data": base64.b64encode(piece).decode("ascii")})
            if asked["at"] + len(piece) >= len(content):
                break
        thread.join(5)
        self.assertEqual(back.read_bytes(), content)
        self.assertFalse(back.with_name("back.bin.part").exists())

    def test_with_the_switch_on_each_command_waits_for_the_person_s_yes(self):
        helper = self.connect()
        helper.read()
        self.ws.send(json.dumps({"type": "mechSettings", "askEach": True}))
        time.sleep(0.1)
        thread, result = self.command({"op": "run", "command": "Remove-Item C:\\Temp -Recurse"})
        asked = None
        while asked is None:
            helper.pump()
            asked = next((m for m in helper.seen if m.get("type") == "mechAsk"), None)
        self.assertEqual(asked["text"], "Run: Remove-Item C:\\Temp -Recurse")
        self.ws.send(json.dumps({"type": "mechAnswer", "id": asked["id"], "allow": False}))
        thread.join(5)
        self.assertFalse(result["ok"])
        self.assertIn("did not allow", result["error"])

        thread, result = self.command({"op": "info"})
        helper.seen.clear()
        while not any(m.get("type") == "mechAsk" for m in helper.seen):
            helper.pump()
        asked = next(m for m in helper.seen if m.get("type") == "mechAsk")
        self.ws.send(json.dumps({"type": "mechAnswer", "id": asked["id"], "allow": True}))
        command = helper.read()
        self.assertEqual(command["op"], "info")
        helper.send({"id": command["id"], "ok": True})
        thread.join(5)
        self.assertTrue(result["ok"])

    def test_end_session_on_the_phone_ends_the_visit_and_changes_the_key(self):
        helper = self.connect()
        helper.read()
        old_key = self.key_of(self.files)
        self.ws.send(json.dumps({"type": "mechEnd"}))
        asked = helper.read()
        self.assertEqual(asked["op"], "end")
        helper.send({"id": asked["id"], "ok": True})
        files = None
        while files is None:
            helper.pump()
            files = next((m["files"] for m in helper.seen if m.get("type") == "mechFiles"), None)
        self.assertNotEqual(self.key_of(files), old_key)
        notes = next((self.home / "visits").iterdir()) / "log.md"
        self.assertIn("End session on the phone", notes.read_text(encoding="utf-8"))
        again = self.connect(stream=2, key=old_key)
        self.assertIn("earlier visit", again.read()["refused"])

    def test_the_friend_closing_the_window_ends_the_visit(self):
        helper = self.connect()
        helper.read()
        helper.send({"event": "closing"})
        files = None
        while files is None:
            helper.pump()
            files = next((m["files"] for m in helper.seen if m.get("type") == "mechFiles"), None)
        self.assertEqual(mechanic_cli.call({"op": "status"}, 5)["connected"], False)

    def test_no_computer_no_command(self):
        answer = mechanic_cli.call({"op": "run", "command": "dir"}, 5)
        self.assertFalse(answer["ok"])
        self.assertIn("No computer is connected", answer["error"])

    def test_a_second_computer_waits_its_turn(self):
        first = self.connect()
        first.read()
        second = self.connect(stream=2, computer="ANOTHER-ONE")
        self.assertIn("Another computer", second.read()["refused"])
        self.assertTrue(mechanic_cli.call({"op": "status"}, 5)["connected"])

    def test_the_same_computer_calling_again_takes_its_own_place(self):
        """The phone went from Wi-Fi to Tailscale: the helper is back before its old connection is noticed as dead."""
        first = self.connect()
        self.assertEqual(first.read(), {"welcome": 1})
        thread, result = self.command({"op": "run", "command": "dir"})
        self.assertEqual(first.read()["op"], "run")  # on its way when the phone changed networks
        again = self.connect(stream=2)
        self.assertEqual(again.read(), {"welcome": 1})
        thread.join(5)
        self.assertFalse(result["ok"])
        self.assertIn("dropped", result["error"])
        thread, result = self.command({"op": "run", "command": "hostname"})
        asked = again.read()
        self.assertEqual(asked["command"], "hostname")
        again.send({"id": asked["id"], "ok": True, "output": "DESKTOP-FRIEND\n", "errors": "", "exit": 0})
        while thread.is_alive():
            again.pump(0.2)
            thread.join(0.05)
        self.assertTrue(result["ok"])
        self.assertEqual(len(list((self.home / "visits").iterdir())), 1)  # the same visit
        notes = next((self.home / "visits").iterdir()) / "log.md"
        self.assertIn("connected again", notes.read_text(encoding="utf-8"))

    def test_a_click_outside_the_last_screenshot_is_not_sent(self):
        """Before 0.46.1 a click outside the screen went to the helper, which clicked nowhere and said "Done"."""
        helper = self.connect()
        helper.read()
        thread, result = self.command({"op": "click", "x": -1, "y": 5})
        thread.join(5)
        self.assertFalse(result["ok"])
        self.assertIn("nothing was clicked", result["error"])
        thread, result = self.command({"op": "shot"})
        asked = helper.read()
        helper.send({"id": asked["id"], "ok": True, "width": 1920, "height": 1080, "left": 0, "top": 0,
                     "png": base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")})
        thread.join(5)
        self.assertTrue(result["ok"], result)
        thread, result = self.command({"op": "click", "x": 5000, "y": 5000})
        thread.join(5)
        self.assertFalse(result["ok"])
        self.assertIn("(it is 1920 × 1080)", result["error"])
        thread, result = self.command({"op": "click", "x": 1919, "y": 1079})  # the last pixel: sent
        asked = helper.read()
        self.assertEqual((asked["op"], asked["x"], asked["y"]), ("click", 1919, 1079))
        helper.send({"id": asked["id"], "ok": True})
        thread.join(5)
        self.assertTrue(result["ok"])

    def test_a_command_with_no_answer_in_time_may_still_run_and_it_says_so(self):
        """The helpers do one command at a time and cannot drop one: when the console stops waiting, Claude is told it
        may still run, so as not to send it again blindly (before 0.46.1 it only said it had no answer)."""
        helper = self.connect()
        helper.read()
        original = mechanic.Session.command  # the real one, with a short wait

        async def quick(session, op, seconds, **fields):
            return await original(session, op, 0.2, **fields)

        with mock.patch.object(mechanic.Session, "command", quick):
            thread, result = self.command({"op": "info"})
            helper.read()  # asked, and never answered
            thread.join(5)
        self.assertFalse(result["ok"])
        self.assertIn("may still run there", result["error"])


class VisitTheWindowsWay(Visit):
    """Every visit again, with the `mechanic` command reaching the console as on Windows (a port with a key, in the
    settings folder), on this computer: until 0.46.1 the command had no way in at all on Windows."""

    def setUp(self):
        for patch in (mock.patch.object(mechanic, "unix_socket", lambda platform=None: False),
                      mock.patch.object(mechanic_cli, "unix_socket", lambda: False)):
            patch.start()
            self.addCleanup(patch.stop)
        super().setUp()
        self.assertFalse((self.folder / mechanic.SOCKET_NAME).exists())
        self.assertTrue((self.folder / mechanic.CLI_FILE).is_file())

    def test_only_this_consoles_key_is_heard_and_the_file_goes_with_the_console(self):
        found = json.loads((self.folder / mechanic.CLI_FILE).read_text(encoding="utf-8"))
        for key in ("not the key", None):
            with socket.create_connection(("127.0.0.1", found["port"]), timeout=5) as connection:
                request = {"op": "status"} if key is None else {"op": "status", "key": key}
                connection.sendall((json.dumps(request) + "\n").encode("utf-8"))
                answer = json.loads(connection.makefile("rb").readline())
            self.assertFalse(answer["ok"])
            self.assertIn("Not this console's key", answer["error"])
        self.assertTrue(mechanic_cli.call({"op": "status"}, 5)["ok"])  # the command brings it
        self.link.shutdown()
        self.assertFalse((self.folder / mechanic.CLI_FILE).exists())


class Pieces(unittest.TestCase):
    def test_a_piece_names_its_stream(self):
        self.assertEqual(stream_piece(piece_message(7, b"abc")), (7, b"abc"))
        self.assertEqual(stream_piece(b'{"upload": "x", "at": 0}\nabc'), (None, b""))

    def test_what_a_command_does_in_a_few_words(self):
        self.assertEqual(describe("click", {"x": 10, "y": 20, "button": "right"}), "Right-click at 10, 20")
        self.assertEqual(describe("click", {"x": 1, "y": 2, "double": True}), "Double-click at 1, 2")
        self.assertEqual(describe("type", {"text": "a  b\nc"}), "Type: a b c")
        self.assertTrue(describe("run", {"command": "x" * 500}).endswith("…"))


class HelpTopic(unittest.TestCase):
    def test_it_says_how_a_visit_goes_with_the_phones_own_words(self):
        from voice_console import help as help_topics
        with tempfile.TemporaryDirectory() as folder:
            text = dict(help_topics.sections(Path(folder)))["Claude Mechanic"]
        self.assertIn(str(mechanic.mechanic_home()), text)  # where its chat is opened
        web = Path(__file__).parents[2] / "phone/app/src/main/assets/web/index.html"
        words = ["Turn on USB tethering", "End session", "Ask me before each command", "File transfer"]
        for word in words:
            self.assertIn(word, text)
        if web.is_file():  # the phone's own words: what the person is told to press is what the phone shows
            page = web.read_text(encoding="utf-8")
            for word in words:
                self.assertIn(word, page)
        self.assertIn(f"{int(mechanic.ASK_SECONDS / 60)} minutes".replace("2 minutes", "two minutes"), text)


class Helper(unittest.TestCase):
    def test_the_helper_is_one_file_windows_reads(self):
        text = helper_text("K" * 43, "f" * 64)
        self.assertNotIn("__MECH_", text)
        self.assertTrue(text.startswith("@echo off\r\n"))
        self.assertNotIn("\n", text.replace("\r\n", ""))  # Windows line endings everywhere
        self.assertEqual(text.count("#MECHANIC-POWERSHELL"), 1)  # what the first lines look for, once
        self.assertTrue(text.isascii())
        self.assertIn("$MechPort = 18766", text)


class Folder(unittest.TestCase):
    def test_the_folder_its_notes_and_the_permission(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "Claude Mechanic"
            prepare_home(home)
            self.assertTrue((home / "visits").is_dir())
            self.assertIn("mechanic shot", (home / "CLAUDE.md").read_text(encoding="utf-8"))
            settings = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(settings["permissions"]["allow"], ["Bash(mechanic:*)"])

    def test_the_person_s_own_files_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "CLAUDE.md").write_text("my own notes\n", encoding="utf-8")
            (home / ".claude").mkdir()
            (home / ".claude" / "settings.json").write_text('{"permissions": {"allow": ["Read"]}, "model": "x"}')
            prepare_home(home)
            self.assertEqual((home / "CLAUDE.md").read_text(encoding="utf-8"), "my own notes\n")
            settings = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(settings, {"permissions": {"allow": ["Read", "Bash(mechanic:*)"]}, "model": "x"})

    def test_an_older_claude_md_of_the_console_s_is_brought_up_to_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "CLAUDE.md").write_text(mechanic.MANAGED + " 0.0.1 -->\nold\n", encoding="utf-8")
            prepare_home(home)
            self.assertIn("mechanic run", (home / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_on_windows_git_bash_and_powershell_both_find_the_command(self):
        """`mechanic` for Claude Code's Git Bash (no path turned into Git's, the arguments straight to Python) and
        mechanic.cmd for PowerShell, in the person's own WindowsApps folder, on their PATH."""
        env = {"LOCALAPPDATA": r"C:\Users\friend\AppData\Local"}
        self.assertEqual(str(mechanic.default_launcher(env, "win32")).replace("\\", "/"),
                         "C:/Users/friend/AppData/Local/Microsoft/WindowsApps/mechanic")
        python = r"C:\Program Files\Voice Console\python\pythonw.exe"
        text = mechanic.launcher_text("win32", python)
        self.assertTrue(text.startswith("#!/bin/sh\n"))
        self.assertIn("export MSYS_NO_PATHCONV=1\n", text)
        self.assertIn("'C:/Program Files/Voice Console/python/python.exe' -I '", text)  # a console of its own
        self.assertIn("mechanic_cli.py' \"$@\"\n", text)
        self.assertNotIn("\\", text)
        cmd = mechanic.cmd_launcher_text("win32", python)
        self.assertIn('"C:\\Program Files\\Voice Console\\python\\python.exe" -I "', cmd)
        self.assertTrue(cmd.endswith('mechanic_cli.py" %*\r\n'))
        self.assertNotIn("\r\r", cmd)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "WindowsApps" / "mechanic"
            mechanic.put_launcher(path, "win32")
            self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["mechanic", "mechanic.cmd"])
            self.assertNotIn(b"\r\n", path.read_bytes())
            self.assertIn(b"\r\n", path.with_name("mechanic.cmd").read_bytes())
        self.assertEqual(mechanic.default_launcher({}, "linux"), Path.home() / ".local" / "bin" / "mechanic")

    def test_the_command_is_put_where_the_shell_finds_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bin" / "mechanic"
            mechanic.put_launcher(path)
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("#!/bin/sh\n"))
            self.assertIn("mechanic_cli.py", text)
            self.assertTrue(os.access(path, os.X_OK))


class Command(unittest.TestCase):
    def test_no_console_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("VOICE_CONSOLE_CONFIG")
            os.environ["VOICE_CONSOLE_CONFIG"] = tmp
            try:
                answer = mechanic_cli.call({"op": "status"}, 2)
            finally:
                if old is None:
                    os.environ.pop("VOICE_CONSOLE_CONFIG", None)
                else:
                    os.environ["VOICE_CONSOLE_CONFIG"] = old
        self.assertFalse(answer["ok"])
        self.assertIn("not running", answer["error"])

    def test_the_requests_it_makes(self):
        args = mechanic_cli.parser().parse_args(["click", "10", "20", "--right", "--double"])
        self.assertEqual(mechanic_cli.request_for(args)[0],
                         {"op": "click", "x": 10, "y": 20, "button": "right", "double": True})
        args = mechanic_cli.parser().parse_args(["run", "Get-Date", "-t", "5"])
        request, seconds = mechanic_cli.request_for(args)
        self.assertEqual(request, {"op": "run", "command": "Get-Date", "timeout": 5})
        self.assertGreater(seconds, 5)


if __name__ == "__main__":
    unittest.main()
