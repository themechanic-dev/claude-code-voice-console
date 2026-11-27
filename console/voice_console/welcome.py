"""The welcome: a short tour the first time the console opens, so that someone who has just installed it talks to Claude
within a minute. Six steps, each a card over the console's moving background (in high definition where it can be,
hd_video.py), with Back, Next and Skip:

1. Hello: what the console is for.
2. Connect to Claude: whether the Claude app runs and the voice bridge answers (looked at each second), and the chat on
   air, chosen from the chats running.
3. Your voice: the microphone, with its loudness as the person talks (levels only, and only while this step is open),
   the language they talk in, the key and the wake word, with a sign when the wake word is heard.
4. Claude's voice: its language, male or female, its volume, and a sentence to hear it (voice_choice.py).
5. Make it yours: the background, chosen from a picture of each, and a go at full screen.
6. Phone: pairing the phone app, or later; then what to say first.

Everything chosen is written where Settings writes it, so it can be changed there later. The welcome shows once:
finished, skipped or closed, welcome.json in the settings folder remembers it; ☰ → Welcome tour opens it again."""

from __future__ import annotations

import array
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QProgressBar, QPushButton, QSlider, QStackedWidget, QVBoxLayout, QWidget)

from voice_console import APP_NAME, hd_video, theme, voice_choice, wake
from voice_console.backdrop import KINDS, LOOPS, PLAIN, RAIN, Backdrop, cover, loop_file, poster
from voice_console.dictation import LANGUAGES
from voice_console.levels import level, microphones
from voice_console.reopen import claude_app_pids
from voice_console.scene import read_settings
from voice_console.widgets import dot, guard_wheel, ring, switch_row

if TYPE_CHECKING:
    from voice_console.window import MainWindow

WELCOME_FILE = "welcome.json"  # in the settings folder: {"seen": true} once the tour was finished, skipped or closed
FIRST_LOOK = "space2"  # behind the welcome while the console's own background is not a video
LOOK_MS = 1000  # how often the Claude app, the bridge and the chats are looked at again
LEVEL_MS = 50  # the microphone's loudness, twenty times a second
HEARD_MS = 5000  # how long "Heard you" stays after the wake word
TILE = QSize(150, 84)
RATE = 24000
WINDOW = RATE // 20  # samples per loudness: 50 ms

HELLO = [("🎙", "Talk", "Hold a key, or just say “Hey Jarvis”."),
         ("🔊", "Listen", "Claude reads its answers aloud, in your language."),
         ("📱", "Phone", "Take the conversation around the house, or anywhere."),
         ("⛶", "Full screen", "A stage for talking: a moving picture, the voice as a wave, subtitles.")]


def seen(folder: Path) -> bool:
    """Whether the welcome has been shown here already."""
    try:
        return json.loads((folder / WELCOME_FILE).read_text(encoding="utf-8")).get("seen") is True
    except (OSError, ValueError, AttributeError):
        return False


