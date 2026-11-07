"""The window reopens with the size, on the screen and at the place where it was left: Qt's own saveGeometry, kept in
window.json in the console's settings folder. It is written a moment after each move or resize, not only on closing:
the console can end without closing its window (a logout, a restart).

As in the Proxmox Controller: on GNOME's Wayland an app is not allowed to place its own windows, so there the console
runs through XWayland, unless the person switched "Reopen the window where it was" off or set QT_QPA_PLATFORM. Wayland
stays the fallback: where Qt's X11 side cannot load (a library missing), the console opens on Wayland instead of not
at all, with its size kept and its place chosen by the desktop."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QByteArray

PLACE_FILE = "window.json"


def read(file: Path) -> dict:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write(file: Path, **changes) -> None:
    data = read(file)
    data.update(changes)
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(file.name + ".tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    temporary.replace(file)


def remember_place(file: Path) -> bool:
    """Whether the window goes back where it was: on until the person switches it off."""
    return read(file).get("rememberPlace", True) is not False


def choose_platform(remember: bool, env=os.environ, platform: str = sys.platform) -> str | None:
    """The Qt platform to ask for, or None to leave Qt's own choice."""
    if (platform.startswith("linux") and remember and env.get("XDG_SESSION_TYPE") == "wayland" and env.get("DISPLAY")
            and "QT_QPA_PLATFORM" not in env):
        return "xcb;wayland"
    return None


def escape_startup_id(env=os.environ) -> None:
    """The desktop shows a busy pointer from a launch until the app says it has started. GNOME names the launch after
    the app ("gnome-shell/Voice Console/…", with a space) and Qt's X11 side hands it back unescaped, so the desktop
    never hears of the start and keeps the busy pointer until it gives up (measured in the Proxmox Controller).
    Escaped with backslashes, as GNOME writes it itself, it matches. Only for X11/XWayland."""
    sid = env.get("DESKTOP_STARTUP_ID", "")
    qpa = env.get("QT_QPA_PLATFORM", "")
    x11 = qpa.split(";")[0].startswith("xcb") if qpa else (env.get("XDG_SESSION_TYPE") != "wayland"
                                                           and bool(env.get("DISPLAY")))
    if sid and x11:
        env["DESKTOP_STARTUP_ID"] = "".join("\\" + ch if ch in ' "\\' else ch for ch in sid)


def restore(window, file: Path, key: str = "geometry") -> bool:
    """`key`: which window's place: the console's ("geometry") or the conversation's."""
    data = read(file).get(key)
    if not isinstance(data, str) or not data:
        return False
    return window.restoreGeometry(QByteArray.fromBase64(data.encode("ascii")))


def save(window, file: Path, key: str = "geometry") -> None:
    try:
        write(file, **{key: bytes(window.saveGeometry().toBase64()).decode("ascii")})
    except OSError:
        pass  # only a convenience: the window opens at its default size next time
