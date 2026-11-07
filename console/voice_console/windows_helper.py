"""The windows helper: what lets Claude look after this desktop's apps and windows when the person asks by voice. Two
parts, both put in place from Settings:

- the `desk` command (desk.py) in ~/.local/bin, which Claude runs; once it is there, the console writes it again at
  every start, so it always runs this console's own copy;
- on GNOME, the "Voice Console windows" extension (gnome/voice-console-windows@themechanic.store), copied to the
  person's GNOME extensions folder and switched on. GNOME on Wayland loads a new extension, or a new version of one,
  only at the next login: until then it is "waiting for a new login".

state() says where things stand: "unsupported" (not GNOME on Linux), "missing", "outdated" (an older version runs and
this console's is not in place yet), "waiting" (in place, not running yet) or "running" (it answers). No Qt here."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path, PureWindowsPath

from voice_console import desk

UUID = desk.EXTENSION
SOURCE = Path(__file__).with_name("gnome") / UUID
UNSUPPORTED, MISSING, OUTDATED, WAITING, RUNNING = "unsupported", "missing", "outdated", "waiting", "running"
WINDOWS_COMMAND = "vcdesk"  # the `desk` command's name on Windows


def supported(env=os.environ, platform: str = sys.platform) -> bool:
    return platform.startswith("win") or (platform.startswith("linux") and
                                          "GNOME" in env.get("XDG_CURRENT_DESKTOP", "").upper())


def extensions_folder(env=os.environ) -> Path:
    data = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(data) / "gnome-shell" / "extensions"


def installed(env=os.environ) -> bool:
    target = extensions_folder(env) / UUID
    return all((target / name).is_file() and (target / name).read_bytes() == (SOURCE / name).read_bytes()
               for name in ("metadata.json", "extension.js"))


def source_version() -> int:
    """The version of this console's own copy of the extension."""
    try:
        return int(json.loads((SOURCE / "metadata.json").read_text(encoding="utf-8")).get("version", 0))
    except (OSError, ValueError, TypeError):
        return 0


def running_version(caller=desk.call) -> int | None:
    """The version of the extension the desktop runs now; None when none answers."""
    try:
        answer = caller("Version")
    except desk.DeskError:
        return None
    version = answer.get("version") if isinstance(answer, dict) else None
    return version if isinstance(version, int) else 0


def state(env=os.environ, platform: str = sys.platform, caller=desk.call) -> str:
    if not supported(env, platform):
        return UNSUPPORTED
    if platform.startswith("win"):  # nothing to load in the desktop: the `desk` command is all
        launcher = default_launcher(env, platform)
        return RUNNING if launcher is not None and launcher.is_file() else MISSING
    running = running_version(caller)
    if running is None:
        return WAITING if installed(env) else MISSING
    if not installed(env):
        return OUTDATED  # an older copy answers, and this console's is not in place
    return RUNNING if running >= source_version() else WAITING  # in place: the new one waits for a login


def install(env=os.environ, run=subprocess.run) -> str | None:
    """Puts the `desk` command in place and, on GNOME, copies the extension into place and switches it on; a problem
    in words, or None. (On Linux the command was left out until 2026-11-04: a clean Ubuntu had the extension and no
    command, and Claude could not use it.)"""
    try:
        put_launcher(default_launcher(env))
    except OSError as e:
        return f"could not put the desk command in place: {e}"
    if sys.platform.startswith("win"):
        return None
    target = extensions_folder(env) / UUID
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(UUID + ".new")
        shutil.rmtree(temporary, ignore_errors=True)
        shutil.copytree(SOURCE, temporary)
        shutil.rmtree(target, ignore_errors=True)
        temporary.rename(target)
    except OSError as e:
        return f"could not copy the extension: {e}"
    try:
        result = run(["gnome-extensions", "enable", UUID], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as e:
        return f"gnome-extensions could not run: {e}"
    if result.returncode != 0:
        # Before a login GNOME may not know the extension yet: it is switched on in its list directly.
        if not _switch_on_in_settings(run):
            return (result.stderr or result.stdout).strip() or "GNOME did not switch it on"
    return None


def _switch_on_in_settings(run) -> bool:
    try:
        current = run(["gsettings", "get", "org.gnome.shell", "enabled-extensions"], capture_output=True, text=True,
                      timeout=10).stdout.strip()
        names = [] if current in ("@as []", "[]", "") else [n.strip(" '") for n in current.strip("[]").split(",")]
        if UUID in names:
            return True
        names.append(UUID)
        value = "[" + ", ".join(f"'{n}'" for n in names if n) + "]"
        return run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", value], capture_output=True,
                   text=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def default_launcher(env=os.environ, platform: str = sys.platform) -> Path | None:
    """Where the `desk` command goes: ~/.local/bin on Linux, which the desktop's shells have on their PATH. Windows:
    the person's own WindowsApps folder, which Windows puts on every user's PATH, as `vcdesk`: Windows' own `desk` is
    its display settings (desk.cpl), found first (it opened them, 2026-11-03)."""
    if platform.startswith("win"):
        local = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local) / "Microsoft" / "WindowsApps" / f"{WINDOWS_COMMAND}.cmd"
    return Path(env.get("HOME") or Path.home()) / ".local" / "bin" / "desk"


def launcher_text(platform: str = sys.platform, executable: str = sys.executable) -> str:
    if platform.startswith("win"):
        # The console's Python with a console of its own (python.exe, not pythonw.exe: the answers are printed), its
        # package found by its folder; the arguments passed on.
        python = PureWindowsPath(executable)
        if python.name.lower() == "pythonw.exe":
            python = python.with_name("python.exe")
        package = Path(__file__).resolve().parent.parent
        code = (f"import sys; sys.path.insert(0, r'{package}'); from voice_console.desk import main; "
                "sys.exit(main())")
        return ("@echo off\r\nrem Voice Console's `desk` command, put here by Voice Console: this desktop's apps and "
                f"windows.\r\n\"{python}\" -I -c \"{code}\" %*\r\n")
    script = Path(__file__).with_name("desk.py").resolve()
    return ("#!/bin/sh\n# Voice Console's `desk` command, put here by Voice Console: this desktop's apps and windows.\n"
            f"exec {_quote(sys.executable)} -I {_quote(str(script))} \"$@\"\n")


def _quote(text: str) -> str:
    return "'" + text.replace("'", "'\"'\"'") + "'"


def put_launcher(path: Path) -> None:
    text = launcher_text()
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(text.encode("utf-8"))  # as written: Windows' line ends stay single
    temporary.chmod(temporary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    os.replace(temporary, path)
