"""The Linux helper of Claude Mechanic: its parts one by one, and the real file, run as a process, through a stand-in for
the phone on the cable, to the real console. Nothing of the desktop is touched: no real screenshot, click or root."""

import base64
import hashlib
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

if sys.platform.startswith("linux"):
    from voice_console import mechanic_helper as helper
from tests.test_mechanic import receive_kind
from tests.test_phone import FakePhone, receive
from voice_console import mechanic_cli
from voice_console.mechanic import LINUX_HELPER_NAME, linux_helper_text, piece_message, stream_piece
from voice_console.phone import PhoneLink

ROUTES = """Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT
wlp2s0\t00000000\t0101A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0
usb0\t00000000\t01A05F0A\t0003\t0\t0\t100\t00000000\t0\t0\t0
usb0\t00A05F0A\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0
"""
WRAP = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("start_claude_mechanic", sys.argv[1])
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)
h.MECH_PORT = int(sys.argv[2])
h.find_phone = lambda *a, **k: ("lo", "127.0.0.1")
h.Root.start = lambda self, say: setattr(self, "refused", "not in a test")
h.take_shot = lambda: sys.modules["base64"].b64decode(sys.argv[3])
sys.modules["__main__"].__file__ = sys.argv[1]
h.__file__ = sys.argv[1]
sys.exit(h.Helper().run())
"""
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 640, 480) + b"\x08\x06\x00\x00\x00" + b"\x00" * 40)


@unittest.skipUnless(sys.platform.startswith("linux"), "the Linux helper")
class Parts(unittest.TestCase):
    def test_the_phone_is_the_gateway_of_the_tethering_adapter(self):
        routes = helper.default_routes(ROUTES)
        self.assertEqual(routes, [("usb0", "10.95.160.1", 100), ("wlp2s0", "192.168.1.1", 600)])  # the metric's order
        drivers = {"usb0": "rndis_host", "wlp2s0": "iwlwifi"}.get
        self.assertEqual(helper.find_phone(routes, lambda name: drivers(name, ""), ""), ("usb0", "10.95.160.1"))
        self.assertIsNone(helper.find_phone(routes[1:], lambda name: drivers(name, ""), ""))  # no cable: no phone
        self.assertEqual(helper.find_phone(routes[1:], lambda name: "", "wlp2s0"), ("wlp2s0", "192.168.1.1"))

    def test_a_character_on_a_us_keyboard(self):
        for char, expected in (("a", (30, False)), ("z", (44, False)), ("1", (2, False)), ("0", (11, False)),
                               ("q", (16, False)), ("m", (50, False)), ("/", (53, False)), ("`", (41, False)),
                               ("A", (30, True)), ("!", (2, True)), ("?", (53, True)), ("~", (41, True)), ("_", (12, True)),
                               ('"', (40, True)), ("|", (43, True)), (" ", (57, False)), ("\n", (28, False))):
            self.assertEqual(helper.char_code(char), expected, char)
        self.assertIsNone(helper.char_code("α"))

    def test_keys_as_sendkeys_writes_them(self):
        self.assertEqual(helper.parse_keys("{ENTER}"), [([], "ENTER")])
        self.assertEqual(helper.parse_keys("^c"), [(["^"], "c")])
        self.assertEqual(helper.parse_keys("%{F4}"), [(["%"], "F4")])
        self.assertEqual(helper.parse_keys("+{TAB}x"), [(["+"], "TAB"), ([], "x")])
        self.assertEqual(helper.parse_keys("^(ac)"), [(["^"], "a"), (["^"], "c")])
        self.assertEqual(helper.parse_keys("{DOWN 2}~"), [([], "DOWN"), ([], "DOWN"), ([], "ENTER")])
        self.assertEqual(helper.parse_keys("{}}"), [([], "}")])
        with self.assertRaises(ValueError):
            helper.parse_keys("{NOSUCHKEY}")
        with self.assertRaises(ValueError):
            helper.parse_keys("{ENTER")

    def test_keys_for_the_kernel_and_for_xdotool(self):
        self.assertEqual(helper.combination_codes(["^"], "c"), [helper.CTRL, 46])
        self.assertEqual(helper.combination_codes(["%"], "F4"), [helper.ALT, 62])
        self.assertEqual(helper.combination_codes([], "A"), [helper.SHIFT, 30])
        self.assertEqual(helper.combination_codes(["+"], "A"), [helper.SHIFT, 30])  # one Shift, not two
        with self.assertRaises(ValueError):
            helper.combination_codes([], "α")
        self.assertEqual(helper.xdotool_key(["^", "+"], "ENTER"), "ctrl+shift+Return")
        self.assertEqual(helper.xdotool_key([], "SUPER"), "super")

    def test_a_picture_tells_its_size(self):
        self.assertEqual(helper.png_size(PNG), (640, 480))
        self.assertIsNone(helper.png_size(b"not a picture"))

    def test_the_root_workers_words_as_a_process_with_no_root(self):
        worker = subprocess.Popen([sys.executable, "-c", helper.ROOT_WORKER], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(worker.wait, 5)  # after the kill: the process is gone, not left running
        self.addCleanup(worker.kill)
        self.addCleanup(worker.stdout.close)
        self.addCleanup(worker.stdin.close)
        self.assertEqual(json.loads(worker.stdout.readline()), {"ready": 1})
        worker.stdin.write(json.dumps({"op": "run", "command": "echo γεια; echo oops >&2; exit 3", "timeout": 10}) + "\n")
        worker.stdin.flush()
        answer = json.loads(worker.stdout.readline())
        self.assertEqual((answer["output"], answer["errors"], answer["exit"]), ("γεια\n", "oops\n", 3))
        worker.stdin.write(json.dumps({"op": "run", "command": "sleep 30", "timeout": 1}) + "\n")
        worker.stdin.flush()
        self.assertTrue(json.loads(worker.stdout.readline())["timedOut"])
        worker.stdin.write(json.dumps({"op": "no such job"}) + "\n")
        worker.stdin.flush()
        self.assertFalse(json.loads(worker.stdout.readline())["ok"])

    def test_the_kernels_device_record_is_the_size_it_expects(self):
        self.assertEqual(struct.calcsize("80s4HI64i64i64i64i"), 1116)  # sizeof(struct uinput_user_dev)
        self.assertEqual(struct.calcsize("@llHHi"), 24)  # sizeof(struct input_event), on 64 bits


GDBUS = """#!/bin/sh
echo "$*" >> "{root}/calls"
case "$*" in
  *PermissionStore.Lookup*)
    if [ -s "{root}/stored" ]; then echo "({{'': ['$(cat "{root}/stored")']}}, <byte 0x00>)"
    else echo "Error: GDBus.Error:org.freedesktop.portal.Error.NotFound: No entry for screenshot" >&2; exit 1; fi ;;
  *SetPermission*) echo yes > "{root}/stored"; echo "()" ;;
  *DeletePermission*) : > "{root}/stored"; echo "()" ;;
  *Screenshot.Screenshot*)
    (head -c 30 "{root}/picture" > "{root}/Pictures/Screenshot.png"; sleep 0.3
     cp "{root}/picture" "{root}/Pictures/Screenshot.png") >/dev/null 2>&1 &
    echo "(objectpath '/org/freedesktop/portal/desktop/request/1_2/x',)" ;;
