"""The phone link, with a made-up phone on this computer: the switch, pairing, the keys, what a phone is told, and that
nothing gets in without being paired. Listens on 127.0.0.1 only, on a port the system picks."""

import atexit
import base64
import hashlib
import json
import os
import socket
import ssl
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from voice_console import phone
from voice_console.phone import BAD_PAIRING, NOT_PAIRED, NOT_UNDERSTOOD, PhoneLink

phone.REFUSED_DELAY = 0.05  # refusals wait a moment on purpose; the tests need not
phone.INBOX_POLL = 0.02
phone.VOICE_POLL = 0.02
# A link made without an inbox of its own never reaches the real bridge's folder.
_STATE = tempfile.TemporaryDirectory()
atexit.register(_STATE.cleanup)  # gone with the tests, not left to the interpreter's end
os.environ["VOICE_BRIDGE_STATE"] = _STATE.name
# Nor the person's own Received folder.
_RECEIVED = tempfile.TemporaryDirectory()
atexit.register(_RECEIVED.cleanup)  # gone with the tests, not left to the interpreter's end
os.environ["VOICE_CONSOLE_RECEIVED"] = _RECEIVED.name


class FakePhone:
    """What the phone app will do: trust only the certificate whose fingerprint the QR code gave."""

    def __init__(self, link_text: str):
        query = parse_qs(urlparse(link_text).query)
        self.address = query["a"][0].split(",")[0]
        self.port = int(query["p"][0])
        self.fingerprint = query["f"][0]
        self.secret = query["s"][0]

    def open(self, port: int | None = None):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # the fingerprint below is the check
        ws = connect(f"wss://{self.address}:{port or self.port}/", ssl=context, open_timeout=5, close_timeout=1)
        der = ws.socket.getpeercert(binary_form=True)
        if hashlib.sha256(der).hexdigest() != self.fingerprint:
            ws.close()
            raise AssertionError("not the console's certificate")
        return ws


def recv(ws, timeout=5.0):
    """The next message as it came (text or bytes), Claude Mechanic's own passed over (test_mechanic.py looks at
    those)."""
    while True:
        raw = ws.recv(timeout=timeout)
        if not (isinstance(raw, str) and raw.startswith('{"type": "mech')):
            return raw


def receive(ws, timeout=5.0) -> dict:
    return json.loads(recv(ws, timeout))


