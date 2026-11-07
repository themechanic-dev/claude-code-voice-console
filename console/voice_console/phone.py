"""The phone link: a small server inside the console that paired phones connect to, over the home Wi-Fi first (later
over Tailscale too). It listens only while the Phone switch is on; off, the port is closed and no phone can connect.

Every connection is encrypted (TLS, WebSocket) with the console's own certificate, made once on this computer. A phone
learns the certificate's fingerprint from the pairing QR code and trusts that certificate alone, so nobody else on the
same Wi-Fi can read or send. Every phone proves itself with the key it got when it was paired; the console keeps only
the key's hash.

Messages are JSON, one per WebSocket text message:
    phone → console, first:  {"type": "pair", "secret", "device"}      with the one-time secret of the QR code
                             {"type": "hello", "deviceId", "token"}     every later time
                    then:    {"type": "forget"}                          the phone unpaired itself: forgotten here too
                             {"type": "send", "id", "text", "files"}    a message for the chat on air, with the
                                                                        files the phone sent before it (their ids;
                                                                        none: the words alone)
                             {"type": "upload", "id", "name", "size"}   a file for a message, sent in pieces next:
                                                                        each a binary message, a line of JSON
                                                                        {"upload": id, "at": where in the file it
                                                                        starts}, then its bytes; again after the
                                                                        connection dropped, to go on with it
                             {"type": "cancelUpload", "id"}             the phone let go of a file before it was whole
                             {"type": "download", "id"}                 a picture or file of the conversation shown,
                                                                        whole, to open or keep on the phone
                             {"type": "air", "id", "chat"}              put this chat (its session id) on air
                             {"type": "open", "id", "chat"}             open this chat that is not running (the Claude
                                                                        app's id, local_…) in the app, which puts it
                                                                        on air
                             {"type": "watch", "chat"}                  show this chat's conversation (its "key" in
                                                                        the state): its last messages, then each new
                                                                        one; {"type": "unwatch"} stops
                             {"type": "picture", "id"}                  a picture of the conversation shown (an
                                                                        attachment's id), as it comes into view
                             {"type": "remote", "on"}                   "Let Claude work on this phone" is on or off:
                                                                        while on, at home, its port 5555 is kept open
                             {"type": "silence"}                        the person started talking into the phone:
                                                                        Claude's voice falls silent everywhere, and
                                                                        what it had yet to say is dropped (a STOP
                                                                        file in the voice's spool folder, as a
                                                                        message does)
                             {"type": "stage", "on"}                    the phone's full screen is open (or closed):
                                                                        what is said on the computer and how the
                                                                        voices sound are sent to it meanwhile
                             {"type": "voices", "on"}                   a conversation is on the phone's screen (or
                                                                        not any more): how the voices sound is sent
                                                                        to it meanwhile, for its bar
    console → phone:         {"type": "paired", "deviceId", "token"}   or {"type": "welcome"}, then at once and on
                             every change {"type": "state", "onAir", "voice", "chats", "projects", "bar"}
                             (window.phone_state);
                             a refused phone is closed with code 4400 (not understood), 4401 (not paired) or 4403
                             (pairing code not valid).
                             For each send or air, with its id: {"type": "done", "id"} once the chat took it, or
                             {"type": "failed", "id", "reason"}; for an open, done once the app was asked to open it.
                             {"type": "messages", "chat", "items", "replace"}: the conversation of the chat watched,
                             each item {"id", "who": "you"/"claude", "text", "at"} (transcript.py); "replace": true with
                             the last ones when it starts, then false with each new one.
                             {"type": "picture", "id", "media", "data"}: that picture, a JPEG no longer than the
                             phone's screen, base64; {"type": "picture", "id", "missing": true} when it is gone.
                             For a file the phone sends: {"type": "upload", "id", "received"} when it begins, how
                             much of it is here already (the phone sends on from there, a little ahead of the answers);
                             {"type": "uploading", "id", "received"} after each piece (no more than before: the piece
                             did not follow on, and was not kept); {"type": "uploaded", "id"} once it is whole and kept
                             (received.py), or {"type": "uploadFailed", "id", "reason"}.
                             For a download: {"type": "download", "id", "name", "size", "media"}, then the file in
                             pieces, each a binary message (a line of JSON {"download": id, "at"}, then its bytes),
                             then {"type": "downloaded", "id"}; or {"type": "downloadFailed", "id", "reason"}.
                             {"type": "addresses", "addresses", "port"}: where this computer can be reached now (the
                             home network's addresses first, then Tailscale's), after hello and whenever they change, so
                             a phone paired at home learns the Tailscale address without pairing again.
                             Claude's voice, while it is to be heard on the phone: each sentence as one binary message
                             (a line of JSON, {"v", "text", "at"}, then the MP3), in the order said; {"type":
                             "voiceStop"} when it is to fall silent at once, dropping what it has not played yet;
                             {"type": "voiceFinish"} when the air moved to another chat: the sentence playing is said
                             to its end, and what it has not played yet is dropped.
                             To a phone whose full screen is open: {"type": "said", "text", "ms"} as each sentence starts
                             playing on the computer (its subtitles); to it and to a phone showing a conversation,
                             {"type": "live", "claude", "you"} ten times a second while a voice is heard (0–1 each, as
                             the console's graphs), once more when both fall silent.

Claude Mechanic rides on this link: its messages ("type" beginning with "mech", and binary pieces whose line of JSON is
{"mech": stream}) are mechanic.py's, which describes them.

A message's files are kept in the Received folder (received.py) before the message goes, and named at its end, one
"[Attached: <path>]" line each, for Claude to open.

A phone's sends and air changes reach the chats through the voice bridge: each is left as one JSON file in the bridge's
inbox folder, in the order the phones sent them, and the next only once a chat took the one before (the bridge deletes
the file it takes). So a message sent right after picking a chat goes to that chat. A request no chat takes within
INBOX_SECONDS is taken back, and the phone told. A chat that is not running has no bridge to take anything: the console
opens it with the Claude app's own link instead, as a click in the window does; the phone app sends nothing more until
it shows on air.

Claude's voice comes the other way: the mouth leaves each sentence meant for the phone as a clip file in the bridge's
phone-voice folder (voice_route.py); the console sends every clip to the connected phones and then removes it. While no
phone is connected the clips wait, two minutes at most, so a phone that was away a moment still hears them.

Nothing here touches Qt: the window calls the methods and reads `status()`; the server runs its own asyncio loop in a
thread."""

