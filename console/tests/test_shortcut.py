"""The dictation key through the desktop portal, with a made-up desktop: the console says who it is, opens its
session, learns the key or asks the person for one, and hears it go down and up; another session's key is not ours."""

import queue
import threading
import unittest

from voice_console import shortcut
from voice_console.session_bus import BusError
from voice_console.shortcut import GLOBAL, REQUEST, PortalShortcut


class FakeDesktop:
    """Answers the portal's calls as GNOME does: each later, with a Response on the request's own path."""

    def __init__(self, keys=None, refuse_session=False, no_registry=False):
        self.unique_name = ":1.77"
        self.handlers = []
        self.calls = []
        self.keys = dict(keys or {})  # what the desktop keeps for the console: id → trigger description
        self.refuse_session = refuse_session
        self.no_registry = no_registry
        self.asked = 0
        self.sessions = 0
        self.bound = set()  # the sessions that bound their shortcuts: GNOME binds once a session
        self.closed = []

    def on_signal(self, handler):
        self.handlers.append(handler)

    def add_match(self, rule):
        self.calls.append(("AddMatch", rule))

    def emit(self, path, interface, member, body):
        for handler in self.handlers:
            handler(path, interface, member, body)

    def call(self, destination, path, interface, member, signature="", body=()):
        self.calls.append((member, body))
        if member == "Register":
            if self.no_registry:
                raise BusError("org.freedesktop.DBus.Error.UnknownMethod: no Registry")
            return ()
        if member == "ConfigureShortcuts":
            return ()
        if member == "Close":
            self.closed.append(path)
            return ()
        options = body[-1]
        token = options["handle_token"].value
        request = f"/org/freedesktop/portal/desktop/request/1_77/{token}"
        if member == "CreateSession":
            self.sessions += 1
            results = (2, {}) if self.refuse_session else (0, {"session_handle": f"/session/{self.sessions}"})
        elif member == "ListShortcuts":
            results = (0, {"shortcuts": [(k, {"trigger_description": v}) for k, v in self.keys.items()]})
        elif member == "BindShortcuts" and body[0] in self.bound:
            results = (2, {})  # once a session
        elif member == "BindShortcuts":
            self.bound.add(body[0])
            # A new id: the person is asked, and picks the next key; an id it keeps: given again, nobody asked.
            if body[1][0][0] not in self.keys:
                self.asked += 1
                self.keys[body[1][0][0]] = ["Ctrl+Alt+Space", "Super+D", "KP_Subtract"][self.asked - 1]
            results = (0, {"shortcuts": [(k, {"description": "Dictate to Claude", "trigger_description": v})
                                         for k, v in self.keys.items()]})
        else:
            raise BusError("unknown")
        threading.Timer(0.01, self.emit, (request, REQUEST, "Response", results)).start()
        return (request,)

    def close(self):
        self.calls.append(("close", ()))


