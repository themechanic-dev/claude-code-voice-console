"""A small D-Bus client of the console's own, for the desktop portal's global shortcuts on Linux (shortcut.py): it
connects to the session bus, calls methods and hears signals; only what that needs, and nothing to install. The
console's Qt speaks D-Bus too, but cannot write an array of structures from Python, which the portal asks for
(measured 2026-11-01). No Qt here.

Values go out as their signature says: a dict for a{..}, a list for a.., a tuple for (..), a Variant for v; they come
back the same way, a variant as its bare value. Little- and big-endian messages are read; ours are little-endian."""

from __future__ import annotations

import os
import socket
import struct
import threading

METHOD_CALL, METHOD_RETURN, ERROR, SIGNAL = 1, 2, 3, 4
NO_REPLY_EXPECTED = 0x1
PATH, INTERFACE, MEMBER, ERROR_NAME, REPLY_SERIAL, DESTINATION, SENDER, SIGNATURE = 1, 2, 3, 4, 5, 6, 7, 8
FIELD_SIGNATURE = {PATH: "o", INTERFACE: "s", MEMBER: "s", ERROR_NAME: "s", REPLY_SERIAL: "u", DESTINATION: "s",
                   SENDER: "s", SIGNATURE: "g"}
ALIGN = {"y": 1, "b": 4, "n": 2, "q": 2, "i": 4, "u": 4, "x": 8, "t": 8, "d": 8, "h": 4, "s": 4, "o": 4, "g": 1,
         "a": 4, "(": 8, "{": 8, "v": 1}
FIXED = {"n": "h", "q": "H", "i": "i", "u": "I", "h": "I", "x": "q", "t": "Q", "d": "d"}
CALL_SECONDS = 10.0
MAX_MESSAGE = 1 << 26


class BusError(Exception):
    """The bus or the other side said no: its error name and message."""


class Variant:
    """A value with its own signature, for a v."""
    __slots__ = ("signature", "value")

    def __init__(self, signature: str, value):
        self.signature, self.value = signature, value

    def __repr__(self) -> str:
        return f"Variant({self.signature!r}, {self.value!r})"


def _type_end(signature: str, start: int) -> int:
    """Where the complete type that starts at `start` ends (one past it)."""
    first = signature[start]
    if first == "a":
        return _type_end(signature, start + 1)
    if first in "({":
        closing = ")" if first == "(" else "}"
        at = start + 1
        while signature[at] != closing:
            at = _type_end(signature, at)
        return at + 1
    return start + 1


def split(signature: str) -> list[str]:
    """A signature's complete types, in order."""
    types, at = [], 0
    while at < len(signature):
        end = _type_end(signature, at)
        types.append(signature[at:end])
        at = end
    return types


class Writer:
    def __init__(self):
        self.data = bytearray()

    def pad(self, alignment: int) -> None:
        self.data += b"\0" * (-len(self.data) % alignment)

    def write(self, signature: str, value) -> None:
        kind = signature[0]
        if kind == "y":
            self.data.append(value)
        elif kind == "b":
            self.write("u", 1 if value else 0)
        elif kind in FIXED:
            self.pad(ALIGN[kind])
            self.data += struct.pack("<" + FIXED[kind], value)
        elif kind in "so":
            encoded = value.encode("utf-8")
            self.write("u", len(encoded))
            self.data += encoded + b"\0"
        elif kind == "g":
            encoded = value.encode("ascii")
            self.data.append(len(encoded))
            self.data += encoded + b"\0"
        elif kind == "v":
            self.write("g", value.signature)
            self.write(value.signature, value.value)
        elif kind == "a":
            element = signature[1:]
            self.pad(4)
            at = len(self.data)
            self.data += b"\0\0\0\0"
            self.pad(ALIGN[element[0]])
            start = len(self.data)
            if element[0] == "{":
                key, item = split(element[1:-1])
                for k, v in value.items():
                    self.pad(8)
                    self.write(key, k)
                    self.write(item, v)
            else:
                for item in value:
                    self.write(element, item)
            struct.pack_into("<I", self.data, at, len(self.data) - start)
        elif kind == "(":
            self.pad(8)
            for part, item in zip(split(signature[1:-1]), value, strict=True):
                self.write(part, item)
        else:
            raise ValueError(f"cannot write the D-Bus type {signature!r}")


