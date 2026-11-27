"""Claude Mechanic: Claude looks at and fixes a friend's computer, through the person's phone on a USB cable.

    Claude, here ── `mechanic` command ──► console ══ phone link (Wi-Fi or Tailscale) ══► phone
                                                                                          ╰── USB cable ──► helper,
                                                                                                            on the
                                                                                                            friend's PC

The friend's computer runs the helper, one file that the phone keeps in Download/Voice Console/Claude Mechanic: on
Windows a .cmd, started there with a double click and the friend's yes (Run, then Yes for an administrator); on Linux a
Python script (mechanic_helper.py), started in a terminal, that asks for the password itself. The helper finds the
phone on the cable network (with USB tethering on, the phone is that network's gateway; its addresses are new every
time), connects to it on CABLE_PORT, and the phone passes the connection on, byte for byte, over its own link to the
console. Helper and console speak TLS end to end: the helper trusts only the console's certificate, whose fingerprint
is written in it, and proves itself with the visit key written in it too. The phone carries bytes it cannot read.

A visit begins when a helper with the current key says hello, and ends with End session on the phone, with the
friend closing the helper's window, or with `mechanic end`. Then the key changes and the phones get a new helper: one
left on a phone from an earlier visit is refused. A dropped cable is not the end: with tethering on again the helper connects by itself.

Phone ↔ console, on the phone link (phone.py):
    phone → console:  {"type": "mech", "op": "open", "stream"}     a helper connected on the cable (a number the
                                                                   phone gave its connection)
                      {"type": "mech", "op": "close", "stream"}    that connection closed
                      binary: a line of JSON {"mech": stream}, then bytes from the helper
                      {"type": "mechEnd"}                          End session, pressed on the phone
                      {"type": "mechSettings", "askEach"}          the "Ask me before each command" switch
                      {"type": "mechAnswer", "id", "allow"}        the person's answer to a question
    console → phone:  binary: a line of JSON {"mech": stream}, then bytes for the helper
                      {"type": "mech", "op": "close", "stream"}    the console closed that connection
                      {"type": "mechState", "state", "computer", "system", "admin", "internet", "last"}: "waiting"
                                                                   (no computer), "connected", or "working" (on
                                                                   `last`), at once and on every change
                      {"type": "mechFiles", "files": [{"name", "text"}]}: the helper, with the visit key in it, for
                                                                   the phone to keep in Download/Voice Console/Claude
                                                                   Mechanic; again whenever the key changes
                      {"type": "mechAsk", "id", "text"}            while the switch is on: may Claude do this?
                      {"type": "mechAskDone", "id"}                that question is closed (answered, or no answer
                                                                   came in time: a no)

Helper ↔ console, inside TLS, one JSON object per line (UTF-8):
    helper → console, first: {"hello": 1, "key", "computer", "system", "user", "admin", "internet", "helper"}
    console → helper:        {"welcome": 1}, or {"refused": why} and the connection closed
    then console → helper:   {"id", "op", …}: "ping"; "info"; "run" (command: PowerShell or bash, timeout s; root: as
                             root, on Linux, where it runs as the person otherwise); "shot"; "click"
                             (x, y, button "left"/"right"/"middle", double); "type" (text); "keys" (keys, written as
                             Windows' SendKeys takes them); "put" (path, at, data: base64, last); "get" (path, at,
                             size); "end"
    helper → console:        {"id", "ok": true, …} or {"id", "ok": false, "error"}; {"event": "closing"} when the
                             friend closed its window.

Claude ↔ console: the `mechanic` command (mechanic_cli.py), one JSON object per line each way, one request a
connection: on Linux a Unix socket only this user can open; on Windows, whose Python has no Unix sockets, a port on
127.0.0.1 with a key, both in CLI_FILE in the person's own settings folder (new each time the console starts). Every command is written down in the visit's folder, in the Claude
Mechanic folder's visits/, with its screenshots.

Runs on the phone link's asyncio loop (phone.py); nothing here touches Qt. The window asks take_greeting() for the
first message of a visit, which it hands to the Mechanic chat."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import os
import re
import secrets
import stat
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from voice_console import __version__

log = logging.getLogger(__name__)

CABLE_PORT = 18766  # where the phone listens on the cable network, for the helper
FOLDER_NAME = "Claude Mechanic"
HELPER_NAME = "Start Claude Mechanic.cmd"
HELPER_TEMPLATE = Path(__file__).with_name("mechanic_helper.cmd")
LINUX_HELPER_NAME = "start-claude-mechanic.py"
LINUX_HELPER_TEMPLATE = Path(__file__).with_name("mechanic_helper.py")
SOCKET_NAME = "mechanic.sock"
KEY_FILE = "mechanic.json"
CLI_FILE = "mechanic-command.json"  # Windows: the port and key the `mechanic` command reaches the console with
PIECE = 32 * 1024  # bytes of a helper's connection in one message to the phone
LINE_LIMIT = 64 << 20  # bytes of one line from the helper (a screenshot, in base64)
HELLO_SECONDS = 15.0
PING_SECONDS = 20.0
PING_TIMEOUT = 20.0
ASK_SECONDS = 120.0  # a question on the phone that waits longer is a no
REFUSED_DELAY = 1.0
RUN_SECONDS = 120  # a command's time when Claude gives none
MAX_RUN_SECONDS = 3600
PUT_PIECE = 256 * 1024  # bytes of a file sent to the friend's computer in one go
GET_PIECE = 512 * 1024
OUTPUT_SHOWN = 2000  # characters of a command's output kept in the visit's notes
MANAGED = "<!-- Written by Voice Console"  # the first line of a CLAUDE.md the console keeps up to date

STREAM_HEADER = re.compile(rb'^\{"mech": ?(\d{1,9})\}\n')


def mechanic_home() -> Path:
    """The Claude Mechanic folder, where its chat lives: VOICE_CONSOLE_MECHANIC when set (tests), else
    <home>/Claude Mechanic."""
    configured = os.environ.get("VOICE_CONSOLE_MECHANIC")
    return Path(configured) if configured else Path.home() / FOLDER_NAME


def stream_piece(raw: bytes) -> tuple[int | None, bytes]:
    """A binary message of a helper's connection: its stream and its bytes; (None, b"") when it is not one."""
    match = STREAM_HEADER.match(raw[:32])
    if match is None:
        return None, b""
    return int(match.group(1)), raw[match.end():]


