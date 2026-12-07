"""Starts the console: the Qt platform that lets the window go back where it was, the theme, then the window with
the voice meters and the phone link, at its last size and place (the first time, narrow and showing a few chats)."""

from __future__ import annotations

import faulthandler
import logging
import os
import subprocess
import sys
import time

from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication

from voice_console import APP_NAME, autostart, place, setup_steps, stage_actions, theme, welcome, windows_helper
from voice_console.collector import MainThreadCollector
from voice_console.ducking import Ducker, OtherSounds, PipeWire
from voice_console.levels import Meters, WindowsMeters
from voice_console.mechanic import default_launcher
from voice_console.one_copy import OneCopy
from voice_console.phone import PhoneLink, config_folder
from voice_console.phone_adb import PortKeeper
from voice_console.reopen import REOPEN_FILE, Reopener
from voice_console.sessions import state_folder
from voice_console.window import MainWindow

CRASH_LOG = "crash.log"  # in the settings folder: the Python stacks of a crash, if there ever is one


def no_console_windows() -> None:
    """Windows: the programs the console starts (its recorder, the voice's sample, node…) open no console window of
    their own, which would flash up over the desktop each time one starts. Programs with windows of their own are left
    as they are (the flag means nothing to them)."""
    started = subprocess.Popen.__init__

    def start(self, *args, creationflags: int = 0, **kwargs):
        # Started without a console (pythonw, at login), the console has no standard streams, and a program given
        # none of its own would inherit nothing usable and end at once: it gets nothing instead.
        for name, stream in (("stdin", sys.stdin), ("stdout", sys.stdout), ("stderr", sys.stderr)):
            if stream is None and kwargs.get(name) is None:
                kwargs[name] = subprocess.DEVNULL
        started(self, *args, creationflags=creationflags | subprocess.CREATE_NO_WINDOW, **kwargs)

    subprocess.Popen.__init__ = start


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    if sys.stderr is None:  # started without a console (Windows, at login): the log goes to a file of its own
        from logging.handlers import RotatingFileHandler
        config_folder().mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(config_folder() / "console.log", maxBytes=2_000_000, backupCount=1,
                                      encoding="utf-8")  # two files of 2 MB at most
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", handlers=[handler])
    else:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    if sys.platform.startswith("win"):
        no_console_windows()
    _crash_stacks()
    place_file = config_folder() / place.PLACE_FILE
    chosen = place.choose_platform(place.remember_place(place_file))
    if chosen:
        os.environ["QT_QPA_PLATFORM"] = chosen
    if sys.platform.startswith("linux"):
        place.escape_startup_id()  # before Qt reads it
        try:
            for file in autostart.refresh_entries():  # an earlier console's, written again as this one writes them
                logging.getLogger(__name__).info("wrote the entry %s again", file)
        except OSError:
            logging.getLogger(__name__).warning("the console's entries could not be looked at", exc_info=True)
    app = QApplication(argv)
    # Before the threads that read the chat records and the routines start: Python's collections run on the main
    # thread only (collector.py: a collection on one of those threads ended the console nine times, 28/11–05/12).
    MainThreadCollector(parent=app)
    if chosen:  # read once, just now: the programs the console starts (the Claude app, players…) choose their own
        os.environ.pop("QT_QPA_PLATFORM", None)  # (measured 2026-11-02: the Claude app it opened passed it on)
    app.setApplicationName(APP_NAME)
    one_copy = OneCopy(config_folder())
    if not one_copy.take():
        reached = one_copy.ask_first()
        logging.getLogger(__name__).info("a console runs already: %s", "it comes to the front" if reached
                                         else "it did not answer")
        return 0
    app.setWindowIcon(QIcon(str(autostart.ICON)))  # the phone app's own: a microphone with sound on both sides
    theme.apply(app)
    # Connected before the window's own, so the colours are new when the window redraws.
    QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: theme.apply(app))
    sounds = meters = None
    looks = []  # what hears each look of the meters, on their thread: the other sounds, then the wake word
    if Meters.available():  # PipeWire: the voices measured, and the other sounds ducked around them
        sounds = OtherSounds(state_folder(), Ducker(PipeWire(), config_folder() / "ducked.json"))
        meters = Meters(on_look=lambda nodes, dictating, speaking: _each(looks, nodes, dictating, speaking))
        looks.append(sounds.look)
    elif sys.platform.startswith("win") and WindowsMeters.available():  # Windows' own sessions, the same way
        from voice_console import winaudio
        sounds = OtherSounds(state_folder(), Ducker(winaudio.Volumes(), config_folder() / "ducked.json"),
                             streams=winaudio.playing_streams)
        meters = WindowsMeters(on_look=lambda nodes, dictating, speaking: _each(looks, nodes, dictating, speaking))
        looks.append(sounds.look)
    link = PhoneLink(port_keeper=PortKeeper(), mechanic_launcher=default_launcher())
    desk = windows_helper.default_launcher()
    if desk is not None and desk.exists():  # put in place from Settings: kept pointing at this console's copy
        try:
            windows_helper.put_launcher(desk)
        except OSError:
            logging.getLogger(__name__).warning("the desk command could not be written", exc_info=True)
    window = MainWindow(state_folder(), meters, link, sounds,
                        reopener=Reopener(config_folder() / REOPEN_FILE), place_file=place_file)
    looks.append(lambda nodes, dictating, speaking: window.dictation.look(dictating, speaking))
    if isinstance(meters, WindowsMeters):  # the console's own dictation is the person's voice there
        meters.dictating = lambda: window.dictation.recording
    first_time = not place.restore(window, place_file)
    if sys.platform.startswith("linux"):
        stage_actions.end_stale_stage()  # a stage left up by a console that ended mid full screen
    one_copy.listen(window.bring_forward)
    window.show()
    if first_time:  # narrow, showing a few chats; the person sizes it from there. Measured once shown: styled
        window.fit_first_time()
    if not welcome.seen(config_folder()):  # the first time here: the setup, then the tour, over the console
        if setup_steps.seen(config_folder()):
            window.show_welcome()
        else:
            window.show_setup(after=window.show_welcome)
    logging.getLogger(__name__).info("window on %s", QGuiApplication.platformName())
    return app.exec()