esac
"""


@unittest.skipUnless(sys.platform.startswith("linux"), "the Linux helper")
class ThePortal(unittest.TestCase):
    """The desktop's portal and its store of permissions, through a stand-in for gdbus that answers as Ubuntu 26.04 was
    measured to: the picture is saved among the person's, and the call's answer does not carry it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "Pictures").mkdir()
        (self.root / "bin").mkdir()
        (self.root / "stored").write_text("")
        self.picture = PNG + b"IEND\xaeB`\x82"
        (self.root / "picture").write_bytes(self.picture)
        tool = self.root / "bin" / "gdbus"
        tool.write_text(GDBUS.format(root=self.root))
        tool.chmod(0o755)
        for patch in (mock.patch.dict(os.environ, {"PATH": f"{self.root / 'bin'}:{os.environ['PATH']}"}),
                      mock.patch.object(helper, "pictures_folder", lambda: str(self.root / "Pictures")),
                      mock.patch.object(helper, "shot_permission", helper.ShotPermission())):
            patch.start()
            self.addCleanup(patch.stop)

    def calls(self):
        path = self.root / "calls"
        return path.read_text() if path.exists() else ""

    def test_no_answer_yet_is_given_for_the_visit_and_taken_back(self):
        said = []
        helper.shot_permission.say = said.append
        self.assertEqual(helper.portal_shot(), self.picture)  # whole: the half-written one was not taken
        self.assertIn("SetPermission screenshot true screenshot  ['yes']", self.calls())
        self.assertEqual((self.root / "stored").read_text().strip(), "yes")
        self.assertIn("allowed for this visit", said[0])
        self.assertEqual(list((self.root / "Pictures").iterdir()), [])  # nothing left among the person's
        helper.shot_permission.restore()
        self.assertIn("DeletePermission screenshot screenshot", self.calls())
        self.assertEqual((self.root / "stored").read_text(), "")

    def test_a_yes_someone_gave_stays(self):
        (self.root / "stored").write_text("yes")
        self.assertEqual(helper.portal_shot(), self.picture)
        helper.shot_permission.restore()
        self.assertNotIn("SetPermission", self.calls())
        self.assertNotIn("DeletePermission", self.calls())

    def test_a_no_someone_gave_stays_and_says_how(self):
        (self.root / "stored").write_text("no")
        with self.assertRaises(RuntimeError) as caught:
            helper.portal_shot()
        self.assertIn("DeletePermission", str(caught.exception))
        self.assertNotIn("Screenshot.Screenshot", self.calls())
        self.assertNotIn("SetPermission", self.calls())

    def test_their_own_picture_of_that_name_is_put_back(self):
        theirs = self.root / "Pictures" / "Screenshot.png"
        theirs.write_bytes(b"theirs")
        self.assertEqual(helper.portal_shot(), self.picture)
        self.assertEqual(theirs.read_bytes(), b"theirs")
        self.assertEqual([path.name for path in (self.root / "Pictures").iterdir()], ["Screenshot.png"])


