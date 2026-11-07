"""The dictation key: one key the person chooses, heard whatever window is in front.

Linux: the desktop's own global shortcuts (the xdg-desktop-portal's GlobalShortcuts: GNOME 48 and later, KDE Plasma 6).
The desktop asks the person in a window of its own which key to use, keeps it for the console, and says when the key
goes down and when it comes up. The console first says who it is (the portal's Registry: the id of its application
entry, which must exist as a desktop file, measured 2026-11-01), so the key is kept for the console, not for whatever
program started it.

Windows: Windows' own hot key (RegisterHotKey), on a thread with a message loop of its own. Windows has no window to
choose a key in, so the console asks for it (dictation_ui), and keeps it as the key's id ("Ctrl+Alt+Space", as Qt
writes it). Windows says when the key goes down, not when it comes up: that is seen by looking at the key until it is
let go.

Measured on GNOME 50 (2026-11-01): the desktop says the key went down again and again while it is held (the
keyboard's repeat) and that it came up once, when it does; the repeats are left out here. Its ConfigureShortcuts opens
nothing, it binds shortcuts once a session (a second BindShortcuts fails at once), and binding an id it keeps a key
for asks nothing: another key is chosen in a new session, by binding a shortcut of a new id, which the desktop asks the
person about. A key it keeps from before is given again, without asking, by binding the same id.

No Qt here: the calls wait for the desktop's answers (start and choose run on a thread of their own), and on_press,
on_release and on_change come on the bus's thread."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time

from voice_console.autostart import APP_ID
from voice_console.session_bus import BusError, SessionBus, Variant

SHORTCUT_ID = "dictate"
DESCRIPTION = "Dictate to Claude"
PORTAL, PORTAL_PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
GLOBAL = "org.freedesktop.portal.GlobalShortcuts"
REQUEST = "org.freedesktop.portal.Request"
REGISTRY = "org.freedesktop.host.portal.Registry"
SESSION = "org.freedesktop.portal.Session"
ANSWER_SECONDS = 15.0
CHOOSE_SECONDS = 600.0  # the person picks a key in the desktop's window
NOT_GIVEN = "This desktop does not give the console a key of its own."

log = logging.getLogger(__name__)


def supported() -> bool:
    return sys.platform.startswith(("linux", "win"))


# Windows' hot keys
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
HOTKEY_ID = 1
RELEASE_LOOK = 0.02  # seconds between looks at a key held down, for when it is let go
MODIFIERS = {"Ctrl": MOD_CONTROL, "Alt": MOD_ALT, "Shift": MOD_SHIFT, "Meta": MOD_WIN}
NAMED_KEYS = {"Space": 0x20, "Return": 0x0D, "Enter": 0x0D, "Tab": 0x09, "Esc": 0x1B, "Backspace": 0x08,
              "Ins": 0x2D, "Del": 0x2E, "Home": 0x24, "End": 0x23, "PgUp": 0x21, "PgDown": 0x22, "Left": 0x25,
              "Up": 0x26, "Right": 0x27, "Down": 0x28, "Pause": 0x13, "Print": 0x2C, "ScrollLock": 0x91}
TAKEN = "Windows did not give the console that key: another program has it. Choose another."


def windows_key(text: str | None) -> tuple[int, int] | None:
    """A key as Qt writes it ("Ctrl+Alt+Space", "Meta+F9") as Windows' modifiers and key code; None for none, or for
    one Windows cannot take as a hot key."""
    if not text:
        return None
    modifiers, key = 0, None
    for part in text.split("+"):
        if part in MODIFIERS:
            modifiers |= MODIFIERS[part]
        elif key is None and part:
            key = part
        else:
            return None
    if key is None:
        return None
    if len(key) == 1 and key.isascii() and key.isalnum():
        return modifiers, ord(key.upper())
    if key[0] == "F" and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        return modifiers, 0x6F + int(key[1:])
    if key in NAMED_KEYS:
        return modifiers, NAMED_KEYS[key]
    return None


class WindowsShortcut:
    """The key on Windows, with PortalShortcut's ways (trigger, problem, ready, shortcut_id; start, choose, stop). The
    person chooses it in the console (`chooses_in_console`), which hands it over with use(). `user32`/`kernel32`
    stand in for Windows' own in tests."""

    chooses_in_console = True

    def __init__(self, on_press, on_release, on_change, shortcut_id: str = "", user32=None, kernel32=None):
        self.on_press, self.on_release, self.on_change = on_press, on_release, on_change
        self.shortcut_id = shortcut_id if windows_key(shortcut_id) else SHORTCUT_ID
        self.trigger: str | None = shortcut_id if windows_key(shortcut_id) else None
        self.problem: str | None = None
        self.ready = False
        self._user32 = user32
        self._kernel32 = kernel32
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None

    def start(self, bind_again: bool = False) -> bool:
        """Takes the key kept from before, if there is one."""
        self.ready = True
        if self.trigger is not None:
            self._listen()
        self.on_change()
        return True

    def choose(self) -> None:
        """The console asks for the key (dictation_ui) and hands it over with use()."""

    def use(self, text: str | None) -> None:
        """The key the person chose in the console; None or one Windows cannot take: the key before stays."""
        if windows_key(text) is None or text == self.trigger:
            self.on_change()
            return
        before = self.trigger
        self._unlisten()
        self.trigger = self.shortcut_id = text
        if not self._listen() and before is not None:  # another program has it: the key before is taken back
            problem = self.problem
            self.trigger = self.shortcut_id = before
            self._listen()
            self.problem = problem
        self.on_change()

    def stop(self) -> None:
        self._unlisten()
        self.ready = False

    def _dlls(self):
        if self._user32 is None:
            self._user32, self._kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        return self._user32, self._kernel32

    def _listen(self) -> bool:
        """Takes the key on a thread of its own; False, with `problem` set, when Windows does not give it."""
        started = threading.Event()
        taken = []
        self._thread = threading.Thread(target=self._loop, args=(started, taken), name="dictation-key", daemon=True)
        self._thread.start()
        started.wait(2.0)
        if not taken:
            self._thread.join(timeout=1.0)
            self._thread = None
            self.problem = TAKEN
            return False
        self.problem = None
        return True

    def _loop(self, started: threading.Event, taken: list) -> None:
        from ctypes import wintypes  # noqa: PLC0415 — Windows' types, on Windows only

        user32, kernel32 = self._dlls()
        modifiers, key = windows_key(self.trigger)
        self._thread_id = kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, HOTKEY_ID, modifiers | MOD_NOREPEAT, key):
            log.warning("Windows did not give the dictation key %s", self.trigger)
            started.set()
            return
        taken.append(True)
        started.set()
        message = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message != WM_HOTKEY:
                    continue
                self.on_press()
                while user32.GetAsyncKeyState(key) & 0x8000:
                    time.sleep(RELEASE_LOOK)
                self.on_release()
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)

    def _unlisten(self) -> None:
        thread, thread_id = self._thread, self._thread_id
        self._thread = self._thread_id = None
        if thread is not None and thread_id is not None:
            self._dlls()[0].PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
            thread.join(timeout=2.0)


