"""Settings, from the ☰ menu: the switches that are set once and left, so the main window keeps its room for what is
happening now. As the Help (and the Proxmox Controller's), its categories are a list on the left, and the one chosen
shows alone on the right (asked for 2026-11-27, instead of one long page): the look, the full screen (its monitor,
background, 3D, intro, bar and graphics card), its instruments, the apps and windows, Claude's voice, dictation with a
key of the console's own and its microphone, the wake word and its own, what happens after a restart, and where the
window opens. The signature stands under the list. It stays open beside the window, which goes on updating; what each
switch does is told in Help."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from voice_console import (APP_NAME, __version__, autostart, gpus, instruments, monitors, place, scene, stage_actions,
                           theme, voice_choice, wake, windows_helper)
from voice_console.backdrop import KINDS, LOOPS, loop_file
from voice_console.dictation import LANGUAGES
from voice_console.levels import microphones
from voice_console.widgets import card, guard_wheel, heading, switch_row

# The window opens this tall at most, as a share of its screen's height; its cards scroll inside it, and it can be made
# as small as SMALLEST.
TALLEST_SHARE = 0.8
SMALLEST = (560, 300)
PAGE_WIDTH = 500  # the chosen category's room, beside the list
WHERE_THE_CONSOLE_IS = "Where the console is"
SENSITIVITIES = [("low", "Low: wakes less often by mistake"), ("normal", "Normal"),
                 ("high", "High: hears you from further away")]

if TYPE_CHECKING:
    from voice_console.window import MainWindow


class SettingsDialog(QDialog):
    def __init__(self, window: "MainWindow"):
        super().__init__(window)
        self.main = window
        self.setWindowTitle(f"Settings — {APP_NAME}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 10)
        outer.setSpacing(12)
        row = QHBoxLayout()
        row.setSpacing(12)
        side = QVBoxLayout()
        side.setSpacing(10)
        self.topics = QListWidget()  # the categories, as the Help's topics
        self.topics.setObjectName("topics")
        self.topics.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.addWidget(self.topics, 1)
        self.pages = QStackedWidget()
        self.page_scrolls: dict[str, QScrollArea] = {}  # each category's page, by its title
        self._page_layouts: list[QVBoxLayout] = []
        row.addLayout(side)
        row.addWidget(self.pages, 1)
        outer.addLayout(row, 1)

        layout = self._page("Look")
        look, look_layout = card()
        background_row = QHBoxLayout()
        background_row.addWidget(QLabel("Background"))
        self.background = QComboBox()
        self.background.setToolTip("Behind the cards, in the conversation window too. It rests while the window is "
                                   "minimized.")
        for kind, name in KINDS:
            if kind not in LOOPS or loop_file(kind) is not None:
                self.background.addItem(name, kind)
        self.background.currentIndexChanged.connect(lambda _: window.set_background(self.background.currentData()))
        background_row.addWidget(self.background, 1)
        look_layout.addLayout(background_row)
        layout.addWidget(look)

        layout = self._page("Full screen")
        stage, stage_layout = card()
        chosen = scene.read_settings(window.scene_file)
        self.scene_screen = self._choice(stage_layout, "Monitor", [("", WHERE_THE_CONSOLE_IS)] + screens(),
                                         scene.chosen_screen(chosen), "screen",
                                         "The monitor the full screen opens on. While the chosen one is not "
                                         "connected, it opens on the console's own.")
        there = scene.backgrounds()
        self.scene_video = self._choice(stage_layout, "Background",
                                        [(k, n + (scene.DEPTH_MARK if there.get(k) else "")) for k, n in scene.VIDEOS
                                         if k == scene.SAME or k in there],
                                        scene.chosen_video(chosen), "video",
                                        "What the full screen shows behind everything, in high definition: a video, "
                                        "or a still picture. Those marked 3D move in depth with 3D on.")
        row, self.depth_off, self.depth_on = switch_row(
            self, "3D", scene.depth_on(chosen), lambda on: scene.write_settings(window.scene_file, depth=on),
            "Depth on the full screen: the backgrounds marked 3D move as a slow camera drifts, near things more than "
            "far ones, and lean in while someone talks. Off: as it always was. A graphics card too slow for it turns "
            "it off by itself.")
        stage_layout.addLayout(row)
        openings = scene.intros()
        self.scene_intro = self._choice(stage_layout, "Intro", [(k, n) for k, n in scene.INTROS
                                                              if k == scene.OFF or k in openings],
                                        scene.chosen_intro(chosen), "intro",
                                        "A few seconds of a cosmic explosion before the full screen opens.")
        self.scene_bar = self._choice(stage_layout, "Bar", scene.BARS, scene.chosen_bar(chosen), "bar",
                                      "The bar at the bottom, where the voice heard is drawn: on the full screen and "
                                      "under the conversation window's messages.")
        self.scene_bar_size = self._choice(stage_layout, "Bar size", [(n, w) for n, w, *_ in scene.BAR_SIZES],
                                           scene.chosen_size(chosen, "barSize"), "barSize",
                                           "How large the bar at the bottom is, there and in the conversation window.")
        self.cards = gpus.cards()
        self.scene_card = self._choice(stage_layout, "Video card",
                                       [(gpus.AUTOMATIC, "Automatic")] + [(c.key, c.describe()) for c in self.cards],
                                       scene.chosen_card(chosen), "card",
                                       "The graphics card that decodes the full screen's video.")
        self.scene_card.setVisible(bool(self.cards))
        self.scene_card_label.setVisible(bool(self.cards))
        row, self.subtitles_off, self.subtitles_on = switch_row(
            self, "Subtitles", scene.subtitles_on(chosen),
            lambda on: scene.write_settings(window.scene_file, subtitles=on),
            "What Claude says, moving along the top of the screen.")
        stage_layout.addLayout(row)
        self.subtitle_size = self._choice(stage_layout, "Subtitle size",
                                          [(n, w) for n, w, _ in scene.SUBTITLE_SIZES],
                                          scene.chosen_size(chosen, "subtitleSize"), "subtitleSize",
                                          "How large the subtitles' letters are.")
        layout.addWidget(stage)

        layout = self._page("Instruments", "Full screen instruments")
        tools, tools_layout = card()
        self.instruments_layout = self._choice(tools_layout, "Layout", instruments.LAYOUTS,
                                               instruments.chosen_layout(chosen), "instruments",
                                               "Glass panels in the corners, or one line of numbers along the top.")
        on = instruments.shown(chosen)
        self.panel_switches: dict[str, tuple] = {}
        for key, name, _ in instruments.PANELS:
            row, off_button, on_button = switch_row(self, name, key in on,
                                                    lambda value, k=key: self.set_panel(k, value))
            tools_layout.addLayout(row)
            self.panel_switches[key] = (off_button, on_button)
        self.city = self._text(tools_layout, "City", instruments.chosen_city(chosen), "city",
                               "The city for the weather. Empty: the time only.", "e.g. Lisbon")
        self.symbol = self._text(tools_layout, "Market", instruments.chosen_symbol(chosen), "symbol",
                                 "The market's symbol, as Binance writes it.", "BTCUSDT, ETHUSDT…")
        row, self.shelves_off, self.shelves_on = switch_row(
            self, "Shelves of apps", scene.shelves_on(chosen),
            lambda on: scene.write_settings(window.scene_file, shelves_on=on),
            "At the left and the right of the stage: a click opens an app, + adds one.")
        tools_layout.addLayout(row)
        self.deck_keys = self._choice(tools_layout, "Deal windows with", stage_actions.KEYS,
                                      stage_actions.chosen_keys(chosen), "keys",
                                      "The keys that deal the windows in the middle of the full screen: the first "
                                      "sends the one in front to the back, the second brings the last one back.")
        self.arrows = self._choice(tools_layout, "Those keys work", stage_actions.ARROWS,
                                   stage_actions.chosen_arrows(chosen), "arrows",
                                   "Only while the full screen itself is in front (your apps keep those keys), or "
                                   "always while it is up.")
        self.turn = self._choice(tools_layout, "Switch windows as", stage_actions.TURNS,
                                 stage_actions.chosen_turn(chosen), "turn",
                                 "Cards: the one in front flips down to the back. Fan: the windows stand on the sides "
                                 "of a fan that turns to the next one, a cube up to four apps, at most six sides. The "
                                 "fan needs Linux with the GNOME extension 4; elsewhere they are dealt as cards.")
        reset_row = QHBoxLayout()
        self.reset_words = QLabel("Moved or sized a panel with its pencil?")
        self.reset_words.setObjectName("caption")
        self.reset_words.setWordWrap(True)
        reset_row.addWidget(self.reset_words, 1)
        self.reset_button = QPushButton("Reset places")
        self.reset_button.setToolTip("Every panel and shelf back where the layout puts it.")
        self.reset_button.clicked.connect(self.reset_places)
        reset_row.addWidget(self.reset_button)
        tools_layout.addLayout(reset_row)
        layout.addWidget(tools)

        self.helper_state = windows_helper.state()
        if self.helper_state != windows_helper.UNSUPPORTED:
            layout = self._page("Apps and windows")
            helper, helper_layout = card()
            helper_row = QHBoxLayout()
            self.helper_words = QLabel()
            self.helper_words.setWordWrap(True)
            helper_row.addWidget(self.helper_words, 1)
            self.helper_button = QPushButton()
            self.helper_button.setToolTip("Lets Claude open apps and look after their windows when you ask.")
            self.helper_button.clicked.connect(self.install_helper)
            helper_row.addWidget(self.helper_button)
            helper_layout.addLayout(helper_row)
            layout.addWidget(helper)
            self._show_helper()

        layout = self._page("Claude's voice")
        speaking, speaking_layout = card()
        control = window.dictation
        language, gender = voice_choice.read_voice(window.folder, control.settings["language"])
        voice_language_row = QHBoxLayout()
        voice_language_row.addWidget(QLabel("Language"))
        self.voice_language = QComboBox()
        self.voice_language.setToolTip("The language Claude's answers are read in.")
        for code, name in LANGUAGES:
            self.voice_language.addItem(name, code)
        self.voice_language.setCurrentIndex(max(0, self.voice_language.findData(language)))
        self.voice_language.currentIndexChanged.connect(
            lambda _: voice_choice.write_voice(window.folder, language=self.voice_language.currentData()))
        voice_language_row.addWidget(self.voice_language, 1)
        speaking_layout.addLayout(voice_language_row)
        gender_row = QHBoxLayout()
        gender_row.addWidget(QLabel("Voice"))
        self.voice_gender = QComboBox()
        for code, name in voice_choice.GENDERS:
            self.voice_gender.addItem(name, code)
        self.voice_gender.setCurrentIndex(max(0, self.voice_gender.findData(gender)))
        self.voice_gender.currentIndexChanged.connect(
            lambda _: voice_choice.write_voice(window.folder, gender=self.voice_gender.currentData()))
        gender_row.addWidget(self.voice_gender, 1)
        self.hear = QPushButton("▶ Hear Claude")
        self.hear.setToolTip("One sentence in this voice, at the mixer's volume.")
        self.hear.clicked.connect(window.hear_claude)
        self.hear.setVisible(window.sampler.available())
        gender_row.addWidget(self.hear)
        speaking_layout.addLayout(gender_row)
        layout.addWidget(speaking)

        layout = self._page("Dictation")
        talk, talk_layout = card()
        row, self.dictate_off, self.dictate_on = switch_row(
            self, "Dictate with a key", control.settings["on"], control.set_on,
            "Talk to the chat on air with a key you choose, without a dictation app.")
        talk_layout.addLayout(row)
        key_row = QHBoxLayout()
        self.key_words = QLabel()
        self.key_words.setWordWrap(True)
        key_row.addWidget(self.key_words, 1)
        self.key_button = QPushButton("Choose…")
        self.key_button.setToolTip("The desktop asks which key, in a window of its own.")
        self.key_button.clicked.connect(control.choose)
        key_row.addWidget(self.key_button)
        talk_layout.addLayout(key_row)
        row, self.hold_off, self.hold_on = switch_row(
            self, "Hold the key while you talk", control.settings["hold"], control.set_hold,
            "Off: press it once to start, and again (or stop talking) to send.")
        talk_layout.addLayout(row)
        language_row = QHBoxLayout()
        language_row.addWidget(QLabel("Language"))
        self.language = QComboBox()
        for code, name in LANGUAGES:
            self.language.addItem(name, code)
        self.language.setCurrentIndex(max(0, self.language.findData(control.settings["language"])))
        self.language.currentIndexChanged.connect(lambda _: control.set_language(self.language.currentData()))
        language_row.addWidget(self.language, 1)
        talk_layout.addLayout(language_row)
        self.mics = microphones()
        microphone_row = QHBoxLayout()
        microphone_row.addWidget(QLabel("Microphone"))
        self.microphone = QComboBox()
        self.microphone.setToolTip("What you say to Claude: with the key, and after the wake word.")
        self._fill(self.microphone, "System default", control.settings["microphone"])
        self.microphone.currentIndexChanged.connect(lambda _: control.set_microphone(self.microphone.currentData()))
        microphone_row.addWidget(self.microphone, 1)
        talk_layout.addLayout(microphone_row)
        layout.addWidget(talk)

        layout = self._page("Wake word")
        waking, waking_layout = card()
        row, self.wake_off, self.wake_on = switch_row(
            self, f"Listen for “{wake.PHRASE}”", control.wake_settings["on"], control.set_wake_on,
            "Say it, wait for the beep, then talk: what you say goes to the chat on air.")
        waking_layout.addLayout(row)
        wake_microphone_row = QHBoxLayout()
        wake_microphone_row.addWidget(QLabel("Microphone"))
        self.wake_microphone = QComboBox()
        self.wake_microphone.setToolTip("Where the console listens for the wake word: one that hears the whole room.")
        self._fill(self.wake_microphone, "Same as dictation", control.wake_settings["microphone"])
        self.wake_microphone.currentIndexChanged.connect(
            lambda _: control.set_wake_microphone(self.wake_microphone.currentData()))
        wake_microphone_row.addWidget(self.wake_microphone, 1)
        waking_layout.addLayout(wake_microphone_row)
        sensitivity_row = QHBoxLayout()
        sensitivity_row.addWidget(QLabel("Sensitivity"))
        self.sensitivity = QComboBox()
        for code, words in SENSITIVITIES:
            self.sensitivity.addItem(words, code)
        self.sensitivity.setCurrentIndex(max(0, self.sensitivity.findData(control.wake_settings["sensitivity"])))
        self.sensitivity.currentIndexChanged.connect(lambda _: control.set_sensitivity(self.sensitivity.currentData()))
        sensitivity_row.addWidget(self.sensitivity, 1)
        waking_layout.addLayout(sensitivity_row)
        self.wake_words = QLabel()
        self.wake_words.setObjectName("caption")
        self.wake_words.setWordWrap(True)
        waking_layout.addWidget(self.wake_words)
        layout.addWidget(waking)

        self.reopen_off = self.reopen_on = self.reopen_note = self.login_off = self.login_on = None
        if window.reopener is not None or autostart.supported():
            layout = self._page("After a restart")
            restart, restart_layout = card()
            if window.reopener is not None:
                row, self.reopen_off, self.reopen_on = switch_row(
                    self, "Reopen the last chat after a restart", window.reopener.on, window.reopener.set_on,
                    "When no chat runs a little after the console or the Claude app starts, the chat that was on air "
                    "is opened again.")
                restart_layout.addLayout(row)
                self.reopen_note = QLabel()
                self.reopen_note.setObjectName("caption")
                self.reopen_note.setWordWrap(True)
                restart_layout.addWidget(self.reopen_note)
            if autostart.supported():
                row, self.login_off, self.login_on = switch_row(
                    self, "Start the console when you log in", autostart.is_on(window.autostart_file),
                    self.set_login_start, "After the computer restarts, the console starts by itself.")
                restart_layout.addLayout(row)
            layout.addWidget(restart)

        layout = self._page("Window")
        place_card, place_layout = card()
        row, self.place_off, self.place_on = switch_row(
            self, "Reopen the window where it was", place.remember_place(window.place_file), self.set_place,
            "The window opens again with its size, on its screen and at its place.")
        place_layout.addLayout(row)
        if sys.platform.startswith("linux"):  # Windows lets an app place its windows: nothing to wait for
            note = QLabel("Takes effect the next time the console starts.")
            note.setObjectName("caption")
            place_layout.addWidget(note)
        layout.addWidget(place_card)

        about = QLabel(f"Reads {window.folder}")
        about.setObjectName("caption")
        about.setWordWrap(True)
        layout.addWidget(about)
        for page_layout in self._page_layouts:
            page_layout.addStretch(1)
        # Under the list: the signature, as in the Proxmox Controller, and the version.
        rule = QFrame()
        rule.setObjectName("signatureRule")
        rule.setFixedHeight(1)
        side.addWidget(rule)
        for text, name in (("HOME LAB", "signatureMark"), ("by the mechanic", "signatureLine"),
                           (f"{APP_NAME} {__version__}", "caption")):
            mark = QLabel(text)
            mark.setObjectName(name)
            side.addWidget(mark, 0, Qt.AlignmentFlag.AlignHCenter)
        self.topics.setFixedWidth(  # as wide as the longest title with its padding, and room for the scroll bar
            max(self.topics.sizeHintForColumn(0) + 2 * self.topics.frameWidth()
                + self.topics.verticalScrollBar().sizeHint().width() + 24, 170))
        self.topics.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.topics.setCurrentRow(0)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        outer.addWidget(buttons)
        # A choice's long name (a microphone's, a monitor's) is cut, so it cannot push the cards and their switches out
        # of the window: a clean Ubuntu's own microphone made the cards 714 wide in this 480 (measured 2026-11-06).
        for combo in self.pages.findChildren(QComboBox):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
        self.setMinimumSize(*SMALLEST)
        screen = window.screen() or QGuiApplication.primaryScreen()
        tallest = int(screen.availableGeometry().height() * TALLEST_SHARE) if screen is not None else 800
        need = max(scroll.widget().sizeHint().height() for scroll in self.page_scrolls.values())
        self.resize(self.topics.width() + PAGE_WIDTH + 44,
                    min(tallest, max(need, self.topics.sizeHintForRow(0) * self.topics.count() + 160)
                        + buttons.sizeHint().height() + 44))
        # The wheel scrolls a page's cards, never a choice it passes over.
        self.wheel_guards = [guard_wheel(scroll.widget(), scroll) for scroll in self.page_scrolls.values()]
        app = QGuiApplication.instance()
        for signal in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged):
            signal.connect(self.fill_monitors)
        self.update_view()

    def _page(self, title: str, heading_words: str | None = None) -> QVBoxLayout:
        """A category: its title in the list, and its page, which scrolls on its own (the mouse wheel, the bar), so the
        window can be as short as the person likes. Gives the page's layout, its heading already in it."""
        self.topics.addItem(title)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(12)
        layout.addWidget(heading(heading_words or title))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        self.pages.addWidget(scroll)
        self.page_scrolls[title] = scroll
        self._page_layouts.append(layout)
        return layout

    @property
    def scroll(self) -> QScrollArea:
        """The page shown now."""
        return self.pages.currentWidget()

    def show_page(self, title: str) -> None:
        """Shows a category, as a click on it in the list does."""
        for row in range(self.topics.count()):
            if self.topics.item(row).text() == title:
                self.topics.setCurrentRow(row)
                return

    def update_view(self) -> None:
        """What changes while the dialog is open: the background (it can be chosen nowhere else, but a test may set
        it), the dictation key as the desktop tells it, the monitors connected now, and the last chat on air."""
        self.fill_monitors()
        self.background.blockSignals(True)
        self.background.setCurrentIndex(max(0, self.background.findData(self.main.backdrop.kind)))
        self.background.blockSignals(False)
        control = self.main.dictation
        (self.dictate_on if control.settings["on"] else self.dictate_off).setChecked(True)
        self.key_words.setText(control.key_words())
        key = control.key
        self.key_button.setVisible(key is not None and key.ready and not key.problem)
        self.key_button.setText("Change…" if key is not None and key.trigger else "Choose…")
        for widget in (self.dictate_off, self.dictate_on, self.hold_off, self.hold_on, self.language):
            widget.setEnabled(control.supported())
        self.microphone.setEnabled(control.supported() or control.wake_supported())
        (self.wake_on if control.wake_settings["on"] else self.wake_off).setChecked(True)
        for widget in (self.wake_off, self.wake_on, self.wake_microphone, self.sensitivity):
            widget.setEnabled(control.wake_supported())
        self.wake_words.setText(control.wake_words({m.name: m.description for m in self.mics}))
        if self.reopen_note is not None:
            last = self.main.reopener.last
            self.reopen_note.setText(f"Last chat on air: {last.title or last.app_id}" if last is not None else
                                     "No chat has been on air yet.")

    def _show_helper(self, problem: str | None = None) -> None:
        words = {windows_helper.MISSING: "Claude cannot open apps or move windows here yet.",
                 windows_helper.OUTDATED: "A newer version is ready: windows open tidily in the full screen, and ← → "
                                          "deal them. Install it, then log in again.",
                 windows_helper.WAITING: "Installed: it starts the next time you log in.",
                 windows_helper.RUNNING: "Claude can open apps and look after windows."}
        self.helper_words.setText(problem or words.get(self.helper_state, ""))
        self.helper_words.setObjectName("problem" if problem else "")
        theme.refresh_widget_style(self.helper_words)
        self.helper_button.setText("Install" if self.helper_state in (windows_helper.MISSING, windows_helper.OUTDATED)
                                   else "Install again")

    def install_helper(self) -> None:
        problem = windows_helper.install()
        launcher = windows_helper.default_launcher()
        if problem is None and launcher is not None:
            try:
                windows_helper.put_launcher(launcher)
            except OSError as e:
                problem = f"could not write the desk command: {e}"
        self.helper_state = windows_helper.state()
        self._show_helper(problem)

    def _choice(self, layout, name: str, items, chosen: str, key: str, tip: str) -> QComboBox:
        """A row of the full screen's settings: a list that writes its choice to scene.json at once."""
        row = QHBoxLayout()
        label = QLabel(name)
        row.addWidget(label)
        combo = QComboBox()
        combo.setToolTip(tip)
        for value, words in items:
            combo.addItem(words, value)
        if combo.findData(chosen) < 0:  # a card that is not there now: still shown, and kept
            combo.addItem(f"{chosen} (not found)", chosen)
        combo.setCurrentIndex(max(0, combo.findData(chosen)))
        combo.currentIndexChanged.connect(lambda _: self._chosen(key, combo.currentData()))
        row.addWidget(combo, 1)
        layout.addLayout(row)
        if key == "card":
            self.scene_card_label = label
        return combo

    def fill_monitors(self, *_) -> None:
        """The monitors as they are now (one plugged in or out: at once, while Settings is open); the chosen one,
        when it is not connected, is still shown and kept."""
        chosen = scene.chosen_screen(scene.read_settings(self.main.scene_file))
        combo = self.scene_screen
        combo.blockSignals(True)
        combo.clear()
        for value, words in [("", WHERE_THE_CONSOLE_IS)] + screens():
            combo.addItem(words, value)
        if combo.findData(chosen) < 0:
            combo.addItem(f"{chosen} (not connected)", chosen)
        combo.setCurrentIndex(max(0, combo.findData(chosen)))
        combo.blockSignals(False)

    def _chosen(self, key: str, value) -> None:
        scene.write_settings(self.main.scene_file, **{key: value})
        if key in ("bar", "barSize"):
            self.main.bar_chosen()  # the conversation window's bar and the phone's are the same, at once

    def _text(self, layout, name: str, value: str, key: str, tip: str, placeholder: str) -> QLineEdit:
        """A row of the instruments' settings: a field written to scene.json when the person is done with it."""
        row = QHBoxLayout()
        row.addWidget(QLabel(name))
        field = QLineEdit(value)
        field.setPlaceholderText(placeholder)
        field.setToolTip(tip)
        field.editingFinished.connect(lambda: scene.write_settings(self.main.scene_file, **{key: field.text().strip()}))
        row.addWidget(field, 1)
        layout.addLayout(row)
        return field

    def reset_places(self) -> None:
        scene.write_settings(self.main.scene_file, places={})
        self.reset_words.setText("Back where the layout puts them, the next time you go full screen.")

    def set_panel(self, key: str, on: bool) -> None:
        """One instrument on or off, the others kept as they are."""
        settings = scene.read_settings(self.main.scene_file)
        chosen = dict(settings.get("show")) if isinstance(settings.get("show"), dict) else {}
        chosen[key] = on
        scene.write_settings(self.main.scene_file, show=chosen)

    def _fill(self, combo: QComboBox, first: str, chosen: str | None) -> None:
        """The computer's microphones, after `first` (None: the default, or the dictation's); the chosen one, when it
        is not connected now, is still shown and kept."""
        combo.addItem(first, None)
        for microphone in self.mics:
            combo.addItem(microphone.description, microphone.name)
        if chosen is not None and combo.findData(chosen) < 0:
            combo.addItem(f"{chosen} (not connected)", chosen)
        combo.setCurrentIndex(max(0, combo.findData(chosen)))

    def set_login_start(self, on: bool) -> None:
        try:
            autostart.set_on(on, self.main.autostart_file)
        except OSError:
            pass
        on = autostart.is_on(self.main.autostart_file)  # what is true now, whatever was asked
        (self.login_on if on else self.login_off).setChecked(True)

    def set_place(self, on: bool) -> None:
        try:
            place.write(self.main.place_file, rememberPlace=on)
        except OSError:
            pass
        (self.place_on if place.remember_place(self.main.place_file) else self.place_off).setChecked(True)


def screens() -> list[tuple[str, str]]:
    """The computer's monitors, each by what the setting keeps and what a person knows it by (monitors.py)."""
    return monitors.describe(QGuiApplication.screens(), QGuiApplication.primaryScreen())
