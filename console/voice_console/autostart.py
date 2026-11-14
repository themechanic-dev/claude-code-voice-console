"""Starting the console when the person logs in, so that after a restart of the computer it is there to open the last
chat again and to let the phone in. No Qt here.

Linux: an entry in ~/.config/autostart (XDG_CONFIG_HOME), the freedesktop way every desktop reads. Windows: a small
script in the person's Startup folder that starts the console without a console window of its own (pythonw), from
its folder. Other systems: not yet (the switch is left out there).

The console's application entry (~/.local/share/applications, XDG_DATA_HOME) is written here too, when no installed
one exists: the desktop needs one to know the console by its id, and to keep a key of its own for it (shortcut.py).
It also shows the console among the computer's applications.

An entry an earlier console wrote is written again at the start when this console would write it otherwise (0.45.3 and
before could leave one without the icon and the window's class: a cog in the dock, measured 2026-11-07). Only the
console's own entries, running the console (voice_console in their Exec line), are rewritten; one switched off is left
off."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from voice_console import APP_NAME

APP_ID = "store.themechanic.VoiceConsole"
DELAY_SECONDS = 10  # after logging in: the sound server and the network are up by then
ICON = Path(__file__).with_name("icons") / "voice-console.png"  # the window's, and the entries'
CATEGORIES = "Utility;Accessibility;"  # one main category (freedesktop): Utility, and Accessibility within it


def supported() -> bool:
    return sys.platform.startswith(("linux", "win"))


def entry_file() -> Path:
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / f"{APP_NAME}.vbs"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "autostart" / f"{APP_ID}.desktop"


def windowless(argv: list[str]) -> list[str]:
    """Windows: the same Python without a console window of its own (pythonw.exe beside python.exe), where there is one."""
    first = Path(argv[0])
    if first.name.lower() == "python.exe" and first.with_name("pythonw.exe").is_file():
        return [str(first.with_name("pythonw.exe")), *argv[1:]]
    return argv


def script_text(argv: list[str], folder: Path | None) -> str:
    """The Startup folder's script on Windows (VBScript): from the console's folder, with no window of its own."""
    line = " ".join('""' + argument.replace('"', '""""') + '""' for argument in argv)
    lines = ['Set shell = CreateObject("WScript.Shell")']
    if folder is not None:
        lines.append(f'shell.CurrentDirectory = "{str(folder).replace(chr(34), chr(34) * 2)}"')
    lines.append(f'shell.Run "{line}", 0, False')
    return "\n".join(lines) + "\n"  # written as Windows' own line ends there (text mode)


def command() -> tuple[list[str], Path | None]:
    """How this console was started, to start it the same way: a built program alone, or this Python with the
    package, from the folder the package is in."""
    if getattr(sys, "frozen", False):
        return [sys.executable], None
    return [sys.executable, "-m", "voice_console"], Path(__file__).resolve().parent.parent


def _quote(argument: str) -> str:
    """An argument for a desktop entry's Exec line (freedesktop rules): quoted, with ", `, $ and \\ escaped."""
    escaped = "".join("\\" + ch if ch in '"`$\\' else ch for ch in argument)
    return f'"{escaped}"'


def app_entry_file() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "applications" / f"{APP_ID}.desktop"


def has_app_entry() -> bool:
    """Whether some application entry for the console exists: the person's own, or one installed with it."""
    folders = [app_entry_file().parent] + [Path(folder) / "applications" for folder in
                                           (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
                                           if folder]
    return any((folder / f"{APP_ID}.desktop").is_file() for folder in folders)


def write_app_entry() -> None:
    """The console's application entry, as it is started now; written whole, or not at all."""
    argv, folder = command()
    text = entry_text(argv, folder, autostart=False)
    file = app_entry_file()
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(file.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(file)


def _ours(text: str) -> bool:
    """An entry that runs the console: one an earlier console wrote."""
    return any(line.startswith("Exec=") and "voice_console" in line for line in text.splitlines())


def refresh_entries() -> list[Path]:
    """Linux: the console's own entries (the application entry, and the login one while it is on), written again when
    they are not what this console writes now. Gives the files written again."""
    if not sys.platform.startswith("linux"):
        return []
    argv, folder = command()
    written = []
    for file, autostart in ((app_entry_file(), False), (entry_file(), True)):
        try:
            text = file.read_text(encoding="utf-8")
        except OSError:
            continue
        if not _ours(text) or (autostart and not is_on(file)):
            continue
        wanted = entry_text(argv, folder, autostart=autostart)
        if text == wanted:
            continue
        try:
            temporary = file.with_name(file.name + ".tmp")
            temporary.write_text(wanted, encoding="utf-8")
            temporary.replace(file)
            written.append(file)
        except OSError:
            continue
    return written


def entry_text(argv: list[str], folder: Path | None, autostart: bool = True) -> str:
    lines = ["[Desktop Entry]", "Type=Application", f"Name={APP_NAME}",
             "Comment=Talk to Claude by voice, here and from your phone",
             "Exec=" + " ".join(_quote(a) for a in argv).replace("%", "%%")]
    if folder is not None:
        lines.append(f"Path={folder}")
    if ICON.is_file():
        lines.append(f"Icon={ICON}")
    # The window's class (Qt gives it the app's name): the desktop's dock knows the window by it, else a cog (measured
    # 2026-11-04 on a clean Ubuntu).
    lines += [f"StartupWMClass={APP_NAME}", "Terminal=false"]
    if autostart:
        lines += ["X-GNOME-Autostart-enabled=true", f"X-GNOME-Autostart-Delay={DELAY_SECONDS}"]
    else:
        lines += [f"Categories={CATEGORIES}", "StartupNotify=false"]
    return "\n".join(lines) + "\n"


def is_on(file: Path | None = None) -> bool:
    file = file or entry_file()
    if file.suffix == ".vbs":
        return file.is_file()
    try:
        text = file.read_text(encoding="utf-8")
    except OSError:
        return False
    return "Hidden=true" not in text and "X-GNOME-Autostart-enabled=false" not in text


def set_on(on: bool, file: Path | None = None) -> None:
    """Writes the entry (whole, or not at all) or removes it."""
    file = file or entry_file()
    if not on:
        file.unlink(missing_ok=True)
        return
    argv, folder = command()
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(file.name + ".tmp")
    if file.suffix == ".vbs":  # Windows: UTF-16 with its mark, which Windows Script Host reads in any language
        temporary.write_text(script_text(windowless(argv), folder), encoding="utf-16")
    else:
        temporary.write_text(entry_text(argv, folder), encoding="utf-8")
    temporary.replace(file)
