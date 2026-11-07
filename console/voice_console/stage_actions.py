"""What the full screen does when the person uses it (scene.py hears the mouse and the keys): an app on a shelf opened
with a click, one added with the shelf's + (a list of every app, with a search) or taken off with a right click, where a
panel was moved or sized kept, the windows in the middle dealt like cards with ← and →, and the desktop told that the
stage is up, so the windows that open go tidily into its middle (the GNOME extension, desk.py).

The stage's middle, where windows open: AREA, as shares of its screen, between the shelves, under the subtitles and
above the bar; an upright window (a phone's picture) keeps its own shape, as large as fits in UPRIGHT_AREA, in its
centre. The windows opened on the stage close when the person leaves it (close_opened). They stay over the stage, a
deck of cards dealt with keys (↓ ↑ unless chosen otherwise): the one in
front flips down to the back, or the one at the back flips up to the front. Or, turned as a fan (Linux, the GNOME
extension 4 or later), they stand on the sides of a fan that turns to the next one: a cube up to four windows, at most
six sides. Kept in scene.json: "shelves", "places", "keys" (updown, leftright or pageupdown), "arrows" ("stage": the
keys deal the windows while the stage itself is in front; "always": while it is up, whatever window is in front) and
"turn" (cards or fan)."""

from __future__ import annotations

import json
import logging
import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QVBoxLayout)

from voice_console import desk, shelves
from voice_console.instruments_view import InstrumentsView, ShelfApp

log = logging.getLogger(__name__)

AREA = (0.19, 0.11, 0.62, 0.72)  # left, top, width, height: shares of the stage's screen
# An upright window's room: under the question and the subtitles, as the others, but on down to near the screen's
# bottom, over the voice's bar (narrower than the bar, it leaves its ends in sight): a phone's picture needs the height.
UPRIGHT_AREA = (0.19, 0.11, 0.62, 0.87)
ARROWS = [("stage", "When the full screen is in front"), ("always", "Always, while the full screen is up")]
DEFAULT_ARROWS = "stage"
KEYS = [("updown", "↓ ↑"), ("leftright", "→ ←"), ("pageupdown", "Page Down / Page Up")]
DEFAULT_KEYS = "updown"
TURNS = [("cards", "Cards"), ("fan", "Fan (up to six apps)")]
DEFAULT_TURN = "cards"
# Each choice's keys, and what they do: 1 the next card (the one in front goes to the back), -1 the card before.
DIRECTIONS = {"updown": {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1},
              "leftright": {Qt.Key.Key_Right: 1, Qt.Key.Key_Left: -1},
              "pageupdown": {Qt.Key.Key_PageDown: 1, Qt.Key.Key_PageUp: -1}}
ICON_PIXELS = 128


def chosen_arrows(settings: dict) -> str:
    value = settings.get("arrows")
    return value if value in dict(ARROWS) else DEFAULT_ARROWS


def chosen_keys(settings: dict) -> str:
    value = settings.get("keys")
    return value if value in dict(KEYS) else DEFAULT_KEYS