class Reader:
    def __init__(self, data: bytes, at: int = 0, little: bool = True):
        self.data, self.at, self.order = data, at, "<" if little else ">"

    def align(self, alignment: int) -> None:
        self.at += -self.at % alignment

    def read(self, signature: str):
        kind = signature[0]
        if kind == "y":
            self.at += 1
            return self.data[self.at - 1]
        if kind == "b":
            return self.read("u") != 0
        if kind in FIXED:
            self.align(ALIGN[kind])
            size = struct.calcsize(FIXED[kind])
            value = struct.unpack_from(self.order + FIXED[kind], self.data, self.at)[0]
            self.at += size
            return value
        if kind in "so":
            length = self.read("u")
            value = self.data[self.at:self.at + length].decode("utf-8", "replace")
            self.at += length + 1
            return value
        if kind == "g":
            length = self.data[self.at]
            value = self.data[self.at + 1:self.at + 1 + length].decode("ascii", "replace")
            self.at += length + 2
            return value
        if kind == "v":
            return self.read(self.read("g"))
        if kind == "a":
            length = self.read("u")
            element = signature[1:]
            self.align(ALIGN[element[0]])
            end = self.at + length
            if element[0] == "{":
                key, item = split(element[1:-1])
                entries = {}
                while self.at < end:
                    self.align(8)
                    k = self.read(key)
                    entries[k] = self.read(item)
                return entries
            items = []
            while self.at < end:
                items.append(self.read(element))
            return items
        if kind == "(":
            self.align(8)
            return tuple(self.read(part) for part in split(signature[1:-1]))
        raise ValueError(f"cannot read the D-Bus type {signature!r}")


def message(kind: int, serial: int, fields: dict[int, object], signature: str = "", body: tuple = (),
            flags: int = 0) -> bytes:
    """One message, little-endian."""
    content = Writer()
    for part, value in zip(split(signature), body, strict=True):
        content.write(part, value)
    if signature:
        fields = {**fields, SIGNATURE: signature}
    head = Writer()
    head.data += b"l" + bytes([kind, flags, 1]) + struct.pack("<II", len(content.data), serial)
    head.write("a(yv)", [(code, Variant(FIELD_SIGNATURE[code], value)) for code, value in fields.items()])
    head.pad(8)
    return bytes(head.data + content.data)


def parse(data: bytes) -> tuple[int, int, int, dict[int, object], tuple]:
    """A whole message: its kind, flags, serial, header fields and body."""
    little = data[0:1] == b"l"
    order = "<" if little else ">"
    kind, flags = data[1], data[2]
    body_length, serial = struct.unpack_from(order + "II", data, 4)
    head = Reader(data, 12, little)
    fields = dict(head.read("a(yv)"))
    head.align(8)
    body = Reader(data[head.at:head.at + body_length], 0, little)
    signature = fields.get(SIGNATURE, "")
    return kind, flags, serial, fields, tuple(body.read(part) for part in split(signature))


def _socket_for(address: str) -> socket.socket:
    """Connects to the first address of a D-Bus address list that answers (unix:path= or unix:abstract=)."""
    error: OSError | None = None
    for entry in address.split(";"):
        transport, _, rest = entry.partition(":")
        if transport != "unix":
            continue
        keys = dict(part.split("=", 1) for part in rest.split(",") if "=" in part)
        target = keys.get("path") or ("\0" + keys["abstract"] if "abstract" in keys else None)
        if target is None:
            continue
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(target)
            return sock
        except OSError as e:
            sock.close()
            error = e
    raise error or OSError("no session bus address this client can use")


