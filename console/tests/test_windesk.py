"""`desk` on Windows, with a made-up Windows: the calls the GNOME extension answers on Linux, and the stage's deck."""

import unittest
from pathlib import Path

from voice_console import windesk
from voice_console.shelves import App


class FakeWindows:
    """Windows' windows and screens: two screens side by side, windows front first, each with its owner and place."""

    def __init__(self):
        self.screens = [{"handle": 1, "x": 0, "y": 0, "width": 1920, "height": 1080, "primary": True,
                         "name": "\\\\.\\DISPLAY1"},
                        {"handle": 2, "x": 1920, "y": 0, "width": 2560, "height": 1440, "primary": False,
                         "name": "\\\\.\\DISPLAY2"}]
        self.order = []  # front first
        self.info = {}  # hwnd → {"title", "pid", "rect", "shown", "minimized", "maximized", "topmost"}
        self.focused = None
        self.calls = []

    def add(self, hwnd, title, pid=500, rect=(100, 100, 800, 600), shown=True):
        self.info[hwnd] = {"title": title, "pid": pid, "rect": rect, "shown": shown, "minimized": False,
                           "maximized": False, "topmost": False}
        self.order.insert(0, hwnd)

    def windows(self):
        return list(self.order)

    def shown(self, hwnd):
        return self.info[hwnd]["shown"]

    def title(self, hwnd):
        return self.info[hwnd]["title"]

    def pid(self, hwnd):
        return self.info[hwnd]["pid"]

    def rect(self, hwnd):
        return self.info[hwnd]["rect"]

    def state(self, hwnd):
        i = self.info[hwnd]
        return {"focused": self.focused == hwnd, "minimized": i["minimized"], "maximized": i["maximized"],
                "topmost": i["topmost"]}

    def monitors(self):
        return [dict(s) for s in self.screens]

    def monitor_of(self, hwnd):
        x = self.info[hwnd]["rect"][0]
        return 2 if x >= 1920 else 1

    def show(self, hwnd, how):
        self.calls.append(("show", hwnd, how))
        i = self.info[hwnd]
        i["minimized"] = how == windesk.SW_MINIMIZE
        i["maximized"] = how == windesk.SW_MAXIMIZE

    def close(self, hwnd):
        self.calls.append(("close", hwnd))

    def front(self, hwnd):
        self.focused = hwnd
        self.info[hwnd]["minimized"] = False
        self._raise(hwnd)

    def place(self, hwnd, x, y, width, height, topmost):
        self.info[hwnd]["rect"] = (x, y, width, height)
        self.info[hwnd]["topmost"] = topmost
        self._raise(hwnd)

    def layer(self, hwnd, topmost, activate=False):
        self.info[hwnd]["topmost"] = topmost
        if topmost:
            self._raise(hwnd)

    def _raise(self, hwnd):
        self.order.remove(hwnd)
        self.order.insert(0, hwnd)

    def app_name(self, pid):
        return {500: "chrome", 600: "explorer", 42: "python"}.get(pid, "")


APPS = [App("Google Chrome.lnk", "Google Chrome", "", Path("C:/Start/Google Chrome.lnk")),
        App("File Explorer.lnk", "File Explorer", "", Path("C:/Start/File Explorer.lnk"))]


