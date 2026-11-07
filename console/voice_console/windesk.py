"""`desk` on Windows: the same calls the GNOME extension answers on Linux (desk.py), done with Windows' own window
functions, in the process that asks. Version, Monitors, Windows, Apps, Open and Act need nothing kept between calls,
so the `desk` command Claude runs answers them by itself. Stage and Cycle keep the stage's deck of windows, so they
belong to the console's own process (stage_actions), which holds one Service for as long as it runs.

The stage, as on GNOME: while the console's full screen is up, a window that opens on its screen (or anywhere, for an
app opened through Open just before) goes to the stage's middle and stays over the stage (topmost), one card of a
deck, an upright one (a phone's picture) at its own shape, in a taller room, the others on all of the middle (spot);
Cycle deals the
deck: the window in front goes to the back, or the one at the back comes to the front. Windows
has no window-created signal for other programs, so the stage looks at the windows a few times a second. "arrows":
"always" takes the deck's two keys from the whole desktop (Windows' hot keys) while the stage is up.

Windows are numbered by their handle (HWND), screens in Windows' own order. Every answer is JSON, as the extension's."""

from __future__ import annotations

import ctypes
import json
import logging
import os
import sys
import threading
import time

log = logging.getLogger(__name__)

VERSION = 3  # the extension's, whose calls these are
ACTIONS = ("focus", "close", "minimize", "maximize", "unmaximize", "fullscreen", "unfullscreen", "monitor")
OPENED_SECONDS = 15.0  # a window of an app opened through Open, this soon after, goes to the stage from any screen
LOOK_SECONDS = 0.25  # how often the stage looks for windows that opened
SETTLE_SECONDS = 0.4  # a window is placed once it has been there this long (it sizes itself first)
HOLD_SECONDS = 3.0  # after it is placed, a window that puts itself back where it was is placed again (Chrome did)
KEY_CODES = {"updown": ((0x28, 1), (0x26, -1)), "leftright": ((0x27, 1), (0x25, -1)),
             "pageupdown": ((0x22, 1), (0x21, -1))}

# Windows' numbers
GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, GW_OWNER = -20, 0x80, 0x8, 4
SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE, SW_SHOW = 6, 3, 9, 5
WM_CLOSE, WM_HOTKEY, WM_QUIT = 0x0010, 0x0312, 0x0012
HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40
DWMWA_CLOAKED = 14
MONITOR_DEFAULTTONEAREST = 2
VK_MENU, KEYEVENTF_KEYUP = 0x12, 0x2
MOD_NOREPEAT = 0x4000