def mark_seen(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{WELCOME_FILE}.tmp"
    temporary.write_text(json.dumps({"seen": True}), encoding="utf-8")
    temporary.replace(folder / WELCOME_FILE)


class MicCheck:
    """How loud a microphone is now, for the voice step: a recorder on it while the step is open, its loudness only
    (nothing is kept or sent). `spawn(command)` starts the recorder: a process whose stdout gives the samples."""

    def __init__(self, spawn=None):
        self._spawn = spawn or (lambda command: subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL))
        self._process = None
        self._loudest = 0.0
        self._lock = threading.Lock()

    @staticmethod
    def available() -> bool:
        if sys.platform.startswith("win"):
            from voice_console import capture
            return capture.available()
        return shutil.which("pw-record") is not None

    def start(self, target: str | None) -> None:
        """Listens on `target` (None: the default microphone), instead of the one before."""
        self.stop()
        props = ('{ application.name = "Voice Console microphone check" node.name = "voice-console-check" '
                 'state.restore-props = false node.dont-reconnect = true }')
        if sys.platform.startswith("win"):  # the console's own recorder (capture.py), the same sound out
            from voice_console import capture
            command = capture.command(target, RATE)
        else:
            command = (["pw-record"] + (["--target", target] if target else []) +
                       ["--raw", "--format", "s16", "--rate", str(RATE), "--channels", "1", "-P", props, "-"])
        try:
            process = self._spawn(command)
        except OSError:
            return
        self._process = process
        threading.Thread(target=self._read, args=(process,), name="mic-check", daemon=True).start()

    def _read(self, process) -> None:
        while self._process is process:
            data = process.stdout.read(WINDOW * 2)
            if not data:
                return
            samples = array.array("h", data[: len(data) // 2 * 2])
            loudness = level(array.array("d", (s / 32768 for s in samples)))
            with self._lock:  # a reading finished after stop() is the microphone before: it never counts
                if self._process is process:
                    self._loudest = max(self._loudest, loudness)

    def take(self) -> float:
        """The loudest since the last take, 0-1."""
        with self._lock:
            loudest, self._loudest = self._loudest, 0.0
        return loudest

    def stop(self) -> None:
        with self._lock:
            process, self._process = self._process, None
            self._loudest = 0.0
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()


class WelcomeWindow(QDialog):
    """The tour, over the console. `folder`: the console's settings folder; `mic_check`: what measures the microphone
    (MicCheck by default); `app_pids()`: the Claude app's processes, None where they cannot be seen; `hd(kind,
    backdrop)`: the background's high-definition video (hd_video.make by default; tests give None)."""

    def __init__(self, window: "MainWindow", folder: Path, mic_check=None, app_pids=claude_app_pids, hd=...):
        super().__init__(window)
        self.main = window
        self.folder = folder
        self.mic_check = mic_check or MicCheck()
        self.app_pids = app_pids
        self.in_scene = False  # gone for a go at full screen: back when the console is
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"Welcome — {APP_NAME}")
        self.resize(820, 640)
        if hd is ...:
            hd = lambda kind, parent: hd_video.make(kind, parent, read_settings(window.scene_file))  # noqa: E731
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.backdrop = Backdrop(window.backdrop.kind if window.backdrop.kind in LOOPS else FIRST_LOOK, hd=hd)
        outer.addWidget(self.backdrop)
        inner = QVBoxLayout(self.backdrop)
        inner.setContentsMargins(56, 40, 56, 40)

        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(30, 22, 30, 20)
        layout.setSpacing(10)
        top = QHBoxLayout()
        self.counter = QLabel()
        self.counter.setObjectName("caption")
        top.addWidget(self.counter)
        top.addStretch(1)
        self.marks: list[QLabel] = []
        self.pages = QStackedWidget()
        for make in (self._hello, self._connect, self._voice, self._claude_voice, self._look, self._phone):
            self.pages.addWidget(make())
        for _ in range(self.pages.count()):
            mark = QLabel()
            self.marks.append(mark)
            top.addWidget(mark)
        layout.addLayout(top)
        layout.addWidget(self.pages, 1)
        buttons = QHBoxLayout()
        self.skip_button = QPushButton("Skip the tour")
        self.skip_button.setProperty("kind", "flat")
        self.skip_button.clicked.connect(self.close)
        buttons.addWidget(self.skip_button)
        buttons.addStretch(1)
        self.back_button = QPushButton("Back")
        self.back_button.clicked.connect(lambda: self.go(self.pages.currentIndex() - 1))
        buttons.addWidget(self.back_button)
        self.next_button = QPushButton()
        self.next_button.setCheckable(True)  # drawn as the theme's chosen button: the way on
        self.next_button.setChecked(True)
        self.next_button.clicked.connect(self.next)
        self.next_button.setDefault(True)
        buttons.addWidget(self.next_button)
        layout.addLayout(buttons)
        inner.addWidget(card)

        self.timer = QTimer(self)
        self.timer.setInterval(LOOK_MS)
        self.timer.timeout.connect(self.update_view)
        self.level_timer = QTimer(self)
        self.level_timer.setInterval(LEVEL_MS)
        self.level_timer.timeout.connect(self._show_level)
        self.heard_timer = QTimer(self)
        self.heard_timer.setSingleShot(True)
        self.heard_timer.setInterval(HEARD_MS)
        self.heard_timer.timeout.connect(self.heard.hide)
        window.dictation.woke.connect(self._heard)
        self.wheel_guard = guard_wheel(self)  # a list or a slider changes with a click only
        self.go(0)

    # Moving through it

    def go(self, index: int) -> None:
        index = max(0, min(self.pages.count() - 1, index))
        self.pages.setCurrentIndex(index)
        last = self.pages.count() - 1
        self.counter.setText(f"Step {index + 1} of {self.pages.count()}")
        c = theme.colors()
        for n, mark in enumerate(self.marks):
            mark.setPixmap(dot(c.accent, 10) if n <= index else ring(c.dim, 10))
        self.back_button.setVisible(index > 0)
        self.skip_button.setVisible(index < last)
        self.next_button.setText("Start" if index == 0 else "Finish" if index == last else "Next")
        self.next_button.setChecked(True)
        if self.pages.currentWidget() is self.voice_page and self.level.isVisibleTo(self.voice_page):
            self.mic_check.start(self.main.dictation.settings["microphone"])
            self.level_timer.start()
        else:
            self.level_timer.stop()
            self.mic_check.stop()
            self.level.setValue(0)
        self.update_view()

    def next(self) -> None:
        if self.pages.currentIndex() == self.pages.count() - 1:
            self.close()
        else:
            self.go(self.pages.currentIndex() + 1)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.main._glass(True)  # the card lets the video show through, whatever the console's own background
        self.timer.start()

    def closeEvent(self, event) -> None:
        try:
            mark_seen(self.folder)
        except OSError:
            pass
        self.timer.stop()
        self.level_timer.stop()
        self.mic_check.stop()
        try:
            self.main.dictation.woke.disconnect(self._heard)
        except (RuntimeError, TypeError):
            pass
        self.backdrop.release()
        self.main._glass(self.main.backdrop.shows_something)
        if self.main.welcome is self:
            self.main.welcome = None
        super().closeEvent(event)

    def try_full_screen(self) -> None:
        """A go at full screen: the welcome waits hidden, and comes back with the console."""
        self.in_scene = True
        self.hide()
        self.main.enter_scene()
        if self.main.scene is None:  # it could not open: still here
            self.back_from_scene()

    def back_from_scene(self) -> None:
        self.in_scene = False
        self.show()
        self.raise_()
        self.activateWindow()

    # What changes while it is open

    def update_view(self) -> None:
        self._show_connection()
        self._show_voice()
        self._show_phone()

    def _show_connection(self) -> None:
        pids = self.app_pids()
        for widget in (self.app_pill, self.app_words):
            widget.setVisible(pids is not None)
        if pids is not None:
            self._set_check(self.app_pill, self.app_words, bool(pids),
                            "Found and running." if pids else "Not found: open the Claude app.")
        running = self.main.running_chats()
        if running:
            words = f"Connected: {len(running)} chat{'s' if len(running) != 1 else ''} can go on air."
        elif (self.main.folder / "sessions").is_dir():  # the bridge makes it (the console writes beside it too)
            words = "Waiting: open a chat in the Claude app, or write to one, and it shows up here."
        else:
            words = "Not set up: the voice bridge is not in the Claude app yet."
        self._set_check(self.bridge_pill, self.bridge_words, bool(running), words)
        shown = [(chat_title(project, entry), self.main.key_of(entry)) for project, entry in running]
        on_air = next((self.main.key_of(entry) for _, entry in running if entry.on_air), None)
        wanted = ([] if on_air is not None else [("Choose a chat…", None)]) + shown
        self.chats.blockSignals(True)
        if [(self.chats.itemText(i), self.chats.itemData(i)) for i in range(self.chats.count())] != wanted:
            self.chats.clear()
            for text, key in wanted:
                self.chats.addItem(text, key)
        self.chats.setCurrentIndex(max(0, self.chats.findData(on_air)) if on_air is not None else 0)
        self.chats.setEnabled(bool(running))
        self.chats.blockSignals(False)

    def _show_voice(self) -> None:
        control = self.main.dictation
        (self.key_on if control.settings["on"] else self.key_off).setChecked(True)
        self.key_words.setText(control.key_words())
        key = control.key
        self.key_button.setVisible(key is not None and key.ready and not key.problem)
        self.key_button.setText("Change…" if key is not None and key.trigger else "Choose…")
        for widget in (self.key_off, self.key_on):
            widget.setEnabled(control.supported())
        (self.wake_on if control.wake_settings["on"] else self.wake_off).setChecked(True)
        for widget in (self.wake_off, self.wake_on):
            widget.setEnabled(control.wake_supported())
        self.wake_words.setText(control.wake_words() if not control.wake_settings["on"] or not
                                control.wake_supported() else f"Say “{wake.PHRASE}”: a beep answers, then talk.")

    def _show_phone(self) -> None:
        card = self.main.phone_card
        if card is not None:
            count = len(card.rows())
            self.phone_pill.setVisible(count > 0)
            self.phone_pill.setText(f"✓ {count} phone{'s' if count != 1 else ''} paired")
        control = self.main.dictation
        if control.wake_settings["on"] and control.wake_supported():
            first = f"Say “{wake.PHRASE}”, wait for the beep, and ask: “What can you do?”"
        elif control.settings["on"] and control.supported():
            first = "Hold your key, and ask: “What can you do?”"
        else:
            first = "Write to the chat on air in the Claude app: Claude answers out loud."
        self.ready_words.setText(first)

    def _show_level(self) -> None:
        self.level.setValue(round(self.mic_check.take() * 100))

    def _heard(self) -> None:
        self.heard.show()
        self.heard_timer.start()

    # The steps

    def _page(self, title: str, words: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(10)
        heading = QLabel(title)
        heading.setObjectName("big")
        heading.setWordWrap(True)
        layout.addWidget(heading)
        text = QLabel(words)
        text.setObjectName("dim")
        text.setWordWrap(True)
        layout.addWidget(text)
        layout.addSpacing(6)
        return page, layout

    def _hello(self) -> QWidget:
        page, layout = self._page(f"Welcome to {APP_NAME}",
                                  "Talk to Claude with your voice and hear it answer, on this computer and on your "
                                  "phone. A minute here, and it is ready.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)
        for row, (icon, name, words) in enumerate(HELLO):
            mark = QLabel(icon)
            mark.setStyleSheet("font-size: 22pt;")  # the theme's stylesheet sets every font size: a font would not do
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            mark.setFixedWidth(40)
            grid.addWidget(mark, row, 0)
            text = QLabel(f"<b>{name}</b><br>{words}")
            text.setWordWrap(True)
            grid.addWidget(text, row, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        layout.addStretch(1)
        return page

    def _connect(self) -> QWidget:
        page, layout = self._page("Connect to Claude", "The console works with the chats of the Claude app. The chat "
                                  "on air listens to you and answers out loud.")
        self.app_pill, self.app_words = self._check(layout, "Claude app")
        self.bridge_pill, self.bridge_words = self._check(layout, "Voice bridge")
        row = QHBoxLayout()
        row.addWidget(QLabel("Chat on air"))
        self.chats = QComboBox()
        self.chats.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.chats.setMinimumContentsLength(24)
        self.chats.activated.connect(self._chat_chosen)
        row.addWidget(self.chats, 1)
        layout.addLayout(row)
        layout.addWidget(caption("Only chats open in the Claude app can go on air. A chat also goes on air when you "
                                 "write to it there."))
        layout.addStretch(1)
        return page

    def _voice(self) -> QWidget:
        page, layout = self._page("Your voice", "Choose your microphone and how you talk to Claude: hold a key, or "
                                  "just say the wake word.")
        self.voice_page = page
        control = self.main.dictation
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.addWidget(QLabel("Microphone"), 0, 0)
        self.microphone = QComboBox()
        self.microphone.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.microphone.setMinimumContentsLength(24)  # a long name is cut, not the page
        self.microphone.addItem("System default", None)
        for microphone in microphones():
            self.microphone.addItem(microphone.description, microphone.name)
        chosen = control.settings["microphone"]
        if chosen is not None and self.microphone.findData(chosen) < 0:
            self.microphone.addItem(f"{chosen} (not connected)", chosen)
        self.microphone.setCurrentIndex(max(0, self.microphone.findData(chosen)))
        self.microphone.currentIndexChanged.connect(self._microphone_chosen)
        grid.addWidget(self.microphone, 0, 1)
        self.level_label = QLabel("Say something")
        grid.addWidget(self.level_label, 1, 0)
        self.level = QProgressBar()
        self.level.setTextVisible(False)
        self.level.setFixedHeight(10)
        grid.addWidget(self.level, 1, 1)
        for widget in (self.level_label, self.level):
            widget.setVisible(MicCheck.available())
        grid.addWidget(QLabel("Language"), 2, 0)
        self.language = QComboBox()
        self.language.setToolTip("The language you talk to Claude in. Claude's voice follows it; it can be set apart "
                                 "in the next step.")
        for code, name in LANGUAGES:
            self.language.addItem(name, code)
        self.language.setCurrentIndex(max(0, self.language.findData(control.settings["language"])))
        self.language.currentIndexChanged.connect(self._language_chosen)
        grid.addWidget(self.language, 2, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        row, self.key_off, self.key_on = switch_row(self, "Talk with a key", control.settings["on"], control.set_on,
                                                    "Hold it while you talk; the words go to the chat on air.")
        layout.addLayout(row)
        key_row = QHBoxLayout()
        self.key_words = QLabel()
        self.key_words.setObjectName("caption")
        self.key_words.setWordWrap(True)
        key_row.addWidget(self.key_words, 1)
        self.key_button = QPushButton("Choose…")
        self.key_button.setToolTip("The desktop asks which key, in a window of its own.")
        self.key_button.clicked.connect(control.choose)
        key_row.addWidget(self.key_button)
        layout.addLayout(key_row)
        row, self.wake_off, self.wake_on = switch_row(
            self, f"Wake word: “{wake.PHRASE}”", control.wake_settings["on"], control.set_wake_on,
            "Say it, wait for the beep, then talk.")
        layout.addLayout(row)
        heard_row = QHBoxLayout()
        self.heard = pill("✓ Heard you", "online")
        self.heard.hide()
        heard_row.addWidget(self.heard)
        self.wake_words = QLabel()
        self.wake_words.setObjectName("caption")
        self.wake_words.setWordWrap(True)
        heard_row.addWidget(self.wake_words, 1)
        layout.addLayout(heard_row)
        layout.addStretch(1)
        return page

    def _claude_voice(self) -> QWidget:
        page, layout = self._page("Claude's voice", "How Claude sounds when it answers.")
        language, gender = voice_choice.read_voice(self.main.folder, self.main.dictation.settings["language"])
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.addWidget(QLabel("Language"), 0, 0)
        self.voice_language = QComboBox()
        for code, name in LANGUAGES:
            self.voice_language.addItem(name, code)
        self.voice_language.setCurrentIndex(max(0, self.voice_language.findData(language)))
        self.voice_language.currentIndexChanged.connect(
            lambda _: voice_choice.write_voice(self.main.folder, language=self.voice_language.currentData()))
        grid.addWidget(self.voice_language, 0, 1)
        grid.addWidget(QLabel("Voice"), 1, 0)
        self.voice_gender = QComboBox()
        for code, name in voice_choice.GENDERS:
            self.voice_gender.addItem(name, code)
        self.voice_gender.setCurrentIndex(max(0, self.voice_gender.findData(gender)))
        self.voice_gender.currentIndexChanged.connect(
            lambda _: voice_choice.write_voice(self.main.folder, gender=self.voice_gender.currentData()))
        grid.addWidget(self.voice_gender, 1, 1)
        grid.addWidget(QLabel("Volume"), 2, 0)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(self.main.voice_slider.value())
        self.volume.valueChanged.connect(self.main.voice_slider.setValue)  # the mixer's own slider writes it
        grid.addWidget(self.volume, 2, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        self.hear = QPushButton("▶  Hear Claude")
        self.hear.clicked.connect(self.main.hear_claude)
        self.hear.setVisible(self.main.sampler.available())
        layout.addWidget(self.hear, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(caption("All of this can be changed later in ☰ → Settings."))
        layout.addStretch(1)
        return page

    def _look(self) -> QWidget:
        page, layout = self._page("Make it yours", "A background for the console and its full screen. It moves, and "
                                  "glows when someone talks.")
        grid = QGridLayout()
        grid.setSpacing(10)
        self.tiles = QButtonGroup(self)
        self.tiles.setExclusive(True)
        shown = [(kind, name) for kind, name in KINDS if kind not in LOOPS or loop_file(kind) is not None]
        for i, (kind, name) in enumerate(shown):
            tile = QPushButton()
            tile.setCheckable(True)
            tile.setIcon(QIcon(tile_picture(kind)))
            tile.setIconSize(TILE)
            tile.setToolTip(name)
            tile.setCursor(Qt.CursorShape.PointingHandCursor)
            tile.setProperty("kind", kind)
            tile.setChecked(kind == self.main.backdrop.kind)
            tile.clicked.connect(lambda _=False, k=kind: self.choose_background(k))
            self.tiles.addButton(tile)
            cell = QVBoxLayout()
            cell.setSpacing(4)
            cell.addWidget(tile)
            words = QLabel(name)
            words.setObjectName("caption")
            words.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            cell.addWidget(words)
            grid.addLayout(cell, i // 3, i % 3)
        layout.addLayout(grid)
        full = QPushButton("⛶  Try full screen")
        full.setToolTip("Esc brings you back here.")
        full.clicked.connect(self.try_full_screen)
        layout.addWidget(full, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        return page

    def _phone(self) -> QWidget:
        page, layout = self._page("Your phone", "With the Voice Console app on an Android phone, you can talk to "
                                  "Claude from anywhere in the house, or away with Tailscale.")
        if self.main.phone_card is not None:
            row = QHBoxLayout()
            pair = QPushButton("Pair a phone…")
            pair.clicked.connect(self.pair_phone)
            row.addWidget(pair)
            self.phone_pill = pill("", "online")
            self.phone_pill.hide()
            row.addWidget(self.phone_pill)
            row.addStretch(1)
            layout.addLayout(row)
            layout.addWidget(caption("Or later, from the Phone card in the console."))
        else:
            layout.addWidget(caption("The phone link is not part of this console."))
        layout.addSpacing(14)
        ready = QLabel("You're ready")
        ready.setObjectName("heading")
        layout.addWidget(ready)
        self.ready_words = QLabel()
        self.ready_words.setWordWrap(True)
        layout.addWidget(self.ready_words)
        layout.addStretch(1)
        return page

    # What the person does

    def _chat_chosen(self, index: int) -> None:
        entry = self.main.find(self.chats.itemData(index)) if self.chats.itemData(index) is not None else None
        if entry is not None:
            self.main.put_on_air(entry)

    def _microphone_chosen(self, _index: int) -> None:
        self.main.dictation.set_microphone(self.microphone.currentData())
        if self.level_timer.isActive():
            self.mic_check.start(self.microphone.currentData())

    def _language_chosen(self, _index: int) -> None:
        code = self.language.currentData()
        self.main.dictation.set_language(code)
        self.voice_language.setCurrentIndex(max(0, self.voice_language.findData(code)))  # writes Claude's voice too

    def choose_background(self, kind: str) -> None:
        self.main.set_background(kind)
        self.backdrop.set_kind(self.main.backdrop.kind)
        self.backdrop.sync()

    def pair_phone(self) -> None:
        card = self.main.phone_card
        if card is None:
            return
        if not card.link.enabled:
            card.switch_on()
        card.pair()

    # Pieces

    def _check(self, layout: QVBoxLayout, name: str) -> tuple[QLabel, QLabel]:
        row = QHBoxLayout()
        row.setSpacing(12)
        mark = pill("", "unknown")
        mark.setMinimumWidth(78)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        words = QLabel()
        words.setWordWrap(True)
        words.setProperty("name", name)
        row.addWidget(words, 1)
        layout.addLayout(row)
        return mark, words

    @staticmethod
    def _set_check(mark: QLabel, words: QLabel, ok: bool, text: str) -> None:
        mark.setText("✓ Ready" if ok else "Not yet")
        mark.setProperty("state", "online" if ok else "unknown")
        theme.refresh_widget_style(mark)
        words.setText(f"<b>{words.property('name')}</b><br>{text}")


def pill(text: str, state: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("pill", True)
    label.setProperty("state", state)
    return label


def caption(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("caption")
    label.setWordWrap(True)
    return label


def chat_title(project, entry) -> str:
    return f"{entry.title} — {project.name}" if project.name else entry.title


def tile_picture(kind: str) -> QPixmap:
    """A background's picture for its tile: a video's first frame, the rain's letters, or the plain colour."""
    c = theme.colors()
    picture = QPixmap(TILE)
    picture.fill(QColor(c.window))
    painter = QPainter(picture)
    image = poster(kind) if kind in LOOPS else None
    if image is not None and not image.isNull():
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(cover(image.width(), image.height(), TILE.width(), TILE.height()), image)
    elif kind == RAIN:
        painter.setPen(QColor(c.success))
        painter.setFont(QFont("monospace", 9))
        for x in range(8, TILE.width(), 14):
            for y in (16 + (x * 7) % 30, 46 + (x * 5) % 30):
                painter.drawText(x, y, "ｱ" if (x + y) % 3 else "1")
    elif kind == PLAIN:
        painter.setPen(QColor(c.dim))
        painter.drawText(picture.rect(), Qt.AlignmentFlag.AlignCenter, "Aa")
    painter.end()
    return picture