def icon_image(app: shelves.App, theme: str | None) -> QImage:
    """An app's icon, drawn at a size that stays sharp on the stage (an SVG is drawn at that size). Windows: the
    shortcut's own icon, as Windows shows it."""
    if app.path.suffix.lower() == ".lnk":
        from PySide6.QtCore import QFileInfo  # noqa: PLC0415
        from PySide6.QtWidgets import QFileIconProvider  # noqa: PLC0415
        return QFileIconProvider().icon(QFileInfo(str(app.path))).pixmap(ICON_PIXELS, ICON_PIXELS).toImage()
    if app.icon.startswith(shelves.STORE_PREFIX):
        return store_icon(app.icon)
    path = shelves.icon_file(app.icon, theme)
    if path is None:
        return QImage()
    reader = QImageReader(str(path))
    if path.suffix == ".svg":
        reader.setScaledSize(QSize(ICON_PIXELS, ICON_PIXELS))
    image = reader.read()
    if not image.isNull() and max(image.width(), image.height()) > ICON_PIXELS:
        image = image.scaled(ICON_PIXELS, ICON_PIXELS, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    return image


def store_icon(parsing_name: str) -> QImage:
    """A Store app's icon as Windows draws it (the shell's own picture of the item); an empty picture where it gives
    none."""
    try:
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        from comtypes import COMMETHOD, GUID, HRESULT, IUnknown  # noqa: PLC0415

        class SIZE(ctypes.Structure):
            _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

        class IShellItemImageFactory(IUnknown):
            _iid_ = GUID("{bcc18b79-ba16-442f-80c4-8a59c30c463b}")
            _methods_ = [COMMETHOD([], HRESULT, "GetImage", (["in"], SIZE, "size"), (["in"], ctypes.c_int, "flags"),
                                   (["out"], ctypes.POINTER(wintypes.HBITMAP), "bitmap"))]

        shell32, gdi32 = ctypes.WinDLL("shell32"), ctypes.WinDLL("gdi32")
        create = shell32.SHCreateItemFromParsingName
        create.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(GUID),
                           ctypes.POINTER(ctypes.POINTER(IShellItemImageFactory))]
        create.restype = HRESULT
        factory = ctypes.POINTER(IShellItemImageFactory)()
        create(parsing_name, None, ctypes.byref(IShellItemImageFactory._iid_), ctypes.byref(factory))
        bitmap = factory.GetImage(SIZE(ICON_PIXELS, ICON_PIXELS), 0x1 | 0x4)  # bigger size is fine, icon only
        try:
            return QImage.fromHBITMAP(bitmap)
        finally:
            gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
            gdi32.DeleteObject(bitmap)
    except Exception:  # noqa: BLE001 — no icon: the shelf shows the app without one
        log.info("stage: no icon for %s", parsing_name, exc_info=True)
        return QImage()


def shelf_apps(chosen: dict[str, list[str]], apps: list[shelves.App], theme: str | None) -> dict[str, list[ShelfApp]]:
    out = {}
    for side in shelves.SIDES:
        out[side] = []
        for app_id in chosen.get(side, []):
            app = shelves.find(app_id, apps)
            if app is not None:
                out[side].append(ShelfApp(app.id, app.name, icon_image(app, theme)))
    return out


