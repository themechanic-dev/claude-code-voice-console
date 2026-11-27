"""The stage as a place to work, without a screen or the desktop: the shelves' apps (from launchers in a folder of the
tests), what a click, a right click and the + do, a panel moved and sized with its pencil and kept, the arrows, and
what the desktop's extension is told when the stage opens and ends."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from voice_console import desk, scene, shelves, stage_actions  # noqa: E402
from voice_console.instruments_view import InstrumentsView, ShelfApp, chosen_places  # noqa: E402

app = QApplication.instance() or QApplication([])

LAUNCHER = "[Desktop Entry]\nType=Application\nName={name}\nExec={name}\nIcon={icon}\n{extra}"


@unittest.skipUnless(sys.platform.startswith("linux"), "the desktop's .desktop files: Linux (Windows' Start menu apps: test_windesk)")
class Launchers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = {"XDG_DATA_HOME": str(self.root / "home"), "XDG_DATA_DIRS": str(self.root / "system")}

    def launcher(self, where, file, name, icon="", extra=""):
        folder = self.root / where / "applications"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / file).write_text(LAUNCHER.format(name=name, icon=icon, extra=extra), encoding="utf-8")

    def test_the_apps_a_menu_shows_the_persons_own_first(self):
        self.launcher("system", "files.desktop", "Files", "org.files")
        self.launcher("system", "hidden.desktop", "Hidden", extra="NoDisplay=true\n")
        self.launcher("system", "editor.desktop", "Old editor")
        self.launcher("home", "editor.desktop", "My editor")
        names = {app.id: app.name for app in shelves.installed(self.env) if app.path.is_relative_to(self.root)}
        self.assertEqual(names, {"files.desktop": "Files", "editor.desktop": "My editor"})

    def test_the_defaults_until_chosen_and_what_was_chosen_after(self):
        apps = [shelves.App("files.desktop", "Files", "", Path("/x")), shelves.App("vlc.desktop", "VLC", "", Path("/x"))]
        defaults = {"inode/directory": "files.desktop", "video/mp4": "vlc.desktop", "audio/mpeg": "gone.desktop"}

        def run(command, **_):
            return subprocess.CompletedProcess(command, 0, defaults.get(command[-1], "") + "\n", "")

        self.assertEqual(shelves.chosen_shelves({}, apps, run), {"left": ["files.desktop"], "right": ["vlc.desktop"]})
        kept = {"shelves": {"left": ["vlc.desktop", 7], "right": "nonsense"}}
        self.assertEqual(shelves.chosen_shelves(kept, apps, run), {"left": ["vlc.desktop"], "right": []})

    def test_an_icon_from_the_theme_its_parents_or_a_file(self):
        theme = self.root / "system" / "icons"
        (theme / "Mine").mkdir(parents=True)
        (theme / "Mine" / "index.theme").write_text("[Icon Theme]\nInherits=Base,hicolor\n")
        (theme / "Base" / "256x256" / "apps").mkdir(parents=True)
        (theme / "Base" / "256x256" / "apps" / "org.files.png").write_bytes(b"png")
        (theme / "hicolor" / "48x48" / "apps").mkdir(parents=True)
        (theme / "hicolor" / "48x48" / "apps" / "other.png").write_bytes(b"png")
        self.assertEqual(shelves.icon_file("org.files", "Mine", self.env).parts[-4:],
                         ("Base", "256x256", "apps", "org.files.png"))
        self.assertEqual(shelves.icon_file("other", "Mine", self.env).name, "other.png")
        self.assertIsNone(shelves.icon_file("nothing", "Mine", self.env))
        self.assertIsNone(shelves.icon_file("", "Mine", self.env))

    def test_opened_through_the_desktop_else_by_its_launcher(self):
        app = shelves.App("files.desktop", "Files", "", Path("/x/files.desktop"))
        asked = []
        self.assertIsNone(shelves.open_app(app, caller=lambda *a: asked.append(a) or {"ok": True},
                                           run=lambda *a, **k: self.fail("not needed")))
        self.assertEqual(asked, [("Open", '"files.desktop"')])
        started = []

        def no_desktop(*args):
            raise desk.DeskError("missing")

        shelves.open_app(app, caller=no_desktop, run=lambda command, **k: started.append(command))
        self.assertEqual(started[0][-1:], ["files.desktop"] if started[0][0] == "gtk-launch" else
                         [str(app.path)])


class Desktop:
    """Stands for the GNOME extension (desk.call): what it was asked, and its answers."""

    def __init__(self, monitors=None):
        self.asked = []
        self.monitors = monitors if monitors is not None else [
            {"index": 0, "x": 0, "y": 0, "width": 1920, "height": 1080},
            {"index": 1, "x": 1920, "y": 0, "width": 2560, "height": 1440}]

    def __call__(self, method, *args):
        self.asked.append((method, *args))
        if method == "Monitors":
            return self.monitors
        return {"ok": True}


class Screen:
    def __init__(self, x, y, w, h):
        from PySide6.QtCore import QRect
        self._geometry = QRect(x, y, w, h)

    def geometry(self):
        return self._geometry


def view_with_shelves():
    icon = QImage(8, 8, QImage.Format.Format_ARGB32)
    return InstrumentsView("corners", {"computer", "claude"}, city=False,
                           shelves={"left": [ShelfApp("files.desktop", "Files", icon),
                                             ShelfApp("web.desktop", "Web", QImage())],
                                    "right": []})


class Actions(unittest.TestCase):
    def setUp(self):
        self.saved = []
        self.desktop = Desktop()
        self.view = view_with_shelves()
        self.apps = [shelves.App("files.desktop", "Files", "", Path("/x")),
                     shelves.App("web.desktop", "Web", "", Path("/x")),
                     shelves.App("music.desktop", "Music", "", Path("/x"))]
        self.actions = stage_actions.StageActions({"arrows": "always"}, lambda **c: self.saved.append(c), self.view,
                                                  self.apps, None, caller=self.desktop)

    def test_the_desktop_is_told_the_stage_middle_on_its_screen_and_its_end(self):
        self.assertTrue(self.actions.stage_on(Screen(1920, 0, 2560, 1440)))
        method, argument = self.desktop.asked[-1]
        sent = json.loads(json.loads(argument))
        self.assertEqual((method, sent["on"], sent["monitor"], sent["arrows"], sent["keys"], sent["turn"]),
                         ("Stage", True, 1, "always", "updown", "cards"))
        left, top, width, height = stage_actions.AREA
        self.assertAlmostEqual(sent["area"]["x"], 1920 + 2560 * left)
        self.assertAlmostEqual(sent["area"]["height"], 1440 * height)
        self.actions.cycle(1)
        self.actions.cycle(-1)
        self.assertEqual(self.desktop.asked[-2:], [("Cycle", "int32 1"), ("Cycle", "int32 -1")])
        self.actions.stage_off()
        ended = [a for a in self.desktop.asked if a[0] == "Stage"][-1]
        self.assertEqual(json.loads(json.loads(ended[1])), {"on": False})
        self.assertFalse(self.actions.stage_on(Screen(9999, 0, 100, 100)))  # a screen the desktop does not list

    def test_the_fan_chosen_is_asked_of_the_desktop(self):
        actions = stage_actions.StageActions({"turn": "fan"}, lambda **c: None, self.view, self.apps, None,
                                             caller=self.desktop)
        self.assertTrue(actions.stage_on(Screen(0, 0, 1920, 1080)))
        self.assertEqual(json.loads(json.loads(self.desktop.asked[-1][1]))["turn"], "fan")
        actions.cycle(1)  # the same Cycle: the desktop turns the fan as it was asked at the stage's start
        self.assertEqual(self.desktop.asked[-1], ("Cycle", "int32 1"))
        self.assertEqual(stage_actions.chosen_turn({"turn": "sphere"}), "cards")
        self.assertEqual(stage_actions.chosen_turn({}), "cards")

    def test_an_older_desktop_says_it_cannot(self):
        def older(method, *args):
            if method == "Stage":
                raise desk.DeskError("No such method")
            return Desktop()(method, *args)

        actions = stage_actions.StageActions({}, lambda **c: None, self.view, self.apps, None, caller=older)
        self.assertFalse(actions.stage_on(Screen(0, 0, 1920, 1080)))
        actions.stage_off()  # nothing to end
        self.assertEqual(actions.arrows, "stage")

    def test_apps_opened_added_once_and_taken_off_and_kept(self):
        self.actions.open_app("left", 1)
        self.assertIn(("Open", '"web.desktop"'), self.desktop.asked)
        chooser = self.actions.add_app("left")
        chooser.search.setText("mus")
        visible = [chooser.list.item(i).text() for i in range(chooser.list.count()) if not chooser.list.item(i).isHidden()]
        self.assertEqual(visible, ["Music"])
        chooser._chosen(next(chooser.list.item(i) for i in range(chooser.list.count())
                             if chooser.list.item(i).text() == "Music"))
        self.assertEqual(self.saved[-1], {"shelves": {"left": ["files.desktop", "web.desktop", "music.desktop"],
                                                      "right": []}})
        self.actions.remove_app("left", 0)
        self.assertEqual(self.saved[-1]["shelves"]["left"], ["web.desktop", "music.desktop"])
        menu = self.actions.menu_for("left", 0)
        self.assertEqual([a.text() for a in menu.actions()], ["Open Web", "Remove from the shelf"])
        self.assertIsNone(self.actions.menu_for("left", 9))


def press(window, x, y, button=Qt.MouseButton.LeftButton):
    window.mousePressEvent(QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(x, y), QPointF(x, y), button,
                                       button, Qt.KeyboardModifier.NoModifier))


def move(window, x, y, buttons=Qt.MouseButton.NoButton):
    window.mouseMoveEvent(QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(x, y), QPointF(x, y), Qt.MouseButton.NoButton,
                                      buttons, Qt.KeyboardModifier.NoModifier))


def release(window, x, y):
    window.mouseReleaseEvent(QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(x, y), QPointF(x, y),
                                         Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                                         Qt.KeyboardModifier.NoModifier))


def key(window, which):
    window.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, which, Qt.KeyboardModifier.NoModifier))


class Stage(unittest.TestCase):
    def setUp(self):
        self.saved = []
        self.desktop = Desktop()
        self.left = []
        self.view = view_with_shelves()
        self.actions = stage_actions.StageActions({}, lambda **c: self.saved.append(c), self.view,
                                                  [shelves.App("files.desktop", "Files", "", Path("/x"))], None,
                                                  caller=self.desktop)
        self.stage = scene.SceneWindow(lambda: self.left.append(1), scene.SceneState(), None, None, None,
                                       scene.bar_room("3"), instruments=(self.view, None), actions=self.actions)
        self.stage.resize(2560, 1440)
        self.addCleanup(self.stage.close)

    def place(self, name):
        return next(p for p in self.view.layout_places(2560, 1440) if p[0] == name)

    def test_the_pencil_moves_and_sizes_a_panel_and_its_place_is_kept(self):
        _, rect, unit = self.place("computer")
        move(self.stage, rect.center().x(), rect.center().y())
        self.assertEqual(self.stage.hovered_panel[0], "computer")
        pencil, _ = self.stage.pencil(rect)
        press(self.stage, pencil.x(), pencil.y())
        self.assertEqual(self.stage.editing, "computer")
        press(self.stage, rect.center().x(), rect.center().y())  # inside: it moves
        move(self.stage, rect.center().x() + 200, rect.center().y() + 100, Qt.MouseButton.LeftButton)
        release(self.stage, rect.center().x() + 200, rect.center().y() + 100)
        _, moved, _ = self.place("computer")
        self.assertAlmostEqual(moved.x(), rect.x() + 200, places=0)
        self.assertEqual(list(self.saved[-1]["places"]), ["computer"])
        corner, _ = self.stage.handle(moved)
        press(self.stage, corner.x(), corner.y())  # its corner: it is sized
        move(self.stage, corner.x() - moved.width() / 2, corner.y() - moved.height() / 2, Qt.MouseButton.LeftButton)
        release(self.stage, corner.x(), corner.y())
        _, smaller, _ = self.place("computer")
        self.assertAlmostEqual(smaller.width(), moved.width() / 2, delta=2)
        self.assertEqual(smaller.topLeft(), moved.topLeft())  # sized from its corner, its top left stays
        key(self.stage, Qt.Key.Key_Escape)  # ends the editing, not the full screen
        self.assertIsNone(self.stage.editing)
        self.assertEqual(self.left, [])
        kept = chosen_places({"places": self.saved[-1]["places"]})
        again = InstrumentsView("corners", {"computer", "claude"}, city=False, places=kept)
        self.assertEqual(next(p for p in again.layout_places(2560, 1440) if p[0] == "computer")[1].toRect(),
                         smaller.toRect())  # the same place the next time
        key(self.stage, Qt.Key.Key_Escape)
        self.assertEqual(self.left, [1])

    def test_a_shelf_opens_its_apps_and_its_plus_adds_one(self):
        _, rect, unit = self.place("shelf-left")
        from voice_console.instruments_view import SHELF_PAD, TILE
        first = rect.top() + (SHELF_PAD + TILE / 2) * unit
        move(self.stage, rect.center().x(), first)
        self.assertEqual(self.view.hovered, ("left", 0))
        press(self.stage, rect.center().x(), first)
        self.assertIn(("Open", '"files.desktop"'), self.desktop.asked)
        plus = rect.top() + (SHELF_PAD + 2 * TILE + 20) * unit
        press(self.stage, rect.center().x(), plus)
        self.assertIsNotNone(self.actions.chooser)
        self.actions.chooser.close()

    def test_the_keys_chosen_deal_the_windows(self):
        key(self.stage, Qt.Key.Key_Down)  # ↓ ↑ until chosen otherwise
        key(self.stage, Qt.Key.Key_Up)
        self.assertEqual(self.desktop.asked[-2:], [("Cycle", "int32 1"), ("Cycle", "int32 -1")])
        asked = len(self.desktop.asked)
        key(self.stage, Qt.Key.Key_Right)  # not one of them: nothing dealt
        self.assertEqual(len(self.desktop.asked), asked)
        self.actions.keys = stage_actions.chosen_keys({"keys": "pageupdown"})
        key(self.stage, Qt.Key.Key_PageDown)
        self.assertEqual(self.desktop.asked[-1], ("Cycle", "int32 1"))
        self.assertEqual(stage_actions.chosen_keys({"keys": "wheel"}), "updown")

    def test_places_kept_are_checked(self):
        self.assertEqual(chosen_places({"places": {"computer": [0.5, 2, 9], "nothing": [0, 0, 1],
                                                   "clock": "x", "claude": [True, 0, 1]}}),
                         {"computer": (0.5, 1.0, 2.0)})


class WindowsShelves(unittest.TestCase):
    def test_the_start_menus_shortcuts_fill_the_shelves_and_open_as_windows_opens_them(self):
        import sys
        from unittest import mock
        with tempfile.TemporaryDirectory() as home:
            own = Path(home, "Roaming", "Microsoft", "Windows", "Start Menu", "Programs")
            everyone = Path(home, "ProgramData", "Microsoft", "Windows", "Start Menu", "Programs")
            for folder, names in ((own, ["File Explorer", "Spotify"]),
                                  (everyone, ["Google Chrome", "Spotify", "VLC media player", "Uninstall VLC"])):
                folder.mkdir(parents=True)
                for name in names:
                    (folder / f"{name}.lnk").write_bytes(b"")
            env = {"APPDATA": str(Path(home, "Roaming")), "ProgramData": str(Path(home, "ProgramData"))}
            opened = []
            with mock.patch.object(sys, "platform", "win32"), \
                    mock.patch.object(shelves.os, "startfile", opened.append, create=True):
                apps = shelves.installed(env, store=lambda: [])
                self.assertEqual([a.name for a in apps], ["File Explorer", "Google Chrome", "Spotify",
                                                          "VLC media player"])  # no uninstaller, Spotify once
                self.assertEqual(shelves.find("Spotify.lnk", apps).path, own / "Spotify.lnk")  # the person's own first
                self.assertEqual(shelves.first_shelves(apps),
                                 {"left": ["File Explorer.lnk", "Google Chrome.lnk"],
                                  "right": ["VLC media player.lnk", "Spotify.lnk"]})
                self.assertIsNone(shelves.open_app(apps[0]))
                self.assertEqual(opened, [own / "File Explorer.lnk"])


class StoreApps(unittest.TestCase):
    def test_the_stores_apps_join_the_start_menus_shortcuts(self):
        import sys
        from unittest import mock
        pairs = [("Photos", "Microsoft.Windows.Photos_8wekyb3d8bbwe!App"), ("Google Chrome", "Chrome"),
                 ("Media Player", "Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic"),
                 ("Spotify", "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify")]
        store = shelves.store_apps(folder=lambda: pairs)
        self.assertEqual([a.name for a in store], ["Photos", "Media Player", "Spotify"])  # only the Store's ("!")
        self.assertEqual(store[0].icon, "shell:AppsFolder\\Microsoft.Windows.Photos_8wekyb3d8bbwe!App")
        with tempfile.TemporaryDirectory() as home:
            own = Path(home, "Roaming", "Microsoft", "Windows", "Start Menu", "Programs")
            own.mkdir(parents=True)
            for name in ("File Explorer", "Google Chrome", "Spotify"):
                (own / f"{name}.lnk").write_bytes(b"")
            env = {"APPDATA": str(Path(home, "Roaming"))}
            with mock.patch.object(sys, "platform", "win32"):
                apps = shelves.installed(env, store=lambda: store)
                self.assertEqual([a.name for a in apps],
                                 ["File Explorer", "Google Chrome", "Media Player", "Photos", "Spotify"])
                self.assertEqual(shelves.find("Spotify.lnk", apps).name, "Spotify")  # the shortcut, not twice
                self.assertEqual(shelves.first_shelves(apps),
                                 {"left": ["File Explorer.lnk", "Google Chrome.lnk"],
                                  "right": ["Microsoft.Windows.Photos_8wekyb3d8bbwe!App",
                                            "Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic", "Spotify.lnk"]})


class Screens(unittest.TestCase):
    def test_a_stage_never_holds_qts_screen_and_is_deleted_by_qt_once_shut(self):
        """A stage that asked for its own screen (QWindow.screen()) became the parent of the screen's wrapper in
        PySide; collected later in a cycle by the garbage collector, the wrapper was handed to Python, which deleted
        Qt's own screen: the console crashed at its next resize (2026-11-03). Measured on the wrappers themselves,
        since the collector's order decides whether it happens on a given run."""
        import gc

        import shiboken6
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtGui import QGuiApplication
        destroyed = []
        QGuiApplication.primaryScreen().destroyed.connect(lambda *_: destroyed.append(1))
        desktop = Desktop()
        actions = stage_actions.StageActions({}, lambda **c: None, view_with_shelves(), [], None, caller=desktop)
        stage = scene.SceneWindow(lambda: None, scene.SceneState(), None, None, None, None,
                                  instruments=(actions.view, None), actions=actions)
        stage.open_on(QGuiApplication.primaryScreen())
        # The stage did not take it (a window that stays, as the console's, may: it is never collected in a cycle).
        self.assertNotIn("SceneWindow", shiboken6.dump(QGuiApplication.primaryScreen()))
        self.assertEqual(desktop.asked[0], ("Monitors",))  # told the desktop of the screen it was given
        stage.leave_desktop()  # what the console does first when the stage ends, before it shows again
        self.assertIn(("Stage", desk.text_arg(json.dumps({"on": False}))), desktop.asked)
        stage.shut()
        self.assertEqual([a[0] for a in desktop.asked].count("Stage"), 2)  # on, then off once
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(shiboken6.isValid(stage))  # deleted by Qt, not left for the collector
        del stage, actions
        gc.collect()
        self.assertEqual(destroyed, [])