class Calls(unittest.TestCase):
    def setUp(self):
        self.win = FakeWindows()
        self.opened = []
        self.desk = windesk.Desk(self.win, apps=lambda: APPS, opener=self.opened.append, own_pid=42)

    def test_screens_windows_and_apps_as_the_extension_answers(self):
        self.win.add(10, "Inbox — Chrome", pid=500)
        self.win.add(11, "", pid=600, shown=False)  # no title: no window a person would name (Win32.shown)
        self.win.add(12, "Documents", pid=600, rect=(2000, 50, 900, 700))
        self.assertEqual([m["index"] for m in self.desk.Monitors()], [0, 1])
        windows = self.desk.Windows()
        self.assertEqual([(w["id"], w["app"], w["monitor"]) for w in windows], [(12, "explorer", 1), (10, "chrome", 0)])
        self.assertEqual([a["name"] for a in self.desk.Apps("chro")], ["Google Chrome"])
        self.assertEqual(self.desk.Open("chrome"), {"ok": True, "app": "Google Chrome", "appId": "Google Chrome.lnk"})
        self.assertEqual(self.opened, [Path("C:/Start/Google Chrome.lnk")])
        self.assertFalse(self.desk.Open("Photoshop")["ok"])

    def test_a_window_looked_after(self):
        self.win.add(10, "Inbox — Chrome", rect=(100, 100, 800, 600))
        self.assertTrue(self.desk.Act(10, "maximize")["window"]["maximized"])
        self.assertTrue(self.desk.Act(10, "minimize")["window"]["minimized"])
        self.assertTrue(self.desk.Act(10, "focus")["window"]["focused"])
        moved = self.desk.Act(10, "monitor", 1)["window"]
        self.assertEqual((moved["monitor"], moved["x"], moved["y"]), (1, 2020, 100))  # the same place, there
        self.assertFalse(self.desk.Act(10, "monitor", 5)["ok"])
        self.assertFalse(self.desk.Act(10, "fullscreen")["ok"])  # said why, not done
        self.assertFalse(self.desk.Act(99, "close")["ok"])
        self.desk.Act(10, "close")
        self.assertIn(("close", 10), self.win.calls)

    def test_the_stores_apps_too_by_default(self):
        """Windows 11's own Notepad is a Store app: the shelves' whole list, not only the Start menu's."""
        from unittest import mock
        from voice_console import shelves
        notepad = App("Microsoft.WindowsNotepad_8wekyb3d8bbwe!App", "Notepad", "",
                      Path("shell:AppsFolder\\Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"))
        with mock.patch.object(shelves, "installed", return_value=APPS + [notepad]) as every_app:
            desk = windesk.Desk(self.win, opener=self.opened.append, own_pid=42)
            self.assertEqual(desk.Open("Notepad")["appId"], notepad.id)
        every_app.assert_called()
        self.assertEqual(self.opened, [notepad.path])

    def test_the_calls_as_desk_writes_them_for_gdbus(self):
        self.assertEqual(windesk.argument('"Google Chrome"'), "Google Chrome")
        self.assertEqual(windesk.argument("int32 -1"), -1)
        self.assertEqual(windesk.argument("123456"), 123456)