@unittest.skipUnless(sys.platform.startswith("linux"), "the Linux helper")
class Typing(unittest.TestCase):
    class Worker:
        here = True

        def __init__(self):
            self.sent = []

        def ask(self, request, seconds):
            self.request = request
            self.sent.append(request["combinations"])
            return {"ok": True}

    def setUp(self):
        self.worker = self.Worker()
        self.hands = helper.Hands(self.worker)
        self.hands._xdotool = lambda: False
        sleeping = mock.patch.object(helper.time, "sleep")
        self.sleep = sleeping.start()
        self.addCleanup(sleeping.stop)

    def test_a_letter_no_us_key_has_goes_by_its_number(self):
        self.hands.input_method_awake = True
        with mock.patch.object(helper, "input_method_runs", lambda: True):
            self.hands.type("a\u039a")
        ctrl_shift_u, three, nine, a, space = [29, 42, 22], [4], [10], [30], [57]
        self.assertEqual(self.worker.request["combinations"], [a, ctrl_shift_u, three, nine, a, space])

    def test_the_first_letter_of_a_visit_lets_the_input_method_wake_once(self):
        ctrl_shift_u, three, nine, a, space = [29, 42, 22], [4], [10], [30], [57]
        with mock.patch.object(helper, "input_method_runs", lambda: True):
            self.hands.type("a\u039aa")
            self.assertEqual(self.worker.sent, [[a, ctrl_shift_u, three, nine, a, space], [a]])
            self.sleep.assert_called_once_with(helper.INPUT_METHOD_WAKES)
            self.sleep.reset_mock()
            self.hands.type("\u039a")
        self.sleep.assert_not_called()
        self.assertEqual(self.worker.sent[-1], [ctrl_shift_u, three, nine, a, space])

    def test_with_no_input_method_and_no_clipboard_tool_it_says_so(self):
        with mock.patch.object(helper, "input_method_runs", lambda: False), \
                mock.patch.object(helper.shutil, "which", lambda name: None), self.assertRaises(RuntimeError) as caught:
            self.hands.type("\u039a")
        self.assertIn("wl-copy", str(caught.exception))

    def test_letters_on_the_keys_ask_nothing_of_an_input_method(self):
        with mock.patch.object(helper, "input_method_runs", side_effect=AssertionError):
            self.hands.type("Ab")
        self.assertEqual(self.worker.request["combinations"], [[42, 30], [48]])


class Relay(threading.Thread):
    """Stands for the phone on the cable: what comes on a TCP port goes to the console as a helper's stream, and back."""

    def __init__(self, ws, host="127.0.0.1", port=0):
        super().__init__(daemon=True)
        self.ws, self.stream, self.conn = ws, 0, None
        self.conns: list[socket.socket] = []
        self.server = socket.create_server((host, port))
        self.port = self.server.getsockname()[1]
        self.messages = []
        self.stopping = False

    def run(self):
        threading.Thread(target=self.accepting, daemon=True).start()
        while not self.stopping:
            try:
                raw = self.ws.recv(timeout=0.2)
            except TimeoutError:
                continue
            except Exception:  # noqa: BLE001 — the console's connection closed at the test's end
                return
            if isinstance(raw, bytes):
                stream, data = stream_piece(raw)
                if stream == self.stream and self.conn is not None:
                    try:
                        self.conn.sendall(data)
                    except OSError:
                        pass
                continue
            message = json.loads(raw)
            self.messages.append(message)
            if message.get("type") == "mech" and message.get("op") == "close" and message.get("stream") == self.stream:
                if self.conn is not None:
                    self.conn.close()
                    self.conn = None

    def accepting(self):
        while not self.stopping:
            try:
                self.server.settimeout(0.3)
                conn, _ = self.server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self.stream += 1
            self.conn = conn
            self.conns.append(conn)  # a helper that calls again leaves the one before open: all closed at stop()
            stream = self.stream
            self.ws.send(json.dumps({"type": "mech", "op": "open", "stream": stream}))
            threading.Thread(target=self.upward, args=(conn, stream), daemon=True).start()

    def upward(self, conn, stream):
        while True:
            try:
                data = conn.recv(32 * 1024)
            except OSError:
                data = b""
            if not data:
                try:
                    self.ws.send(json.dumps({"type": "mech", "op": "close", "stream": stream}))
                except Exception:  # noqa: BLE001 — the test is over
                    pass
                return
            self.ws.send(piece_message(stream, data))

    def stop(self):
        self.stopping = True
        self.server.close()
        for conn in self.conns:
            conn.close()