class Frames(unittest.TestCase):
    def test_a_frame_that_cannot_be_drawn_costs_that_frame_not_the_console(self):
        """A mistake while drawing, left out of paintGL with the painter open, ended the console on Windows
        (2026-11-03): the painter is ended whatever happens, and the mistake said once in the log."""
        from types import SimpleNamespace
        from unittest import mock

        ended = []

        class Painter:
            def __init__(self, device):
                pass

            def end(self):
                ended.append(1)

        def broken(*_):
            raise ValueError("Invalid format string")

        stage = scene.SceneWindow(lambda: None, scene.SceneState(), None, None, None, scene.bar_room("3"))
        self.addCleanup(stage.close)
        stage.context = lambda: SimpleNamespace(functions=lambda: None)
        stage._paint = broken
        with mock.patch.object(scene, "QPainter", Painter), self.assertLogs("voice_console.scene", "ERROR") as said:
            stage.paintGL()
            stage.paintGL()
        self.assertEqual(ended, [1, 1])
        self.assertTrue(stage.frame_failed)
        self.assertEqual(len(said.records), 1)


class PictureInTheMiddle(unittest.TestCase):
    """A picture that comes in the chat on air shows in the stage's middle for a few seconds, then goes by itself;
    only while no window of the person's is over the middle (his wish, 2026-11-04)."""

    def windows(self, *found):
        desktop = Desktop()
        listed = [list(found)]

        def call(method, *args):
            if method == "Windows":
                return listed[0]
            return desktop(method, *args)
        return call, listed

    def test_the_middle_is_free_while_no_window_of_the_persons_is_over_it(self):
        own = os.getpid()
        behind = {"id": 7, "pid": 1, "monitor": 1, "minimized": False, "focused": False}
        call, listed = self.windows(behind, {"id": 8, "pid": own, "monitor": 1})
        actions = stage_actions.StageActions({}, lambda **c: None, view_with_shelves(), [], None, caller=call)
        self.assertTrue(actions.middle_free())  # no stage yet: nothing to tell
        self.assertTrue(actions.stage_on(Screen(1920, 0, 2560, 1440)))
        self.assertTrue(actions.middle_free())  # the windows already there stay behind the stage
        opened = {"id": 9, "pid": 2, "monitor": 1, "minimized": False, "focused": False}
        listed[0] = [behind, opened]
        self.assertFalse(actions.middle_free())  # opened since: dealt into the middle
        listed[0] = [behind, {**opened, "minimized": True}, {"id": 10, "pid": 3, "monitor": 0}]
        self.assertTrue(actions.middle_free())  # put away, or on another screen
        listed[0] = [{**behind, "focused": True}]
        self.assertFalse(actions.middle_free())  # brought to the front over the stage
        listed[0] = [{"id": 11, "pid": own, "monitor": 1, "focused": True}]
        self.assertTrue(actions.middle_free())  # the console's own windows
        actions.stage_off()
        listed[0] = [opened]
        self.assertTrue(actions.middle_free())

    def test_without_the_desktops_windows_the_middle_counts_as_free(self):
        desktop = Desktop()

        def call(method, *args):
            if method == "Windows":
                raise desk.DeskError("no extension")
            return desktop(method, *args)
        actions = stage_actions.StageActions({}, lambda **c: None, view_with_shelves(), [], None, caller=call)
        self.assertTrue(actions.stage_on(Screen(0, 0, 1920, 1080)))
        self.assertTrue(actions.middle_free())

    def test_shown_for_a_few_seconds_coming_and_going_then_gone(self):
        from voice_console import transcript
        image = QImage(400, 200, QImage.Format.Format_RGB32)
        image.fill(0xFF3366)
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        picture = transcript.Attachment(id="p1", name="Picture (png)", picture=True, data=bytes(data))
        now = [100.0]
        call, listed = self.windows()
        actions = stage_actions.StageActions({}, lambda **c: None, view_with_shelves(), [], None, caller=call)
        actions.stage_on(Screen(0, 0, 1920, 1080))
        stage = scene.SceneWindow(lambda: None, scene.SceneState(), None, None, None, None, actions=actions,
                                  clock=lambda: now[0])
        self.addCleanup(stage.close)
        stage.resize(1920, 1080)
        self.assertTrue(stage.show_picture(picture))
        self.assertEqual(stage.picture_opacity(), 0.0)  # coming in
        now[0] += scene.PICTURE_FADE
        self.assertEqual(stage.picture_opacity(), 1.0)
        rect = stage.picture_rect(stage.picture[0])
        left, top, width, height = stage_actions.AREA
        self.assertAlmostEqual(rect.center().x(), 1920 * (left + width / 2))
        self.assertAlmostEqual(rect.width() / rect.height(), 2.0)  # its own shape
        self.assertLessEqual(rect.width(), 1920 * width * scene.PICTURE_SHARE + 0.01)
        now[0] += scene.PICTURE_SECONDS - scene.PICTURE_FADE * 1.5
        self.assertAlmostEqual(stage.picture_opacity(), 0.5)  # going
        now[0] += scene.PICTURE_FADE
        self.assertEqual(stage.picture_opacity(), 0.0)  # gone by itself
        # A window of the person's in the middle: not shown.
        listed[0] = [{"id": 5, "pid": 1, "monitor": 0}]
        stage.picture = None
        self.assertFalse(stage.show_picture(picture))
        self.assertIsNone(stage.picture)
        # Not a picture that can be read: nothing.
        listed[0] = []
        self.assertFalse(stage.show_picture(transcript.Attachment(id="x", name="x", picture=True, data=b"no")))

    def test_the_newest_picture_of_the_chat_on_air_is_shown_not_the_ones_it_held(self):
        import base64
        import tempfile as temporary
        image = QImage(40, 20, QImage.Format.Format_RGB32)
        image.fill(0x00FF00)
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        encoded = base64.b64encode(bytes(data)).decode()

        def screenshot(uuid):
            return json.dumps({"type": "user", "uuid": uuid, "timestamp": "2026-11-04T18:00:00Z", "message": {
                "role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": encoded}}]}]}})
        folder = temporary.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        record = Path(folder.name) / "chat.jsonl"
        record.write_text(screenshot("old") + "\n", encoding="utf-8")
        state = scene.SceneState()
        state.record = record
        stage = scene.SceneWindow(lambda: None, state, None, None, None, None)
        self.addCleanup(stage.close)
        shown = []
        stage.show_picture = lambda attachment: shown.append(attachment.id) or True
        stage.intro_phase = None
        stage.look_question()
        self.assertEqual(shown, [])  # what the chat held already is not new
        with open(record, "a", encoding="utf-8") as file:
            file.write(screenshot("new1") + "\n" + screenshot("new2") + "\n")
        stage.look_question()
        self.assertEqual(len(shown), 1)  # several at once: the newest only
        stage.look_question()
        self.assertEqual(len(shown), 1)