class PortalShortcut:
    """The key through the desktop portal. `trigger`: the key as the desktop describes it ("Ctrl+Alt+Space"), None
    while none is chosen; `problem`: why there can be none, in words, or None; `shortcut_id`: the id the desktop keeps
    the key under (a new one each time the person changes it)."""

    def __init__(self, on_press, on_release, on_change, bus_factory=SessionBus, app_id: str = APP_ID,
                 shortcut_id: str = SHORTCUT_ID):
        self.on_press, self.on_release, self.on_change = on_press, on_release, on_change
        self.bus_factory = bus_factory
        self.app_id = app_id
        self.shortcut_id = shortcut_id
        self._down = False  # the key is down: the desktop's repeats of it are left out
        self._bound = False  # this session bound its shortcut already: another needs a new session
        self._sessions = 0
        self.trigger: str | None = None
        self.problem: str | None = None
        self.ready = False
        self._bus = None
        self._session: str | None = None
        self._sender = ""
        self._count = 0
        self._lock = threading.Lock()
        self._answers: dict[str, list] = {}  # a request's path → [event, (code, results)]

    def start(self, bind_again: bool = False) -> bool:
        """Opens the session with the desktop and learns the key, if one was chosen; `bind_again`: one was chosen
        before (the console was restarted), so it is asked for again, which the desktop gives without asking the
        person. False, with `problem` set, when the desktop gives no key."""
        try:
            bus = self.bus_factory()
        except (OSError, BusError) as error:
            log.warning("no session bus for the dictation key: %s", error)
            return self._fail("The desktop's session bus could not be reached.")
        self._bus = bus
        self._sender = bus.unique_name.lstrip(":").replace(".", "_")
        bus.on_signal(self._heard)
        try:
            bus.add_match(f"type='signal',interface='{REQUEST}',member='Response'")
            bus.add_match(f"type='signal',interface='{GLOBAL}'")
            try:
                bus.call(PORTAL, PORTAL_PATH, REGISTRY, "Register", "sa{sv}", (self.app_id, {}))
            except BusError as error:  # an older portal, or no application entry: known by how it was started
                log.warning("the portal did not take the console's id: %s", error)
            if not self._new_session():
                return self._fail(NOT_GIVEN)
            self._list()
            if self.trigger is None and bind_again:
                self._bind(ANSWER_SECONDS)
        except BusError as error:
            log.warning("the desktop gives no dictation key: %s", error)
            return self._fail(NOT_GIVEN)
        self.ready = True
        self.on_change()
        return True

    def choose(self) -> None:
        """The person picks the key (or another) in the desktop's own window; on_change hears the outcome. Another
        key is asked for under a new id: the desktop asks nothing for an id it has a key for."""
        if self._session is None:
            return
        try:
            if self.trigger is None and not self._bound:
                self._bind(CHOOSE_SECONDS)
            else:
                old = self.shortcut_id, self.trigger
                if self.trigger is not None:
                    self.shortcut_id = f"{SHORTCUT_ID}-{int(time.time())}"
                self.trigger = None
                if not self._new_session():
                    raise BusError("the desktop opened no new session")
                self._bind(CHOOSE_SECONDS)
                if self.trigger is None and old[1] is not None:  # cancelled: the key before stays
                    self.shortcut_id = old[0]
                    if self._new_session():
                        self._bind(ANSWER_SECONDS)
        except BusError as error:
            log.warning("the dictation key could not be chosen: %s", error)
            self.problem = "The desktop's window to choose a key could not be opened."
        self.on_change()

    def stop(self) -> None:
        bus, self._bus, self._session, self.ready = self._bus, None, None, False
        if bus is not None:
            bus.close()  # the desktop ends the session, and lets go of the key, with the connection

    # The desktop's answers

    def _new_session(self) -> bool:
        """A session of the desktop's own for the key, the one before closed (which lets go of its key)."""
        if self._session is not None:
            try:
                self._bus.call(PORTAL, self._session, SESSION, "Close")
            except BusError:
                pass  # gone already
            self._session = None
        self._sessions += 1
        session_token = Variant("s", f"voiceconsole{os.getpid()}_{self._sessions}")
        code, results = self._request("CreateSession", "a{sv}", lambda token: (
            {"handle_token": Variant("s", token), "session_handle_token": session_token},), ANSWER_SECONDS)
        if code != 0 or not isinstance(results.get("session_handle"), str):
            return False
        self._session, self._bound, self._down = results["session_handle"], False, False
        return True

    def _bind(self, seconds: float) -> None:
        code, results = self._request("BindShortcuts", "oa(sa{sv})sa{sv}", lambda token: (
            self._session, [(self.shortcut_id, {"description": Variant("s", DESCRIPTION)})], "",
            {"handle_token": Variant("s", token)}), seconds)
        self._bound = True
        log.info("dictation key: the desktop bound %s: %s %s", self.shortcut_id, code, results.get("shortcuts"))
        if code == 0:
            self._take(results.get("shortcuts") or [])

    def _list(self) -> None:
        code, results = self._request("ListShortcuts", "oa{sv}", lambda token: (
            self._session, {"handle_token": Variant("s", token)}), ANSWER_SECONDS)
        log.info("dictation key: the desktop lists %s %s", code, results.get("shortcuts"))
        if code == 0:
            self._take(results.get("shortcuts") or [])

    def _take(self, shortcuts) -> None:
        for shortcut_id, properties in shortcuts:
            if shortcut_id == self.shortcut_id and isinstance(properties, dict):
                described = properties.get("trigger_description")
                self.trigger = described if isinstance(described, str) and described else self.trigger or "Set"
                self.problem = None

    def _request(self, method: str, signature: str, body_for, seconds: float) -> tuple[int, dict]:
        """Calls one of the portal's methods that answers later, with a Response signal on a request object of its
        own, and waits for that answer: (0 done, 1 cancelled, 2 other; its results)."""
        with self._lock:
            self._count += 1
            token = f"voiceconsole{os.getpid()}_{self._count}"
            path = f"{PORTAL_PATH}/request/{self._sender}/{token}"
            waiting = [threading.Event(), (2, {})]
            self._answers[path] = waiting
        try:
            self._bus.call(PORTAL, PORTAL_PATH, GLOBAL, method, signature, body_for(token))
        except BusError:
            with self._lock:
                self._answers.pop(path, None)
            raise
        waiting[0].wait(seconds)
        with self._lock:
            self._answers.pop(path, None)
        return waiting[1]

    def _heard(self, path, interface, member, body) -> None:
        if interface == REQUEST and member == "Response":
            with self._lock:
                waiting = self._answers.get(path)
            if waiting is not None and len(body) == 2:
                waiting[1] = (body[0], body[1] if isinstance(body[1], dict) else {})
                waiting[0].set()
        elif interface == GLOBAL and body and body[0] == self._session:
            if member == "Activated" and len(body) > 1 and body[1] == self.shortcut_id:
                if not self._down:  # else the keyboard's repeat while it is held
                    self._down = True
                    self.on_press()
            elif member == "Deactivated" and len(body) > 1 and body[1] == self.shortcut_id:
                self._down = False
                self.on_release()
            elif member == "ShortcutsChanged" and len(body) > 1:
                self._take(body[1])
                self.on_change()

    def _fail(self, problem: str) -> bool:
        self.problem = problem
        self.ready = False
        self.on_change()
        return False