class AppChooser(QDialog):
    """Every app of the computer, with a search: the one chosen goes on a shelf."""

    def __init__(self, apps: list[shelves.App], theme: str | None, choose):
        super().__init__(None, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("Add an app to the shelf")
        self.apps = apps
        self.choose = choose
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.setIconSize(QSize(32, 32))
        for app in apps:
            image = icon_image(app, theme)
            icon = QIcon(QPixmap.fromImage(image)) if not image.isNull() else QIcon()
            item = QListWidgetItem(icon, app.name)
            item.setData(Qt.ItemDataRole.UserRole, app.id)
            self.list.addItem(item)
        self.list.itemActivated.connect(self._chosen)
        layout.addWidget(self.list, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add")
        buttons.accepted.connect(lambda: self._chosen(self.list.currentItem()))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(420, 560)

    def _filter(self, text: str) -> None:
        wanted = text.strip().lower()
        for row in range(self.list.count()):
            item = self.list.item(row)
            item.setHidden(bool(wanted) and wanted not in item.text().lower())

    def _chosen(self, item) -> None:
        if item is not None and not item.isHidden():
            self.choose(item.data(Qt.ItemDataRole.UserRole))
            self.accept()


def chosen_turn(settings: dict) -> str:
    value = settings.get("turn")
    return value if value in dict(TURNS) else DEFAULT_TURN


def end_stale_stage(caller=desk.call) -> bool:
    """At the console's start: a stage a console left up (stopped or ended while its full screen was open, never telling
    the desktop) is ended before the window shows, or the desktop deals the new window into the stage's middle, wide
    (three columns at 2381×1518 on a 4K screen, 2026-11-03). Whether the desktop answered."""
    try:
        caller("Stage", desk.text_arg(json.dumps({"on": False})))
        return True
    except desk.DeskError:
        return False  # no extension (another desktop, Windows' own in this process): no stage to end


class StageActions:
    """`save(**changes)` writes scene.json; `view` is the stage's instruments and shelves; `caller` speaks to the
    desktop's extension (desk.call)."""

    def __init__(self, settings: dict, save, view: InstrumentsView, apps: list[shelves.App] | None = None,
                 theme: str | None = None, caller=desk.call):
        self.save = save
        self.view = view
        self.apps = apps if apps is not None else []
        self.theme = theme
        self.caller = caller
        self.arrows = chosen_arrows(settings)
        self.keys = chosen_keys(settings)
        self.turn = chosen_turn(settings)
        self.staged = False
        self.chooser: AppChooser | None = None
        self.problem: str | None = None  # the last thing that went wrong, for the stage to say
        self.monitor: int | None = None  # the stage's screen, as the desktop counts them, once it is up
        self.before: set = set()  # the person's windows already there when the stage came up (behind it)

    # The shelves

    def _ids(self) -> dict[str, list[str]]:
        return {side: [app.id for app in self.view.shelves.get(side, [])] for side in shelves.SIDES}

    def open_app(self, side: str, index: int) -> None:
        apps = self.view.shelves.get(side, [])
        if not 0 <= index < len(apps):
            return
        app = shelves.find(apps[index].id, self.apps)
        self.problem = shelves.open_app(app, self.caller) if app is not None else f"{apps[index].name} is gone."

    def add_app(self, side: str, near=None) -> AppChooser:
        """The list of every app; the one chosen goes at the end of the shelf."""
        def chosen(app_id: str) -> None:
            app = shelves.find(app_id, self.apps)
            current = self.view.shelves.setdefault(side, [])
            if app is None or any(a.id == app_id for a in current) or len(current) >= shelves.MOST:
                return
            current.append(ShelfApp(app.id, app.name, icon_image(app, self.theme)))
            self.save(shelves=self._ids())

        self.chooser = AppChooser(self.apps, self.theme, chosen)
        if near is not None:
            self.chooser.move(near.geometry().center() - self.chooser.rect().center())
        self.chooser.show()
        self.chooser.raise_()
        self.chooser.activateWindow()
        return self.chooser

    def remove_app(self, side: str, index: int) -> None:
        current = self.view.shelves.get(side, [])
        if 0 <= index < len(current):
            del current[index]
            self.save(shelves=self._ids())

    def menu_for(self, side: str, index: int) -> QMenu | None:
        """What a right click on a shelf's app offers."""
        current = self.view.shelves.get(side, [])
        if not 0 <= index < len(current):
            return None
        menu = QMenu()
        menu.addAction(f"Open {current[index].name}", lambda: self.open_app(side, index))
        menu.addAction("Remove from the shelf", lambda: self.remove_app(side, index))
        return menu

    # The panels' places

    def save_places(self) -> None:
        self.save(places={name: list(place) for name, place in self.view.kept.items()})

    # The desktop: the stage's middle, and the cards

    def stage_on(self, screen) -> bool:
        """Tells the desktop the stage is up on `screen`; False where the desktop cannot do it (no extension, or an
        older one)."""
        if screen is None:
            return False
        geometry = screen.geometry()
        try:
            monitors = self.caller("Monitors")
            # Windows names its screens as Qt does, and counts them in its own pixels: there the screen is found by
            # its name, and the area reckoned on its own rectangle.
            named = next((m for m in monitors if m.get("name") and m.get("name") == screen.name()), None)
            monitor = named["index"] if named is not None else next(
                (m["index"] for m in monitors if (m["x"], m["y"]) == (geometry.x(), geometry.y())), None)
            if monitor is None:
                return False
            x, y, w, h = ((named["x"], named["y"], named["width"], named["height"]) if named is not None else
                          (geometry.x(), geometry.y(), geometry.width(), geometry.height()))
            def room(shares):
                left, top, width, height = shares
                return {"x": x + w * left, "y": y + h * top, "width": w * width, "height": h * height}
            area = room(AREA)
            try:
                windows = self.caller("Windows")  # those there before the stage: they stay behind it
            except desk.DeskError:
                windows = None  # the middle cannot be told: pictures show there whatever is open
            answer = self.caller("Stage", desk.text_arg(json.dumps({"on": True, "monitor": monitor, "area": area,
                                                                    "upright": room(UPRIGHT_AREA),
                                                                    "arrows": self.arrows, "keys": self.keys,
                                                                    "turn": self.turn})))
        except (desk.DeskError, KeyError, TypeError, ValueError) as e:
            log.info("stage: the desktop cannot place windows here: %s", e)
            return False
        self.staged = isinstance(answer, dict) and bool(answer.get("ok"))
        if isinstance(windows, list):  # else what was there before is not known: nothing counts as opened on it
            self.monitor = monitor
            self.before = {w.get("id") for w in windows if isinstance(w, dict)}
        return self.staged

    def middle_free(self) -> bool:
        """Whether the stage's middle is free for a picture: no window of the person's over the stage, one opened since
        it came up (the desktop deals those into its middle) or one brought to the front on its screen. True where the
        desktop cannot tell."""
        if self.monitor is None:
            return True
        try:
            windows = self.caller("Windows")
        except desk.DeskError:
            return True
        own = os.getpid()  # the stage and the console are this program's own
        for window in windows if isinstance(windows, list) else []:
            if (not isinstance(window, dict) or window.get("pid") == own or window.get("minimized")
                    or window.get("monitor") != self.monitor):
                continue
            if window.get("id") not in self.before or window.get("focused"):
                return False
        return True

    def stage_off(self) -> None:
        monitor, self.monitor = self.monitor, None
        if not self.staged:
            return
        self.staged = False
        try:
            self.caller("Stage", desk.text_arg(json.dumps({"on": False})))
        except desk.DeskError as e:
            log.info("stage: could not end it: %s", e)
        self.close_opened(monitor)

    def close_opened(self, monitor: int | None) -> None:
        """The person left the full screen: the windows opened on it go too (his choice, 2026-11-05: "nothing stays").
        Closed as their own ✕ would: an app with unsaved work asks first. Those that were open before it came up stay,
        wherever they are now (behind it, or brought to it because their app has one window), and so do those on the
        other screens and the console's own. Here and not in the desktop, so both systems do the same, and a stage that
        ends by itself (the screen locked, a console that crashed) closes nothing."""
        if monitor is None:
            return
        try:
            windows = self.caller("Windows")
        except desk.DeskError as e:
            log.info("stage: the windows opened on it could not be told: %s", e)
            return
        own = os.getpid()
        for window in windows if isinstance(windows, list) else []:
            if (not isinstance(window, dict) or window.get("pid") == own or window.get("monitor") != monitor
                    or window.get("id") in self.before):
                continue
            log.info("stage: over, %s closes with it", str(window.get("title"))[:60])
            try:
                self.caller("Act", str(window.get("id")), desk.text_arg("close"), "0")
            except desk.DeskError as e:
                log.info("stage: it could not be closed: %s", e)

    def direction(self, key) -> int | None:
        """What a key pressed on the stage does to the deck: 1, -1, or None (not one of the keys chosen)."""
        return DIRECTIONS[self.keys].get(key)

    def cycle(self, direction: int) -> None:
        """1: the window in front flips down to the back (or the fan turns to the next one); -1: the one at the back
        flips up to the front (or the fan turns back to it)."""
        try:
            # As GVariant text with its type: a bare "-1" would be taken by gdbus for an option of its own.
            self.caller("Cycle", f"int32 {1 if direction > 0 else -1}")
        except desk.DeskError as e:
            log.info("stage: the windows could not be dealt: %s", e)