def piece_message(stream: int, data: bytes) -> bytes:
    return b'{"mech": ' + str(stream).encode("ascii") + b"}\n" + data


def describe(op: str, request: dict) -> str:
    """What a command does, in a few words: for the person's question, the phone's status and the visit's notes."""
    if op == "info":
        return "Read the computer's details"
    if op == "run":
        return f"Run: {_short(request.get('command'), 300)}"
    if op == "shot":
        return "Take a screenshot"
    if op == "click":
        kind = {"right": "Right-click", "middle": "Middle-click"}.get(request.get("button"), "Click")
        if request.get("double"):
            kind = "Double-click"
        return f"{kind} at {request.get('x')}, {request.get('y')}"
    if op == "type":
        return f"Type: {_short(request.get('text'), 200)}"
    if op == "keys":
        return f"Press keys: {_short(request.get('keys'), 100)}"
    if op == "put":
        return f"Copy {Path(str(request.get('local'))).name} to {_short(request.get('remote'), 200)}"
    if op == "get":
        return f"Copy {_short(request.get('remote'), 200)} to this computer"
    if op == "end":
        return "End the session"
    return op


def _short(value, length: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= length else text[:length - 1] + "…"


def _helper_from(template: Path, key: str, fingerprint: str, version: str) -> str:
    text = template.read_text(encoding="utf-8")
    for name, value in (("__MECH_KEY__", key), ("__MECH_PIN__", fingerprint), ("__MECH_PORT__", str(CABLE_PORT)),
                        ("__MECH_VERSION__", version)):
        text = text.replace(name, value)
    return text


def helper_text(key: str, fingerprint: str, version: str = __version__) -> str:
    """The Windows helper, with this visit's key and the console's fingerprint in it, in Windows' line endings."""
    return _helper_from(HELPER_TEMPLATE, key, fingerprint, version).replace("\r\n", "\n").replace("\n", "\r\n")


def linux_helper_text(key: str, fingerprint: str, version: str = __version__) -> str:
    """The Linux helper, with this visit's key and the console's fingerprint in it."""
    return _helper_from(LINUX_HELPER_TEMPLATE, key, fingerprint, version)


def unix_socket(platform: str = sys.platform) -> bool:
    """Whether the `mechanic` command reaches the console on a Unix socket (Linux), or on a port with a key (Windows).
    mechanic_cli.unix_socket() answers the same."""
    return not platform.startswith("win") and hasattr(asyncio, "start_unix_server")


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def safe_name(text: str) -> str:
    """A computer's name made safe for a folder's name."""
    cleaned = re.sub(r"[^\w .-]", "_", str(text or ""), flags=re.UNICODE).strip(" .")
    return cleaned[:60] or "computer"


@dataclass
class Session:
    """A helper connected now."""
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    info: dict
    pending: dict = field(default_factory=dict)  # a command's id → its answer, on its way
    sequence: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)  # one command at a time
    closed: bool = False
    shot_size: tuple[int, int] | None = None  # the last screenshot's width and height: what a click's x, y are in

    async def command(self, op: str, seconds: float, **fields) -> dict:
        """Sends one command and waits for its answer: {"ok": true, …} or {"ok": false, "error"}."""
        self.sequence += 1
        number = self.sequence
        answer = asyncio.get_running_loop().create_future()
        self.pending[number] = answer
        try:
            line = json.dumps({"id": number, "op": op, **fields}, ensure_ascii=False) + "\n"
            self.writer.write(line.encode("utf-8"))
            await self.writer.drain()
            return await asyncio.wait_for(answer, seconds)
        except TimeoutError:
            # The helpers do one command at a time and cannot be told to drop one: it may still run there.
            return {"ok": False, "error": f"The computer did not answer within {int(seconds)} s. The command may still "
                                          "run there: look (mechanic shot, or a short command) before sending it "
                                          "again."}
        except (ConnectionError, OSError):
            return {"ok": False, "error": "The connection to the computer dropped."}
        finally:
            self.pending.pop(number, None)

    def close(self) -> None:
        self.closed = True
        for answer in self.pending.values():
            if not answer.done():
                answer.set_result({"ok": False, "error": "The connection to the computer dropped."})
        self.writer.close()


