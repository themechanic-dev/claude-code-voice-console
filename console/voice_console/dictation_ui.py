"""Dictation in the console's window: the key the desktop keeps for the console (shortcut.py), the recording and the
recognition (dictation.py), and the words sent to the chat on air as a message from this computer, with the files
waiting in the conversation window's tray. A line under the voices' graphs says how it goes. Settings has its switches.

Held (the default), the key records while it is down and sends when it comes up; pressed once, it records until it is
pressed again or the person stops talking. Pressed again while it records, it always sends. A key said to come up
sooner than HOLD_LEAST after it went down was tapped, not held, and recording goes on until the next press: a desktop
that says a key came up at once, whatever the person does (the console's first try on GNOME 50 recorded half a second
at a time, 2026-11-01), still works.

The wake word (wake.py) starts the same dictation without a key: heard on its own microphone, it beeps, and the
dictation records on the dictation's microphone until the person stops talking, or ends at once if they say nothing
within WAKE_WAIT."""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QKeySequenceEdit, QLabel, QVBoxLayout

from voice_console import autostart, dictation, received, shortcut, theme, wake
from voice_console.levels import PERSON, microphones

if TYPE_CHECKING:
    from voice_console.window import MainWindow

NOTE_MS = 10_000  # how long the line says what was sent
SHOWN_WORDS = 80  # characters of the words sent, in that line
HOLD_LEAST = 0.6  # seconds: a key up sooner than this after it went down was a tap
WAKE_BEEP_MS = 150  # after the beep has played, so the dictation does not take it for the person's voice
BEEP_LONGEST = 1.5  # seconds: a beep still playing after this is not waited for any more
BEEP_ECHO = 0.6  # seconds of the dictation after a wake that do not count as speech: the beep, still heard from the
# speakers after its player ended (measured 2026-11-02: 0.30 on the microphone in front, 0.3 counts as speech)
WAKE_WAIT = 8.0  # seconds after the beep with no speech at all: the dictation ends, nothing is sent
LOOK_MS = 250  # where no meters look (Windows): how often the wake word hears whether a dictation or Claude's voice is on

log = logging.getLogger(__name__)


def short(text: str) -> str:
    return text if len(text) <= SHOWN_WORDS else text[:SHOWN_WORDS - 1].rstrip() + "…"