_crash_file = None  # kept open for as long as the console runs: faulthandler writes to it when it ends by a crash


def _crash_stacks() -> None:
    """If the console ever ends by a crash (SIGSEGV…), the Python stack of every thread is written to crash.log in its
    settings folder, with the time it started: a crash of 05/12/2026 showed only where it fell in C, and finding the
    Python lines took its core."""
    global _crash_file
    try:
        config_folder().mkdir(parents=True, exist_ok=True)
        path = config_folder() / CRASH_LOG
        if path.exists() and path.stat().st_size > 256_000:  # a line each start: the old ones go, now and then
            path.replace(path.with_name(CRASH_LOG + ".old"))
        _crash_file = open(path, "a", encoding="utf-8")  # noqa: SIM115 — kept open while the console runs
        _crash_file.write(f"--- console started {time.strftime('%Y-%m-%d %H:%M:%S')}, pid {os.getpid()}\n")
        _crash_file.flush()
        faulthandler.enable(_crash_file, all_threads=True)
    except (OSError, RuntimeError):
        logging.getLogger(__name__).warning("the crash log could not be opened", exc_info=True)


def _each(looks: list, nodes, dictating: bool, speaking: bool) -> None:
    """Every look hears it, whatever happened to the one before."""
    for look in looks:
        try:
            look(nodes, dictating, speaking)
        except Exception:  # noqa: BLE001 — the next one still hears it
            logging.getLogger(__name__).warning("a look at the voices failed", exc_info=True)