@unittest.skipUnless(sys.platform.startswith("linux"), "the Linux helper")
class WholeVisit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        folder = self.root / "config"
        folder.mkdir()
        (folder / "phone.json").write_text('{"port": 0}')
        self.link = PhoneLink(folder, host="127.0.0.1", inbox=self.root / "inbox", voice=self.root / "phone-voice",
                              open_chat=lambda app_id: True, received_folder=self.root / "Received",
                              mechanic_home=self.root / "Claude Mechanic")
        self.old_config = os.environ.get("VOICE_CONSOLE_CONFIG")
        os.environ["VOICE_CONSOLE_CONFIG"] = str(folder)
        self.assertIsNone(self.link.start())
        fake = FakePhone(self.link.start_pairing(["127.0.0.1"], "desk"))
        self.ws = fake.open()
        self.ws.send(json.dumps({"type": "pair", "secret": fake.secret, "device": "S22"}))
        self.assertEqual(receive(self.ws)["type"], "paired")
        self.fingerprint = fake.fingerprint
        self.files = receive_kind(self.ws, "mechFiles")["files"]
        self.relay = Relay(self.ws)
        self.relay.start()
        self.helpers = []

    def tearDown(self):
        for process in self.helpers:
            if process.poll() is None:
                process.kill()
            process.wait(5)
            process.stdout.close()
        self.relay.stop()
        self.relay.join(timeout=3)
        self.ws.close()
        self.link.shutdown()
        if self.old_config is None:
            os.environ.pop("VOICE_CONSOLE_CONFIG", None)
        else:
            os.environ["VOICE_CONSOLE_CONFIG"] = self.old_config

    def start_helper(self, text=None):
        """The helper's real file, as a process of its own; its home, its lock and its picture are the test's."""
        home = self.root / "home"
        home.mkdir(exist_ok=True)
        path = home / LINUX_HELPER_NAME
        path.write_text(text if text is not None else next(f["text"] for f in self.files
                                                           if f["name"] == LINUX_HELPER_NAME), encoding="utf-8")
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home), "XDG_RUNTIME_DIR": str(home), "LANG": "C.UTF-8"}
        process = subprocess.Popen([sys.executable, "-c", WRAP, str(path), str(self.relay.port),
                                    base64.b64encode(PNG).decode("ascii")], env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, encoding="utf-8")
        self.helpers.append(process)
        return process, path

    def call(self, request, seconds=30):
        return mechanic_cli.call(request, seconds)

    def wait_connected(self):
        deadline = time.time() + 15
        while time.time() < deadline:
            answer = self.call({"op": "status"})
            if answer.get("connected"):
                return answer
            time.sleep(0.1)
        for process in self.helpers:
            process.kill()
        self.fail(f"no computer connected: {answer}; the helper said: {self.helpers[-1].stdout.read()}")

    def test_a_whole_visit(self):
        process, path = self.start_helper()
        status = self.wait_connected()
        self.assertIn("Linux", status.get("system") or json.dumps(status))
        info = self.call({"op": "info"})
        self.assertTrue(info["ok"])
        self.assertFalse(info["admin"])
        self.assertIn("Linux", info["system"])
        self.assertTrue(info["helper"])
        # A command: its output in any language, its errors, its exit code; in the person's home.
        answer = self.call({"op": "run", "command": "pwd; echo Γειά; echo oops >&2; exit 4", "timeout": 20})
        self.assertEqual((answer["output"], answer["errors"], answer["exit"], answer["timedOut"]),
                         (f"{self.root / 'home'}\nΓειά\n", "oops\n", 4, False))
        late = self.call({"op": "run", "command": "sleep 30", "timeout": 1})
        self.assertTrue(late["timedOut"])
        refused = self.call({"op": "run", "command": "id", "root": True, "timeout": 5})
        self.assertFalse(refused["ok"])
        self.assertIn("administrator", refused["error"])
        # A screenshot lands in the visit's folder; hands need administrator rights, and it says so.
        shot = self.call({"op": "shot"})
        self.assertEqual((shot["width"], shot["height"]), (640, 480))
        self.assertEqual(Path(shot["path"]).read_bytes(), PNG)
        os.environ.pop("DISPLAY", None)
        self.assertIn("administrator", self.call({"op": "click", "x": 5, "y": 6, "button": "left"})["error"])
        self.assertIn("administrator", self.call({"op": "type", "text": "hello"})["error"])
        self.assertIn("administrator", self.call({"op": "keys", "keys": "^c"})["error"])
        # A file each way, bigger than one piece.
        data = os.urandom(1_500_000)
        local = self.root / "here.bin"
        local.write_bytes(data)
        remote = self.root / "home" / "sub" / "there.bin"
        self.assertTrue(self.call({"op": "put", "local": str(local), "remote": str(remote)}, 60)["ok"])
        self.assertEqual(remote.read_bytes(), data)
        back = self.root / "back.bin"
        self.assertTrue(self.call({"op": "get", "remote": str(remote), "local": str(back)}, 60)["ok"])
        self.assertEqual(hashlib.sha256(back.read_bytes()).hexdigest(), hashlib.sha256(data).hexdigest())
        # The end: it goes, and takes its file with it.
        self.assertTrue(self.call({"op": "end"})["ok"])
        self.assertEqual(process.wait(timeout=15), 0)
        self.assertFalse(path.exists())
        self.assertFalse(self.call({"op": "status"}).get("connected"))

    def test_a_console_fallen_silent_is_left_and_called_again(self):
        """A cable pulled out leaves the helper's connection open, with nothing more on it: silence is the only sign."""
        text = next(f["text"] for f in self.files if f["name"] == LINUX_HELPER_NAME)
        self.assertIn("SILENCE_SECONDS = 60", text)
        self.start_helper(text.replace("SILENCE_SECONDS = 60", "SILENCE_SECONDS = 1"))
        self.wait_connected()
        deadline = time.time() + 15
        while time.time() < deadline and self.relay.stream < 2:
            time.sleep(0.1)
        self.assertGreaterEqual(self.relay.stream, 2)
        self.wait_connected()

    def test_closing_the_terminal_ends_the_visit(self):
        process, path = self.start_helper()
        self.wait_connected()
        process.send_signal(signal.SIGHUP)
        self.assertEqual(process.wait(timeout=15), 0)
        self.assertFalse(path.exists())
        deadline = time.time() + 10
        while time.time() < deadline and self.call({"op": "status"}).get("connected"):
            time.sleep(0.1)
        self.assertFalse(self.call({"op": "status"}).get("connected"))

    def test_a_helper_from_an_earlier_visit_is_refused_and_says_so(self):
        text = next(f["text"] for f in self.files if f["name"] == LINUX_HELPER_NAME)
        key = text.split('MECH_KEY = "', 1)[1].split('"', 1)[0]
        process, path = self.start_helper(text.replace(key, "K" * len(key)))
        self.assertEqual(process.wait(timeout=20), 0)
        self.assertTrue(path.exists())  # kept: it is no use, but the person sees why
        self.assertFalse(self.call({"op": "status"}).get("connected"))

    def test_it_tells_nothing_to_another_console(self):
        text = next(f["text"] for f in self.files if f["name"] == LINUX_HELPER_NAME)
        process, _ = self.start_helper(text.replace(self.fingerprint, "0" * 64))
        time.sleep(3)
        self.assertFalse(self.call({"op": "status"}).get("connected"))
        self.assertIsNone(process.poll())  # it goes on trying, as it does when a connection drops
        process.send_signal(signal.SIGINT)
        self.assertEqual(process.wait(timeout=15), 0)

    def test_the_file_is_what_the_phone_keeps(self):
        text = linux_helper_text("K" * 43, "f" * 64)
        self.assertNotIn("__MECH_", text)
        self.assertTrue(text.startswith("#!/usr/bin/env python3\n"))
        self.assertNotIn("\r", text)
        self.assertIn('MECH_PIN = "' + "f" * 64 + '"', text)
        self.assertIn('int("18766")', text)
        compile(text, LINUX_HELPER_NAME, "exec")


if __name__ == "__main__":
    unittest.main()
