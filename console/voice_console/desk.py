"""`desk`: the apps and windows of this desktop, for Claude to look after when the person asks by voice ("open Firefox",
"bring the terminal to the front", "move it to the left screen", "close it"). Claude runs it in a terminal command.

On Linux with GNOME it asks the "Voice Console windows" extension (gnome/voice-console-windows@themechanic.store),
which lives in the desktop: on GNOME's Wayland only the desktop may raise, move or close another program's windows.
It talks to the extension on the session's message bus with `gdbus` (part of GLib, on every GNOME desktop), so it
needs nothing but the standard library. Without the extension it says so, and how to put it in place. On Windows the
same calls are answered by Windows' own window functions, in the asking process (windesk.py), and the command is
called `vcdesk` there: Windows' own `desk` is its display settings.

    desk screens                     the screens, numbered (0 is the first)
    desk windows                     the windows: their numbers, apps, titles, screens and states
    desk apps [words]                the apps that can be opened (those whose name or id has the words)
    desk open <app>                  opens an app by its name or id ("Firefox", "org.gnome.Nautilus")
    desk focus|close|minimize|maximize|unmaximize|fullscreen|unfullscreen <window>
    desk screen <window> <screen>    moves a window to another screen
    Add --json for the extension's own answer. (On Windows: `vcdesk`, the same commands.)"""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys

BUS_NAME = "store.themechanic.VoiceConsole.Windows"
OBJECT_PATH = "/store/themechanic/VoiceConsole/Windows"
EXTENSION = "voice-console-windows@themechanic.store"
WINDOW_ACTIONS = ("focus", "close", "minimize", "maximize", "unmaximize", "fullscreen", "unfullscreen")
MISSING = (f"The \"Voice Console windows\" GNOME extension is not running. Put it in place from Voice Console "
           f"(Help tells how: {EXTENSION}), then log out and in once: GNOME loads a new extension only then.")


class DeskError(Exception):
    pass


def call(method: str, *args: str, run=subprocess.run) -> object:
    """Calls the extension; its answer, from JSON. `args` are in GVariant's text form (gdbus parses them)."""
    if sys.platform.startswith("win") and run is subprocess.run:
        from voice_console import windesk
        return windesk.call(method, *args)
    if run is subprocess.run and shutil.which("gdbus") is None:
        raise DeskError("gdbus is not installed (it comes with GLib's tools).")
    try:
        result = run(["gdbus", "call", "--session", "--dest", BUS_NAME, "--object-path", OBJECT_PATH,
                      "--method", f"{BUS_NAME}.{method}", *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        raise DeskError(f"gdbus could not run: {e}") from None
    if result.returncode != 0:
        problem = (result.stderr or result.stdout).strip()
        if "ServiceUnknown" in problem or "was not provided by any .service files" in problem:
            raise DeskError(MISSING)
        raise DeskError(problem or "the extension did not answer")
    return json.loads(_unwrap(result.stdout))


def _unwrap(text: str) -> str:
    """The one string in gdbus's answer, `('…',)`: GVariant's text form, which reads as a Python tuple of one string."""
    value = ast.literal_eval(text.strip())
    if not (isinstance(value, tuple) and len(value) == 1 and isinstance(value[0], str)):
        raise DeskError(f"an answer not understood: {text.strip()[:200]}")
    return value[0]


def text_arg(value: str) -> str:
    """A string as GVariant text: JSON's double-quoted form is one too."""
    return json.dumps(value)


def show_windows(windows: list[dict]) -> str:
    if not windows:
        return "No windows."
    lines = []
    for w in windows:
        state = ", ".join(s for s, on in (("in front", w.get("focused")), ("minimized", w.get("minimized")),
                                          ("maximized", w.get("maximized")), ("full screen", w.get("fullscreen")))
                          if on)
        lines.append(f"{w['id']}  {w.get('app') or '?'} — {w.get('title') or '(no title)'}  [screen {w.get('monitor')}"
                     f"{', ' + state if state else ''}]")
    return "\n".join(lines)


def show_screens(screens: list[dict]) -> str:
    return "\n".join(f"{s['index']}  {s['width']}×{s['height']} at {s['x']},{s['y']}"
                     f"{'  (primary)' if s.get('primary') else ''}" for s in screens)


def run(argv: list[str], caller=call) -> tuple[int, str]:
    """Runs one command; its exit code and what it prints."""
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    if not argv or argv[0] in ("-h", "--help", "help"):
        return 0, __doc__.split("\n\n", 2)[2] if __doc__ else ""
    command, rest = argv[0], argv[1:]
    try:
        if command == "screens":
            answer = caller("Monitors")
            out = show_screens(answer)
        elif command == "windows":
            answer = caller("Windows")
            out = show_windows(answer)
        elif command == "apps":
            answer = caller("Apps", text_arg(" ".join(rest)))
            out = "\n".join(f"{a['name']}  ({a['id']})" for a in answer) or "No apps match."
        elif command == "open":
            if not rest:
                return 2, "desk open <app>: which app?"
            answer = caller("Open", text_arg(" ".join(rest)))
            out = f"Opened {answer['app']}." if answer.get("ok") else answer.get("error", "could not open it")
        elif command in WINDOW_ACTIONS or command == "screen":
            if not rest or not rest[0].isdigit() or (command == "screen" and (len(rest) < 2 or not rest[1].isdigit())):
                return 2, (f"desk {command} <window number>" + (" <screen number>" if command == "screen" else "")
                           + ": the numbers are in `desk windows` and `desk screens`.")
            action, value = ("monitor", rest[1]) if command == "screen" else (command, "0")
            answer = caller("Act", rest[0], text_arg(action), value)
            if answer.get("ok"):
                w = answer["window"]
                out = f"Done: {w.get('app')} — {w.get('title')} [screen {w.get('monitor')}]"
            else:
                out = answer.get("error", "could not do it")
        else:
            return 2, f"desk: no command \"{command}\". `desk help` lists them."
    except DeskError as e:
        return 1, str(e)
    if as_json:
        out = json.dumps(answer, ensure_ascii=False, indent=1)
    failed = isinstance(answer, dict) and answer.get("ok") is False
    return (1 if failed else 0), out


def main() -> int:
    code, out = run(sys.argv[1:])
    if out:
        stream = sys.stderr if code else sys.stdout
        if not stream.isatty():
            # UTF-8 into a pipe, as Claude's terminal reads it: Windows' own code page has no "×" and no titles in
            # another alphabet (cp1253 stopped `vcdesk screens` on a Greek Windows, 2026-11-04).
            stream.reconfigure(encoding="utf-8")
        print(out, file=stream)
    return code


if __name__ == "__main__":
    sys.exit(main())