class Win32:
    """The few window functions used, over ctypes; tests give a fake with the same methods."""

    def __init__(self):
        from ctypes import wintypes as wt  # noqa: PLC0415 — Windows only
        self.wt = wt
        # Their own copies, with every function's types said: without them ctypes passes a number as a 32-bit int,
        # and HWND_TOPMOST (-1) reached Windows as 0xFFFFFFFF, no window at all, so SetWindowPos did nothing (the
        # stage's windows stayed where they were, 2026-11-03).
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.dwm = ctypes.WinDLL("dwmapi")
        u = self.user32
        types = {
            "IsWindowVisible": ([wt.HWND], wt.BOOL), "GetWindow": ([wt.HWND, wt.UINT], wt.HWND),
            "GetWindowLongW": ([wt.HWND, ctypes.c_int], wt.LONG), "GetWindowTextLengthW": ([wt.HWND], ctypes.c_int),
            "GetWindowTextW": ([wt.HWND, wt.LPWSTR, ctypes.c_int], ctypes.c_int),
            "GetWindowThreadProcessId": ([wt.HWND, ctypes.POINTER(wt.DWORD)], wt.DWORD),
            "GetWindowRect": ([wt.HWND, ctypes.POINTER(wt.RECT)], wt.BOOL), "GetForegroundWindow": ([], wt.HWND),
            "IsIconic": ([wt.HWND], wt.BOOL), "IsZoomed": ([wt.HWND], wt.BOOL),
            "MonitorFromWindow": ([wt.HWND, wt.DWORD], wt.HMONITOR),
            "GetMonitorInfoW": ([wt.HMONITOR, ctypes.c_void_p], wt.BOOL),
            "ShowWindow": ([wt.HWND, ctypes.c_int], wt.BOOL),
            "PostMessageW": ([wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM], wt.BOOL),
            "SetForegroundWindow": ([wt.HWND], wt.BOOL),
            "SetWindowPos": ([wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT],
                             wt.BOOL),
            "keybd_event": ([wt.BYTE, wt.BYTE, wt.DWORD, ctypes.c_void_p], None),
        }
        for name, (arguments, result) in types.items():
            function = getattr(u, name)
            function.argtypes, function.restype = arguments, result
        self.dwm.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]

    def windows(self) -> list[int]:
        """Every top-level window, front first."""
        found = []
        callback = ctypes.WINFUNCTYPE(ctypes.c_bool, self.wt.HWND, self.wt.LPARAM)(
            lambda hwnd, _: found.append(int(hwnd or 0)) or True)
        self.user32.EnumWindows(callback, 0)
        return found

    def shown(self, hwnd: int) -> bool:
        """A window a person would call a window: visible, in the taskbar's kind, not hidden by Windows (cloaked)."""
        user32 = self.user32
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, GW_OWNER):
            return False
        if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return False
        cloaked = ctypes.c_int(0)
        self.dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return cloaked.value == 0 and bool(self.title(hwnd))

    def title(self, hwnd: int) -> str:
        length = self.user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        self.user32.GetWindowTextW(hwnd, buffer, length + 1)
        return buffer.value

    def pid(self, hwnd: int) -> int:
        pid = self.wt.DWORD(0)
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def rect(self, hwnd: int) -> tuple[int, int, int, int]:
        r = self.wt.RECT()
        self.user32.GetWindowRect(hwnd, ctypes.byref(r))
        return r.left, r.top, r.right - r.left, r.bottom - r.top

    def state(self, hwnd: int) -> dict:
        return {"focused": int(self.user32.GetForegroundWindow() or 0) == hwnd,
                "minimized": bool(self.user32.IsIconic(hwnd)), "maximized": bool(self.user32.IsZoomed(hwnd)),
                "topmost": bool(self.user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST)}

    def monitors(self) -> list[dict]:
        """The screens, in Windows' order: their rectangles, device names, and which is the main one."""
        wt = self.wt

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD),
                        ("szDevice", wt.WCHAR * 32)]

        found = []

        def each(monitor, _dc, _rect, _data):
            info = MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(MONITORINFOEXW)
            self.user32.GetMonitorInfoW(monitor, ctypes.byref(info))
            r = info.rcMonitor
            found.append({"handle": int(monitor), "x": r.left, "y": r.top, "width": r.right - r.left,
                          "height": r.bottom - r.top, "primary": bool(info.dwFlags & 1), "name": info.szDevice})
            return True

        callback = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)(each)
        self.user32.EnumDisplayMonitors(None, None, callback, 0)
        return found

    def monitor_of(self, hwnd: int) -> int:
        return int(self.user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST) or 0)

    def _check(self, done: bool, what: str) -> None:
        if not done:
            log.info("windows: %s failed (error %d)", what, ctypes.get_last_error())

    def show(self, hwnd: int, how: int) -> None:
        self.user32.ShowWindow(hwnd, how)

    def close(self, hwnd: int) -> None:
        self.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    def front(self, hwnd: int) -> None:
        """To the front, with the keys: Windows lets a program bring another forward only just after a key, so Alt
        is pressed and let go first (nothing reads it)."""
        if self.user32.IsIconic(hwnd):
            self.user32.ShowWindow(hwnd, SW_RESTORE)
        self.user32.keybd_event(VK_MENU, 0, 0, 0)
        self.user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        self.user32.SetForegroundWindow(hwnd)

    def place(self, hwnd: int, x: int, y: int, width: int, height: int, topmost: bool) -> None:
        self._check(self.user32.SetWindowPos(hwnd, HWND_TOPMOST if topmost else HWND_NOTOPMOST, x, y, width, height,
                                             SWP_SHOWWINDOW), "placing a window")

    def layer(self, hwnd: int, topmost: bool, activate: bool = False) -> None:
        """Over (or no longer over) every other window; as the top one of its layer."""
        flags = SWP_NOMOVE | SWP_NOSIZE | (0 if activate else SWP_NOACTIVATE)
        self._check(self.user32.SetWindowPos(hwnd, HWND_TOPMOST if topmost else HWND_NOTOPMOST, 0, 0, 0, 0, flags),
                    "layering a window")

    def app_name(self, pid: int) -> str:
        try:
            import psutil  # noqa: PLC0415 — with the console's sound on Windows
            return os.path.splitext(psutil.Process(pid).name())[0]
        except Exception:  # noqa: BLE001 — a process that went, or one not ours to read
            return ""