from __future__ import annotations

import asyncio
import base64
import errno
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import socket
import ssl
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from voice_console import pictures, received, transcript
from voice_console.mechanic import Mechanic, stream_piece
from voice_console.catalog import APP_ID
from voice_console.reopen import chat_link, open_link
from voice_console.sessions import state_folder
from voice_console.voice_route import STOP, VOICE_FOLDER, collect

DEFAULT_PORT = 18765
PAIRING_SECONDS = 120  # a QR code works this long, and once
HELLO_SECONDS = 10  # a phone that says nothing this long after connecting is closed
REFUSED_DELAY = 1.0  # a refused phone waits this long before it is closed: guessing keys stays slow
MAX_MESSAGE = 64 * 1024
NAME_LENGTH = 40
LINK_SCHEME = "voiceconsole"
INBOX_SECONDS = 10.0  # a request no chat took this long is taken back (the bridge looks every second)
INBOX_POLL = 0.1  # how often the console looks whether its request was taken
WAITING_REQUESTS = 20  # sends and air changes waiting their turn; more at once are refused
MAX_TEXT = 20_000  # characters in one message from a phone
REQUEST_ID_LENGTH = 64
LIVE_STEPS = 2  # the window's steps (twenty a second) in one sending of the voices' levels to a phone: ten a second
PIECE_HEADER = 512  # bytes a file piece's line of JSON may take
DOWNLOAD_PIECE = 256 * 1024  # bytes of a file sent to the phone in one message
VOICE_POLL = 0.1  # how often the console looks for Claude's voice to send to the phone
FOLLOW_POLL = 1.0  # how often the conversation a phone shows is looked at for new messages
SHOWN_ATTACHMENTS = 400  # the pictures and files a phone may still ask for, the latest ones

NOT_UNDERSTOOD, NOT_PAIRED, BAD_PAIRING = 4400, 4401, 4403

# Why a request no chat took was not done.
NOT_TAKEN = {"message": "No chat on the computer took the message. Is the Claude app running there?",
             "air": "That chat did not answer. Is the Claude app running on the computer?"}

log = logging.getLogger(__name__)


def config_folder() -> Path:
    """Where the console keeps the phone link's settings, certificate and paired phones: VOICE_CONSOLE_CONFIG if set;
    else %APPDATA%\\VoiceConsole on Windows, ~/.config/voice-console (XDG_CONFIG_HOME) on Linux."""
    if os.environ.get("VOICE_CONSOLE_CONFIG"):
        return Path(os.environ["VOICE_CONSOLE_CONFIG"])
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "VoiceConsole"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "voice-console"


def _write_private(path: Path, data: bytes) -> None:
    """Writes a file only its owner can read, all at once: a reader never sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not sys.platform.startswith("win"):
        os.chmod(path.parent, 0o700)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def leave_request(inbox: Path, request: dict, number: int, who: str = "") -> Path:
    """Leaves one request for the chats in the voice bridge's inbox, only its owner can read it, all at once: named by
    the moment and a count, so the bridge takes requests in the order they were left (`who` keeps two writers' names
    apart). The bridge takes it within a second, or leaves it once it is 30 s old."""
    path = inbox / f"{time.time_ns() // 1_000_000}-{number:06d}{who}.json"
    _write_private(path, json.dumps({"v": 1, **request}, ensure_ascii=False).encode("utf-8"))
    return path


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def certificate(folder: Path) -> tuple[Path, Path, str]:
    """The console's certificate and key (made the first time) and the certificate's SHA-256 fingerprint, the one a
    paired phone checks. A new certificate means every phone has to be paired again."""
    cert_path, key_path = folder / "phone-cert.pem", folder / "phone-key.pem"
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    if not (cert_path.exists() and key_path.exists()):
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Voice Console")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=3650))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .sign(key, hashes.SHA256()))
        _write_private(key_path, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()))
        _write_private(cert_path, cert.public_bytes(serialization.Encoding.PEM))
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    fingerprint = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    return cert_path, key_path, fingerprint


def clean_name(value) -> str:
    """A phone's name as it says it, made safe to show: printable characters only, not too long."""
    text = "".join(ch for ch in str(value or "") if ch.isprintable()).strip()
    return text[:NAME_LENGTH] or "Phone"


@dataclass(frozen=True)
class Phone:
    """A paired phone."""
    device_id: str
    name: str
    paired_at: float
    last_seen: float


@dataclass(frozen=True)
class LinkStatus:
    listening: bool
    port: int
    error: str | None  # why the link could not listen, in a few words
    connected: tuple[str, ...]  # the names of the phones connected now
    connected_ids: frozenset[str]  # and their device ids
    pairing_left: int  # seconds the shown pairing code still works; 0: none shown, or it ran out or was used
    paired: str | None  # the name of the phone paired with the last code shown