class Key(unittest.TestCase):
    def make(self, desktop):
        events = []
        key = PortalShortcut(lambda: events.append("press"), lambda: events.append("release"),
                             lambda: events.append("change"), bus_factory=lambda: desktop)
        return key, events

    def test_none_until_the_person_chooses_one_then_heard_down_and_up(self):
        desktop = FakeDesktop()
        key, events = self.make(desktop)
        self.assertTrue(key.start())
        self.assertEqual(desktop.calls[2], ("Register", (shortcut.APP_ID, {})))  # who it is, before the session
        self.assertIsNone(key.trigger)
        key.choose()
        self.assertEqual(key.trigger, "Ctrl+Alt+Space")
        bound = next(body for member, body in desktop.calls if member == "BindShortcuts")
        self.assertEqual(bound[0], "/session/1")
        self.assertEqual(bound[1][0][0], "dictate")
        # Held: GNOME says it went down again and again (the keyboard's repeat), and up once.
        for at in (1, 2, 3):
            desktop.emit("/org/freedesktop/portal/desktop", GLOBAL, "Activated", ("/session/1", "dictate", at, {}))
        desktop.emit("/org/freedesktop/portal/desktop", GLOBAL, "Deactivated", ("/session/1", "dictate", 4, {}))
        desktop.emit("/org/freedesktop/portal/desktop", GLOBAL, "Activated", ("/session/9", "dictate", 5, {}))
        self.assertEqual([e for e in events if e != "change"], ["press", "release"])  # not another session's
        # Chosen already: another key is asked for in a new session (the one before closed), under a new id, and
        # that is the one heard from then on.
        key.choose()
        self.assertEqual(key.trigger, "Super+D")
        self.assertTrue(key.shortcut_id.startswith("dictate-"), key.shortcut_id)
        self.assertEqual((desktop.asked, desktop.closed), (2, ["/session/1"]))
        events.clear()
        desktop.emit("/org/freedesktop/portal/desktop", GLOBAL, "Activated", ("/session/1", key.shortcut_id, 6, {}))
        desktop.emit("/org/freedesktop/portal/desktop", GLOBAL, "Activated", ("/session/2", "dictate", 7, {}))
        desktop.emit("/org/freedesktop/portal/desktop", GLOBAL, "Activated", ("/session/2", key.shortcut_id, 8, {}))
        self.assertEqual([e for e in events if e != "change"], ["press"])
        desktop.emit("/org/freedesktop/portal/desktop", GLOBAL, "ShortcutsChanged",
                     ("/session/2", [(key.shortcut_id, {"trigger_description": "Super+K"})]))
        self.assertEqual(key.trigger, "Super+K")
        key.stop()
        self.assertEqual(desktop.calls[-1][0], "close")

    def test_a_key_chosen_before_is_asked_for_again_after_a_restart(self):
        desktop = FakeDesktop()
        key, _ = self.make(desktop)
        self.assertTrue(key.start(bind_again=True))
        self.assertEqual(key.trigger, "Ctrl+Alt+Space")
        # GNOME lists nothing for a new session, and gives the key it keeps when the same id is bound again.
        desktop = FakeDesktop(keys={"dictate-5": "KP_Subtract"})
        desktop_list = desktop.call

        def listing_nothing(destination, path, interface, member, signature="", body=()):
            if member == "ListShortcuts":
                saved, desktop.keys = desktop.keys, {}
                try:
                    return desktop_list(destination, path, interface, member, signature, body)
                finally:
                    desktop.keys = saved
            return desktop_list(destination, path, interface, member, signature, body)
        desktop.call = listing_nothing
        events = []
        key = PortalShortcut(lambda: None, lambda: None, lambda: events.append("change"), bus_factory=lambda: desktop,
                             shortcut_id="dictate-5")
        self.assertTrue(key.start(bind_again=True))
        self.assertEqual(key.trigger, "KP_Subtract")
        self.assertEqual(desktop.asked, 0)  # nobody was asked

    def test_a_change_cancelled_keeps_the_key_before(self):
        desktop = FakeDesktop(keys={"dictate": "KP_Subtract"})
        key, _ = self.make(desktop)
        self.assertTrue(key.start(bind_again=True))
        self.assertEqual(key.trigger, "KP_Subtract")
        real = desktop.call

        def cancelling(destination, path, interface, member, signature="", body=()):
            if member == "BindShortcuts" and body[1][0][0] != "dictate":  # the person closes the desktop's window
                token = body[-1]["handle_token"].value
                request = f"/org/freedesktop/portal/desktop/request/1_77/{token}"
                threading.Timer(0.01, desktop.emit, (request, REQUEST, "Response", (1, {}))).start()
                return (request,)
            return real(destination, path, interface, member, signature, body)
        desktop.call = cancelling
        key.choose()
        self.assertEqual((key.shortcut_id, key.trigger), ("dictate", "KP_Subtract"))
        self.assertEqual(desktop.sessions, 3)  # one to ask in, one to give the key before back in

    def test_a_desktop_without_the_portal_says_so(self):
        key, events = self.make(FakeDesktop(refuse_session=True))
        self.assertFalse(key.start())
        self.assertEqual(key.problem, shortcut.NOT_GIVEN)
        self.assertIn("change", events)

        def no_bus():
            raise OSError("no bus")
        key = PortalShortcut(lambda: None, lambda: None, lambda: None, bus_factory=no_bus)
        self.assertFalse(key.start())
        self.assertEqual(key.problem, "The desktop's session bus could not be reached.")
        # An older portal without the Registry: the console goes on, known by how it was started.
        key, _ = self.make(FakeDesktop(no_registry=True))
        self.assertTrue(key.start())