class Desk:
    """The calls that need nothing kept: what the `desk` command and the console both ask."""

    def __init__(self, win: Win32 | None = None, apps=None, opener=None, own_pid: int | None = None):
        self.win = win or Win32()
        self._apps = apps  # () -> the shelves' apps (shelves.installed by default)
        self._opener = opener or (lambda path: os.startfile(path))  # noqa: S606 — a Start menu shortcut
        self.own_pid = os.getpid() if own_pid is None else own_pid

    def apps(self) -> list:
        """The Start menu's apps and the Microsoft Store's (Windows 11's own Notepad, Photos and Calculator are Store
        apps: with the Start menu's alone, `vcdesk open Notepad` found none, 2026-11-03)."""
        if self._apps is not None:
            return self._apps()
        from voice_console import shelves  # noqa: PLC0415
        return shelves.installed()

    # The calls

    def Version(self) -> dict:  # noqa: N802 — the extension's names
        return {"version": VERSION, "shell": None, "system": "windows"}

    def Monitors(self) -> list[dict]:  # noqa: N802
        return [{"index": i, "x": m["x"], "y": m["y"], "width": m["width"], "height": m["height"],
                 "primary": m["primary"], "name": m["name"]} for i, m in enumerate(self.win.monitors())]

    def Windows(self) -> list[dict]:  # noqa: N802
        return [self.describe(hwnd) for hwnd in self.person_windows()]

    def Apps(self, query: str = "") -> list[dict]:  # noqa: N802
        lower = query.strip().lower()
        return [{"id": app.id, "name": app.name} for app in self.apps()
                if not lower or lower in app.name.lower() or lower in app.id.lower()]

    def Open(self, name: str) -> dict:  # noqa: N802
        app = self.find_app(name)
        if app is None:
            return {"ok": False, "error": f'no app called "{name}"'}
        try:
            self._opener(app.path)
        except OSError as error:
            return {"ok": False, "error": f"{app.name} could not be opened: {error}"}
        self.opened(app)
        return {"ok": True, "app": app.name, "appId": app.id}

    def Act(self, hwnd: int, action: str, value: int = 0) -> dict:  # noqa: N802
        if hwnd not in self.person_windows():
            return {"ok": False, "error": f"no window {hwnd}"}
        if action not in ACTIONS:
            return {"ok": False, "error": f'no action "{action}"; there are: {", ".join(ACTIONS)}'}
        win = self.win
        if action == "focus":
            win.front(hwnd)
        elif action == "close":
            win.close(hwnd)
        elif action == "minimize":
            win.show(hwnd, SW_MINIMIZE)
        elif action == "maximize":
            win.show(hwnd, SW_MAXIMIZE)
        elif action == "unmaximize":
            win.show(hwnd, SW_RESTORE)
        elif action in ("fullscreen", "unfullscreen"):
            return {"ok": False, "error": "Windows has no full screen for another program's window: maximize it "
                                          "instead (the app's own key, often F11, does it)."}
        elif action == "monitor":
            monitors = win.monitors()
            if not 0 <= value < len(monitors):
                return {"ok": False, "error": f"no screen {value}"}
            self.move_to(hwnd, monitors[value])
        return {"ok": True, "window": self.describe(hwnd)}

    # Helpers

    def person_windows(self) -> list[int]:
        return [hwnd for hwnd in self.win.windows() if self.win.shown(hwnd)]

    def describe(self, hwnd: int) -> dict:
        win = self.win
        x, y, width, height = win.rect(hwnd)
        handles = [m["handle"] for m in win.monitors()]
        monitor = win.monitor_of(hwnd)
        pid = win.pid(hwnd)
        return {"id": hwnd, "title": win.title(hwnd), "app": win.app_name(pid), "appId": "", "pid": pid,
                "monitor": handles.index(monitor) if monitor in handles else -1, "workspace": 0,
                "x": x, "y": y, "width": width, "height": height, "fullscreen": False, **win.state(hwnd)}

    def find_app(self, name: str):
        wanted = name.strip()
        lower = wanted.lower()
        apps = self.apps()
        return (next((a for a in apps if a.id == wanted or a.id.lower() == f"{lower}.lnk"), None) or
                next((a for a in apps if a.name.lower() == lower), None) or
                next((a for a in apps if a.name.lower().startswith(lower)), None) or
                next((a for a in apps if lower in a.name.lower()), None))

    def move_to(self, hwnd: int, monitor: dict) -> None:
        """To another screen, at the same place on it, as large as it fits; maximized again if it was."""
        win = self.win
        state = win.state(hwnd)
        if state["maximized"]:
            win.show(hwnd, SW_RESTORE)
        x, y, width, height = win.rect(hwnd)
        handles = {m["handle"]: m for m in win.monitors()}
        here = handles.get(win.monitor_of(hwnd), monitor)
        width, height = min(width, monitor["width"]), min(height, monitor["height"])
        nx = monitor["x"] + min(max(0, x - here["x"]), monitor["width"] - width)
        ny = monitor["y"] + min(max(0, y - here["y"]), monitor["height"] - height)
        win.place(hwnd, nx, ny, width, height, topmost=state["topmost"])
        if state["maximized"]:
            win.show(hwnd, SW_MAXIMIZE)

    def opened(self, app) -> None:
        """An app was opened through Open (the stage takes its window)."""


