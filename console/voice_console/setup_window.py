"""The setup window: every part Voice Console needs on this computer, ticked to begin with ("install everything,
recommended"), each with what it gives and where it stands; Install selected puts the ticked ones in place, one after
the other, saying how each goes. A part already in place, or one this computer cannot have, takes no tick. It opens by
itself the first time the console opens (then the welcome tour), and from ☰ → Set up… whenever the person likes. The
same window on Linux and Windows: only what a part does differs (setup_steps.py)."""

from __future__ import annotations

import sys
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from voice_console import APP_NAME, autostart, setup_steps, theme, windows_helper
from voice_console.setup_steps import DONE, MISSING, UNSUPPORTED, State

if TYPE_CHECKING:
    from voice_console.window import MainWindow


@dataclass
class Step:
    key: str
    title: str
    words: str  # what it gives the person
    state: Callable[[], State]
    install: Callable[[Callable[[str], None]], str | None]  # told how it goes; a problem, or None
    background: bool = False  # done off the window's thread: a download, the system's password window
    after: str = ""  # what the person does then for it to work


@dataclass
class Row:
    step: Step
    tick: QCheckBox
    status: QLabel  # a word or two, right of the part's name
    problem_label: QLabel  # under its words, only when it could not be put in place
    state: State | None = None
    problem: str | None = None


def steps_for(window: "MainWindow") -> list[Step]:
    """The parts, in the order they are put in place; the console's own switches through the console itself."""
    control = window.dictation
    link = window.link

    def dictation_state() -> State:
        if not control.supported():
            return State(UNSUPPORTED, "Not on this system yet.")
        if control.settings["on"]:
            return State(DONE, f"On. {control.key_words()}")
        return State(MISSING, "Off: you talk to Claude with Spokenly, or not by voice.")

    def wake_state() -> State:
        if not control.wake_supported():
            return State(UNSUPPORTED, "Not on this system yet.")
        if control.wake_settings["on"]:
            return State(DONE, "On: say “Hey Jarvis”, wait for the beep, then talk.")
        return State(MISSING, "Off.")

    def phone_state() -> State:
        if link is None:
            return State(UNSUPPORTED, "Not in this console.")
        if link.enabled:
            return State(DONE, "On: pair a phone on the Phone card (Pair a phone).")
        return State(MISSING, "Off: no phone can reach the console.")

    def autostart_state() -> State:
        if not autostart.supported():
            return State(UNSUPPORTED, "Not on this system yet.")
        return State(DONE, "On.") if autostart.is_on() else State(MISSING, "Off: you open the console yourself.")

    return [
        Step("bridge", "Talk to Claude by voice",
             "The voice bridge, in the Claude app: your words reach the chat on air, and its answers are read aloud.",
             setup_steps.bridge_state, lambda say: setup_steps.install_bridge(),
             after="Close the Claude app and open it again: it loads the voice bridge then."),
        Step("voice", "Claude's voice", "Node.js, which reads Claude's answers aloud.",
             setup_steps.voice_state, lambda say: setup_steps.install_voice(), background=True),
        Step("video", "Full screen in high definition",
             "GStreamer, which plays the full screen's video on the graphics card.",
             setup_steps.video_state, setup_steps.install_video, background=True),
        Step("desk", "Apps and windows",
             "Claude opens, moves and closes this desktop's apps and windows when you ask; on the full screen they "
             "open in its middle.", setup_steps.desk_state, lambda say: windows_helper.install(),
             after="" if sys.platform.startswith("win") else "Log out and in again: the windows extension starts then."),
        Step("dictation", "Dictate with a key",
             "A key of your own to talk to Claude, with Google's speech recognition.",
             dictation_state, lambda say: control.set_on(True)),
        Step("wake", "“Hey Jarvis”", "Talk to Claude with no key: say “Hey Jarvis”, wait for the beep, then talk.",
             wake_state, lambda say: control.set_wake_on(True)),
        Step("phone", "Your phone", "The phone app talks to Claude and hears it, at home and away.",
             phone_state, lambda say: link.start() if link is not None else None),
        Step("autostart", "Start when you log in", "The console is there again after every restart of the computer.",
             autostart_state, lambda say: autostart.set_on(True)),
    ]


class _Relay(QObject):
    """Carries a background part's news to the window's thread."""
    said = Signal(object, str)
    done = Signal(object, object)