class Stage(unittest.TestCase):
    def setUp(self):
        self.win = FakeWindows()
        self.clock = [100.0]
        self.service = windesk.Service(self.win, apps=lambda: APPS, opener=lambda path: None, own_pid=42,
                                       clock=lambda: self.clock[0], hotkeys=lambda keys, on_key: None)
        self.service._watch = lambda: None  # looks are made by the test
        self.addCleanup(self.service.end_stage)

    def settle(self):
        self.service.look()
        self.clock[0] += windesk.SETTLE_SECONDS
        self.service.look()

    def test_windows_that_open_go_to_the_stage_and_are_dealt_like_cards(self):
        self.win.add(1, "Already there")  # on the stage's screen before it came up: left as it was
        answer = self.service.Stage({"on": True, "monitor": 0, "area": {"x": 365, "y": 119, "width": 1190,
                                                                        "height": 778}, "arrows": "stage"})
        self.assertEqual(answer, {"ok": True, "on": True, "arrows": False})
        self.win.add(2, "Chrome")
        self.win.add(3, "Settings — the console", pid=42)  # the console's own window: never a card
        self.win.add(4, "On the other screen", rect=(2000, 100, 800, 600))  # where the person works: left there
        self.settle()
        self.assertEqual(self.win.rect(2), (365, 119, 1190, 778))
        self.assertTrue(self.win.state(2)["topmost"])
        self.assertEqual(self.win.rect(4), (2000, 100, 800, 600))
        self.assertEqual(self.win.rect(1), (100, 100, 800, 600))
        self.service.Open("File Explorer")  # opened for the stage: comes from any screen
        self.win.add(5, "Documents", pid=600, rect=(2100, 0, 900, 700))
        self.settle()
        self.assertEqual(self.win.rect(5), (365, 119, 1190, 778))
        self.assertEqual(self.service.stage_windows(), [5, 2])  # front first
        self.service.Cycle(1)  # the one in front goes to the back
        self.assertEqual(self.service.stage_windows(), [2, 5])
        self.assertEqual(self.win.focused, 2)
        self.service.Cycle(-1)  # the one at the back comes to the front
        self.assertEqual(self.service.stage_windows(), [5, 2])
        self.service.Stage({"on": False})
        self.assertFalse(self.win.state(2)["topmost"])  # as any other window again
        self.assertFalse(self.win.state(5)["topmost"])

    def test_an_upright_window_keeps_its_own_shape_in_the_middle(self):
        area = {"x": 365, "y": 119, "width": 1190, "height": 778}
        self.service.Stage({"on": True, "monitor": 0, "area": area})
        self.service.Open("File Explorer")  # a phone's picture, opened for the stage on the other screen
        self.win.add(2, "S22", rect=(2100, 0, 500, 1000))
        self.settle()
        wide = round(500 * 778 / 1000)
        self.assertEqual(self.win.rect(2), (365 + (1190 - wide) // 2, 119, wide, 778))  # as tall as fits, in the centre
        self.assertTrue(self.win.state(2)["topmost"])
        self.win.info[2]["rect"] = (2100, 0, 500, 1000)  # puts itself back: placed again at the same shape
        self.clock[0] += 0.5
        self.service.look()
        self.assertEqual(self.win.rect(2), (365 + (1190 - wide) // 2, 119, wide, 778))
        self.win.add(3, "Wide")
        self.settle()
        self.assertEqual(self.win.rect(3), (365, 119, 1190, 778))  # the others: all of the middle

    def test_where_a_window_stands_in_the_middle(self):
        wide = {"x": 0, "y": 0, "width": 1000, "height": 500}
        self.assertEqual(windesk.spot(wide, 800, 600), (0, 0, 1000, 500))
        self.assertEqual(windesk.spot(wide, 600, 600), (0, 0, 1000, 500))  # square is not upright
        self.assertEqual(windesk.spot(wide, 200, 800), (437, 0, 125, 500))
        narrow = {"x": 10, "y": 20, "width": 300, "height": 1000}
        self.assertEqual(windesk.spot(narrow, 600, 800), (10, 320, 300, 400))  # as wide as fits
        self.assertEqual(windesk.spot(wide, 0, 800), (0, 0, 1000, 500))
        taller = {"x": 0, "y": 0, "width": 1000, "height": 900}
        self.assertEqual(windesk.spot(wide, 200, 800, taller), (387, 0, 225, 900))  # upright: the taller room
        self.assertEqual(windesk.spot(wide, 800, 600, taller), (0, 0, 1000, 500))  # the others: still the middle

    def test_a_window_that_puts_itself_back_is_placed_again_for_a_moment(self):
        """Chrome placed its window back where it had been, after the stage had placed it (2026-11-03)."""
        self.service.Stage({"on": True, "monitor": 0, "area": {"x": 365, "y": 119, "width": 1190, "height": 778}})
        self.win.add(2, "Chrome")
        self.settle()
        self.win.info[2]["rect"] = (714, 208, 628, 492)  # Chrome's own bounds again
        self.clock[0] += 0.5
        self.service.look()
        self.assertEqual(self.win.rect(2), (365, 119, 1190, 778))
        self.clock[0] += windesk.HOLD_SECONDS
        self.service.look()
        self.win.info[2]["rect"] = (10, 10, 300, 200)  # the person moved it later: theirs
        self.clock[0] += 0.5
        self.service.look()
        self.assertEqual(self.win.rect(2), (10, 10, 300, 200))

    def test_the_keys_from_the_whole_desktop_while_asked(self):
        taken = []
        self.service._hotkeys = lambda keys, on_key: taken.append(keys) or (lambda: taken.append("given back"))
        answer = self.service.Stage({"on": True, "monitor": 0, "area": {"x": 0, "y": 0, "width": 800, "height": 600},
                                     "arrows": "always", "keys": "leftright"})
        self.assertTrue(answer["arrows"])
        self.assertEqual(taken, [windesk.KEY_CODES["leftright"]])
        self.service.end_stage()
        self.assertEqual(taken[-1], "given back")

    def test_a_stage_asked_wrongly_is_said(self):
        self.assertFalse(self.service.Stage({"on": True, "monitor": 7, "area": {}})["ok"])
        self.assertFalse(self.service.Stage({"on": True, "monitor": 0, "area": {"x": 0}})["ok"])
        self.assertFalse(self.service.Stage("{not json")["ok"])


class Helper(unittest.TestCase):
    def test_on_windows_the_desk_command_is_all_there_is_to_put_in_place(self):
        import tempfile
        from voice_console import windows_helper
        with tempfile.TemporaryDirectory() as local:
            env = {"LOCALAPPDATA": local}
            launcher = windows_helper.default_launcher(env, "win32")
            self.assertEqual(launcher, Path(local, "Microsoft", "WindowsApps", "vcdesk.cmd"))  # Windows' desk: its own
            self.assertTrue(windows_helper.supported(env, "win32"))
            self.assertEqual(windows_helper.state(env, "win32"), windows_helper.MISSING)
            launcher.parent.mkdir(parents=True)
            launcher.write_text("@echo off\r\n")
            self.assertEqual(windows_helper.state(env, "win32"), windows_helper.RUNNING)
            text = windows_helper.launcher_text("win32", r"C:\v\Scripts\pythonw.exe")
            self.assertIn('"C:\\v\\Scripts\\python.exe" -I -c', text)  # with a console: the answers are printed
            self.assertTrue(text.endswith(" %*\r\n"))


if __name__ == "__main__":
    unittest.main()