def spot(area: dict, width: int, height: int, upright: dict | None = None) -> tuple[int, int, int, int]:
    """Where a window this size stands on the stage: all of its middle (area), or, upright (taller than wide), at its
    own shape, as large as fits in the room for such windows, in its centre."""
    if height <= width or width <= 0:
        return area["x"], area["y"], area["width"], area["height"]
    room = upright or area
    scale = min(room["width"] / width, room["height"] / height)
    wide, tall = round(width * scale), round(height * scale)
    return room["x"] + (room["width"] - wide) // 2, room["y"] + (room["height"] - tall) // 2, wide, tall


class Service(Desk):
    """Desk with the stage, for the console's own process."""

    def __init__(self, *args, clock=time.monotonic, hotkeys=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.clock = clock
        self._lock = threading.Lock()
        self._stage: dict | None = None
        self._deck: list[int] = []
        self._known: set[int] = set()  # the windows there when the stage came up, or already looked at
        self._seen: dict[int, float] = {}  # new windows waiting to settle: when each was first seen
        self._opened: list[float] = []  # when apps were opened through Open lately
        self._holding: dict[int, tuple[float, tuple]] = {}  # windows just placed: until when they are kept, and where
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._hotkeys = hotkeys  # (keys, on_key) -> stop function; Windows' own by default
        self._stop_keys = None

    def opened(self, app) -> None:
        with self._lock:
            if self._stage is not None:
                self._opened.append(self.clock())

    def Stage(self, wanted) -> dict:  # noqa: N802
        if isinstance(wanted, str):
            try:
                wanted = json.loads(wanted)
            except ValueError:
                return {"ok": False, "error": "not JSON"}
        self.end_stage()
        if not isinstance(wanted, dict) or not wanted.get("on"):
            return {"ok": True, "on": False}
        monitors = self.win.monitors()
        monitor, area = wanted.get("monitor"), wanted.get("area") or {}
        if not isinstance(monitor, int) or not 0 <= monitor < len(monitors):
            return {"ok": False, "error": f"no screen {monitor}"}
        try:
            whole = {k: round(float(area[k])) for k in ("x", "y", "width", "height")}
            upright = wanted.get("upright") or area  # an older console says only the middle
            upright = {k: round(float(upright[k])) for k in ("x", "y", "width", "height")}
            area = whole
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "error": "the stage needs an area: x, y, width, height"}
        if area["width"] < 100 or area["height"] < 100:
            return {"ok": False, "error": "the stage needs an area: x, y, width, height"}
        with self._lock:
            self._stage = {"monitor": monitors[monitor]["handle"], "area": area, "upright": upright}
            self._known = set(self.win.windows())
            self._seen, self._deck, self._opened = {}, [], []
        log.info("stage: on, screen %d, area %s", monitor, area)
        self._stop.clear()
        self._thread = threading.Thread(target=self._watch, name="stage-windows", daemon=True)
        self._thread.start()
        arrows = False
        if wanted.get("arrows") == "always":
            arrows = self._take_keys(KEY_CODES.get(wanted.get("keys"), KEY_CODES["updown"]))
        return {"ok": True, "on": True, "arrows": arrows}

    def end_stage(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        if self._stop_keys is not None:
            self._stop_keys()
            self._stop_keys = None
        with self._lock:
            deck, self._deck, self._stage = self._deck, [], None
        for hwnd in deck:  # as any other window again
            if hwnd in self.win.windows():
                self.win.layer(hwnd, topmost=False)

    def Cycle(self, direction: int) -> dict:  # noqa: N802
        deck = self.stage_windows()
        if len(deck) < 2:
            return {"ok": True, "windows": len(deck)}
        back_to_front = list(reversed(deck))
        if direction > 0:  # the one in front goes to the back
            order = [back_to_front[-1]] + back_to_front[:-1]
        else:  # the one at the back comes to the front
            order = back_to_front[1:] + [back_to_front[0]]
        for hwnd in order:  # each to the top of the topmost layer: the last one ends in front
            self.win.layer(hwnd, topmost=True)
        self.win.front(order[-1])
        return {"ok": True, "windows": len(deck)}

    def stage_windows(self) -> list[int]:
        """The deck still open and shown, front first."""
        with self._lock:
            deck = set(self._deck)
        return [hwnd for hwnd in self.win.windows() if hwnd in deck and self.win.shown(hwnd)
                and not self.win.state(hwnd)["minimized"]]

    # Watching for windows

    def _watch(self) -> None:
        said = False
        while not self._stop.wait(LOOK_SECONDS):
            try:
                self.look()
            except Exception:  # noqa: BLE001 — a window that went while being looked at: the next look goes on
                if not said:
                    log.warning("stage: a look failed", exc_info=True)
                said = True

    def look(self) -> None:
        """One look: the windows that opened since, each placed on the stage once it has settled."""
        now = self.clock()
        with self._lock:
            if self._stage is None:
                return
            stage = dict(self._stage)
            self._opened = [t for t in self._opened if now - t < OPENED_SECONDS]
        present = self.win.windows()
        with self._lock:
            self._deck = [h for h in self._deck if h in present]
        for hwnd, (until, wanted) in list(self._holding.items()):
            if hwnd not in present or now > until:
                del self._holding[hwnd]
            elif self.win.rect(hwnd) != wanted and not self.win.state(hwnd)["minimized"]:
                log.info("stage: %s moved itself back: placed again", self.win.title(hwnd)[:60])
                self.win.place(hwnd, *wanted, topmost=True)
        for hwnd in present:
            if hwnd in self._known:
                continue
            if not self.win.shown(hwnd):
                continue  # not yet visible, or never a person's window: looked at again
            if self.win.pid(hwnd) == self.own_pid:
                self._known.add(hwnd)  # the console's own (a dialog, the conversation)
                continue
            first = self._seen.setdefault(hwnd, now)
            if now - first < SETTLE_SECONDS:
                continue
            self._known.add(hwnd)
            self._seen.pop(hwnd, None)
            with self._lock:
                asked = bool(self._opened)
                if asked:
                    self._opened.pop(0)
            if asked or self.win.monitor_of(hwnd) == stage["monitor"]:
                self.place_on_stage(hwnd, stage["area"], stage["upright"])
            else:
                log.info("stage: %s opened on another screen: left there", self.win.title(hwnd)[:60])

    def place_on_stage(self, hwnd: int, area: dict, upright: dict | None = None) -> None:
        log.info("stage: %s goes to the stage", self.win.title(hwnd)[:60])
        if self.win.state(hwnd)["maximized"]:
            self.win.show(hwnd, SW_RESTORE)
        _, _, width, height = self.win.rect(hwnd)
        wanted = spot(area, width, height, upright)
        self.win.place(hwnd, *wanted, topmost=True)
        self.win.front(hwnd)
        self._holding[hwnd] = (self.clock() + HOLD_SECONDS, wanted)
        with self._lock:
            if hwnd not in self._deck:
                self._deck.append(hwnd)

    # The deck's keys from the whole desktop

    def _take_keys(self, keys) -> bool:
        if self._hotkeys is None:
            self._hotkeys = windows_hotkeys
        try:
            self._stop_keys = self._hotkeys(keys, lambda direction: self.Cycle(direction))
        except OSError:
            log.info("stage: Windows did not give the deck's keys")
            return False
        return self._stop_keys is not None


def windows_hotkeys(keys, on_key):
    """Takes the keys from the whole desktop (Windows' hot keys) on a thread of their own; a function that gives them
    back. None when Windows did not give them (another program has them)."""
    from ctypes import wintypes  # noqa: PLC0415
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    started, taken, thread_id = threading.Event(), [], []

    def loop() -> None:
        thread_id.append(kernel32.GetCurrentThreadId())
        for number, (code, _) in enumerate(keys, 1):
            if user32.RegisterHotKey(None, number, MOD_NOREPEAT, code):
                taken.append(number)
        started.set()
        message = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == WM_HOTKEY and 1 <= message.wParam <= len(keys):
                    try:
                        on_key(keys[message.wParam - 1][1])
                    except Exception:  # noqa: BLE001
                        log.warning("stage: the deck could not be dealt", exc_info=True)
        finally:
            for number in taken:
                user32.UnregisterHotKey(None, number)

    thread = threading.Thread(target=loop, name="stage-keys", daemon=True)
    thread.start()
    started.wait(2)
    if len(taken) < len(keys):
        if thread_id:
            user32.PostThreadMessageW(thread_id[0], WM_QUIT, 0, 0)
        return None

    def give_back() -> None:
        user32.PostThreadMessageW(thread_id[0], WM_QUIT, 0, 0)
        thread.join(timeout=2)

    return give_back


# How desk.call reaches it on Windows

_service: Service | None = None
_service_lock = threading.Lock()


def service() -> Service:
    global _service
    with _service_lock:
        if _service is None:
            _service = Service()
        return _service


def argument(text: str):
    """One argument as desk.py writes it for gdbus: JSON text ("…"), a number, or "int32 -1"."""
    text = text.strip()
    if text.startswith("int32 "):
        text = text[len("int32 "):]
    try:
        return json.loads(text)
    except ValueError:
        return text


def call(method: str, *args: str):
    """The extension's call, answered here; what it answers, as the extension's JSON would read."""
    from voice_console.desk import DeskError  # noqa: PLC0415
    try:
        target = service()
    except (AttributeError, OSError) as error:  # not Windows after all, or its window functions would not load
        raise DeskError(f"Windows' window functions could not be used: {error}") from None
    function = getattr(target, method, None)
    if function is None or method.startswith("_") or not method[0].isupper():
        raise DeskError(f"no call {method}")
    return json.loads(json.dumps(function(*(argument(a) for a in args))))


def supported() -> bool:
    return sys.platform.startswith("win")
