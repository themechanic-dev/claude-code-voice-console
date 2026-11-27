"""The console's own D-Bus client: values written as their signature says and read back the same, messages laid out
as the specification asks, and calls and signals over a made-up bus on a socket pair."""

import socket
import struct
import threading
import sys
import unittest

from voice_console import session_bus
from voice_console.session_bus import (METHOD_CALL, METHOD_RETURN, SIGNAL, Reader, SessionBus, Variant, Writer,
                                       message, parse, split)


class Wire(unittest.TestCase):
    def roundtrip(self, signature, value):
        writer = Writer()
        writer.write(signature, value)
        return Reader(bytes(writer.data)).read(signature)

    def test_values_come_back_as_they_went(self):
        self.assertEqual(self.roundtrip("s", "Héllo"), "Héllo")
        self.assertEqual(self.roundtrip("u", 7), 7)
        self.assertEqual(self.roundtrip("b", True), True)
        self.assertEqual(self.roundtrip("t", 1 << 40), 1 << 40)
        self.assertEqual(self.roundtrip("as", ["a", "bc"]), ["a", "bc"])
        self.assertEqual(self.roundtrip("a{sv}", {"handle_token": Variant("s", "t1"), "n": Variant("u", 3)}),
                         {"handle_token": "t1", "n": 3})
        shortcuts = [("dictate", {"description": Variant("s", "Dictate to Claude")})]
        self.assertEqual(self.roundtrip("a(sa{sv})", shortcuts), [("dictate", {"description": "Dictate to Claude"})])
        self.assertEqual(self.roundtrip("(ou)", ("/a/b", 1)), ("/a/b", 1))
        self.assertEqual(self.roundtrip("a(sa{sv})", []), [])

    def test_alignment_as_the_specification_says(self):
        writer = Writer()
        writer.write("y", 1)
        writer.write("u", 2)  # padded to 4
        writer.write("y", 3)
        writer.write("t", 4)  # padded to 8
        self.assertEqual(bytes(writer.data), b"\x01\0\0\0\x02\0\0\0\x03" + b"\0" * 7 + struct.pack("<Q", 4))
        writer = Writer()
        writer.write("a(yy)", [(1, 2)])  # the array's length counts from its first element, after the padding
        self.assertEqual(bytes(writer.data), b"\x02\0\0\0" + b"\0" * 4 + b"\x01\x02")

    def test_signatures_split_into_complete_types(self):
        self.assertEqual(split("oa(sa{sv})sa{sv}"), ["o", "a(sa{sv})", "s", "a{sv}"])
        self.assertEqual(split(""), [])

    def test_a_message_and_back(self):
        data = message(METHOD_CALL, 5, {session_bus.PATH: "/org/freedesktop/DBus",
                                        session_bus.MEMBER: "AddMatch"}, "s", ("type='signal'",))
        self.assertEqual(len(data[:16]), 16)
        self.assertEqual(data[0:4], b"l\x01\x00\x01")
        kind, flags, serial, fields, body = parse(data)
        self.assertEqual((kind, serial, body), (METHOD_CALL, 5, ("type='signal'",)))
        self.assertEqual(fields[session_bus.MEMBER], "AddMatch")
        self.assertEqual(fields[session_bus.SIGNATURE], "s")


class FakeDaemon:
    """The bus's side of a socket pair: lets the client in, answers Hello and one method, then sends a signal."""

    def __init__(self, sock):
        self.sock = sock
        self.calls = []
        threading.Thread(target=self.serve, daemon=True).start()

    def read_message(self):
        start = self.exactly(16)
        body_length, _, fields_length = struct.unpack_from("<III", start, 4)
        head = 16 + fields_length + (-(16 + fields_length) % 8)
        return parse(start + self.exactly(head - 16 + body_length))

    def exactly(self, count):
        data = b""
        while len(data) < count:
            data += self.sock.recv(count - len(data))
        return data

    def serve(self):
        line = b""
        while not line.endswith(b"\r\n"):
            line += self.sock.recv(1)
        assert line.startswith(b"\0AUTH EXTERNAL ")
        self.sock.sendall(b"OK 0123456789abcdef\r\n")
        line = b""
        while not line.endswith(b"\r\n"):
            line += self.sock.recv(1)
        assert line == b"BEGIN\r\n"
        serial = 100
        while True:
            try:
                kind, _, call_serial, fields, body = self.read_message()
            except (OSError, struct.error):
                return
            self.calls.append((fields.get(session_bus.MEMBER), body))
            serial += 1
            if fields.get(session_bus.MEMBER) == "Hello":
                answer = message(METHOD_RETURN, serial, {session_bus.REPLY_SERIAL: call_serial}, "s", (":1.42",))
            elif fields.get(session_bus.MEMBER) == "Fail":
                answer = message(session_bus.ERROR, serial, {session_bus.REPLY_SERIAL: call_serial,
                                                             session_bus.ERROR_NAME: "org.example.Error"}, "s", ("no",))
            else:
                answer = message(METHOD_RETURN, serial, {session_bus.REPLY_SERIAL: call_serial}, "o", ("/a/request",))
            self.sock.sendall(answer)
            if fields.get(session_bus.MEMBER) == "CreateSession":
                serial += 1
                self.sock.sendall(message(SIGNAL, serial, {session_bus.PATH: "/a/request",
                                                           session_bus.INTERFACE: "org.freedesktop.portal.Request",
                                                           session_bus.MEMBER: "Response"}, "ua{sv}",
                                          (0, {"session_handle": Variant("o", "/a/session")})))


@unittest.skipUnless(sys.platform.startswith("linux"), "the session bus (D-Bus): Linux, where the console uses it")
class Calls(unittest.TestCase):
    def test_calls_wait_for_their_answer_and_signals_reach_the_handlers(self):
        ours, theirs = socket.socketpair()
        daemon = FakeDaemon(theirs)
        original = session_bus._socket_for
        session_bus._socket_for = lambda address: ours
        try:
            bus = SessionBus("unix:path=/nowhere")
        finally:
            session_bus._socket_for = original
        self.assertEqual(bus.unique_name, ":1.42")
        heard, done = [], threading.Event()
        bus.on_signal(lambda *signal: (heard.append(signal), done.set()))
        answer = bus.call("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                          "org.freedesktop.portal.GlobalShortcuts", "CreateSession", "a{sv}",
                          ({"handle_token": Variant("s", "t1")},))
        self.assertEqual(answer, ("/a/request",))
        self.assertTrue(done.wait(3))
        self.assertEqual(heard[0], ("/a/request", "org.freedesktop.portal.Request", "Response",
                                    (0, {"session_handle": "/a/session"})))
        self.assertEqual(daemon.calls[1], ("CreateSession", ({"handle_token": "t1"},)))
        with self.assertRaises(session_bus.BusError):
            bus.call("x.y", "/x", "x.y", "Fail")
        bus.close()


if __name__ == "__main__":
    unittest.main()