class FakeWindows:
    """Windows' hot keys, made up: RegisterHotKey gives a key unless another program has it (`taken`), the message
    loop hands out what was put in it, and the key is let go at once."""

    def __init__(self, taken=()):
        self.taken = set(taken)
        self.registered = []
        self.messages = queue.Queue()

    # user32
    def RegisterHotKey(self, window, ident, modifiers, key):
        if key in self.taken:
            return 0
        self.registered.append((modifiers, key))
        return 1

    def UnregisterHotKey(self, window, ident):
        self.registered.pop()
        return 1

    def GetMessageW(self, message, window, low, high):
        kind = self.messages.get(timeout=5)
        if kind == shortcut.WM_QUIT:
            return 0
        message._obj.message = kind
        return 1

    def GetAsyncKeyState(self, key):
        return 0

    def PostThreadMessageW(self, thread, kind, w, l):
        self.messages.put(kind)
        return 1

    # kernel32
    def GetCurrentThreadId(self):
        return 7


class WindowsKey(unittest.TestCase):
    def test_keys_as_qt_writes_them_are_windows_hot_keys(self):
        self.assertEqual(shortcut.windows_key("Ctrl+Alt+Space"), (shortcut.MOD_CONTROL | shortcut.MOD_ALT, 0x20))
        self.assertEqual(shortcut.windows_key("Meta+F9"), (shortcut.MOD_WIN, 0x78))
        self.assertEqual(shortcut.windows_key("Shift+D"), (shortcut.MOD_SHIFT, ord("D")))
        for none in ("", None, "Ctrl", "Ctrl+A+B", "Ctrl+Ω", "Ctrl+F30"):
            self.assertIsNone(shortcut.windows_key(none), none)

    def make(self, windows, key_id=""):
        heard = []
        key = shortcut.WindowsShortcut(lambda: heard.append("down"), lambda: heard.append("up"),
                                       lambda: heard.append("change"), shortcut_id=key_id, user32=windows,
                                       kernel32=windows)
        self.addCleanup(key.stop)
        return key, heard

    def test_none_until_chosen_in_the_console_then_heard_down_and_up(self):
        windows = FakeWindows()
        key, heard = self.make(windows)
        self.assertTrue(key.chooses_in_console)
        self.assertTrue(key.start())
        self.assertTrue(key.ready)
        self.assertIsNone(key.trigger)
        self.assertEqual(windows.registered, [])
        key.use("Ctrl+Alt+D")
        self.assertEqual((key.trigger, key.shortcut_id, key.problem), ("Ctrl+Alt+D", "Ctrl+Alt+D", None))
        self.assertEqual(windows.registered, [(shortcut.MOD_CONTROL | shortcut.MOD_ALT | shortcut.MOD_NOREPEAT,
                                               ord("D"))])
        windows.messages.put(shortcut.WM_HOTKEY)
        for _ in range(100):
            if "up" in heard:
                break
            threading.Event().wait(0.02)
        self.assertEqual([h for h in heard if h != "change"], ["down", "up"])
        key.stop()
        self.assertEqual(windows.registered, [])  # let go of with the loop's end

    def test_a_key_kept_from_before_is_taken_again_and_one_another_program_has_is_said(self):
        windows = FakeWindows(taken={ord("K")})
        key, _ = self.make(windows, "Ctrl+Alt+D")
        key.start()
        self.assertEqual(key.trigger, "Ctrl+Alt+D")
        self.assertEqual(len(windows.registered), 1)
        key.use("Ctrl+Alt+K")  # another program has it: the key before stays
        self.assertEqual(key.trigger, "Ctrl+Alt+D")
        self.assertEqual(key.problem, shortcut.TAKEN)
        self.assertEqual(len(windows.registered), 1)
        key.use("Ctrl+Alt+Ω")  # one Windows cannot take: nothing changes
        self.assertEqual(key.trigger, "Ctrl+Alt+D")


if __name__ == "__main__":
    unittest.main()