def ask_for_key(parent, current: str | None) -> str | None:
    """The console's own window to choose the key, where the system has none of its own (Windows): the keys pressed
    together, as Qt writes them ("Ctrl+Alt+Space"); None when cancelled."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("Dictation key")
    layout = QVBoxLayout(dialog)
    words = QLabel("Press the keys you want to hold while you talk to Claude, for example Ctrl+Alt+Space. A key with "
                   "Ctrl, Alt or the Windows key is best: it does nothing else.")
    words.setWordWrap(True)
    layout.addWidget(words)
    edit = QKeySequenceEdit(QKeySequence(current or ""))
    edit.setMaximumSequenceLength(1)
    layout.addWidget(edit)
    problem = QLabel()
    problem.setObjectName("problem")
    problem.setWordWrap(True)
    problem.hide()
    layout.addWidget(problem)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    layout.addWidget(buttons)

    def accept() -> None:
        text = edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
        if shortcut.windows_key(text) is None:
            problem.setText("That key cannot be used: press one key, with Ctrl, Alt, Shift or the Windows key if "
                            "you like.")
            problem.show()
            return
        dialog.accept()

    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    edit.setFocus()
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText)


def voice_playing(folder: Path, now_ms: float | None = None) -> bool:
    """Whether Claude's voice is saying a sentence now, by the mouth's own note of it (saying.json: when it started and
    how long it plays): what the meters tell where there are none (Windows)."""
    now_ms = time.time() * 1000 if now_ms is None else now_ms
    try:
        data = json.loads((folder / "saying.json").read_text(encoding="utf-8"))
        return now_ms < float(data["at"]) + float(data["ms"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


class DictationControl(QObject):
    pressed = Signal()
    released = Signal()
    changed = Signal()
    finished = Signal(str, str)
    woke = Signal()

    def __init__(self, window: "MainWindow", folder: Path, key_factory=None, recorder=None, listener=None,
                 beep=None):
        """`folder`: where the settings are kept (the console's settings folder). `key_factory()`: makes the key
        (shortcut.PortalShortcut, by default); `recorder`: what records and writes out (dictation.Dictation);
        `listener`: what listens for the wake word (wake.WakeListener); `beep()`: plays the wake word's beep."""
        super().__init__(window)
        self.window = window
        self.folder = folder
        self.settings = dictation.read_settings(folder)
        self.wake_settings = wake.read_settings(folder)
        self.wake = listener or wake.WakeListener(self.woke.emit)
        self.beep = beep or (lambda: wake.play_beep(folder))
        self._waking = False  # between the wake and the dictation's start
        self.woke.connect(self._woke)
        self.key = None
        self._choose_when_ready = False
        self._down_at = 0.0
        if key_factory is None and sys.platform.startswith("win"):
            key_factory = lambda: shortcut.WindowsShortcut(  # noqa: E731
                self.pressed.emit, self.released.emit, self.changed.emit, shortcut_id=self.settings.get("keyId") or "")
        self.key_factory = key_factory or (lambda: shortcut.PortalShortcut(
            self.pressed.emit, self.released.emit, self.changed.emit,
            shortcut_id=self.settings.get("keyId") or shortcut.SHORTCUT_ID))
        self.ask_key = ask_for_key  # the console's own window for the key, where the system has none
        self.recorder = recorder or dictation.Dictation(lambda text, problem: self.finished.emit(text, problem or ""),
                                                        on_level=self._heard)
        self.note = QLabel()
        self.note.setObjectName("caption")
        self.note.setWordWrap(True)
        self.note.hide()
        self._note_timer = QTimer(self)
        self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self.note.hide)
        self.pressed.connect(self._pressed)
        self.released.connect(self._released)
        self.changed.connect(self._changed)
        self.finished.connect(self._finished)
        if self.settings["on"] and self.supported():
            self._open_key()
        if self.wake_settings["on"] and self.wake_supported():
            self._listen_for_wake()
        # Where no meters look (Windows), the wake word hears from here whether a dictation or Claude's voice is on,
        # so neither wakes it.
        self._look_timer = QTimer(self)
        self._look_timer.setInterval(LOOK_MS)
        self._look_timer.timeout.connect(self.look_without_meters)
        if sys.platform.startswith("win") and getattr(window, "meters", None) is None:
            self._look_timer.start()

    def _heard(self, value: float) -> None:
        """How loud the person is now, from the dictation (its own thread): for the graph, where the meters do not
        hear the dictation themselves (Windows)."""
        meters = getattr(self.window, "meters", None)
        if hasattr(meters, "hear"):
            meters.hear(PERSON, value)

    def look_without_meters(self) -> None:
        self.look(self.recorder.recording, voice_playing(Path(self.window.folder)))

    @staticmethod
    def supported() -> bool:
        return shortcut.supported() and dictation.available()

    @staticmethod
    def wake_supported() -> bool:
        return dictation.available() and wake.available()

    @property
    def recording(self) -> bool:
        return self.recorder.recording

    # The switches in Settings

    def set_on(self, on: bool) -> None:
        self.settings = dictation.write_settings(self.folder, on=on)
        if on and self.key is None and self.supported():
            self._choose_when_ready = not self.settings.get("keyChosen")
            self._open_key()
        elif not on:
            self.shutdown()
        self._changed()

    def set_hold(self, hold: bool) -> None:
        self.settings = dictation.write_settings(self.folder, hold=hold)

    def set_language(self, language: str) -> None:
        self.settings = dictation.write_settings(self.folder, language=language)

    def set_microphone(self, name: str | None) -> None:
        """The dictation's microphone (None: the default one); the wake word's too while it is "same as dictation"."""
        self.settings = dictation.write_settings(self.folder, microphone=name)
        if self.wake_settings["on"] and self.wake_settings["microphone"] is None and self.wake_supported():
            self._listen_for_wake()

    # The wake word, in Settings

    def set_wake_on(self, on: bool) -> None:
        self.wake_settings = wake.write_settings(self.folder, on=on)
        if on and self.wake_supported():
            self._listen_for_wake()
        else:
            self.wake.stop()
        self._changed()

    def set_wake_microphone(self, name: str | None) -> None:
        """The wake word's own microphone; None: the dictation's."""
        self.wake_settings = wake.write_settings(self.folder, microphone=name)
        if self.wake_settings["on"] and self.wake_supported():
            self._listen_for_wake()

    def set_sensitivity(self, sensitivity: str) -> None:
        self.wake_settings = wake.write_settings(self.folder, sensitivity=sensitivity)
        self.wake.set_sensitivity(sensitivity)

    def wake_microphone(self) -> str | None:
        """Where the wake word listens: its own microphone, else the dictation's (None: the default one)."""
        return self.wake_settings["microphone"] or self.settings["microphone"]

    def _listen_for_wake(self) -> None:
        self.wake.start(self.wake_microphone(), self.wake_settings["sensitivity"])

    def wake_words(self, names: dict[str, str] | None = None) -> str:
        """What Settings says of the wake word. `names`: the microphones' names for people, by PipeWire's (looked up
        when not given)."""
        if not self.wake_supported():
            return "Not on this system yet."
        if not self.wake_settings["on"]:
            return f"Off. On: say “{wake.PHRASE}”, wait for the beep, then talk."
        if self.wake.problem:
            return self.wake.problem
        if names is None:
            names = {m.name: m.description for m in microphones()}
        wanted = self.wake_microphone()
        if wanted is not None and self.wake.missing:
            return (f"{names.get(wanted, wanted)} is not connected: listening on the default microphone until it is "
                    "back.")
        where = names.get(wanted, wanted) if wanted else "the default microphone"
        return f"Listening for “{wake.PHRASE}” on {where}."

    def look(self, dictating: bool, claude_speaking: bool) -> None:
        """What the meters see, a few times a second (on their thread): the wake word stays deaf while either is so."""
        self.wake.look(dictating, claude_speaking)

    def _woke(self) -> None:
        if self.recorder.recording or self._waking:
            return
        self._waking = True
        beep = self.beep()
        self.say("Heard you: talk after the beep…", keep=True)
        self._after_beep(beep, time.monotonic() + BEEP_LONGEST)

    def _after_beep(self, beep, until: float) -> None:
        """The dictation starts once the beep has played (measured 2026-11-02: started sooner, it took the beep for
        speech, and ended three seconds later, before the person had begun)."""
        if beep is not None and beep.poll() is None and time.monotonic() < until:
            QTimer.singleShot(50, lambda: self._after_beep(beep, until))
            return
        QTimer.singleShot(WAKE_BEEP_MS, self._talk_after_wake)

    def _talk_after_wake(self) -> None:
        self._waking = False
        problem = self.recorder.start(self.settings["language"], hold=False, microphone=self.settings["microphone"],
                                      wait_for_speech=WAKE_WAIT, ignore_first=BEEP_ECHO)
        if problem:
            self.say(problem, problem=True)
            return
        self._silence_claude()
        self.say("Listening… stop talking to send.", keep=True)

    def choose(self) -> None:
        """Choose… or Change…: the desktop's own window for the key, or the console's where it has none (Windows)."""
        if self.key is None or not self.key.ready:
            return
        if getattr(self.key, "chooses_in_console", False):
            parent = getattr(self.window, "settings", None) or self.window
            self.key.use(self.ask_key(parent, self.key.trigger))
            return
        threading.Thread(target=self.key.choose, name="dictation-key", daemon=True).start()

    def key_words(self) -> str:
        """What Settings says of the key."""
        if not self.supported():
            return "Not on this system yet."
        if self.key is None:
            return "Switch it on to choose a key."
        if self.key.problem:
            return self.key.problem
        if not self.key.ready:
            return "Asking the desktop…"
        return f"Key: {self.key.trigger}" if self.key.trigger else "No key chosen yet."

    def _open_key(self) -> None:
        if sys.platform.startswith("linux") and not autostart.has_app_entry():
            try:
                autostart.write_app_entry()  # the desktop keeps a key only for a program it knows
            except OSError:
                pass
        self.key = self.key_factory()
        threading.Thread(target=self.key.start, kwargs={"bind_again": bool(self.settings.get("keyChosen"))},
                         name="dictation-key", daemon=True).start()

    def _changed(self) -> None:
        key = self.key
        key_id = getattr(key, "shortcut_id", None)
        if key is not None and key.trigger and (not self.settings.get("keyChosen") or
                                                (key_id and self.settings.get("keyId") != key_id)):
            changes = {"keyChosen": True, **({"keyId": key_id} if key_id else {})}
            self.settings = dictation.write_settings(self.folder, **changes)
        if key is not None and key.ready and key.trigger is None and self._choose_when_ready:
            self._choose_when_ready = False
            self.choose()  # switched on for the first time: the desktop asks which key at once
        for view in (getattr(self.window, "settings", None), getattr(self.window, "welcome", None)):
            if view is not None:
                view.update_view()

    # The key

    def _pressed(self) -> None:
        if not self.settings["on"]:
            return
        log.info("dictation key down%s", " (recording: sends)" if self.recorder.recording else "")
        if self.recorder.recording:
            self._end()  # pressed again: sent, whatever the mode
            return
        self._down_at = time.monotonic()
        problem = self.recorder.start(self.settings["language"], hold=self.settings["hold"],
                                      microphone=self.settings["microphone"])
        if problem:
            self.say(problem, problem=True)
            return
        self._silence_claude()
        self.say("Listening… let go of the key to send." if self.settings["hold"] else
                 "Listening… press the key again to send, or stop talking.", keep=True)

    def _released(self) -> None:
        held = time.monotonic() - self._down_at
        log.info("dictation key up after %.2f s", held)
        if not (self.settings["hold"] and self.recorder.recording):
            return
        if held >= HOLD_LEAST:
            self._end()
        else:  # tapped: recording goes on until the next press
            self.say("Listening… press the key again to send.", keep=True)

    def _silence_claude(self) -> None:
        """The person talks: Claude's voice falls silent. On Linux the voice hears the recording start by itself
        (PipeWire); on Windows the console tells it, with a STOP file in its spool folder (voice/mouth.cjs)."""
        if not sys.platform.startswith("win"):
            return
        try:
            speak = Path(self.window.folder) / "speak"
            speak.mkdir(parents=True, exist_ok=True)
            (speak / "STOP").write_bytes(b"")
        except (OSError, AttributeError, TypeError):
            log.warning("Claude's voice could not be told to stop", exc_info=True)

    def _end(self) -> None:
        self.say("Writing it out…", keep=True)
        self.recorder.stop()

    def _finished(self, text: str, problem: str) -> None:
        if not text:
            self.say(problem or "Nothing was heard.", problem=bool(problem))
            return
        conversation = self.window.conversation
        files = []
        if conversation is not None and conversation.entry is not None and conversation.entry.on_air:
            files = list(conversation.waiting)
        # For Claude alone, wherever the chat is: with none on air, the window puts one on air first (send_to_claude).
        outcome = self.window.send_to_claude(received.attached_text(text, files), self.say)
        if outcome == "failed":
            QGuiApplication.clipboard().setText(text)
            self.say("The console could not pass it on. The words are on the clipboard.", problem=True)
            return
        if files:
            conversation.set_waiting([])
        if outcome == "waiting":
            return  # the window says how it goes
        self.say(f"Sent: “{short(text)}”" + (f" with {len(files)} file{'s' if len(files) > 1 else ''}" if files
                                             else "") + (f" · {problem}" if problem else ""))

    def say(self, words: str, problem: bool = False, keep: bool = False) -> None:
        self.note.setText(words)
        self.note.setObjectName("problem" if problem else "caption")
        theme.refresh_widget_style(self.note)
        self.note.show()
        self._note_timer.stop()
        if not keep:
            self._note_timer.start(NOTE_MS)

    def shutdown(self) -> None:
        if self.key is not None:
            self.key.stop()
            self.key = None
        self.recorder.stop()

    def close(self) -> None:
        """The console closes: the key, the recording and the wake word's listening all end."""
        self._look_timer.stop()
        self.shutdown()
        self.wake.stop()