class Link(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "config"
        self.now = [1000.0]
        (self.folder).mkdir()
        (self.folder / "phone.json").write_text('{"port": 0}')  # the system picks a free port
        self.inbox = Path(self.tmp.name) / "inbox"
        self.voice = Path(self.tmp.name) / "phone-voice"
        self.opened = []  # the chats a phone opened: never the real Claude app
        self.open_works = True
        self.received = Path(self.tmp.name) / "Received"
        self.link = PhoneLink(self.folder, host="127.0.0.1", clock=lambda: self.now[0], inbox=self.inbox,
                              inbox_seconds=1.0, voice=self.voice,
                              open_chat=lambda app_id: self.opened.append(app_id) or self.open_works,
                              received_folder=self.received)

    def tearDown(self):
        self.link.shutdown()
        self.tmp.cleanup()

    def pair(self, name="Galaxy S22"):
        fake = FakePhone(self.link.start_pairing(["127.0.0.1"], "desk"))
        ws = fake.open()
        ws.send(json.dumps({"type": "pair", "secret": fake.secret, "device": name}))
        answer = receive(ws)
        self.assertEqual(answer["type"], "paired")
        return fake, ws, answer

    def wait_for(self, check, timeout=3.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if check():
                return True
            time.sleep(0.02)
        return check()

    def test_off_by_default_and_nothing_listens(self):
        self.assertFalse(self.link.enabled)
        status = self.link.status()
        self.assertFalse(status.listening)
        self.assertIsNone(status.error)

    def test_the_certificate_is_made_once_and_kept_private(self):
        first = phone.certificate(self.folder)
        second = phone.certificate(self.folder)
        self.assertEqual(first[2], second[2])
        self.assertEqual(len(first[2]), 64)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(first[1].stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.folder.stat().st_mode), 0o700)

    def test_pairing_gives_a_key_that_works_later(self):
        self.assertIsNone(self.link.start())
        self.assertTrue(self.link.enabled)
        status = self.link.status()
        self.assertTrue(status.listening)
        self.assertNotEqual(status.port, 0)
        text = self.link.start_pairing(["127.0.0.1", "100.64.0.7"], "desk")
        query = parse_qs(urlparse(text).query)
        self.assertEqual(urlparse(text).scheme, "voiceconsole")
        self.assertEqual(query["a"], ["127.0.0.1,100.64.0.7"])
        self.assertEqual(query["p"], [str(status.port)])
        self.assertEqual(query["n"], ["desk"])
        self.assertEqual(self.link.status().pairing_left, phone.PAIRING_SECONDS)

        self.link.publish({"onAir": "aaa", "chats": [{"id": "aaa", "title": "Continue MD"}]})
        fake = FakePhone(text)
        with fake.open() as ws:
            ws.send(json.dumps({"type": "pair", "secret": fake.secret, "device": "Galaxy S22\x07"}))
            answer = receive(ws)
            self.assertEqual(answer["type"], "paired")
            state = receive(ws)
            self.assertEqual(state, {"type": "state", "onAir": "aaa", "chats": [{"id": "aaa", "title": "Continue MD"}]})
            self.assertTrue(self.wait_for(lambda: self.link.status().connected == ("Galaxy S22",)))
        status = self.link.status()
        self.assertEqual(status.pairing_left, 0)  # used: gone
        self.assertEqual(status.paired, "Galaxy S22")
        self.assertTrue(self.wait_for(lambda: self.link.status().connected == ()))

        saved = json.loads((self.folder / "phone.json").read_text())
        self.assertEqual(len(saved["devices"]), 1)
        self.assertNotIn(answer["token"], json.dumps(saved))  # only its hash is kept
        self.assertEqual(saved["devices"][0]["tokenHash"], phone.token_hash(answer["token"]))
        self.assertEqual([p.name for p in self.link.phones()], ["Galaxy S22"])

        with fake.open() as ws:  # later: the key, no code
            ws.send(json.dumps({"type": "hello", "deviceId": answer["deviceId"], "token": answer["token"]}))
            self.assertEqual(receive(ws), {"type": "welcome"})
            self.assertEqual(receive(ws)["onAir"], "aaa")
            self.link.publish({"onAir": None, "chats": []})  # a change reaches the phone at once
            self.assertEqual(receive(ws), {"type": "state", "onAir": None, "chats": []})

        # The same code a second time does not work.
        with fake.open() as ws:
            ws.send(json.dumps({"type": "pair", "secret": fake.secret, "device": "Someone else"}))
            with self.assertRaises(ConnectionClosed):
                receive(ws)
            self.assertEqual(ws.close_code, BAD_PAIRING)
        self.assertEqual(len(self.link.phones()), 1)

    def test_a_code_works_only_two_minutes(self):
        self.link.start()
        fake = FakePhone(self.link.start_pairing(["127.0.0.1"], "desk"))
        self.now[0] += phone.PAIRING_SECONDS
        self.assertEqual(self.link.status().pairing_left, 0)
        with fake.open() as ws:
            ws.send(json.dumps({"type": "pair", "secret": fake.secret, "device": "Late"}))
            with self.assertRaises(ConnectionClosed):
                receive(ws)
            self.assertEqual(ws.close_code, BAD_PAIRING)
        self.assertEqual(self.link.phones(), [])

    def test_a_new_code_ends_the_old_one(self):
        self.link.start()
        old = FakePhone(self.link.start_pairing(["127.0.0.1"], "desk"))
        self.link.start_pairing(["127.0.0.1"], "desk")
        with old.open() as ws:
            ws.send(json.dumps({"type": "pair", "secret": old.secret, "device": "Old"}))
            with self.assertRaises(ConnectionClosed):
                receive(ws)

    def test_wrong_keys_and_strangers_are_refused(self):
        self.link.start()
        fake, ws, answer = self.pair()
        ws.close()
        cases = [({"type": "hello", "deviceId": answer["deviceId"], "token": answer["token"] + "x"}, NOT_PAIRED),
                 ({"type": "hello", "deviceId": "nobody", "token": answer["token"]}, NOT_PAIRED),
                 ({"type": "hello"}, NOT_PAIRED),
                 ({"type": "say", "text": "rm -rf"}, NOT_UNDERSTOOD),
                 (["not", "an", "object"], NOT_UNDERSTOOD)]
        for message, code in cases:
            with fake.open() as ws:
                ws.send(json.dumps(message))
                with self.assertRaises(ConnectionClosed):
                    receive(ws)
                self.assertEqual(ws.close_code, code, message)
        with fake.open() as ws:
            ws.send("not json")
            with self.assertRaises(ConnectionClosed):
                receive(ws)
            self.assertEqual(ws.close_code, NOT_UNDERSTOOD)

    def test_a_phone_that_says_nothing_is_closed(self):
        self.link.hello_seconds = 0.2
        self.link.start()
        fake = FakePhone(self.link.start_pairing(["127.0.0.1"], "desk"))
        with fake.open() as ws:
            with self.assertRaises(ConnectionClosed):
                recv(ws, timeout=5)
            self.assertEqual(ws.close_code, NOT_UNDERSTOOD)

    def test_removing_a_phone_closes_it_and_its_key_stops_working(self):
        self.link.start()
        fake, ws, answer = self.pair()
        receive(ws)  # its state
        self.link.remove(answer["deviceId"])
        with self.assertRaises(ConnectionClosed):
            recv(ws, timeout=5)
        self.assertEqual(ws.close_code, NOT_PAIRED)
        self.assertEqual(self.link.phones(), [])
        with fake.open() as again:
            again.send(json.dumps({"type": "hello", "deviceId": answer["deviceId"], "token": answer["token"]}))
            with self.assertRaises(ConnectionClosed):
                receive(again)

    def test_a_phone_that_unpairs_itself_is_forgotten(self):
        self.link.start()
        fake, ws, answer = self.pair()
        receive(ws)  # its state
        ws.send(json.dumps({"type": "something newer"}))  # ignored
        ws.send("not json")  # ignored
        ws.send(json.dumps({"type": "forget"}))
        with self.assertRaises(ConnectionClosed):
            recv(ws, timeout=5)
        self.assertEqual(self.link.phones(), [])

    def test_switching_off_closes_every_phone_and_the_port(self):
        self.link.start()
        fake, ws, answer = self.pair()
        receive(ws)  # its state
        port = self.link.status().port
        self.link.stop()
        with self.assertRaises(ConnectionClosed):
            recv(ws, timeout=5)
        self.assertFalse(self.link.status().listening)
        self.assertFalse(self.link.enabled)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=2).close()
        self.assertFalse(any(t.name == "phone-link" for t in threading.enumerate()))

    def test_the_switch_is_remembered_but_closing_the_console_does_not_change_it(self):
        self.link.start()
        self.link.shutdown()
        self.assertTrue(PhoneLink(self.folder, host="127.0.0.1").enabled)
        self.link.stop()
        self.assertFalse(PhoneLink(self.folder, host="127.0.0.1").enabled)

    def test_a_busy_port_is_said_in_words(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            port = busy.getsockname()[1]
            (self.folder / "phone.json").write_text(json.dumps({"port": port}))
            link = PhoneLink(self.folder, host="127.0.0.1")
            error = link.start()
            self.assertEqual(error, f"Port {port} is already used by another program.")
            self.assertFalse(link.status().listening)
            self.assertEqual(link.status().error, error)
            link.stop()
            self.assertIsNone(link.status().error)

    def test_bad_settings_files_are_ignored(self):
        for text in ("", "[]", '{"devices": "x", "port": "y", "enabled": 1}', '{"devices": [{"id": 3}]}'):
            (self.folder / "phone.json").write_text(text)
            link = PhoneLink(self.folder)
            self.assertFalse(link.enabled)
            self.assertEqual(link.phones(), [])
            self.assertEqual(link.status().port, phone.DEFAULT_PORT)

    # Sends and air changes: what the bridge finds in its inbox, and what the phone hears back

    CHATS = {"onAir": "aaa", "chats": [{"id": "aaa", "title": "Continue MD"}, {"id": "bbb", "title": "Torque"}]}

    def connected_phone(self, state=None):
        self.link.publish(state if state is not None else self.CHATS)
        self.link.start()
        fake, ws, answer = self.pair()
        receive(ws)  # its state
        return ws

    def requests(self) -> list[Path]:
        return sorted(self.inbox.glob("*.json")) if self.inbox.exists() else []

    def wait_for_request(self) -> Path:
        self.assertTrue(self.wait_for(lambda: len(self.requests()) == 1), self.requests())
        return self.requests()[0]

    def test_a_message_is_left_for_the_chat_on_air_and_the_phone_hears_when_a_chat_took_it(self):
        ws = self.connected_phone()
        ws.send(json.dumps({"type": "send", "id": "m1", "text": "  Hello, Claude\n "}))
        path = self.wait_for_request()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"v": 1, "kind": "message", "text": "Hello, Claude"})
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        path.unlink()  # what the bridge does when it takes it
        self.assertEqual(receive(ws), {"type": "done", "id": "m1"})

    def test_picking_a_chat_is_left_for_that_chat(self):
        ws = self.connected_phone()
        ws.send(json.dumps({"type": "air", "id": "a1", "chat": "bbb"}))
        path = self.wait_for_request()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"v": 1, "kind": "air", "chat": "bbb"})
        path.unlink()
        self.assertEqual(receive(ws), {"type": "done", "id": "a1"})

    def test_a_request_no_chat_takes_is_taken_back_and_the_phone_told(self):
        ws = self.connected_phone()
        ws.send(json.dumps({"type": "send", "id": "m1", "text": "hello"}))
        self.wait_for_request()
        answer = receive(ws)
        self.assertEqual(answer, {"type": "failed", "id": "m1", "reason": phone.NOT_TAKEN["message"]})
        self.assertEqual(self.requests(), [])
        ws.send(json.dumps({"type": "air", "id": "a1", "chat": "bbb"}))
        self.assertEqual(receive(ws), {"type": "failed", "id": "a1", "reason": phone.NOT_TAKEN["air"]})
        self.assertEqual(list(self.inbox.iterdir()), [])  # no half-written file either

    def test_requests_are_left_one_at_a_time_in_the_order_they_came(self):
        ws = self.connected_phone()
        ws.send(json.dumps({"type": "air", "id": "a1", "chat": "bbb"}))
        ws.send(json.dumps({"type": "send", "id": "m1", "text": "for Torque"}))
        first = self.wait_for_request()
        time.sleep(0.2)
        self.assertEqual(self.requests(), [first])  # the message waits until a chat took the air change
        self.assertEqual(json.loads(first.read_text())["kind"], "air")
        first.unlink()
        self.assertEqual(receive(ws), {"type": "done", "id": "a1"})
        second = self.wait_for_request()
        self.assertEqual(json.loads(second.read_text())["text"], "for Torque")
        self.assertGreater(second.name, first.name)  # the bridge takes them in name order
        second.unlink()
        self.assertEqual(receive(ws), {"type": "done", "id": "m1"})

    def test_what_cannot_be_done_is_refused_at_once_without_asking_the_chats(self):
        ws = self.connected_phone({"onAir": None, "chats": [{"id": "aaa", "title": "Continue MD"}]})
        cases = [({"type": "send", "id": "1", "text": "hello"}, "No chat is on air on the computer."),
                 ({"type": "send", "id": "2", "text": "   "}, "There is nothing to send."),
                 ({"type": "send", "id": "3"}, "There is nothing to send."),
                 ({"type": "send", "id": "4", "text": "x" * (phone.MAX_TEXT + 1)}, "The message is too long"),
                 ({"type": "air", "id": "5", "chat": "zzz"}, "That chat is not running on the computer any more."),
                 ({"type": "air", "id": "6", "chat": ["aaa"]}, "That chat is not running")]
        for message, start in cases:
            ws.send(json.dumps(message))
            answer = receive(ws)
            self.assertEqual((answer["type"], answer["id"]), ("failed", message["id"]), message)
            self.assertTrue(answer["reason"].startswith(start), answer)
        ws.send(json.dumps({"type": "send", "id": 7, "text": "hello"}))  # an id that is not text: no answer
        ws.send(json.dumps({"type": "send", "id": "x" * 65, "text": "hello"}))  # too long an id: none either
        ws.send(json.dumps({"type": "air", "id": "8", "chat": "aaa"}))  # a running chat: left for it, nobody took it
        self.assertEqual(receive(ws), {"type": "failed", "id": "8", "reason": phone.NOT_TAKEN["air"]})

    def test_a_chat_that_is_not_running_is_opened_in_the_claude_app(self):
        state = dict(self.CHATS, projects=[
            {"name": "Voice", "hint": "", "chats": [{"id": "aaa", "app": "local_a1", "running": True},
                                                    {"id": None, "app": "local_a2", "running": False}]},
            {"name": "Server", "hint": "", "chats": [{"id": None, "app": "local_b1", "running": False}]}])
        ws = self.connected_phone(state)
        ws.send(json.dumps({"type": "open", "id": "o1", "chat": "local_b1"}))
        self.assertEqual(receive(ws), {"type": "done", "id": "o1"})
        self.assertEqual(self.opened, ["local_b1"])
        self.assertEqual(self.requests(), [])  # not through the bridge: no chat runs there to take it
        for number, chat in enumerate(("local_zz", "../x", ["local_a2"], None, "local_" + "a" * 65)):
            ws.send(json.dumps({"type": "open", "id": f"bad{number}", "chat": chat}))
            answer = receive(ws)
            self.assertEqual((answer["type"], answer["id"]), ("failed", f"bad{number}"), chat)
            self.assertTrue(answer["reason"].startswith("That chat is not in the Claude app"), answer)
        self.open_works = False
        ws.send(json.dumps({"type": "open", "id": "o2", "chat": "local_a2"}))
        self.assertEqual(receive(ws), {"type": "failed", "id": "o2",
                                       "reason": "The computer could not open the Claude app."})
        self.assertEqual(self.opened, ["local_b1", "local_a2"])

    def test_talking_into_the_phone_silences_claudes_voice(self):
        ws = self.connected_phone()
        stop = self.inbox.parent / "speak" / "STOP"
        self.assertFalse(stop.exists())
        ws.send(json.dumps({"type": "silence"}))
        self.assertTrue(self.wait_for(stop.exists))  # what the voice (voice/mouth.cjs) stops for

    def test_a_phones_full_screen_gets_what_is_said_and_how_the_voices_sound(self):
        ws = self.connected_phone()
        self.link.said("Not shown: no full screen is open.", 900)
        self.link.live(0.5, 0.0)
        self.link.live(0.5, 0.0)
        with self.assertRaises(TimeoutError):
            receive(ws, timeout=0.3)
        ws.send(json.dumps({"type": "stage", "on": True}))
        self.assertTrue(self.wait_for(self.link.staged))
        self.link.said("Good evening.", 1200)
        self.assertEqual(receive(ws), {"type": "said", "text": "Good evening.", "ms": 1200})
        # Twenty steps a second here, ten a second to the phone: the louder of each two.
        self.link.live(0.2, 0.0)
        self.link.live(0.6, 0.1)
        self.assertEqual(receive(ws), {"type": "live", "claude": 0.6, "you": 0.1})
        self.link.live(0.0, 0.0)
        self.link.live(0.0, 0.0)
        self.assertEqual(receive(ws), {"type": "live", "claude": 0.0, "you": 0.0})  # once more when both fall silent
        self.link.live(0.0, 0.0)
        self.link.live(0.0, 0.0)
        with self.assertRaises(TimeoutError):
            receive(ws, timeout=0.3)  # and then nothing while it stays silent
        ws.send(json.dumps({"type": "stage", "on": False}))
        self.assertTrue(self.wait_for(lambda: not self.link.staged()))

    def test_a_phone_showing_a_conversation_gets_how_the_voices_sound_for_its_bar(self):
        ws = self.connected_phone()
        ws.send(json.dumps({"type": "voices", "on": True}))
        self.assertTrue(self.wait_for(lambda: self.link._voiced_count == 1))
        self.assertFalse(self.link.staged())  # not a full screen: no subtitles
        self.link.said("Not for a conversation.", 900)
        self.link.live(0.1, 0.7)
        self.link.live(0.0, 0.3)
        self.assertEqual(receive(ws), {"type": "live", "claude": 0.1, "you": 0.7})
        ws.send(json.dumps({"type": "voices", "on": False}))
        self.assertTrue(self.wait_for(lambda: self.link._voiced_count == 0))
        self.link.live(0.0, 0.0)
        self.link.live(0.0, 0.0)  # the silence after a voice: no longer for it
        self.link.live(0.5, 0.0)
        self.link.live(0.5, 0.0)
        with self.assertRaises(TimeoutError):
            receive(ws, timeout=0.3)
        ws.send(json.dumps({"type": "voices", "on": True}))
        self.assertTrue(self.wait_for(lambda: self.link._voiced_count == 1))
        ws.close()  # a phone gone is no longer sent to
        self.assertTrue(self.wait_for(lambda: self.link._voiced_count == 0))

    def test_a_phone_watching_a_chat_gets_its_last_messages_then_each_new_one(self):
        old_root, old_poll = os.environ.get("CLAUDE_CONFIG_DIR"), phone.FOLLOW_POLL
        claude = Path(self.tmp.name) / "claude"
        (claude / "projects" / "-p-Voice").mkdir(parents=True)
        path = claude / "projects" / "-p-Voice" / "cli-1.jsonl"

        def said(kind, text, uuid):
            content = text if kind == "user" else [{"type": "text", "text": text}]
            return json.dumps({"type": kind, "uuid": uuid, "message": {"content": content}}) + "\n"

        path.write_text(said("user", "Hello", "u1") + said("assistant", "Good evening", "a1"), encoding="utf-8")
        os.environ["CLAUDE_CONFIG_DIR"] = str(claude)
        phone.FOLLOW_POLL = 0.05
        try:
            self.link.set_sessions({"local_a1": "cli-1", "running-2": "cli-2"})
            ws = self.connected_phone()
            ws.send(json.dumps({"type": "watch", "chat": "local_a1"}))
            first = receive(ws)
            self.assertEqual((first["type"], first["chat"], first["replace"]), ("messages", "local_a1", True))
            self.assertEqual([(m["who"], m["text"]) for m in first["items"]], [("you", "Hello"), ("claude", "Good evening")])
            with open(path, "a", encoding="utf-8") as file:
                file.write(said("assistant", "New message", "a2"))
            added = receive(ws)
            self.assertEqual((added["chat"], added["replace"], [m["text"] for m in added["items"]]),
                             ("local_a1", False, ["New message"]))
            # A chat whose transcript is not there, or one the console never listed: no messages, nothing followed.
            for key in ("running-2", "local_zz", 5):
                ws.send(json.dumps({"type": "watch", "chat": key}))
                answer = receive(ws)
                self.assertEqual((answer["type"], answer["items"], answer["replace"]), ("messages", [], True), key)
            with open(path, "a", encoding="utf-8") as file:
                file.write(said("assistant", "not for this phone now", "a3"))
            ws.send(json.dumps({"type": "unwatch"}))
            with self.assertRaises(TimeoutError):
                receive(ws, timeout=0.4)
        finally:
            phone.FOLLOW_POLL = old_poll
            if old_root is None:
                os.environ.pop("CLAUDE_CONFIG_DIR", None)
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = old_root

    def test_a_phone_gets_the_pictures_of_the_conversation_it_was_shown_and_no_other_file(self):
        from PySide6.QtGui import QColor, QImage
        old_root = os.environ.get("CLAUDE_CONFIG_DIR")
        claude = Path(self.tmp.name) / "claude"
        (claude / "projects" / "-p-Voice").mkdir(parents=True)
        picture = Path(self.tmp.name) / "big.png"
        image = QImage(3200, 1000, QImage.Format.Format_RGB32)
        image.fill(QColor("orange"))
        image.save(str(picture))
        secret = Path(self.tmp.name) / "secret.png"
        image.save(str(secret))
        sent = {"type": "assistant", "uuid": "a1", "message": {"content": [{"type": "tool_use", "name": "SendUserFile",
                "input": {"files": [str(picture), str(Path(self.tmp.name) / "gone.png")], "caption": "Look"}}]}}
        (claude / "projects" / "-p-Voice" / "cli-1.jsonl").write_text(json.dumps(sent) + "\n", encoding="utf-8")
        os.environ["CLAUDE_CONFIG_DIR"] = str(claude)
        try:
            self.link.set_sessions({"local_a1": "cli-1"})
            ws = self.connected_phone()
            ws.send(json.dumps({"type": "watch", "chat": "local_a1"}))
            message = receive(ws)["items"][0]
            self.assertEqual(message["text"], "Look")
            shown, gone = message["attachments"]
            self.assertEqual((shown["name"], shown["picture"], shown["missing"]), ("big.png", True, False))
            self.assertTrue(gone["missing"])
            ws.send(json.dumps({"type": "picture", "id": shown["id"]}))
            answer = receive(ws)
            self.assertEqual((answer["type"], answer["id"], answer["media"]), ("picture", shown["id"], "image/jpeg"))
            back = QImage()
            back.loadFromData(base64.b64decode(answer["data"]))
            self.assertEqual((back.width(), back.height()), (1600, 500))  # no longer than a phone's screen
            ws.send(json.dumps({"type": "picture", "id": gone["id"]}))
            self.assertEqual(receive(ws), {"type": "picture", "id": gone["id"], "missing": True})
            # Anything else on this computer: not shown to the phone, so not asked for, so not answered.
            from voice_console.transcript import _sent
            ws.send(json.dumps({"type": "picture", "id": _sent(str(secret)).id}))
            with self.assertRaises(TimeoutError):
                receive(ws, timeout=0.4)
        finally:
            if old_root is None:
                os.environ.pop("CLAUDE_CONFIG_DIR", None)
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = old_root

    # Files sent with a message

    @staticmethod
    def piece(upload_id, at, data) -> bytes:
        return json.dumps({"upload": upload_id, "at": at}).encode("utf-8") + b"\n" + data

    def upload(self, ws, upload_id, name, data, size=None, piece=1000):
        """Sends a file as the phone app does, a little ahead of the answers; the console's last answer."""
        ws.send(json.dumps({"type": "upload", "id": upload_id, "name": name, "size": size or len(data)}))
        answer = receive(ws)
        if answer["type"] != "upload":
            return answer
        here = answer["received"]
        while True:
            ws.send(self.piece(upload_id, here, data[here:here + piece]))
            answer = receive(ws)
            if answer["type"] != "uploading":
                return answer
            here = answer["received"]

    def test_a_file_comes_in_pieces_and_the_message_names_it_for_claude(self):
        ws = self.connected_phone()
        data = os.urandom(5000)
        self.assertEqual(self.upload(ws, "f1", "IMG_1234.jpg", data), {"type": "uploaded", "id": "f1"})
        kept = next(self.received.glob("*/IMG_1234.jpg"))
        self.assertEqual(kept.read_bytes(), data)
        ws.send(json.dumps({"type": "send", "id": "m1", "text": " What do you see? ", "files": ["f1"]}))
        path = self.wait_for_request()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"v": 1, "kind": "message", "text": f"What do you see?\n\n[Attached: {kept}]"})
        path.unlink()
        self.assertEqual(receive(ws), {"type": "done", "id": "m1"})
        # Files alone are a message too.
        self.assertEqual(self.upload(ws, "f2", "notes.pdf", b"%PDF")["type"], "uploaded")
        ws.send(json.dumps({"type": "send", "id": "m2", "text": "", "files": ["f2"]}))
        path = self.wait_for_request()
        self.assertEqual(json.loads(path.read_text())["text"], f"[Attached: {kept.parent / 'notes.pdf'}]")
        path.unlink()
        self.assertEqual(receive(ws), {"type": "done", "id": "m2"})

    def test_pieces_sent_ahead_of_the_answers_are_kept_in_order(self):
        ws = self.connected_phone()
        data = os.urandom(phone.MAX_MESSAGE * 3)
        piece = 60 * 1024  # as the phone app sends them, its line of JSON included under the 64 KB a message may be
        ws.send(json.dumps({"type": "upload", "id": "f1", "name": "video.mp4", "size": len(data)}))
        self.assertEqual(receive(ws), {"type": "upload", "id": "f1", "received": 0})
        starts = list(range(0, len(data), piece))
        for at in starts:
            ws.send(self.piece("f1", at, data[at:at + piece]))
        answers = [receive(ws) for _ in starts]
        self.assertEqual([a["received"] for a in answers[:-1]], starts[1:])
        self.assertEqual(answers[-1], {"type": "uploaded", "id": "f1"})
        self.assertEqual(next(self.received.glob("*/video.mp4")).read_bytes(), data)

    def test_a_file_goes_on_where_it_was_after_the_connection_dropped(self):
        self.link.publish(self.CHATS)
        self.link.start()
        fake, ws, answer = self.pair()
        receive(ws)
        data = os.urandom(3000)
        ws.send(json.dumps({"type": "upload", "id": "f1", "name": "big.mp4", "size": len(data)}))
        self.assertEqual(receive(ws), {"type": "upload", "id": "f1", "received": 0})
        ws.send(self.piece("f1", 0, data[:1200]))
        self.assertEqual(receive(ws), {"type": "uploading", "id": "f1", "received": 1200})
        ws.send(self.piece("f1", 600, data[600:1200]))  # not following on: not kept, and the phone hears so
        self.assertEqual(receive(ws), {"type": "uploading", "id": "f1", "received": 1200})
        ws.close()
        ws = fake.open()
        ws.send(json.dumps({"type": "hello", "deviceId": answer["deviceId"], "token": answer["token"]}))
        self.assertEqual(receive(ws)["type"], "welcome")
        receive(ws)  # its state
        self.assertEqual(self.upload(ws, "f1", "big.mp4", data), {"type": "uploaded", "id": "f1"})
        self.assertEqual(next(self.received.glob("*/big.mp4")).read_bytes(), data)
        # Asked again (the answer was missed): it is here.
        ws.send(json.dumps({"type": "upload", "id": "f1", "name": "big.mp4", "size": len(data)}))
        self.assertEqual(receive(ws), {"type": "uploaded", "id": "f1"})

    def test_what_cannot_be_sent_with_files_is_said(self):
        ws = self.connected_phone()
        ws.send(json.dumps({"type": "send", "id": "m1", "text": "Look", "files": ["never-sent"]}))
        self.assertEqual(receive(ws), {"type": "failed", "id": "m1",
                                       "reason": "A file did not reach the computer. Send it again."})
        ws.send(json.dumps({"type": "send", "id": "m2", "text": "", "files": []}))
        self.assertEqual(receive(ws)["reason"], "There is nothing to send.")
        self.assertEqual(self.upload(ws, "f1", "huge.iso", b"", size=101 << 20),
                         {"type": "uploadFailed", "id": "f1", "reason": "The file is too large: 100 MB at most."})
        self.assertEqual(self.upload(ws, "../f", "x", b"abc"),
                         {"type": "uploadFailed", "id": "../f", "reason": "The file could not be named."})
        # A piece not understood, or of a file not begun: nothing kept.
        ws.send(b"no header at all")
        ws.send(self.piece("zzz", 0, b"abc"))
        self.assertEqual(receive(ws), {"type": "uploadFailed", "id": "zzz",
                                       "reason": "The computer has no such file on its way. Send it again."})
        # A file let go of before it was whole is removed.
        ws.send(json.dumps({"type": "upload", "id": "f2", "name": "a", "size": 10}))
        receive(ws)
        ws.send(self.piece("f2", 0, b"12345"))
        receive(ws)
        ws.send(json.dumps({"type": "cancelUpload", "id": "f2"}))
        self.assertTrue(self.wait_for(lambda: not any((self.received / ".incoming").iterdir())))
        self.assertEqual(self.requests(), [])

    def test_a_phone_gets_a_file_it_was_shown_whole_and_no_other(self):
        old_root = os.environ.get("CLAUDE_CONFIG_DIR")
        claude = Path(self.tmp.name) / "claude"
        (claude / "projects" / "-p-Voice").mkdir(parents=True)
        report = Path(self.tmp.name) / "Résumé.pdf"
        data = os.urandom(phone.DOWNLOAD_PIECE * 2 + 1000)
        report.write_bytes(data)
        secret = Path(self.tmp.name) / "secret.txt"
        secret.write_text("no")
        lines = [{"type": "assistant", "uuid": "a1", "message": {"content": [{"type": "tool_use", "name": "SendUserFile",
                  "input": {"files": [str(report), str(Path(self.tmp.name) / "gone.zip")]}}]}},
                 {"type": "user", "uuid": "u1", "message": {"content": [{"type": "image", "source": {
                  "type": "base64", "media_type": "image/png", "data": base64.b64encode(b"\x89PNG-pasted").decode()}}]}}]
        (claude / "projects" / "-p-Voice" / "cli-1.jsonl").write_text(
            "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        os.environ["CLAUDE_CONFIG_DIR"] = str(claude)
        try:
            self.link.set_sessions({"local_a1": "cli-1"})
            ws = self.connected_phone()
            ws.send(json.dumps({"type": "watch", "chat": "local_a1"}))
            sent, pasted = receive(ws)["items"]
            shown, gone = sent["attachments"]
            ws.send(json.dumps({"type": "download", "id": shown["id"]}))
            self.assertEqual(receive(ws), {"type": "download", "id": shown["id"], "name": "Résumé.pdf",
                                           "size": len(data), "media": "application/pdf"})
            got = b""
            while True:
                message = recv(ws, timeout=5)
                if isinstance(message, str):
                    break
                header, piece = message.split(b"\n", 1)
                self.assertEqual(json.loads(header), {"download": shown["id"], "at": len(got)})
                got += piece
            self.assertEqual(json.loads(message), {"type": "downloaded", "id": shown["id"]})
            self.assertEqual(got, data)
            # A pasted picture, named by its kind.
            ws.send(json.dumps({"type": "download", "id": pasted["attachments"][0]["id"]}))
            self.assertEqual(receive(ws)["name"], "Picture.png")
            self.assertEqual(recv(ws, timeout=5).split(b"\n", 1)[1], b"\x89PNG-pasted")
            self.assertEqual(receive(ws)["type"], "downloaded")
            # Gone from the computer: said. Never shown to the phone: not answered at all.
            ws.send(json.dumps({"type": "download", "id": gone["id"]}))
            self.assertEqual(receive(ws), {"type": "downloadFailed", "id": gone["id"],
                                           "reason": "It is not on the computer any more."})
            from voice_console.transcript import _sent
            ws.send(json.dumps({"type": "download", "id": _sent(str(secret)).id}))
            with self.assertRaises(TimeoutError):
                receive(ws, timeout=0.4)
        finally:
            if old_root is None:
                os.environ.pop("CLAUDE_CONFIG_DIR", None)
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = old_root

    def test_too_many_at_once_are_refused(self):
        self.link.inbox_seconds = 5.0
        ws = self.connected_phone()
        for number in range(phone.WAITING_REQUESTS + 2):  # one is being handed over, the rest wait their turn
            ws.send(json.dumps({"type": "send", "id": str(number), "text": "hello"}))
        answer = receive(ws)
        self.assertEqual((answer["type"], answer["id"]), ("failed", str(phone.WAITING_REQUESTS + 1)))
        self.assertTrue(answer["reason"].startswith("Too many at once"))

    def test_switching_off_takes_back_a_request_no_chat_took_yet(self):
        self.link.inbox_seconds = 30.0
        ws = self.connected_phone()
        ws.send(json.dumps({"type": "send", "id": "m1", "text": "hello"}))
        self.wait_for_request()
        self.link.stop()
        self.assertEqual(self.requests(), [])

    def test_requests_an_earlier_console_left_behind_are_cleared(self):
        self.inbox.mkdir()
        (self.inbox / "1700000000000-000001.json").write_text('{"v": 1, "kind": "message", "text": "old"}')
        (self.inbox / "1700000000000-000002.json.tmp").write_text("{")
        (self.inbox / "notes.txt").write_text("not ours")
        self.link.start()
        self.assertTrue(self.wait_for(lambda: sorted(p.name for p in self.inbox.iterdir()) == ["notes.txt"]))

    def test_a_link_made_without_an_inbox_uses_the_bridges_state_folder(self):
        self.assertEqual(PhoneLink(self.folder).inbox, Path(_STATE.name) / "inbox")

    # Claude's voice: the clips the mouth leaves for the phone

    def leave_clip(self, name: str, text: str) -> bytes:
        self.voice.mkdir(exist_ok=True)
        data = json.dumps({"v": 1, "text": text, "at": 1}, ensure_ascii=False).encode() + b"\n" + b"ID3" + name.encode()
        temporary = self.voice / f"{name}.tmp"
        temporary.write_bytes(data)
        os.replace(temporary, self.voice / f"{name}.clip")
        return data

    def leftover(self) -> list[str]:
        return sorted(p.name for p in self.voice.iterdir()) if self.voice.exists() else []

    def test_claudes_voice_reaches_the_phone_in_order_and_is_removed_once_sent(self):
        ws = self.connected_phone()
        first = self.leave_clip("1793429000100-42-000001", "Good morning.")
        second = self.leave_clip("1793429000200-42-000002", "How are you?")
        self.assertEqual(recv(ws, timeout=5), first)
        self.assertEqual(recv(ws, timeout=5), second)
        self.assertTrue(self.wait_for(lambda: self.leftover() == []))

    def test_a_stop_reaches_the_phone_at_once(self):
        ws = self.connected_phone()
        self.voice.mkdir()
        (self.voice / "1793429000300-42-000003.stop").write_bytes(b"")
        self.assertEqual(receive(ws), {"type": "voiceStop"})
        self.assertTrue(self.wait_for(lambda: self.leftover() == []))

    def test_a_finish_reaches_the_phone_at_once(self):
        ws = self.connected_phone()
        self.voice.mkdir()
        (self.voice / "1793429000300-42-000003.finish").write_bytes(b"")
        self.assertEqual(receive(ws), {"type": "voiceFinish"})
        self.assertTrue(self.wait_for(lambda: self.leftover() == []))

    def test_the_voice_waits_for_a_phone_that_is_away(self):
        self.link.publish(self.CHATS)
        self.link.start()
        data = self.leave_clip("1793429000100-42-000001", "Are you there?")
        time.sleep(0.3)
        self.assertEqual(self.leftover(), ["1793429000100-42-000001.clip"])
        fake, ws, answer = self.pair()
        heard = [recv(ws, timeout=5), recv(ws, timeout=5)]  # its state and the clip, whichever comes first
        self.assertIn(data, heard)
        self.assertTrue(any(isinstance(m, str) and json.loads(m)["type"] == "state" for m in heard))
        self.assertTrue(self.wait_for(lambda: self.leftover() == []))

    def test_a_stop_while_no_phone_is_connected_drops_the_voice_waiting_for_one(self):
        self.link.start()
        self.leave_clip("1793429000100-42-000001", "Forgotten.")
        (self.voice / "1793429000200-42-000002.stop").write_bytes(b"")
        self.assertTrue(self.wait_for(lambda: self.leftover() == []))
        fake, ws, answer = self.pair()
        receive(ws)  # its state, and nothing more
        with self.assertRaises(TimeoutError):
            recv(ws, timeout=0.3)

    def test_the_phone_is_told_where_claudes_voice_is_heard(self):
        ws = self.connected_phone({**self.CHATS, "voice": "phone"})
        self.link.publish({**self.CHATS, "voice": "computer"})
        self.assertEqual(receive(ws)["voice"], "computer")

    def test_a_link_made_without_a_voice_folder_uses_the_bridges_state_folder(self):
        self.assertEqual(PhoneLink(self.folder).voice, Path(_STATE.name) / "phone-voice")

    def test_a_phone_is_told_where_the_computer_is_on_connecting_and_when_it_changes(self):
        self.link.set_addresses(["192.168.1.10"])
        ws = self.connected_phone()
        port = self.link.status().port
        self.assertEqual(receive(ws), {"type": "addresses", "addresses": ["192.168.1.10"], "port": port})
        self.link.set_addresses(["192.168.1.10"])  # the same: nothing new to say
        self.link.set_addresses(["192.168.1.10", "100.101.102.103"])  # Tailscale came up
        self.assertEqual(receive(ws), {"type": "addresses", "addresses": ["192.168.1.10", "100.101.102.103"],
                                       "port": port})

    def test_a_phone_letting_claude_work_on_it_has_its_port_looked_after_only_from_home(self):
        homes = []

        class Keeper:
            def phone_at_home(self, address):
                homes.append(address)

        self.link.port_keeper = Keeper()
        ws = self.connected_phone()
        ws.send(json.dumps({"type": "remote", "on": True}))
        ws.send(json.dumps({"type": "remote", "on": False}))
        time.sleep(0.2)
        self.assertEqual(homes, [])  # the test's phone is this computer (127.0.0.1), not a home-network address
        original = phone.at_home
        phone.at_home = lambda address: True
        try:
            ws.send(json.dumps({"type": "remote", "on": True}))
            self.assertTrue(self.wait_for(lambda: homes == ["127.0.0.1"]))
            ws.send(json.dumps({"type": "remote", "on": False}))
            time.sleep(0.2)
            self.assertEqual(homes, ["127.0.0.1"])  # switched off: nothing to keep open
        finally:
            phone.at_home = original

    def test_names(self):
        self.assertEqual(phone.clean_name("  Galaxy\nS22\x00 "), "GalaxyS22")
        self.assertEqual(phone.clean_name(None), "Phone")
        self.assertEqual(len(phone.clean_name("x" * 100)), phone.NAME_LENGTH)


if __name__ == "__main__":
    unittest.main()