@dataclass
class Visit:
    folder: Path
    computer: str
    started: float
    shots: int = 0
    greeted: bool = False


class Mechanic:
    def __init__(self, config: Path, fingerprint, home: Path | None = None, clock=time.time,
                 ask_seconds: float = ASK_SECONDS, socket_path: Path | None = None, launcher: Path | None = None):
        """`config`: the console's settings folder (the visit key is kept there); `fingerprint()`: the console's
        certificate's fingerprint, which the helper trusts. `home`: the Claude Mechanic folder. `launcher`: where the
        `mechanic` command is put (~/.local/bin/mechanic on Linux by default; None in tests: not put)."""
        self.config = config
        self.fingerprint = fingerprint
        self.home = home if home is not None else mechanic_home()
        self.clock = clock
        self.ask_seconds = ask_seconds
        self.socket_path = socket_path if socket_path is not None else config / SOCKET_NAME
        self.cli_file = config / CLI_FILE
        self.launcher = launcher
        self._lock = threading.Lock()  # guards the greeting, read by the window's thread
        self._greeting: str | None = None
        self._key = self._read_key()
        self._phones: set = set()  # the connected phones (their connections); the loop's own, as is the rest
        self._streams: dict[tuple[object, int], asyncio.Future] = {}  # (phone, stream) → its writer, once open
        self._session: Session | None = None
        self._visit: Visit | None = None
        self._ask_each = False
        self._asks: dict[str, asyncio.Future] = {}
        self._last = ""
        self._server = None
        self._cli_server = None
        self._cli_key: str | None = None  # Windows: what the `mechanic` command must bring
        self._port = 0
        self._tasks: set[asyncio.Task] = set()

    # The visit key

    def _read_key(self) -> str:
        try:
            data = json.loads((self.config / KEY_FILE).read_text(encoding="utf-8"))
            key = data.get("key") if isinstance(data, dict) else None
            if isinstance(key, str) and len(key) >= 32:
                return key
        except (OSError, ValueError):
            pass
        return self._new_key()

    def _new_key(self) -> str:
        key = secrets.token_urlsafe(32)
        try:
            _write_private(self.config / KEY_FILE, json.dumps({"key": key, "made": self.clock()}).encode("utf-8"))
        except OSError as error:
            log.warning("could not keep the Claude Mechanic key: %s", error)
        return key

    def files(self) -> list[dict]:
        """The helper files for the phone, with the current key."""
        try:
            return [{"name": HELPER_NAME, "text": helper_text(self._key, self.fingerprint())},
                    {"name": LINUX_HELPER_NAME, "text": linux_helper_text(self._key, self.fingerprint())}]
        except (OSError, ValueError) as error:
            log.error("the Claude Mechanic helper could not be made: %s", error)
            return []

    # Starting and stopping, on the phone link's loop

    async def start(self, context) -> None:
        """The helpers' TLS server (on this computer only: the phone passes them on) and Claude's socket."""
        self._server = await asyncio.start_server(self._helper, "127.0.0.1", 0, ssl=context, limit=LINE_LIMIT,
                                                  ssl_handshake_timeout=HELLO_SECONDS)
        self._port = self._server.sockets[0].getsockname()[1]
        try:
            await asyncio.to_thread(self.prepare)
        except OSError as error:
            log.warning("could not prepare the Claude Mechanic folder: %s", error)
        if unix_socket():
            try:
                self.socket_path.unlink(missing_ok=True)
                self._cli_server = await asyncio.start_unix_server(self._cli, path=str(self.socket_path),
                                                                   limit=1 << 20)
                os.chmod(self.socket_path, 0o600)
            except OSError as error:
                log.warning("the mechanic command cannot reach the console: %s", error)
        else:  # Windows (until 0.46.1 the command had no way in there at all)
            try:
                key = secrets.token_urlsafe(32)
                self._cli_server = await asyncio.start_server(self._cli, "127.0.0.1", 0, limit=1 << 20)
                port = self._cli_server.sockets[0].getsockname()[1]
                _write_private(self.cli_file, json.dumps({"port": port, "key": key}).encode("utf-8"))
                self._cli_key = key
            except OSError as error:
                log.warning("the mechanic command cannot reach the console: %s", error)
        log.info("Claude Mechanic ready (helpers on 127.0.0.1:%s)", self._port)

    async def stop(self) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None
        for server in (self._server, self._cli_server):
            if server is not None:
                server.close()
        if self._cli_server is not None:
            (self.socket_path if self._cli_key is None else self.cli_file).unlink(missing_ok=True)
        self._server = self._cli_server = None
        self._cli_key = None

    def prepare(self) -> None:
        """The Claude Mechanic folder, where its chat lives: its CLAUDE.md, the permission for the `mechanic` command,
        visits/; and the command itself."""
        prepare_home(self.home)
        if self.launcher is not None:
            put_launcher(self.launcher)

    # The phones

    async def phone_joined(self, connection) -> None:
        self._phones.add(connection)
        await self._send(connection, self._state_message())
        await self._send(connection, json.dumps({"type": "mechFiles", "files": self.files()}, ensure_ascii=False))

    def phone_gone(self, connection) -> None:
        self._phones.discard(connection)
        for key in [k for k in self._streams if k[0] is connection]:
            self._close_stream(key)

    def phone_message(self, connection, message: dict) -> None:
        """A phone's message about Claude Mechanic (its "type" starts with "mech")."""
        kind = message.get("type")
        if kind == "mech":
            stream = message.get("stream")
            if not isinstance(stream, int) or isinstance(stream, bool):
                return
            if message.get("op") == "open":
                self._open_stream(connection, stream)
            elif message.get("op") == "close":
                self._close_stream((connection, stream))
        elif kind == "mechSettings":
            self._ask_each = message.get("askEach") is True
        elif kind == "mechAnswer":
            answer = self._asks.get(message.get("id")) if isinstance(message.get("id"), str) else None
            if answer is not None and not answer.done():
                answer.set_result(message.get("allow") is True)
        elif kind == "mechEnd":
            self._spawn(self.end_visit("The person pressed End session on the phone."))

    def _open_stream(self, connection, stream: int) -> None:
        """A helper connected to the phone: a connection to this computer's TLS server stands in for it. Its bytes
        may come before that connection is open: they wait for it (stream_data)."""
        key = (connection, stream)
        self._close_stream(key)
        writer = asyncio.get_running_loop().create_future()
        self._streams[key] = writer
        self._spawn(self._pump(connection, stream, writer))

    async def _pump(self, connection, stream: int, opened: asyncio.Future) -> None:
        """The TLS server's bytes, to the phone and on to the helper."""
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", self._port)
        except OSError:
            if not opened.done():
                opened.cancel()
            await self._send(connection, json.dumps({"type": "mech", "op": "close", "stream": stream}))
            return
        if opened.done():  # closed meanwhile
            writer.close()
            return
        opened.set_result(writer)
        try:
            while data := await reader.read(PIECE):
                await connection.send(piece_message(stream, data))
        except Exception:  # noqa: BLE001 — the phone went, or the connection broke: it ends here either way
            pass
        finally:
            writer.close()
            if self._streams.get((connection, stream)) is opened:
                self._streams.pop((connection, stream), None)
                await self._send(connection, json.dumps({"type": "mech", "op": "close", "stream": stream}))

    async def stream_data(self, connection, stream: int, data: bytes) -> None:
        """Bytes from a helper, through the phone: to the TLS server, in order."""
        opened = self._streams.get((connection, stream))
        if opened is None:
            return
        if not opened.done():
            await asyncio.wait({opened}, timeout=HELLO_SECONDS)
        if not opened.done() or opened.cancelled():
            self._close_stream((connection, stream))
            return
        writer = opened.result()
        try:
            writer.write(data)
            await writer.drain()
        except (ConnectionError, OSError):
            self._close_stream((connection, stream))

    def _close_stream(self, key) -> None:
        opened = self._streams.pop(key, None)
        if opened is None:
            return
        if opened.done() and not opened.cancelled():
            opened.result().close()
        else:
            opened.cancel()

    def _state_message(self) -> str:
        info = self._session.info if self._session is not None else {}
        state = "waiting" if self._session is None else ("working" if self._last else "connected")
        return json.dumps({"type": "mechState", "state": state, "computer": info.get("computer", ""),
                           "system": info.get("system", ""), "admin": info.get("admin") is True,
                           "internet": info.get("internet") is True, "last": self._last}, ensure_ascii=False)

    def _tell_phones(self, text: str) -> None:
        for connection in list(self._phones):
            self._spawn(self._send(connection, text))

    @staticmethod
    async def _send(connection, text) -> None:
        try:
            await connection.send(text)
        except Exception:  # noqa: BLE001 — a phone that went: nothing to tell it
            pass

    # The helper

    async def _helper(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """One helper's connection (through the phone): its hello, then the commands, until it goes."""
        try:
            hello = json.loads(await asyncio.wait_for(reader.readline(), HELLO_SECONDS))
        except (TimeoutError, ValueError, ConnectionError, OSError, asyncio.LimitOverrunError):
            writer.close()
            return
        if not isinstance(hello, dict) or hello.get("hello") != 1:
            writer.close()
            return
        info = {name: hello.get(name) for name in ("computer", "system", "user", "admin", "internet", "helper")}
        info["computer"] = _short(info.get("computer"), 60) or "computer"
        info["system"] = _short(info.get("system"), 120)
        key = hello.get("key")
        reason = None
        if not isinstance(key, str) or not hmac.compare_digest(key.encode("utf-8"), self._key.encode("utf-8")):
            reason = "This helper is from an earlier visit. Take the new one from the phone."
        elif self._session is not None and not self._session.closed:
            if all(self._session.info.get(name) == info.get(name) for name in ("computer", "system", "user")):
                # The same computer calling again (one helper runs on a computer): its old connection is dead and not
                # noticed yet, as when the phone goes from Wi-Fi to Tailscale.
                log.info("Claude Mechanic: %s called again, its old connection is let go", info["computer"])
                self._session.close()
                self._last = ""
            else:
                reason = "Another computer is connected to Claude Mechanic now."
        if reason is not None:
            log.info("refused a helper: %s", reason)
            await asyncio.sleep(REFUSED_DELAY)
            try:
                writer.write((json.dumps({"refused": reason}) + "\n").encode("utf-8"))
                await writer.drain()
            except (ConnectionError, OSError):
                pass
            writer.close()
            return
        session = Session(reader, writer, info)
        try:
            writer.write(b'{"welcome": 1}\n')
            await writer.drain()
        except (ConnectionError, OSError):
            writer.close()
            return
        self._session = session
        if self._visit is None:
            self._start_visit(info)
        else:
            self._note(f"The computer connected again ({info['computer']}).")
        log.info("Claude Mechanic: %s connected", info["computer"])
        self._tell_phones(self._state_message())
        pinging = asyncio.get_running_loop().create_task(self._ping(session))
        try:
            await self._listen(session)
        finally:
            pinging.cancel()
            session.close()
            if self._session is session:
                self._session = None
                self._last = ""
                self._tell_phones(self._state_message())
            log.info("Claude Mechanic: %s disconnected", info["computer"])

    async def _listen(self, session: Session) -> None:
        while True:
            try:
                line = await session.reader.readline()
            except (ConnectionError, OSError, ValueError, asyncio.LimitOverrunError):
                return
            if not line:
                return
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            if message.get("event") == "closing":
                self._spawn(self.end_visit("The friend closed the helper's window."))
                return
            answer = session.pending.get(message.get("id"))
            if answer is not None and not answer.done():
                answer.set_result(message)

    async def _ping(self, session: Session) -> None:
        """A helper that stops answering (the cable pulled out, the phone away) is let go: it connects again."""
        while not session.closed:
            await asyncio.sleep(PING_SECONDS)
            if session.lock.locked():
                continue  # a command is running: it says enough
            async with session.lock:
                answer = await session.command("ping", PING_TIMEOUT)
            if not answer.get("ok"):
                log.info("Claude Mechanic: the computer stopped answering")
                session.close()
                return

    # Visits

    def _start_visit(self, info: dict) -> None:
        moment = datetime.fromtimestamp(self.clock())
        folder = self.home / "visits" / f"{moment:%Y-%m-%d %H.%M} {safe_name(info['computer'])}"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            log.warning("could not make the visit's folder: %s", error)
        self._visit = Visit(folder, info["computer"], self.clock())
        self._note(f"# Visit to {info['computer']}\n\n- System: {info.get('system') or '?'}\n"
                   f"- User: {info.get('user') or '?'} · administrator: {'yes' if info.get('admin') else 'no'}"
                   f" · its own internet: {'yes' if info.get('internet') else 'no'}\n"
                   f"- Helper {info.get('helper') or '?'}, began {moment:%Y-%m-%d %H:%M}\n", bare=True)
        greeting = (f"Claude Mechanic: connected to {info['computer']} ({info.get('system') or 'Windows'}), user "
                    f"{info.get('user') or '?'}, administrator: {'yes' if info.get('admin') else 'no'}, its own "
                    f"internet: {'yes' if info.get('internet') else 'no'}. Visit notes: {folder}. Use the mechanic "
                    "command (CLAUDE.md says how).")
        with self._lock:
            self._greeting = greeting

    def take_greeting(self) -> str | None:
        """The first message of a visit that began, for the Mechanic chat; None when there is none. Once."""
        with self._lock:
            greeting, self._greeting = self._greeting, None
        return greeting

    async def end_visit(self, why: str) -> None:
        """The visit is over: the helper told to stop, a new key, and the phones get the new helper."""
        session = self._session
        if session is not None and not session.closed:
            # Not after a command still running: the helper hears it when that is done, and a helper that does not
            # answer is let go anyway (it finds its key changed when it connects again, and stops).
            await session.command("end", 10)
            session.close()
        self._session = None
        self._last = ""
        if self._visit is not None:
            self._note(f"Ended: {why}")
            log.info("Claude Mechanic: the visit to %s ended (%s)", self._visit.computer, why)
        self._visit = None
        with self._lock:
            self._greeting = None
        self._key = self._new_key()
        self._tell_phones(self._state_message())
        self._tell_phones(json.dumps({"type": "mechFiles", "files": self.files()}, ensure_ascii=False))

    def _note(self, text: str, bare: bool = False) -> None:
        """A line in the visit's notes (log.md in its folder)."""
        visit = self._visit
        if visit is None:
            return
        line = text if bare else f"- {datetime.fromtimestamp(self.clock()):%H:%M:%S} {text}\n"
        try:
            with open(visit.folder / "log.md", "a", encoding="utf-8") as notes:
                notes.write(line)
        except OSError:
            pass

    # Questions on the phone

    async def _ask(self, text: str) -> bool:
        """While the switch is on, every command waits for the person's yes on the phone; no phone, or no answer in
        time, is a no."""
        if not self._phones:
            return False
        ask_id = secrets.token_hex(6)
        answer = asyncio.get_running_loop().create_future()
        self._asks[ask_id] = answer
        self._tell_phones(json.dumps({"type": "mechAsk", "id": ask_id, "text": text}, ensure_ascii=False))
        try:
            return await asyncio.wait_for(answer, self.ask_seconds)
        except TimeoutError:
            return False
        finally:
            self._asks.pop(ask_id, None)
            self._tell_phones(json.dumps({"type": "mechAskDone", "id": ask_id}))

    # Claude's command

    async def _cli(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = json.loads(await reader.readline())
            request = request if isinstance(request, dict) else {}
            key = request.pop("key", None)
            if self._cli_key is not None and not (isinstance(key, str) and hmac.compare_digest(key, self._cli_key)):
                answer = {"ok": False, "error": "Not this console's key: run the mechanic command on this computer, "
                                                "as this user."}
            else:
                answer = await self.serve(request)
        except (ValueError, ConnectionError, OSError, asyncio.LimitOverrunError):
            answer = {"ok": False, "error": "The request was not understood."}
        except Exception as error:  # noqa: BLE001 — Claude hears what went wrong; the console goes on
            log.error("a mechanic command failed", exc_info=True)
            answer = {"ok": False, "error": f"The console could not do it: {error}"}
        try:
            writer.write((json.dumps(answer, ensure_ascii=False) + "\n").encode("utf-8"))
            await writer.drain()
        except (ConnectionError, OSError):
            pass
        writer.close()

    def status(self) -> dict:
        session, visit = self._session, self._visit
        return {"ok": True, "connected": session is not None, **(session.info if session else {}),
                "visit": str(visit.folder) if visit else None, "askEach": self._ask_each,
                "phones": len(self._phones)}

    async def serve(self, request: dict) -> dict:
        """One request of the `mechanic` command."""
        op = request.get("op")
        if op == "status":
            return self.status()
        if op not in ("info", "run", "shot", "click", "type", "keys", "put", "get", "end"):
            return {"ok": False, "error": f"Not a mechanic command: {op}"}
        session = self._session
        if session is None:
            return {"ok": False, "error": "No computer is connected. The friend starts the helper from the phone "
                                          "(Download/Voice Console/Claude Mechanic) and turns on USB tethering."}
        text = describe(op, request)
        if self._ask_each and not await self._ask(text):
            self._note(f"{text} — **not allowed** on the phone")
            return {"ok": False, "error": "The person did not allow it on the phone."}
        if session is not self._session or session.closed:
            return {"ok": False, "error": "The connection to the computer dropped."}
        if op == "end":
            await self.end_visit("Claude ended it.")
            return {"ok": True}
        self._last = text
        self._tell_phones(self._state_message())
        try:
            async with session.lock:
                answer = await self._do(session, op, request)
        finally:
            if self._last == text:
                self._last = ""
                self._tell_phones(self._state_message())
        self._note(f"{text} — {self._outcome(op, answer)}")
        return answer

    async def _do(self, session: Session, op: str, request: dict) -> dict:
        if op == "info":
            return await session.command("info", 60)
        if op == "run":
            command = request.get("command")
            if not isinstance(command, str) or not command.strip():
                return {"ok": False, "error": "No command to run."}
            seconds = request.get("timeout")
            seconds = int(seconds) if isinstance(seconds, (int, float)) and seconds > 0 else RUN_SECONDS
            seconds = min(seconds, MAX_RUN_SECONDS)
            root = {"root": True} if request.get("root") is True else {}
            return await session.command("run", seconds + 30, command=command, timeout=seconds, **root)
        if op == "shot":
            return await self._shot(session)
        if op == "click":
            x, y = request.get("x"), request.get("y")
            if not all(isinstance(v, int) and not isinstance(v, bool) for v in (x, y)):
                return {"ok": False, "error": "A click needs x and y in whole pixels of the screenshot."}
            size = session.shot_size
            if x < 0 or y < 0 or (size is not None and (x >= size[0] or y >= size[1])):
                # Before 0.46.1 the helpers clicked nowhere and said "Done".
                within = f" (it is {size[0]} × {size[1]})" if size is not None else ""
                return {"ok": False, "error": f"{x}, {y} is outside the last screenshot{within}: nothing was "
                                              "clicked."}
            button = request.get("button") if request.get("button") in ("left", "right", "middle") else "left"
            return await session.command("click", 30, x=x, y=y, button=button, double=request.get("double") is True)
        if op in ("type", "keys"):
            value = request.get("text" if op == "type" else "keys")
            if not isinstance(value, str) or not value:
                return {"ok": False, "error": "Nothing to type." if op == "type" else "No keys to press."}
            return await session.command(op, 60, **{"text" if op == "type" else "keys": value})
        if op == "put":
            return await self._put(session, request)
        return await self._get(session, request)

    async def _shot(self, session: Session) -> dict:
        answer = await session.command("shot", 90)
        if not answer.get("ok"):
            return answer
        try:
            data = base64.b64decode(answer.get("png") or "", validate=True)
        except ValueError:
            return {"ok": False, "error": "The screenshot came broken."}
        visit = self._visit
        if visit is None:
            return {"ok": False, "error": "The visit ended."}
        width, height = answer.get("width"), answer.get("height")
        if all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in (width, height)):
            session.shot_size = (width, height)
        visit.shots += 1
        path = visit.folder / "shots" / f"{visit.shots:03d} {datetime.fromtimestamp(self.clock()):%H.%M.%S}.png"
        await asyncio.to_thread(_save, path, data)
        return {"ok": True, "path": str(path), "width": answer.get("width"), "height": answer.get("height"),
                "left": answer.get("left"), "top": answer.get("top")}

    async def _put(self, session: Session, request: dict) -> dict:
        local, remote = request.get("local"), request.get("remote")
        if not isinstance(local, str) or not isinstance(remote, str) or not remote.strip():
            return {"ok": False, "error": "put needs a file here and a path there."}
        try:
            size = os.path.getsize(local)
        except OSError as error:
            return {"ok": False, "error": f"Cannot read {local}: {error.strerror or error}"}
        at = 0
        while True:
            piece = await asyncio.to_thread(_read, local, at, PUT_PIECE)
            last = at + len(piece) >= size
            answer = await session.command("put", 120, path=remote, at=at,
                                           data=base64.b64encode(piece).decode("ascii"), last=last)
            if not answer.get("ok"):
                return answer
            at += len(piece)
            if last:
                return {"ok": True, "bytes": at, "path": answer.get("path") or remote}

    async def _get(self, session: Session, request: dict) -> dict:
        remote, local = request.get("remote"), request.get("local")
        if not isinstance(local, str) or not isinstance(remote, str) or not remote.strip():
            return {"ok": False, "error": "get needs a path there and a file here."}
        target = Path(local)
        partial = target.with_name(target.name + ".part")
        at = 0
        try:
            await asyncio.to_thread(_save, partial, b"")
            while True:
                answer = await session.command("get", 120, path=remote, at=at, size=GET_PIECE)
                if not answer.get("ok"):
                    partial.unlink(missing_ok=True)
                    return answer
                try:
                    piece = base64.b64decode(answer.get("data") or "", validate=True)
                except ValueError:
                    partial.unlink(missing_ok=True)
                    return {"ok": False, "error": "A piece of the file came broken."}
                await asyncio.to_thread(_append, partial, piece)
                at += len(piece)
                total = answer.get("total")
                if not piece or not isinstance(total, int) or at >= total:
                    break
            await asyncio.to_thread(os.replace, partial, target)
        except OSError as error:
            partial.unlink(missing_ok=True)
            return {"ok": False, "error": f"Cannot write {local}: {error.strerror or error}"}
        return {"ok": True, "bytes": at, "path": str(target)}

    @staticmethod
    def _outcome(op: str, answer: dict) -> str:
        if not answer.get("ok"):
            return f"failed: {_short(answer.get('error'), 300)}"
        if op == "run":
            output = (answer.get("output") or "") + (answer.get("errors") or "")
            shown = output if len(output) <= OUTPUT_SHOWN else output[:OUTPUT_SHOWN] + "\n…"
            timed = " (stopped: took too long)" if answer.get("timedOut") else ""
            return f"exit {answer.get('exit')}{timed}\n\n```\n{shown.rstrip()}\n```\n"
        if op == "shot":
            return f"[{Path(answer['path']).name}](shots/{Path(answer['path']).name.replace(' ', '%20')})"
        if op in ("put", "get"):
            return f"{answer.get('bytes')} bytes"
        return "done"

    def _spawn(self, coroutine) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


def _save(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _append(path: Path, data: bytes) -> None:
    with open(path, "ab") as file:
        file.write(data)


def _read(path: str, at: int, count: int) -> bytes:
    with open(path, "rb") as file:
        file.seek(at)
        return file.read(count)


# The Claude Mechanic folder

CLAUDE_MD = f"""{MANAGED} {{version}}; it rewrites this file when it updates. Delete this line to keep your own. -->
# Claude Mechanic

This chat is Claude Mechanic: you help the person fix a friend's computer, from here, through the person's phone.

- The friend's computer runs the helper, started from the person's phone over a USB cable (USB tethering). While the
  helper's window is open there, the `mechanic` command reaches that computer. A message "Claude Mechanic: connected
  to …" starts each visit; `mechanic status` says whether a computer is connected now.
- Talk with the person in their language, short and plain: they are next to the friend, maybe reading from the phone.
- Look before you change anything: `mechanic info`, then `mechanic shot` and read the picture it saves.
- Say what you are about to change and why, and wait for the person's yes before anything that changes the computer
  (settings, installs, deletions, restarts). Reading and looking need no yes.
- Every command shows on the friend's screen and is written down in the visit's notes (visits/…/log.md).
- When the work is done, ask the person, then `mechanic end`: the helper restores what it changed and deletes itself.

## The mechanic command

    mechanic status                      whether a computer is connected, and which
    mechanic info                        the computer: system, user, disks, network, internet
    mechanic run 'COMMAND' [-t SECONDS]  Windows: PowerShell as administrator. Linux: bash as the person; with --root,
                                         as root (2 minutes unless -t says)
    mechanic shot                        a screenshot, saved in the visit's folder (prints its path: read it)
    mechanic click X Y [--right|--middle] [--double]   in the screenshot's pixels
    mechanic type 'TEXT'                 types text, any language
    mechanic keys 'KEYS'                 presses keys, as Windows SendKeys writes them: {{ENTER}} {{TAB}} ^c %{{F4}}; on Linux also {{SUPER}}
    mechanic put LOCAL REMOTE            copies a file from here to there
    mechanic get REMOTE LOCAL            copies a file from there to here
    mechanic end                         ends the visit

- The first message, and `mechanic info`, say which system it is.
- On Windows `run` is PowerShell 5.1 as administrator, with no window: no prompts can be answered, so use -Force, /quiet
  and the like. A command that never ends is stopped at its time.
- On Linux `run` is bash, as the person (their desktop settings, their files); `--root` when it needs an administrator,
  if the friend gave the password. No prompts here either: `apt-get -y`, `nmcli`, and so on. Its window is a terminal.
- Linux desktops differ: clicks and keys need administrator rights (a virtual pointer and keyboard), or xdotool on X11,
  and an error says so. Typing goes as on a US keyboard, so look at a screenshot after it. Prefer `run` where it can do
  the job.
- To fix the friend's internet, look first whether the computer has its own (`mechanic info`): while the phone is on
  the cable, the computer prefers the friend's own network, and uses the phone's only when it has none.
- If the person turned on "Ask me before each command" on the phone, each command waits for their yes there.
"""

SETTINGS_RULE = "Bash(mechanic:*)"


def prepare_home(home: Path) -> None:
    """The folder, its CLAUDE.md (kept up to date while its first line is the console's), the permission for the
    `mechanic` command in .claude/settings.json (added to what is there), and visits/."""
    (home / "visits").mkdir(parents=True, exist_ok=True)
    claude_md = home / "CLAUDE.md"
    text = CLAUDE_MD.replace("{version}", __version__)
    try:
        current = claude_md.read_text(encoding="utf-8")
    except FileNotFoundError:
        current = None
    if current is None or (current.startswith(MANAGED) and current != text):
        claude_md.write_text(text, encoding="utf-8")
    settings_path = home / ".claude" / "settings.json"
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        settings = {}
    except ValueError:
        return  # written by hand and not readable: left as it is
    if not isinstance(settings, dict):
        return
    permissions = settings.setdefault("permissions", {})
    allow = permissions.setdefault("allow", []) if isinstance(permissions, dict) else None
    if isinstance(allow, list) and SETTINGS_RULE not in allow:
        allow.append(SETTINGS_RULE)
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def default_launcher(env=os.environ, platform: str = sys.platform) -> Path | None:
    """Where the `mechanic` command goes: ~/.local/bin on Linux, which the desktop's shells have on their PATH. Windows:
    the person's own WindowsApps folder, on every user's PATH (as the `vcdesk` command, windows_helper.py): `mechanic`
    for Claude Code's Git Bash, and mechanic.cmd beside it for PowerShell and cmd."""
    if platform.startswith("win"):
        local = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local) / "Microsoft" / "WindowsApps" / "mechanic"
    return Path.home() / ".local" / "bin" / "mechanic"


def _python(platform: str = sys.platform, executable: str = sys.executable) -> str:
    """The console's Python, with a console of its own on Windows (python.exe, not pythonw.exe: answers are printed)."""
    if platform.startswith("win") and executable.lower().endswith("pythonw.exe"):
        return executable[: -len("pythonw.exe")] + "python.exe"
    return executable


def launcher_text(platform: str = sys.platform, executable: str = sys.executable) -> str:
    script = str(Path(__file__).with_name("mechanic_cli.py").resolve())
    head = "#!/bin/sh\n# Claude Mechanic's command, put here by Voice Console. It talks to the running console.\n"
    if platform.startswith("win"):
        # Git Bash: a path given to the command stays as written (/home/… on a friend's Linux is not a path here), and
        # the arguments go to Python as they are, past no cmd.exe (PowerShell's | " % stay whole).
        return (head + "export MSYS_NO_PATHCONV=1\n"
                f"exec {_quote(_python(platform, executable).replace(chr(92), '/'))} -I "
                f"{_quote(script.replace(chr(92), '/'))} \"$@\"\n")
    return head + f"exec {_quote(executable)} -I {_quote(script)} \"$@\"\n"


def cmd_launcher_text(platform: str = sys.platform, executable: str = sys.executable) -> str:
    """mechanic.cmd, for PowerShell and cmd on Windows."""
    script = Path(__file__).with_name("mechanic_cli.py").resolve()
    return ("@echo off\r\nrem Claude Mechanic's command, put here by Voice Console. It talks to the running console.\r\n"
            f"\"{_python(platform, executable)}\" -I \"{script}\" %*\r\n")


def _quote(text: str) -> str:
    return "'" + text.replace("'", "'\"'\"'") + "'"


def put_launcher(path: Path, platform: str = sys.platform) -> None:
    """The `mechanic` command at `path`; on Windows mechanic.cmd beside it too."""
    _put(path, launcher_text(platform))
    if platform.startswith("win"):
        _put(path.with_name(path.name + ".cmd"), cmd_launcher_text(platform))


def _put(path: Path, text: str) -> None:
    try:
        if path.read_bytes() == text.encode("utf-8"):
            return
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))  # as written: Git Bash wants \n, cmd \r\n, each once
    tmp.chmod(tmp.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    os.replace(tmp, path)