class SetupWindow(QDialog):
    def __init__(self, main: "MainWindow", steps: list[Step] | None = None, after=None):
        """`after()`: called once the window is closed, whatever was done (the welcome tour, the first time)."""
        super().__init__(main)
        self.main = main
        self.after = after
        self.setWindowTitle(f"Set up {APP_NAME}")
        self.setMinimumWidth(680)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        title = QLabel(f"Set up {APP_NAME}")
        title.setObjectName("title")
        layout.addWidget(title)
        intro = QLabel("Everything is ticked: install all of it (recommended) for all of Voice Console's features. "
                       "Untick what you do not want; ☰ → Set up… brings this window back, to add it later.")
        intro.setWordWrap(True)
        intro.setObjectName("dim")
        layout.addWidget(intro)
        card = QFrame()
        card.setObjectName("card")
        parts = QVBoxLayout(card)
        parts.setContentsMargins(16, 12, 16, 12)
        parts.setSpacing(10)
        self.rows: list[Row] = []
        for step in steps if steps is not None else steps_for(main):
            # Each part: its name with a tick and, at the right, a word or two of where it stands (the whole of it in
            # that word's tip); under them, the whole width long, what it gives, and what went wrong, if anything.
            line = QHBoxLayout()
            tick = QCheckBox(step.title)
            line.addWidget(tick, 1)
            status = QLabel()
            status.setObjectName("caption")
            status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            line.addWidget(status)
            parts.addLayout(line)
            below = QVBoxLayout()  # under the name, past the tick: the layout's margin, not the labels' own, which
            below.setContentsMargins(26, 0, 0, 0)  # made a line that fits measure as two (2026-11-04)
            below.setSpacing(parts.spacing())
            words = QLabel(step.words)
            words.setObjectName("caption")
            words.setWordWrap(True)
            below.addWidget(words)
            problem = QLabel()
            problem.setObjectName("problem")
            problem.setWordWrap(True)
            problem.hide()
            below.addWidget(problem)
            parts.addLayout(below)
            self.rows.append(Row(step, tick, status, problem))
        # The parts scroll on a screen too short for all of them: on a clean Windows at 1024×768 the buttons were under
        # the bottom of the screen once a problem was told (measured 2026-11-04). A window taller than its parts: the
        # room under them, not around the title.
        page = QWidget()
        page.setObjectName("page-content")
        held = QVBoxLayout(page)
        held.setContentsMargins(0, 0, 0, 0)
        held.addWidget(card)
        held.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("page")
        self.scroll.setWidget(page)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll, 1)
        page.installEventFilter(self)  # the parts wider once the scroll bar goes: their words fitted again
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.hide()
        layout.addWidget(self.note)
        self._wrapped = [intro, self.note]  # words that wrap outside the scrolled parts (fit_screen)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.later = QPushButton("Later")
        self.later.clicked.connect(self.close)
        buttons.addWidget(self.later)
        self.install = QPushButton("Install selected")
        self.install.setProperty("kind", "primary")
        self.install.setDefault(True)
        self.install.clicked.connect(self.install_selected)
        buttons.addWidget(self.install)
        layout.addLayout(buttons)
        self.relay = _Relay(self)
        self.relay.said.connect(self._said)
        self.relay.done.connect(self._done)
        self._queue: list[Row] = []
        self._installed: list[Row] = []
        self.busy = False
        self.look(first=True)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self.fit_screen)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self.fit_screen)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            QTimer.singleShot(0, self.fit_screen)
        return super().eventFilter(watched, event)

    def fit_screen(self) -> None:
        """The words above and under the parts as tall as their width needs: a dialog does not ask its wrapped labels
        for that by itself, and their second line was cut (measured 2026-11-04 on a clean Ubuntu at 1024×768); the
        parts' own words get theirs from the scrolled page's layout. Then all the parts in sight when the screen has
        the room, the rest scrolled to when it has not."""
        for label in self._wrapped:
            if label.isVisible() and label.width() > 0:
                label.setMinimumHeight(label.heightForWidth(label.width()) if label.text() else 0)
        page = self.scroll.widget()
        width = self.scroll.viewport().width()
        need = page.heightForWidth(width) if page.hasHeightForWidth() else page.sizeHint().height()
        screen = (self.main.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        title_bar = self.frameGeometry().height() - self.geometry().height()
        scroll = max(self.scroll.minimumHeight(), self.scroll.minimumSizeHint().height())
        others = self.layout().minimumSize().height() - scroll  # the title, the words above, the note, the buttons
        room = screen.height() - title_bar - others
        self.scroll.setMinimumHeight(max(120, min(need, room)))
        self.layout().activate()  # the window's least height from that now, not from before it: the resize below
        frame = self.frameGeometry()
        if frame.height() > screen.height():  # grown past the screen before: back to what it holds
            self.resize(self.width(), self.height() - (frame.height() - screen.height()))
            frame = self.frameGeometry()
        if frame.top() < screen.top() or frame.bottom() > screen.bottom():
            self.move(self.x(), max(screen.top(), min(frame.top(), screen.bottom() - frame.height() + 1)))

    # Where each part stands

    def look(self, first: bool = False) -> None:
        for row in self.rows:
            self._look_at(row, first)
        self._update_button()

    def _look_at(self, row: Row, tick: bool = False) -> None:
        try:
            row.state = row.step.state()
        except Exception as error:  # noqa: BLE001 — a part that cannot say stays one to put in place
            row.state = State(MISSING, f"Could not be looked at: {error}")
        missing = row.state.status == MISSING
        row.tick.setEnabled(missing and not self.busy)
        if tick or not missing:
            row.tick.setChecked(missing)  # every part not there yet is ticked: install everything (recommended)
        row.problem_label.setText(row.problem or "")
        row.problem_label.setVisible(bool(row.problem))
        if row.problem:
            self._status(row, "Problem", "problem")
        elif row.state.status == DONE:
            self._status(row, "✓ In place", "done")
        elif row.state.status == UNSUPPORTED:
            self._status(row, "Not on this computer", "caption")
        else:
            self._status(row, "Not yet", "caption")
        row.status.setToolTip(row.state.words)

    def _status(self, row: Row, words: str, kind: str) -> None:
        row.status.setText(words)
        row.status.setObjectName({"problem": "problem", "done": "doing"}.get(kind, "caption"))
        row.status.setProperty("state", "working" if kind == "done" else "")
        theme.refresh_widget_style(row.status)

    def _update_button(self) -> None:
        waiting = [row for row in self.rows if row.tick.isEnabled() and row.tick.isChecked()]
        self.install.setEnabled(bool(waiting) and not self.busy)
        self.later.setText("Close" if not any(r.state and r.state.status == MISSING for r in self.rows) else "Later")

    # Putting the ticked parts in place

    def install_selected(self) -> None:
        if self.busy:
            return
        self._queue = [row for row in self.rows if row.tick.isEnabled() and row.tick.isChecked()]
        if not self._queue:
            return
        self.busy = True
        for row in self.rows:
            row.tick.setEnabled(False)
        self.install.setEnabled(False)
        self.later.setEnabled(False)
        self._next()

    def _next(self) -> None:
        if not self._queue:
            self._finish()
            return
        row = self._queue.pop(0)
        row.problem = None
        row.problem_label.hide()
        self._status(row, "Installing…", "caption")
        if row.step.background:
            threading.Thread(target=self._run, args=(row,), name=f"setup-{row.step.key}", daemon=True).start()
        else:
            self._done(row, self._call(row))

    def _run(self, row: Row) -> None:
        self.relay.done.emit(row, self._call(row, lambda words: self.relay.said.emit(row, words)))

    def _call(self, row: Row, say=None) -> str | None:
        try:
            problem = row.step.install(say or (lambda words: self._said(row, words)))
        except Exception as error:  # noqa: BLE001 — one part's mistake is said on its line, the others go on
            problem = str(error) or type(error).__name__
        return problem if isinstance(problem, str) and problem else None

    def _said(self, row: Row, words: str) -> None:
        self._status(row, words, "caption")

    def _done(self, row: Row, problem) -> None:
        row.problem = problem
        if problem is None:
            self._installed.append(row)
        self._look_at(row)
        self._next()

    def _finish(self) -> None:
        self.busy = False
        self.look()
        self.later.setEnabled(True)
        afterwards = [row.step.after for row in self._installed if row.step.after]
        problems = sum(1 for row in self.rows if row.problem)
        words = ("Done." if not problems else
                 f"Done, but {problems} part{'s' if problems > 1 else ''} could not be put in place: see "
                 f"{'their lines' if problems > 1 else 'its line'}.")
        if afterwards:
            words += " " + " ".join(afterwards)
        self.note.setText(words)
        self.note.setObjectName("problem" if problems else "dim")
        theme.refresh_widget_style(self.note)
        self.note.show()
        self.later.setText("Close")

    def closeEvent(self, event) -> None:
        if self.busy:
            event.ignore()  # a part is being put in place: it ends first
            return
        try:
            setup_steps.mark_seen(self.main_settings_folder())
        except OSError:
            pass
        super().closeEvent(event)
        after, self.after = self.after, None
        if after is not None:
            after()

    def main_settings_folder(self):
        from voice_console.phone import config_folder  # noqa: PLC0415 — the console's settings folder
        return config_folder()