class SessionBus:
    """A connection to the session bus. Calls wait for their answer (a thread reads everything that comes); signals
    go to the handlers added with on_signal, on that thread."""

    def __init__(self, address: str | None = None):
        address = address or os.environ.get("DBUS_SESSION_BUS_ADDRESS") or f"unix:path=/run/user/{os.getuid()}/bus"
        self._sock = _socket_for(address)
        self._sock.sendall(b"\0AUTH EXTERNAL " + str(os.getuid()).encode("ascii").hex().encode("ascii") + b"\r\n")
        answer = self._line()
        if not answer.startswith(b"OK "):
            self._sock.close()
            raise BusError(f"the session bus did not let this program in: {answer!r}")
        self._sock.sendall(b"BEGIN\r\n")
        self._lock = threading.Lock()
        self._serial = 0
        self._waiting: dict[int, list] = {}  # serial → [event, answer]
        self._handlers: list = []
        self._closed = False
        self._thread = threading.Thread(target=self._read_all, name="session-bus", daemon=True)
        self._thread.start()
        self.unique_name = self.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                     "Hello")[0]

    def _line(self) -> bytes:
        line = b""
        while not line.endswith(b"\r\n"):
            piece = self._sock.recv(1)
            if not piece:
                raise BusError("the session bus closed the connection")
            line += piece
        return line

    def call(self, destination: str, path: str, interface: str, member: str, signature: str = "",
             body: tuple = (), seconds: float = CALL_SECONDS) -> tuple:
        """Calls a method and waits for its answer: its body, or BusError."""
        with self._lock:
            self._serial += 1
            serial = self._serial
            waiting = [threading.Event(), None]
            self._waiting[serial] = waiting
            self._sock.sendall(message(METHOD_CALL, serial, {PATH: path, INTERFACE: interface, MEMBER: member,
                                                             DESTINATION: destination}, signature, body))
        if not waiting[0].wait(seconds):
            with self._lock:
                self._waiting.pop(serial, None)
            raise BusError(f"{interface}.{member} did not answer")
        if waiting[1] is None:
            raise BusError("the session bus closed the connection")
        kind, fields, answer = waiting[1]
        if kind == ERROR:
            raise BusError(f"{fields.get(ERROR_NAME)}: {answer[0] if answer else ''}")
        return answer

    def on_signal(self, handler) -> None:
        """handler(path, interface, member, body) for every signal that comes (add_match decides which)."""
        self._handlers.append(handler)

    def add_match(self, rule: str) -> None:
        self.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "AddMatch", "s", (rule,))

    def close(self) -> None:
        self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._sock.close()

    def _exactly(self, count: int) -> bytes:
        data = bytearray()
        while len(data) < count:
            piece = self._sock.recv(count - len(data))
            if not piece:
                raise OSError("closed")
            data += piece
        return bytes(data)

    def _read_all(self) -> None:
        while not self._closed:
            try:
                start = self._exactly(16)
                order = "<" if start[0:1] == b"l" else ">"
                body_length, _, fields_length = struct.unpack_from(order + "III", start, 4)
                head_length = 16 + fields_length + (-(16 + fields_length) % 8)
                if head_length + body_length > MAX_MESSAGE:
                    raise OSError("a message too large")
                data = start + self._exactly(head_length - 16 + body_length)
                kind, _, _, fields, body = parse(data)
            except (OSError, ValueError, struct.error, IndexError):
                break
            if kind in (METHOD_RETURN, ERROR):
                with self._lock:
                    waiting = self._waiting.pop(fields.get(REPLY_SERIAL), None)
                if waiting is not None:
                    waiting[1] = (kind, fields, body)
                    waiting[0].set()
            elif kind == SIGNAL:
                for handler in list(self._handlers):
                    try:
                        handler(fields.get(PATH), fields.get(INTERFACE), fields.get(MEMBER), body)
                    except Exception:  # noqa: BLE001 — one handler's trouble never stops the reading
                        pass
        self._closed = True
        with self._lock:
            waiting, self._waiting = self._waiting, {}
        for event, _ in waiting.values():
            event.set()  # answered with nothing: the caller hears the bus is gone