class PhoneLink:
    def __init__(self, folder: Path | None = None, host: str = "0.0.0.0", clock=time.time,
                 hello_seconds: float = HELLO_SECONDS, inbox: Path | None = None,
                 inbox_seconds: float = INBOX_SECONDS, voice: Path | None = None, port_keeper=None,
                 open_chat=None, received_folder: Path | None = None, mechanic_home: Path | None = None,
                 mechanic_launcher: Path | None = None):
        """`host`: where to listen; every IPv4 address of this computer by default (not IPv6: a home router lets IPv6
        in from the internet more often than IPv4). Tests listen on 127.0.0.1. `inbox`: where the voice bridge looks
        for the phones' requests; `voice`: where the mouth leaves Claude's voice for the phone. Both in the bridge's
        state folder by default. `port_keeper`: keeps a phone's debugging port open while it lets Claude work on it
        (phone_adb.PortKeeper); None: not looked after. `open_chat(app_id)`: opens a chat in the Claude app, True
        once asked (its link, by default). `received_folder`: where the files phones send are kept (received.py's,
        by default). `mechanic_home`, `mechanic_launcher`: Claude Mechanic's folder and where its command is put
        (mechanic.py; the command is not put when None)."""
        self.folder = folder if folder is not None else config_folder()
        self.host = host
        self.clock = clock
        self.hello_seconds = hello_seconds
        self.inbox = inbox if inbox is not None else state_folder() / "inbox"
        self.inbox_seconds = inbox_seconds
        self.voice = voice if voice is not None else state_folder() / VOICE_FOLDER
        self.port_keeper = port_keeper
        self.open_chat = open_chat or (lambda app_id: open_link(chat_link(app_id)))
        self.incoming = received.Incoming(received_folder)
        self._peers: dict[ServerConnection, str] = {}  # connection → the address it came from; the loop's own
        self._lock = threading.Lock()  # guards the settings, the pairing code and the status
        self._settings = self._read_settings()
        self._fingerprint: str | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._server = None
        self._port = 0
        self._error: str | None = None
        self._connections: dict[ServerConnection, str] = {}  # connection → device id; touched in the loop only
        self._names: dict[ServerConnection, tuple[str, str]] = {}  # → (device id, name); read by status(): lock
        self._pairing: tuple[str, float] | None = None  # secret, the moment it stops working
        self._paired: str | None = None
        self._state = json.dumps({"type": "state", "onAir": None, "chats": []})
        self._on_air: str | None = None  # from the state last published: the chat on air, every running chat, and
        self._chat_ids: frozenset[str] = frozenset()  # every chat the Claude app can open (its own ids)
        self._app_ids: frozenset[str] = frozenset()
        self._sessions: dict[str, str] = {}  # a chat's key on the phone → the session id its transcript is named by
        self._staged: set[ServerConnection] = set()  # phones whose full screen is open; the loop's own
        self._staged_count = 0  # how many, for the window's thread (the lock)
        self._voiced: set[ServerConnection] = set()  # phones showing a conversation, with its bar; the loop's own
        self._voiced_count = 0
        self._live = [0.0, 0.0, 0, False]  # the loudest levels since the last sending, the steps, whether it was heard
        self._watching: dict[ServerConnection, tuple[str, transcript.Transcript]] = {}  # the loop's own, as is
        self._watch_asked: dict[ServerConnection, object] = {}  # the latest watch each phone asked for
        self._shown: dict[ServerConnection, dict[str, transcript.Attachment]] = {}  # what each phone was told of
        self._requests: asyncio.Queue | None = None  # (connection, id, request) waiting their turn; the loop's own
        self._sequence = 0
        self._addresses: tuple[str, ...] = ()  # where this computer can be reached, as the window found them
        # Claude Mechanic rides on this link: a friend's computer reaches the console through a phone (mechanic.py).
        self.mechanic = Mechanic(self.folder, self.fingerprint, home=mechanic_home, launcher=mechanic_launcher)

    # Settings: phone.json, {"enabled", "port", "devices": [{"id", "name", "tokenHash", "pairedAt", "lastSeen"}]}

    def _read_settings(self) -> dict:
        try:
            data = json.loads((self.folder / "phone.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        devices = [d for d in data.get("devices", []) if isinstance(d, dict) and isinstance(d.get("id"), str)
                   and isinstance(d.get("tokenHash"), str)] if isinstance(data.get("devices"), list) else []
        port = data.get("port")
        return {"enabled": data.get("enabled") is True,
                "port": port if isinstance(port, int) and 0 <= port <= 65535 else DEFAULT_PORT,
                "devices": devices}

    def _save_settings(self) -> None:
        """Called with the lock held."""
        _write_private(self.folder / "phone.json", json.dumps(self._settings, indent=2).encode("utf-8"))

    @property
    def enabled(self) -> bool:
        """The switch as the person left it: on means the console listens again when it starts."""
        with self._lock:
            return self._settings["enabled"]

    def fingerprint(self) -> str:
        if self._fingerprint is None:
            self._fingerprint = certificate(self.folder)[2]
        return self._fingerprint

    def phones(self) -> list[Phone]:
        with self._lock:
            return [Phone(d["id"], clean_name(d.get("name")), float(d.get("pairedAt") or 0),
                          float(d.get("lastSeen") or 0)) for d in self._settings["devices"]]

    def status(self) -> LinkStatus:
        with self._lock:
            left = 0
            if self._pairing is not None:
                left = max(0, int(self._pairing[1] - self.clock() + 0.999))
            return LinkStatus(self._server is not None, self._port or self._settings["port"], self._error,
                              tuple(sorted(name for _, name in self._names.values())),
                              frozenset(device for device, _ in self._names.values()), left, self._paired)

    # The switch

    def start(self) -> str | None:
        """Starts listening and remembers the switch as on. Returns None, or why it could not listen."""
        with self._lock:
            self._settings["enabled"] = True
            self._save_settings()
        if self._thread is not None:
            return None
        try:
            cert_path, key_path, self._fingerprint = certificate(self.folder)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            # No TLS 1.3 session tickets: a phone trusts one certificate and needs no resumption, and with tickets
            # about one connection in forty hung before its first message (measured 31/10, asyncio + Python 3.14).
            context.num_tickets = 0
            context.load_cert_chain(cert_path, key_path)
        except (OSError, ValueError, ssl.SSLError) as error:
            with self._lock:
                self._error = f"The certificate could not be made or read: {error}"
            return self._error
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(context, ready), name="phone-link", daemon=True)
        self._thread.start()
        ready.wait(10)
        if self._error is not None:
            self._thread.join(5)
            self._thread = None
            return self._error
        return None

    def stop(self) -> None:
        """Stops listening and closes every phone's connection at once; remembers the switch as off."""
        with self._lock:
            self._settings["enabled"] = False
            self._error = None
            self._save_settings()
        self.shutdown()

    def shutdown(self) -> None:
        """Stops listening without changing the switch (the console is closing)."""
        thread, loop = self._thread, self._loop
        if thread is None:
            return
        if loop is not None and loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(self._close_server(), loop).result(timeout=5)
            except Exception:  # a phone that does not answer the closing: the loop is stopped anyway
                log.warning("the phone link did not close cleanly", exc_info=True)
            loop.call_soon_threadsafe(loop.stop)
        thread.join(5)
        self._thread = None
        with self._lock:
            self._pairing = None

    def _run(self, context: ssl.SSLContext, ready: threading.Event) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            port = self.enabled_port()
            self._requests = asyncio.Queue(WAITING_REQUESTS)
            try:
                server = loop.run_until_complete(self._open(context, port))
            except Exception as error:  # noqa: BLE001 — whatever it is, the window says it
                with self._lock:
                    self._error = describe(error, port) if isinstance(error, OSError) else f"Could not listen: {error}"
                if not isinstance(error, OSError):
                    log.error("the phone link could not start", exc_info=True)
                return
            with self._lock:
                self._server, self._error = server, None
                self._port = server.sockets[0].getsockname()[1]
            self._loop = loop
            try:
                loop.run_until_complete(self.mechanic.start(context))
            except Exception:  # noqa: BLE001 — the phones work without it
                log.error("Claude Mechanic could not start", exc_info=True)
            self.incoming.clear_incoming()
            loop.create_task(self._hand_over_all(self._requests))
            loop.create_task(self._relay_voice())
            loop.create_task(self._follow())
            ready.set()
            log.info("listening for phones on %s:%s", self.host, self._port)
            loop.run_forever()
            loop.run_until_complete(_cancel_the_rest())
            loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            with self._lock:
                self._server, self._port, self._names = None, 0, {}
            self._loop = None
            loop.close()
            ready.set()

    async def _open(self, context: ssl.SSLContext, port: int):
        return await serve(self._handle, self.host, port, ssl=context, compression=None, max_size=MAX_MESSAGE,
                           open_timeout=10, ping_interval=20, ping_timeout=20, close_timeout=2, logger=log,
                           server_header=None)

    def enabled_port(self) -> int:
        with self._lock:
            return self._settings["port"]

    async def _close_server(self) -> None:
        await self.mechanic.stop()
        server = self._server
        if server is not None:
            server.close(code=1001, reason="Phone switched off")
            await server.wait_closed()
        log.info("stopped listening for phones")

    # Pairing

    def start_pairing(self, addresses: list[str], console_name: str | None = None) -> str:
        """A new one-time pairing code, as the link the QR code holds: the console's addresses (the phone tries them
        in order), port, certificate fingerprint and the secret. Any earlier code stops working."""
        secret = secrets.token_urlsafe(16)
        with self._lock:
            self._pairing = (secret, self.clock() + PAIRING_SECONDS)
            self._paired = None
            port = self._port or self._settings["port"]
        query = urlencode({"v": 1, "a": ",".join(addresses), "p": port, "f": self.fingerprint(), "s": secret,
                           "n": console_name if console_name is not None else socket.gethostname()})
        return f"{LINK_SCHEME}://pair?{query}"

    def cancel_pairing(self) -> None:
        with self._lock:
            self._pairing = None

    def remove(self, device_id: str) -> None:
        """Forgets a paired phone: its key stops working, and its connection is closed now."""
        with self._lock:
            self._settings["devices"] = [d for d in self._settings["devices"] if d["id"] != device_id]
            self._save_settings()
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._close_device, device_id)

    def _close_device(self, device_id: str) -> None:
        for connection, owner in list(self._connections.items()):
            if owner == device_id:
                asyncio.get_running_loop().create_task(connection.close(NOT_PAIRED, "Removed from the console"))

    # What the phones are told

    def publish(self, state: dict) -> None:
        """What the console shows (the chat on air and every chat), for every connected phone: sent now if it
        changed, and to each phone as it connects."""
        text = json.dumps({"type": "state", **state}, ensure_ascii=False, sort_keys=True)
        chats = state.get("chats") if isinstance(state.get("chats"), list) else []
        projects = state.get("projects") if isinstance(state.get("projects"), list) else []
        apps = frozenset(c["app"] for p in projects if isinstance(p, dict) and isinstance(p.get("chats"), list)
                         for c in p["chats"] if isinstance(c, dict) and isinstance(c.get("app"), str))
        with self._lock:
            self._on_air = state.get("onAir") if isinstance(state.get("onAir"), str) else None
            self._chat_ids = frozenset(c["id"] for c in chats if isinstance(c, dict) and isinstance(c.get("id"), str))
            self._app_ids = apps
            if text == self._state:
                return
            self._state = text
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._send_all, text)

    def set_sessions(self, sessions: dict[str, str]) -> None:
        """Which session each chat's key stands for (the Claude app's id, or a running chat's own): what a phone may
        watch."""
        with self._lock:
            self._sessions = dict(sessions)

    def set_addresses(self, addresses: list[str]) -> None:
        """Where this computer can be reached now; every connected phone is told when it changes, and each phone as it
        connects."""
        with self._lock:
            if tuple(addresses) == self._addresses:
                return
            self._addresses = tuple(addresses)
            text = self._addresses_message()
        loop = self._loop
        if text is not None and loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._send_all, text)

    def _addresses_message(self) -> str | None:
        """Called with the lock held."""
        if not self._addresses:
            return None
        return json.dumps({"type": "addresses", "addresses": list(self._addresses),
                           "port": self._port or self._settings["port"]})

    def _silence(self) -> None:
        """The person talks into the phone: the voice (voice/mouth.cjs) stops and drops what it had yet to say, wherever
        it was to be heard, so that the sentences still on their way do not talk over the person (his report,
        2026-11-03). The voice's spool folder lies beside the bridge's inbox."""
        speak = self.inbox.parent / "speak"
        try:
            speak.mkdir(parents=True, exist_ok=True)
            (speak / "STOP").write_bytes(b"")
        except OSError as error:
            log.warning("Claude's voice could not be told to stop: %s", error)

    # A phone's full screen: what is said here, and how the voices sound

    def _stage(self, connection: ServerConnection, on: bool) -> None:
        if on:
            self._staged.add(connection)
        else:
            self._staged.discard(connection)
        with self._lock:
            self._staged_count = len(self._staged)

    def _voices(self, connection: ServerConnection, on: bool) -> None:
        if on:
            self._voiced.add(connection)
        else:
            self._voiced.discard(connection)
        with self._lock:
            self._voiced_count = len(self._voiced)

    def staged(self) -> bool:
        """Whether a phone's full screen is open now (the window then looks at what the mouth says)."""
        with self._lock:
            return self._staged_count > 0

    def said(self, text: str, ms: int) -> None:
        """A sentence that starts playing on the computer now: the subtitles of the phones whose full screen is open."""
        if self.staged():
            self._send_staged(json.dumps({"type": "said", "text": text, "ms": ms}, ensure_ascii=False))

    def live(self, claude: float, you: float) -> None:
        """One step of the voices (twenty a second, from the window's graphs): the louder of each two steps goes to the
        phones whose full screen or a conversation is open, while a voice is heard, and once more when both fall
        silent."""
        with self._lock:
            if not self._staged_count and not self._voiced_count:
                return
        live = self._live
        live[0], live[1], live[2] = max(live[0], claude), max(live[1], you), live[2] + 1
        if live[2] < LIVE_STEPS:
            return
        heard = live[0] > 0 or live[1] > 0
        if heard or live[3]:
            self._send_staged(json.dumps({"type": "live", "claude": round(live[0], 3), "you": round(live[1], 3)}),
                              voiced=True)
        self._live = [0.0, 0.0, 0, heard]

    def _send_staged(self, text: str, voiced: bool = False) -> None:
        """To the phones whose full screen is open, and with `voiced` to those showing a conversation too."""
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(lambda: [asyncio.get_running_loop().create_task(self._send(c, text))
                                               for c in self._staged | (self._voiced if voiced else set())])

    def _send_all(self, text: str) -> None:
        for connection in list(self._connections):
            asyncio.get_running_loop().create_task(self._send(connection, text))

    @staticmethod
    async def _send(connection: ServerConnection, text: str) -> None:
        try:
            await connection.send(text)
        except ConnectionClosed:
            pass

    # One phone's connection

    async def _handle(self, connection: ServerConnection) -> None:
        peer = connection.remote_address[0] if connection.remote_address else "?"
        try:
            first = await asyncio.wait_for(connection.recv(), self.hello_seconds)
            message = json.loads(first)
        except (TimeoutError, ValueError, TypeError):
            await self._refuse(connection, NOT_UNDERSTOOD, "Say hello first", peer)
            return
        except ConnectionClosed:
            return
        kind = message.get("type") if isinstance(message, dict) else None
        try:
            if kind == "pair":
                device_id, token, name = self._pair(message)
                if device_id is None:
                    await self._refuse(connection, BAD_PAIRING, "Pairing code not valid", peer)
                    return
                await connection.send(json.dumps({"type": "paired", "deviceId": device_id, "token": token}))
                log.info("paired %s from %s", name, peer)
            elif kind == "hello":
                device_id, name = self._check(message)
                if device_id is None:
                    await self._refuse(connection, NOT_PAIRED, "Not paired", peer)
                    return
                await connection.send(json.dumps({"type": "welcome"}))
            else:
                await self._refuse(connection, NOT_UNDERSTOOD, "Say hello first", peer)
                return
        except ConnectionClosed:
            return
        self._connections[connection] = device_id
        self._peers[connection] = peer
        with self._lock:
            self._names[connection] = (device_id, name)
            state = self._state
            addresses = self._addresses_message()
        self._seen(device_id)
        log.info("%s connected from %s", name, peer)
        try:
            await connection.send(state)
            if addresses is not None:
                await connection.send(addresses)
            await self.mechanic.phone_joined(connection)
            async for raw in connection:
                if isinstance(raw, bytes):
                    stream, data = stream_piece(raw)
                    if stream is not None:  # a helper's bytes, through the phone (mechanic.py), in order
                        await self.mechanic.stream_data(connection, stream, data)
                    else:
                        await self._piece(connection, device_id, raw)  # in order: a file's pieces follow one another
                else:
                    self._message(connection, device_id, raw)
        except ConnectionClosed:
            pass
        finally:
            self._connections.pop(connection, None)
            self._peers.pop(connection, None)
            self._watching.pop(connection, None)
            self._watch_asked.pop(connection, None)
            self._shown.pop(connection, None)
            self._stage(connection, False)
            self._voices(connection, False)
            self.mechanic.phone_gone(connection)
            with self._lock:
                self._names.pop(connection, None)
            self._seen(device_id)
            log.info("%s disconnected", name)

    def _message(self, connection: ServerConnection, device_id: str, raw) -> None:
        """What a connected phone asks for. Anything not understood is ignored: a newer phone app may know more."""
        try:
            message = json.loads(raw)
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        kind = message.get("type")
        if isinstance(kind, str) and kind.startswith("mech"):
            self.mechanic.phone_message(connection, message)
        elif kind == "forget":
            log.info("a phone unpaired itself")
            self.remove(device_id)
        elif kind == "remote":
            peer = self._peers.get(connection, "")
            if message.get("on") is True and self.port_keeper is not None and at_home(peer):
                self.port_keeper.phone_at_home(peer)
        elif kind == "silence":
            self._silence()
        elif kind == "stage":
            self._stage(connection, message.get("on") is True)
        elif kind == "voices":
            self._voices(connection, message.get("on") is True)
        elif kind == "watch":
            asyncio.get_running_loop().create_task(self._watch(connection, message.get("chat")))
        elif kind == "unwatch":
            self._watching.pop(connection, None)
            self._watch_asked.pop(connection, None)
        elif kind == "picture":
            asyncio.get_running_loop().create_task(self._picture(connection, message.get("id")))
        elif kind == "upload":
            asyncio.get_running_loop().create_task(self._begin_upload(connection, device_id, message))
        elif kind == "cancelUpload":
            self.incoming.cancel(device_id, message.get("id"))
        elif kind == "download":
            asyncio.get_running_loop().create_task(self._download(connection, message.get("id")))
        elif kind in ("send", "air", "open"):
            request_id = message.get("id")
            if not isinstance(request_id, str) or not 0 < len(request_id) <= REQUEST_ID_LENGTH:
                return  # no answer could be matched to it
            if kind == "open":
                self._answer(connection, request_id, self._open_chat(message.get("chat")))
                return
            request, reason = self._request(kind, message, device_id)
            if request is None:
                self._answer(connection, request_id, reason)
                return
            try:
                self._requests.put_nowait((connection, request_id, request))
            except asyncio.QueueFull:
                self._answer(connection, request_id, "Too many at once. Wait a moment, then try again.")

    def _request(self, kind: str, message: dict, device_id: str) -> tuple[dict | None, str]:
        """What to leave for the chats, or why it cannot be done (said at once, without asking the chats)."""
        with self._lock:
            on_air, chat_ids = self._on_air, self._chat_ids
        if kind == "send":
            text = message.get("text")
            text = text.strip() if isinstance(text, str) else ""
            files = message.get("files", [])
            if not text and not files:
                return None, "There is nothing to send."
            if len(text) > MAX_TEXT:
                return None, f"The message is too long: {MAX_TEXT} characters at most."
            if on_air is None:
                return None, "No chat is on air on the computer. Tap a chat in the list first."
            paths, reason = self.incoming.finished(device_id, files)
            if paths is None:
                return None, reason
            return {"kind": "message", "text": received.attached_text(text, [str(p) for p in paths])}, ""
        chat = message.get("chat")
        if not isinstance(chat, str) or chat not in chat_ids:
            return None, "That chat is not running on the computer any more."
        return {"kind": "air", "chat": chat}, ""

    def _open_chat(self, chat) -> str | None:
        """Opens a chat the console listed in the Claude app: None once asked, else why not."""
        with self._lock:
            known = self._app_ids
        if not isinstance(chat, str) or not APP_ID.match(chat) or chat not in known:
            return "That chat is not in the Claude app on the computer any more."
        try:
            opened = self.open_chat(chat)
        except Exception:  # noqa: BLE001 — the phone hears why; the link goes on
            log.warning("could not open a chat for a phone", exc_info=True)
            opened = False
        if opened is False:
            return "The computer could not open the Claude app."
        log.info("a phone opened chat %s", chat)
        return None

    def _answer(self, connection: ServerConnection, request_id: str, reason: str | None) -> None:
        """Tells the phone how its request went: done (reason None), or failed and why."""
        answer = {"type": "done", "id": request_id} if reason is None else \
            {"type": "failed", "id": request_id, "reason": reason}
        asyncio.get_running_loop().create_task(self._send(connection, json.dumps(answer, ensure_ascii=False)))

    # The files a phone sends with a message

    async def _begin_upload(self, connection: ServerConnection, device_id: str, message: dict) -> None:
        """A file begins (or goes on after the connection dropped): the phone hears how much of it is here."""
        upload_id = message.get("id")
        if not isinstance(upload_id, str) or not 0 < len(upload_id) <= REQUEST_ID_LENGTH:
            return  # no answer could be matched to it
        size = message.get("size")
        here, reason = await asyncio.to_thread(self.incoming.begin, device_id, upload_id, message.get("name"), size)
        await self._tell_upload(connection, "upload", upload_id, here, reason is None and here == size, reason)

    async def _piece(self, connection: ServerConnection, device_id: str, raw: bytes) -> None:
        """One piece of a file: a line of JSON, {"upload": id, "at"}, then its bytes."""
        end = raw.find(b"\n", 0, PIECE_HEADER)
        try:
            header = json.loads(raw[:end]) if end > 0 else None
        except ValueError:
            header = None
        upload_id, at = (header.get("upload"), header.get("at")) if isinstance(header, dict) else (None, None)
        if not isinstance(upload_id, str) or not 0 < len(upload_id) <= REQUEST_ID_LENGTH or not isinstance(at, int):
            return  # not understood: a newer phone app may send what this console does not know
        here, path, reason = await asyncio.to_thread(self.incoming.write, device_id, upload_id, at, raw[end + 1:])
        await self._tell_upload(connection, "uploading", upload_id, here, path is not None, reason)

    async def _tell_upload(self, connection: ServerConnection, kind: str, upload_id: str, here: int, whole: bool,
                           reason: str | None) -> None:
        """How a file is coming on (`kind`: as it begins, or after a piece): how much of it is here, that it is whole
        and kept, or why it cannot be."""
        if reason is not None:
            answer = {"type": "uploadFailed", "id": upload_id, "reason": reason}
        elif whole:
            answer = {"type": "uploaded", "id": upload_id}
        else:
            answer = {"type": kind, "id": upload_id, "received": here}
        await self._send(connection, json.dumps(answer, ensure_ascii=False))

    # The phones' requests, handed to the chats through the bridge's inbox

    async def _hand_over_all(self, requests: asyncio.Queue) -> None:
        """One request at a time, in the order they came: the next is left only once a chat took the one before."""
        self._clear_inbox()
        while True:
            connection, request_id, request = await requests.get()
            try:
                reason = await self._hand_over(request)
            except Exception as error:  # noqa: BLE001 — one request's trouble never stops the ones after it
                log.error("a phone's request could not be handed over", exc_info=True)
                reason = f"The console could not pass it on: {error}"
            self._answer(connection, request_id, reason)

    async def _hand_over(self, request: dict) -> str | None:
        """Leaves one request for the chats and waits for one to take it. None once taken, else why it was not."""
        try:
            path = self._leave(request)
        except OSError as error:
            log.warning("could not leave a request in %s: %s", self.inbox, error)
            return f"The console could not pass it on: {error.strerror or error}"
        deadline = time.monotonic() + self.inbox_seconds
        try:
            while time.monotonic() < deadline:
                await asyncio.sleep(INBOX_POLL)
                if not path.exists():
                    return None
        except asyncio.CancelledError:  # the link stops: what no chat took yet is taken back
            path.unlink(missing_ok=True)
            raise
        try:
            path.unlink()  # taken back: no chat acts on it any more
        except FileNotFoundError:
            return None  # a chat took it at the last moment
        except OSError as error:
            log.warning("could not take back a request: %s", error)
        return NOT_TAKEN[request["kind"]]

    def _leave(self, request: dict) -> Path:
        """Writes the request's file, only its owner can read it, all at once: named by the moment and a count, so the
        bridge takes requests in the order they were left."""
        self._sequence += 1
        return leave_request(self.inbox, request, self._sequence)

    def _clear_inbox(self) -> None:
        """Requests an earlier console left behind are of no use: the phone that sent them was answered long ago."""
        try:
            entries = list(self.inbox.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.name.endswith((".json", ".tmp")):
                entry.unlink(missing_ok=True)

    # The conversation a phone shows

    async def _watch(self, connection: ServerConnection, key) -> None:
        """Sends the last messages of the chat, and from then on each new one (_follow). A chat whose transcript is
        not found shows no messages. Only the latest chat a phone asked for is shown, however the reads end."""
        self._watching.pop(connection, None)
        asked = self._watch_asked[connection] = object()
        with self._lock:
            session = self._sessions.get(key) if isinstance(key, str) else None
        path = await asyncio.to_thread(transcript.find, session) if session else None
        items: list[transcript.Message] = []
        followed = transcript.Transcript(path) if path is not None else None
        if followed is not None:
            try:
                items = await asyncio.to_thread(followed.last)
            except OSError as error:
                log.warning("could not read a chat's transcript: %s", error)
                followed = None
        if self._watch_asked.get(connection) is not asked or connection not in self._connections:
            return  # another chat was asked for meanwhile, or the phone went
        if followed is not None:
            self._watching[connection] = (key, followed)
        await self._tell_messages(connection, key if isinstance(key, str) else None, items, True)

    async def _follow(self) -> None:
        """Once a second, what was added to each conversation a phone shows."""
        while True:
            await asyncio.sleep(FOLLOW_POLL)
            for connection, (key, followed) in list(self._watching.items()):
                try:
                    items = await asyncio.to_thread(followed.more)
                except Exception:  # noqa: BLE001 — one look's trouble never stops the next
                    log.warning("could not follow a chat's transcript", exc_info=True)
                    continue
                if items and self._watching.get(connection, (None, None))[1] is followed:
                    await self._tell_messages(connection, key, items, False)

    async def _tell_messages(self, connection: ServerConnection, key: str | None, items: list[transcript.Message],
                             replace: bool) -> None:
        """Sends messages, and remembers their pictures and files: a phone may ask only for those it was told of."""
        shown = self._shown.setdefault(connection, {})
        for message in items:
            for attachment in message.attachments:
                shown.pop(attachment.id, None)
                shown[attachment.id] = attachment
        while len(shown) > SHOWN_ATTACHMENTS:
            shown.pop(next(iter(shown)))
        await self._send(connection, json.dumps({"type": "messages", "chat": key,
                                                 "items": [m.as_json() for m in items], "replace": replace},
                                                ensure_ascii=False))

    async def _picture(self, connection: ServerConnection, picture_id) -> None:
        """One picture the phone was shown, made small for it; read off the loop, a phone's picture at a time."""
        attachment = self._shown.get(connection, {}).get(picture_id) if isinstance(picture_id, str) else None
        if attachment is None:
            return  # not one this phone was told of: nothing to say
        try:
            data = await asyncio.to_thread(pictures.for_phone, attachment)
        except Exception:  # noqa: BLE001 — a picture that cannot be made is a missing one
            log.warning("could not make a picture for the phone", exc_info=True)
            data = None
        answer = {"type": "picture", "id": picture_id}
        if data is None:
            answer["missing"] = True
        else:
            answer.update(media="image/jpeg", data=base64.b64encode(data).decode("ascii"))
        await self._send(connection, json.dumps(answer))

    async def _download(self, connection: ServerConnection, file_id) -> None:
        """A picture or file of the conversation the phone was shown, whole, as it is on this computer, for the phone
        to open or keep. Its pieces go one after another (the connection takes them as fast as the phone does)."""
        attachment = self._shown.get(connection, {}).get(file_id) if isinstance(file_id, str) else None
        if attachment is None:
            return  # not one this phone was told of: nothing to say

        async def failed(reason: str) -> None:
            await self._send(connection, json.dumps({"type": "downloadFailed", "id": file_id, "reason": reason}))

        name, media = attachment.whole()
        try:
            size = len(attachment.data) if attachment.data is not None else os.path.getsize(attachment.path)
        except (OSError, TypeError):
            await failed("It is not on the computer any more.")
            return
        if size > received.MAX_FILE:
            await failed(f"It is too large for the phone: {received.MAX_FILE >> 20} MB at most.")
            return
        await self._send(connection, json.dumps({"type": "download", "id": file_id, "name": name, "size": size,
                                                 "media": media}, ensure_ascii=False))
        at = 0
        try:
            while at < size:
                if attachment.data is not None:
                    piece = attachment.data[at:at + DOWNLOAD_PIECE]
                else:
                    piece = await asyncio.to_thread(_read_piece, attachment.path, at, DOWNLOAD_PIECE)
                if not piece:
                    raise OSError("it got shorter while it was being sent")
                header = json.dumps({"download": file_id, "at": at}).encode("utf-8")
                await connection.send(header + b"\n" + piece)
                at += len(piece)
        except ConnectionClosed:
            return
        except OSError as error:
            log.warning("could not send a file to the phone: %s", error)
            await failed(f"The computer could not read it: {error.strerror or error}")
            return
        await self._send(connection, json.dumps({"type": "downloaded", "id": file_id}))
        log.info("a phone got a file of %d bytes", size)

    # Claude's voice, to the phones

    async def _relay_voice(self) -> None:
        """Looks a few times a second for what the mouth left for the phone, and sends it."""
        while True:
            await asyncio.sleep(VOICE_POLL)
            try:
                await self._relay_once()
            except Exception:  # noqa: BLE001 — one bad look never stops the voice for good
                log.warning("Claude's voice could not be sent to the phone", exc_info=True)

    async def _relay_once(self) -> None:
        """A stop or a finish goes to every connected phone at once; then each clip in turn, removed once a phone has
        it. With no phone connected, the clips wait."""
        signal, clips = collect(self.voice, time.time())
        if not self._connections:
            return
        if signal is not None:
            text = json.dumps({"type": "voiceStop" if signal == STOP else "voiceFinish"})
            for connection in list(self._connections):
                await self._send(connection, text)
        for clip in clips:
            try:
                data = clip.read_bytes()
            except OSError:
                continue  # dropped meanwhile
            delivered = False
            for connection in list(self._connections):
                try:
                    await connection.send(data)
                    delivered = True
                except ConnectionClosed:
                    pass
            if not delivered:
                return  # every phone went away: the rest wait for one to come back
            clip.unlink(missing_ok=True)

    async def _refuse(self, connection: ServerConnection, code: int, reason: str, peer: str) -> None:
        log.info("refused a connection from %s: %s", peer, reason)
        await asyncio.sleep(REFUSED_DELAY)
        await connection.close(code, reason)

    def _pair(self, message: dict) -> tuple[str | None, str | None, str]:
        secret = message.get("secret")
        name = clean_name(message.get("device"))
        with self._lock:
            pairing = self._pairing
            if (not isinstance(secret, str) or pairing is None or self.clock() >= pairing[1]
                    or not hmac.compare_digest(secret.encode("utf-8"), pairing[0].encode("utf-8"))):
                return None, None, name
            self._pairing = None  # once
            self._paired = name
            device_id, token = secrets.token_hex(8), secrets.token_urlsafe(32)
            now = self.clock()
            self._settings["devices"].append({"id": device_id, "name": name, "tokenHash": token_hash(token),
                                              "pairedAt": now, "lastSeen": now})
            self._save_settings()
        return device_id, token, name

    def _check(self, message: dict) -> tuple[str | None, str]:
        device_id, token = message.get("deviceId"), message.get("token")
        if not isinstance(device_id, str) or not isinstance(token, str):
            return None, ""
        wanted = token_hash(token).encode("ascii")
        with self._lock:
            for d in self._settings["devices"]:
                if d["id"] == device_id and hmac.compare_digest(d["tokenHash"].encode("ascii"), wanted):
                    return device_id, clean_name(d.get("name"))
        return None, ""

    def _seen(self, device_id: str) -> None:
        with self._lock:
            for d in self._settings["devices"]:
                if d["id"] == device_id:
                    d["lastSeen"] = self.clock()
                    self._save_settings()
                    return


def _read_piece(path: str, at: int, count: int) -> bytes:
    with open(path, "rb") as file:
        file.seek(at)
        return file.read(count)


def at_home(address: str) -> bool:
    """A home-network address (private IPv4), not Tailscale's 100.64.0.0/10 nor this computer itself."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return (ip.version == 4 and ip.is_private and not ip.is_loopback
            and ip not in ipaddress.ip_network("100.64.0.0/10"))


async def _cancel_the_rest() -> None:
    """What is still running when the loop stops (a send to a phone that went away…) is cancelled, not left behind."""
    tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def describe(error: OSError, port: int) -> str:
    if error.errno == errno.EADDRINUSE:
        return f"Port {port} is already used by another program."
    if error.errno in (errno.EACCES, errno.EPERM):
        return f"This computer does not let the console listen on port {port}."
    return f"Could not listen on port {port}: {error.strerror or error}"
