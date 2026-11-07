"""The full screen's shelves: two columns of apps, at the left and the right of the stage, that the person fills
(Settings, or the stage's own +) and opens with a click; Claude opens the same apps when asked (desk.py). No Qt here.

The apps are the computer's own launchers (.desktop files, as the desktop's menu lists them, snaps' and flatpaks'
included) and their icons from the icon theme in use. Until the person chooses, the shelves hold the computer's own
choices for files, the web and email (left), and pictures, videos and music (right): what opens each by default.

Windows: the apps are the shortcuts of the Start menu (the person's and everyone's) and the apps from the Microsoft
Store (Photos, Media Player…, from Windows' own apps folder), their icons Windows' own; a click opens them as Windows
does. Until the person chooses, the shelves hold File Explorer and the web browser
found (left), and the pictures, video and music players found (right).

Kept in scene.json: "shelves": {"left": [app ids], "right": [app ids]}."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from voice_console import desk

SIDES = ("left", "right")
MOST = 8  # apps on a shelf
# What fills the shelves before the person chooses: the default app for each, in order.
FIRST = {"left": ["inode/directory", "x-scheme-handler/https", "x-scheme-handler/mailto"],
         "right": ["image/jpeg", "video/mp4", "audio/mpeg"]}
# Windows: what fills the shelves first, the first Start menu shortcut found of each (by its name).
FIRST_WINDOWS = {"left": [["File Explorer"], ["Google Chrome", "Microsoft Edge", "Firefox"], ["Thunderbird", "Outlook"]],
                 "right": [["Photos"], ["VLC media player", "Media Player"], ["Spotify"]]}
ICON_SIZES = ("scalable", "512x512", "256x256", "192x192", "128x128", "96x96", "64x64", "48x48")


@dataclass(frozen=True)
class App:
    id: str  # its launcher's name: "org.gnome.Nautilus.desktop"
    name: str
    icon: str  # a theme's icon name or a file
    path: Path


def data_folders(env=os.environ) -> list[Path]:
    home = Path(env.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    folders = [home] + [Path(p) for p in (env.get("XDG_DATA_DIRS") or "").split(":") if p]
    folders += [Path("/usr/local/share"), Path("/usr/share"), Path("/var/lib/snapd/desktop"),
                Path("/var/lib/flatpak/exports/share"), home / "flatpak" / "exports" / "share"]
    seen, out = set(), []
    for folder in folders:
        if folder not in seen:
            seen.add(folder)
            out.append(folder)
    return out


def read_entry(path: Path) -> App | None:
    """A launcher a person would open: an application, shown in menus."""
    values = {}
    section = None
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        line = line.strip()
        if line.startswith("["):
            section = line
            continue
        if section != "[Desktop Entry]" or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values.setdefault(key.strip(), value.strip())
    if values.get("Type") != "Application" or values.get("NoDisplay") == "true" or values.get("Hidden") == "true":
        return None
    if not values.get("Name") or not values.get("Exec"):
        return None
    return App(path.name, values["Name"], values.get("Icon", ""), path)


def start_menu_folders(env=os.environ) -> list[Path]:
    """Windows' Start menu: the person's own, then everyone's."""
    folders = []
    for variable in ("APPDATA", "ProgramData"):
        if env.get(variable):
            folders.append(Path(env[variable]) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return folders


def installed_windows(env=os.environ) -> list[App]:
    """The Start menu's shortcuts, by name; one found twice counts once (the person's own first). Uninstallers and
    help files are left out."""
    found: dict[str, App] = {}
    for folder in start_menu_folders(env):
        try:
            paths = sorted(folder.rglob("*.lnk"))
        except OSError:
            continue
        for path in paths:
            name = path.stem
            lowered = name.lower()
            if name in found or any(word in lowered for word in ("uninstall", "readme", "help", "documentation")):
                continue
            found[name] = App(f"{name}.lnk", name, str(path), path)
    return sorted(found.values(), key=lambda app: app.name.lower())


STORE_PREFIX = "shell:AppsFolder\\"  # how Windows opens an app of its apps folder by its id


def store_apps(folder=None) -> list[App]:
    """The Microsoft Store's apps (their ids have a "!": "Microsoft.Windows.Photos_8wekyb3d8bbwe!App"), from Windows'
    own apps folder; none where it cannot be read. `folder()` gives (name, id) pairs in tests."""
    try:
        if folder is None:
            from voice_console import winaudio  # noqa: PLC0415 — COM set up for this thread
            winaudio._com()
            import comtypes.client  # noqa: PLC0415 — Windows only, with the console's sound
            items = comtypes.client.CreateObject("Shell.Application").NameSpace("shell:AppsFolder").Items()
            pairs = [(items.Item(i).Name, items.Item(i).Path) for i in range(items.Count)]
        else:
            pairs = folder()
    except Exception:  # noqa: BLE001 — no apps folder: the Start menu's shortcuts are still there
        return []
    return [App(app_id, name, STORE_PREFIX + app_id, Path(STORE_PREFIX + app_id))
            for name, app_id in pairs if isinstance(app_id, str) and "!" in app_id and name]


def installed(env=os.environ, store=store_apps) -> list[App]:
    """Every app of the computer, by name; a launcher found twice counts once (the person's own first)."""
    if sys.platform.startswith("win"):
        shortcuts = installed_windows(env)
        names = {app.name.lower() for app in shortcuts}
        extra = [app for app in store() if app.name.lower() not in names]
        return sorted(shortcuts + extra, key=lambda app: app.name.lower())
    found: dict[str, App] = {}
    for folder in data_folders(env):
        try:
            paths = sorted((folder / "applications").rglob("*.desktop"))
        except OSError:
            continue
        for path in paths:
            if path.name not in found:
                app = read_entry(path)
                if app is not None:
                    found[path.name] = app
    return sorted(found.values(), key=lambda app: app.name.lower())


def find(app_id: str, apps: list[App]) -> App | None:
    return next((app for app in apps if app.id == app_id), None)


def default_for(kind: str, run=subprocess.run) -> str | None:
    """The app that opens a kind of file or link by default (xdg-mime), by its launcher's name."""
    if shutil.which("xdg-mime") is None and run is subprocess.run:
        return None
    try:
        answer = run(["xdg-mime", "query", "default", kind], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    name = answer.stdout.strip()
    return name if name.endswith(".desktop") else None


def first_shelves(apps: list[App], run=subprocess.run) -> dict[str, list[str]]:
    if sys.platform.startswith("win"):
        names = {app.name: app.id for app in apps}
        return {side: [next(names[n] for n in choice if n in names) for choice in FIRST_WINDOWS[side]
                       if any(n in names for n in choice)] for side in SIDES}
    shelves = {}
    for side in SIDES:
        chosen = []
        for kind in FIRST[side]:
            app_id = default_for(kind, run)
            if app_id and find(app_id, apps) is not None and app_id not in chosen:
                chosen.append(app_id)
        shelves[side] = chosen
    return shelves


def chosen_shelves(settings: dict, apps: list[App], run=subprocess.run) -> dict[str, list[str]]:
    """The apps on each shelf, as kept in scene.json; the computer's defaults until the person chooses."""
    kept = settings.get("shelves")
    if not isinstance(kept, dict):
        return first_shelves(apps, run)
    shelves = {}
    for side in SIDES:
        listed = kept.get(side) if isinstance(kept.get(side), list) else []
        shelves[side] = [app_id for app_id in listed if isinstance(app_id, str)][:MOST]
    return shelves


def icon_file(icon: str, theme: str | None = None, env=os.environ) -> Path | None:
    """The picture of an icon: a file named in the launcher, or the icon's picture in the theme in use (and the themes
    it inherits from, then hicolor), the largest there is."""
    if not icon:
        return None
    if icon.startswith("/"):
        return Path(icon) if Path(icon).is_file() else None
    themes = []
    theme = theme or icon_theme()
    folders = [folder / "icons" for folder in data_folders(env)] + [Path.home() / ".icons"]
    while theme and theme not in themes:
        themes.append(theme)
        theme = _inherits(theme, folders)
    if "hicolor" not in themes:
        themes.append("hicolor")
    for theme in themes:
        for folder in folders:
            base = folder / theme
            if not base.is_dir():
                continue
            for size in ICON_SIZES:
                for kind in ("apps", "places", "mimetypes", "devices"):
                    for extension in (".svg", ".png"):
                        path = base / size / kind / f"{icon}{extension}"
                        if path.is_file():
                            return path
    for folder in data_folders(env):
        for extension in (".svg", ".png", ".xpm"):
            path = folder / "pixmaps" / f"{icon}{extension}"
            if path.is_file():
                return path
    return None


def _inherits(theme: str, folders: list[Path]) -> str | None:
    for folder in folders:
        index = folder / theme / "index.theme"
        try:
            for line in index.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("Inherits="):
                    return line.split("=", 1)[1].split(",")[0].strip() or None
        except OSError:
            continue
    return None


def icon_theme(run=subprocess.run) -> str | None:
    if shutil.which("gsettings") is None and run is subprocess.run:
        return None
    try:
        answer = run(["gsettings", "get", "org.gnome.desktop.interface", "icon-theme"], capture_output=True,
                     text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return answer.stdout.strip().strip("'") or None


def open_app(app: App, caller=desk.call, run=subprocess.Popen) -> str | None:
    """Opens an app: through the desktop's own extension where it runs (so the stage takes its window), else by its
    launcher. What went wrong, or None. Windows: its Start menu shortcut, opened as Windows opens it."""
    if sys.platform.startswith("win"):
        try:  # through desk's Open, so the stage takes its window (windesk.py)
            answer = caller("Open", desk.text_arg(app.id))
            if isinstance(answer, dict) and answer.get("ok"):
                return None
        except desk.DeskError:
            pass
        try:
            os.startfile(app.path)  # noqa: S606 — a shortcut of the Start menu the person put on a shelf
            return None
        except OSError:
            return f"{app.name} could not be opened."
    try:
        answer = caller("Open", desk.text_arg(app.id))
        if isinstance(answer, dict) and answer.get("ok"):
            return None
    except desk.DeskError:
        pass
    for command in (["gtk-launch", app.id], ["gio", "launch", str(app.path)]):
        if shutil.which(command[0]) is None:
            continue
        try:
            run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True)
            return None
        except OSError:
            continue
    return f"{app.name} could not be opened."