if __name__ == "__main__":
    unittest.main()


class ClosingWithTheStage(unittest.TestCase):
    def actions(self, before, after=None):
        """Stage actions over a desktop that lists `before` as the stage comes up, and `after` as it ends."""
        self.asked = []
        self.listed = before

        def call(method, *args):
            self.asked.append((method, *args))
            if method == "Monitors":
                return Desktop().monitors
            if method == "Windows":
                return self.listed
            return {"ok": True}
        actions = stage_actions.StageActions({}, lambda **c: None, view_with_shelves(), [], None, caller=call)
        self.assertTrue(actions.stage_on(Screen(1920, 0, 2560, 1440)))  # the desktop's screen 1
        self.listed = after if after is not None else before
        return actions

    def closed(self):
        return [a[1] for a in self.asked if a[0] == "Act" and a[2] == desk.text_arg("close")]

    def test_those_opened_on_it_close_and_nothing_else(self):
        own = os.getpid()
        behind = {"id": 1, "pid": 5, "monitor": 1}  # on its screen before it came up
        elsewhere = {"id": 2, "pid": 5, "monitor": 0}  # on another screen before it came up
        adopted = {"id": 3, "pid": 6, "monitor": 1}  # there before, on another screen: its app has one window
        stage = {"id": 4, "pid": own, "monitor": 1, "fullscreen": True}
        actions = self.actions([behind, elsewhere, {**adopted, "monitor": 0}, stage],
                               [behind, elsewhere, adopted, stage,
                                {"id": 10, "pid": 7, "monitor": 1},
                                {"id": 11, "pid": 7, "monitor": 1, "minimized": True},  # put away: gone too
                                {"id": 12, "pid": 8, "monitor": 0},  # opened meanwhile on another screen
                                {"id": 13, "pid": own, "monitor": 1}])  # the console's own
        actions.stage_off()
        self.assertEqual(self.closed(), ["10", "11"])
        ended = self.asked.index(("Stage", desk.text_arg(json.dumps({"on": False}))))
        first = next(i for i, a in enumerate(self.asked) if a[0] == "Act")
        self.assertLess(ended, first)  # out of the stage's layer first: a fan still turning ends first
        self.asked.clear()
        actions.stage_off()  # the stage's own shutting comes after the console's: nothing twice
        self.assertEqual(self.asked, [])

    def test_a_window_that_cannot_be_closed_leaves_the_others_to_close(self):
        actions = self.actions([], [{"id": 10, "pid": 7, "monitor": 1}, {"id": 11, "pid": 7, "monitor": 1}])
        tried = []
        inner = actions.caller

        def call(method, *args):
            if method == "Act":
                tried.append(args[0])
                raise desk.DeskError("gone")
            return inner(method, *args)
        actions.caller = call
        actions.stage_off()
        self.assertEqual(tried, ["10", "11"])

    def test_with_no_list_of_windows_nothing_is_closed(self):
        actions = self.actions([{"id": 1, "pid": 5, "monitor": 1}])
        inner = actions.caller

        def call(method, *args):
            if method == "Windows":
                raise desk.DeskError("no extension")
            return inner(method, *args)
        actions.caller = call
        actions.stage_off()
        self.assertEqual(self.closed(), [])

    def test_a_desktop_that_could_not_tell_the_windows_at_the_start_closes_nothing(self):
        """Not knowing what was there before, everything would look opened on the stage."""
        self.asked = []
        started = [False]

        def call(method, *args):
            self.asked.append((method, *args))
            if method == "Monitors":
                return Desktop().monitors
            if method == "Windows":
                if not started[0]:
                    started[0] = True
                    raise desk.DeskError("not yet")
                return [{"id": 10, "pid": 7, "monitor": 1}]
            return {"ok": True}
        actions = stage_actions.StageActions({}, lambda **c: None, view_with_shelves(), [], None, caller=call)
        self.assertTrue(actions.stage_on(Screen(1920, 0, 2560, 1440)))
        actions.stage_off()
        self.assertEqual(self.closed(), [])

    def test_the_real_command_form_reaches_windows_own_answer(self):
        from voice_console import windesk
        self.assertEqual(windesk.argument("10"), 10)
        self.assertEqual(windesk.argument(desk.text_arg("close")), "close")
        self.assertEqual(windesk.argument("0"), 0)

    def test_the_first_time_card_says_so(self):
        self.assertIn("closes the apps", dict(scene.first_words())["Leaving"])


class StaleStage(unittest.TestCase):
    def test_a_stage_left_up_is_ended_at_the_start(self):
        from voice_console import desk, stage_actions
        calls = []
        self.assertTrue(stage_actions.end_stale_stage(lambda *args: calls.append(args) or {"ok": True}))
        self.assertEqual(calls, [("Stage", desk.text_arg('{"on": false}'))])

        def missing(*args):
            raise desk.DeskError("no extension")
        self.assertFalse(stage_actions.end_stale_stage(missing))
