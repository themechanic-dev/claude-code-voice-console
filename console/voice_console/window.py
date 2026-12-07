"""The console's window: the phone link, the chat on air, the two voices' graphs, the mixer and every chat, as cards
that arrange themselves in one, two or three columns as the window widens. Only what is happening now is shown here;
the switches set once live in Settings and every explanation in Help (both in the ☰ menu). Chats are read once a second
(the running ones from the bridge's folder, all of them from the Claude app's records) and redrawn only when something
changed; the graphs move twenty times a second. While Claude's voice goes to the phone, its graph says so: nothing plays
here then.

The chats are listed by project, as the Claude app's sidebar groups them: a running chat has a green dot, one that is
not running a ring. A click on a chat shows its conversation in a window of its own (conversation.py) and puts the chat
on air: a running one quietly through the voice bridge, one that is not running by opening it in the Claude app. A click
on a project folds it or opens it again; the folded ones are remembered. Closing the console while the conversation
window is open only hides it: the phone, the sounds and the air go on, until that window is closed too. Full screen
(scene.py) is a stage with nothing to press: the console waits hidden behind it and feeds it the voices."""

from __future__ import annotations

import json
import logging
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QFont, QFontMetrics, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QPushButton, QScrollArea, QSizePolicy, QSlider,
                               QVBoxLayout, QWidget)

from voice_console import (APP_NAME, autostart, chat_status, dictations, mic_volume, monitors, place, received, theme,
                           transcript, voice_choice)
from voice_console.catalog import RECORDS_FILE, AppCatalog, CatalogWatch, Entry, Project, Record, group
from voice_console.chat_status import ActivityWatch, Doing
from voice_console.graph import MARK, LevelGraph
from voice_console.help import HelpDialog
from voice_console.levels import CLAUDE, PERSON, RECORDING, Meters, list_nodes, microphones
from voice_console.mixer import (read_mute_others, read_others_percent, read_voice_percent, write_mixer,
                                  write_voice_percent)
from voice_console.conversation import ConversationWindow, LostBox
from voice_console.dictation_ui import DictationControl, short
from voice_console.instruments_view import Claude
from voice_console.scene import (SAYING_FILE, SCENE_FILE, SceneState, bar_choice, chosen_screen, make_scene,
                                 read_saying, read_settings, write_settings)
from voice_console.phone import INBOX_SECONDS, PhoneLink, config_folder, leave_request
from voice_console.backdrop import LOOK_FILE, Backdrop, read_background, stage_up, write_background
from voice_console.phone_card import PhoneCard
from voice_console.place import PLACE_FILE
from voice_console.sessions import Chat, ChatReader, on_air
from voice_console.reopen import AppRecords, chat_link, claude_app_pids, open_link
from voice_console.routines import FAULT, OFF, RUNNING, WAITING, Routine, RoutineWatch, state_words
from voice_console.settings import SettingsDialog
from voice_console.voice_route import COMPUTER, PHONE, heard_from
from voice_console.setup_window import SetupWindow
from voice_console.welcome import WelcomeWindow
from voice_console.widgets import MenuButton, WheelGuard, dot, heading, over_video, ring, switch_row, when

log = logging.getLogger(__name__)

REFRESH_MS = 1000
GRAPH_MS = 50
NO_METERS_NOTE = "Voice levels are not measured here: they need PipeWire on Linux, or Windows' own sound."
APP_LOOK_EVERY = 5  # refreshes between two looks for the Claude app's processes
VOLUME_WRITE_MS = 60  # a dragged slider is written this often at most; the mouth reads it within 200 ms
MIC_LOOK_MS = 2000  # how often the microphones' volumes are read again (the desktop's settings may change them)
MIC_FIRST_ROW = 4  # the mixer's rows for the microphones start here
SAYING_LOOK_MS = 150  # while full screen is up, how often the mouth's sentence is looked at (for its subtitles)
PLACE_WRITE_MS = 800  # the window's place is written this long after it last moved or changed size
CHATS_FILE = "chats.json"  # in the settings folder: the folded projects
FIRST_LOOK_SECONDS = 0.3  # the chat records read before the window shows, the newest first: the rest on a thread
OPENING_SECONDS = 20.0  # a chat opened with a click says "opening" until it is on air, this long at most
MECHANIC_GREETING_SECONDS = 90.0  # a visit's first message waits this long for the Mechanic chat to be on air
PAGE_MARGIN = 18
COLUMN_SPACING = 18
FIRST_WIDTH = 460  # the first time the console opens (nothing remembered yet): one narrow column…
FIRST_CHATS = 3  # …and tall enough to show this many chats: three fit a 1080p screen
CHAT_ROW_GUESS = 48  # pixels of a chat in the list, for the chats that are not there yet
ROOM_SAVED_GUESS = 150  # pixels the cards close together save, until the usual room is measured
ROOM_SLACK = 6  # pixels: the first size is this much taller than it needs, and a room changes only past this
CLICK_TRAVEL = 6  # pixels: a press that moves further before it is let go (dragging the window's edge) opens nothing
CLICK_SECONDS = 1.0
COLUMN_MIN = 400  # a column narrower than this wraps the cards' lines too often
MAX_COLUMNS = 3
# Words for Claude with no chat on air (dictations.py): a chat goes on air for them, opened in the Claude app if it must,
# and they wait this long for it.
WAKE_CHAT_SECONDS = 90.0
# Spokenly's Claude mode, after it wrote the words down: with no chat on air, no bridge sends them (it drops them), so
# the console does once this long passed and no chat got the person's words since…
UNSENT_LOOK = 3.0
# …and with a chat on air its bridge sends them within a second or two: the console steps in only after this long.
UNSENT_LAST = 10.0
SAID_LOOK = 6  # a chat's last messages looked through for a voice message it may already have
LOST_LOOK = 6.0  # another mode's words no chat got within this long were typed where nothing takes them…
LOST_SHOWN = 180.0  # …and are offered to Claude this long


def columns_for(width: int) -> int:
    """How many columns of cards a window this wide holds: one, two or three, each at least COLUMN_MIN wide."""
    count = 1
    while count < MAX_COLUMNS and (width >= (count + 1) * COLUMN_MIN + count * COLUMN_SPACING + 2 * PAGE_MARGIN):
        count += 1
    return count


def block(*parts) -> QWidget:
    """A card with its heading (or a few widgets) as one piece that moves between the columns. A part given as
    (widget, stretch) takes the room left in its column."""
    piece = QWidget()
    piece.setObjectName("block")
    layout = QVBoxLayout(piece)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)
    for part in parts:
        widget, stretch = part if isinstance(part, tuple) else (part, 0)
        layout.addWidget(widget, stretch)
    return piece


class ChatRow(QWidget):
    """One chat in its project: a green dot while it runs, a ring when it does not; its name (bold on air) and where it
    runs (the Claude app, or a terminal), and a line under it: on air, or running, and when it was last used. A running
    chat says what Claude does in it: always the one on air, the others while Claude thinks or works in them."""

    def __init__(self, entry: Entry, now: float, opening: str | None = None, doing: Doing | None = None):
        super().__init__()
        c = theme.colors()
        self.entry = entry
        layout = QHBoxLayout(self)
        layout.setContentsMargins(26, 6, 8, 6)  # under the project's name
        layout.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(dot(c.success) if entry.running else ring(c.dim))
        mark.setFixedWidth(12)
        mark.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        mark.setContentsMargins(0, 4, 0, 0)
        layout.addWidget(mark)
        lines = QVBoxLayout()
        lines.setSpacing(2)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        self.name_label = QLabel(entry.title)
        self.name_label.setWordWrap(True)
        font = QFont(self.name_label.font())
        font.setBold(entry.on_air)
        self.name_label.setFont(font)
        name_row.addWidget(self.name_label, 1)
        self.place_label = QLabel("Terminal" if entry.place == "terminal" else "App")
        self.place_label.setObjectName("tag")
        self.place_label.setProperty("place", entry.place)
        self.place_label.setToolTip("Runs in a terminal (claude on the command line)." if entry.place == "terminal" else
                                    "A chat of the Claude app.")
        name_row.addWidget(self.place_label, 0, Qt.AlignmentFlag.AlignTop)
        lines.addLayout(name_row)
        used = f"last used {when(entry.last_used, now)}" if entry.last_used else "not used yet"
        self.detail_label = QLabel("on air" if entry.on_air else "opening in the Claude app…" if opening == "open" else
                                   "putting it on air…" if opening == "air" else
                                   f"running · {used}" if entry.running else used)
        self.detail_label.setObjectName("caption")
        self.detail_label.setWordWrap(True)
        lines.addWidget(self.detail_label)
        shown = entry.running and doing is not None and (entry.on_air or doing.state != chat_status.WAITING)
        self.doing_label = QLabel(chat_status.words(doing) if shown else "")
        self.doing_label.setObjectName("doing")
        self.doing_label.setProperty("state", doing.state if shown else "")
        self.doing_label.setWordWrap(True)
        self.doing_label.setVisible(shown)
        lines.addWidget(self.doing_label)
        layout.addLayout(lines, 1)
        # Every chat shows its conversation; one that is not on air goes on air too, if it can.
        self.clickable = chat_key(entry) is not None
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Shows its conversation." if entry.on_air else
                        "Shows its conversation and puts it on air." if entry.running else
                        "Shows its conversation, and opens it in the Claude app, which puts it on air."
                        if entry.app_id is not None else "Shows its conversation.")


class Elided(QLabel):
    """A line of words cut with … where its room ends, whatever the room."""

    def __init__(self):
        super().__init__()
        self.full = ""
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_full(self, text: str) -> None:
        self.full = text
        self._cut()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._cut()

    def _cut(self) -> None:
        self.setText(QFontMetrics(self.font()).elidedText(self.full, Qt.TextElideMode.ElideRight, max(0, self.width())))


class Clickable(QWidget):
    """A row that answers a click: a press and a let-go on it, without moving between them."""

    def __init__(self, clicked):
        super().__init__()
        self.clicked = clicked
        self._press = None
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = (event.globalPosition().toPoint(), time.monotonic())
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        pressed, self._press = self._press, None
        if (event.button() == Qt.MouseButton.LeftButton and pressed is not None
                and self.rect().contains(event.position().toPoint())
                and (event.globalPosition().toPoint() - pressed[0]).manhattanLength() <= CLICK_TRAVEL
                and time.monotonic() - pressed[1] <= CLICK_SECONDS):
            self.clicked()
        super().mouseReleaseEvent(event)


def routines_line(found: list[Routine], now: float) -> str:
    """The folded routines in a line: the one that matters most (running, else in trouble, else the next to start;
    the list comes in that order) and how it stands."""
    if not found:
        return ""
    focus = found[0]
    if focus.status == OFF:
        return "all off"
    return f"{focus.name} · {'needs a look' if focus.status == FAULT else state_words(focus, now)}"


class RoutineRow(QWidget):
    """One routine of the Claude app: a dot (green while it runs, red when it needs a look, blue while it waits, a
    ring when it is off), its name, how long it has run or when it starts next, and under it what is wrong, or what
    its last run waits for, or its schedule (not in the close room). A click opens its last run in the Claude app."""

    def __init__(self, routine: Routine, now: float, compact: bool, opened=None):
        super().__init__()
        c = theme.colors()
        self.routine = routine
        self.opened = opened
        self._press = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 3, 2, 3)
        layout.setSpacing(10)
        mark = QLabel()
        color = {RUNNING: c.success, FAULT: c.danger, WAITING: c.accent}.get(routine.status)
        mark.setPixmap(dot(color) if color else ring(c.dim))
        mark.setFixedWidth(12)
        mark.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        mark.setContentsMargins(0, 4, 0, 0)
        layout.addWidget(mark)
        lines = QVBoxLayout()
        lines.setSpacing(1)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.name_label = QLabel(routine.name)
        self.name_label.setWordWrap(True)
        if routine.status == OFF:
            self.name_label.setObjectName("dim")
        top.addWidget(self.name_label, 1)
        self.state_label = QLabel()
        if routine.status == RUNNING:
            self.state_label.setObjectName("doing")
            self.state_label.setProperty("state", "working")
        else:
            self.state_label.setObjectName("problem" if routine.status == FAULT else "caption")
        top.addWidget(self.state_label, 0, Qt.AlignmentFlag.AlignTop)
        lines.addLayout(top)
        under = (routine.reason if routine.status == FAULT else
                 f"Waits for you: {routine.attention}" if routine.attention else
                 "" if compact else routine.schedule)
        self.detail_label = QLabel(under)
        self.detail_label.setObjectName("problem" if routine.status == FAULT else "caption")
        self.detail_label.setWordWrap(True)
        self.detail_label.setVisible(bool(under))
        lines.addWidget(self.detail_label)
        layout.addLayout(lines, 1)
        self.update_state(routine, now)
        if routine.chat:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip(f"{routine.schedule}. A click opens its last run in the Claude app.")
        else:
            self.setToolTip(f"{routine.schedule}. Its last run is not there to open: it has not run yet, or that chat "
                            "was archived in the Claude app.")

    def update_state(self, routine: Routine, now: float) -> None:
        """The words beside the name, again: the countdown goes on between two readings."""
        self.routine = routine
        self.state_label.setText("needs a look" if routine.status == FAULT else state_words(routine, now))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = (event.globalPosition().toPoint(), time.monotonic())
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        pressed, self._press = self._press, None
        if (event.button() == Qt.MouseButton.LeftButton and pressed is not None and self.routine.chat
                and self.rect().contains(event.position().toPoint())
                and (event.globalPosition().toPoint() - pressed[0]).manhattanLength() <= CLICK_TRAVEL
                and time.monotonic() - pressed[1] <= CLICK_SECONDS and self.opened is not None):
            self.opened(self.routine)
        super().mouseReleaseEvent(event)


class ProjectRow(QWidget):
    """A project's line above its chats: ▾ open or ▸ folded, its name, where it is when another project has the same
    name, and how many chats it holds (and run)."""

    def __init__(self, project: Project, folded: bool):
        super().__init__()
        self.project = project
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 8, 8, 4)
        layout.setSpacing(6)
        arrow = QLabel("▸" if folded else "▾")
        arrow.setObjectName("dim")
        arrow.setFixedWidth(14)
        layout.addWidget(arrow)
        self.name_label = QLabel(project.name)
        font = QFont(self.name_label.font())
        font.setBold(True)
        self.name_label.setFont(font)
        layout.addWidget(self.name_label)
        if project.hint:
            hint = QLabel(project.hint)
            hint.setObjectName("caption")
            layout.addWidget(hint)
        layout.addStretch(1)
        running = sum(e.running for e in project.chats)
        total = len(project.chats)
        self.count_label = QLabel((f"{running} of {total} running" if running else
                                   f"{total} chat" + ("" if total == 1 else "s")))
        self.count_label.setObjectName("caption")
        layout.addWidget(self.count_label)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(project.folder)


class MainWindow(QMainWindow):
    def __init__(self, folder: Path, meters: Meters | None = None, link: PhoneLink | None = None, sounds=None,
                 look: Path | None = None, rain_seed: int | None = None, reopener=None,
                 autostart_file: Path | None = None, place_file: Path | None = None,
                 catalog: AppCatalog | CatalogWatch | None = None, open_chat=None, chats_file: Path | None = None,
                 dictation_key=None, dictation_recorder=None, scene_factory=None,
                 heard: dictations.History | None = None, activity: ActivityWatch | None = None,
                 routines: RoutineWatch | None = None):
        """`meters`: what measures the voices for the graphs; None leaves the graphs still (tests, pictures).
        `link`: the phone link; None leaves the Phone card out. `sounds`: what ducks the other sounds around the voices
        (ducking.OtherSounds); None leaves its controls out (no PipeWire). `look`: the file that remembers whether the
        background rains (in the console's settings folder by default). `reopener`: opens the last chat again after
        a restart (reopen.Reopener); None leaves it, and its switch, out. `autostart_file`: the login entry the
        "Start when you log in" switch writes (the system's autostart folder by default). `place_file`: where the
        window's size and place are kept (window.json in the settings folder by default). `catalog`: every chat the
        Claude app keeps (the app's own records by default), or a catalog.CatalogWatch that reads it on a thread of
        its own. `open_chat(app_id)`: opens a chat in the Claude app (its
        link, by default). `chats_file`: where the folded projects are remembered (chats.json in the settings
        folder by default). `dictation_key()`, `dictation_recorder`: the key and the recorder of the console's own
        dictation (dictation_ui.py; the desktop's and the microphone's, by default). `scene_factory(leave, state,
        settings, background)`: makes the full screen's stage (scene.make_scene by default; tests give their own).
        `heard`: what Spokenly writes down (dictations.History; Spokenly's own history by default, none without a
        screen). `activity`: what tells what Claude does in each running chat (chat_status.ActivityWatch).
        `routines`: what reads the Claude app's routines (routines.RoutineWatch; the real ones, read on a thread of
        its own, for a window on a screen; none in tests unless they give one). The catalog is read on a thread of its
        own too for a window on a screen, and on the window's own in tests unless they give a watch."""
        super().__init__()
        self.folder = folder
        self.look = look if look is not None else config_folder() / LOOK_FILE
        self.reader = ChatReader(folder)
        self.catalog_watch = catalog if isinstance(catalog, CatalogWatch) else None
        if self.catalog_watch is None and QGuiApplication.platformName() != "offscreen":
            self.catalog_watch = CatalogWatch(catalog or AppCatalog(kept=config_folder() / RECORDS_FILE))
        self.catalog = self.catalog_watch.catalog if self.catalog_watch is not None else catalog or AppCatalog()
        if self.catalog_watch is not None:
            # Opens with its chats: what the last start read, and the newest of those that changed since, for a
            # moment only (all of them took 5.4 s, 2026-12-07); the rest on the watch's thread, a second later.
            self.catalog_watch.look(FIRST_LOOK_SECONDS)
            self.catalog_watch.start()
        self.open_chat = open_chat or (lambda app_id: open_link(chat_link(app_id)))
        self.chats_file = chats_file if chats_file is not None else config_folder() / CHATS_FILE
        self.folded = self._read_folded()
        # The chat clicked to go on air: its key, until when it may say so, and how ("open" in the app, or "air").
        self._opening: tuple[str, float, str] | None = None
        self.conversation: ConversationWindow | None = None
        self._quitting = False  # Quit, or the last window closed: closing really ends the console
        self._air_sequence = 0
        self._projects: list[Project] = []
        # Claude Mechanic's first message of a visit, on its way to the Mechanic chat: [text, until when, air asked].
        self._mechanic_greeting: list | None = None
        # What Claude does in each running chat (by the bridge's id), as last looked.
        self.activity = activity if activity is not None else ActivityWatch()
        self.doings: dict[str, Doing] = {}
        # Spokenly's dictations (dictations.py): the real history only for a window on a screen, so tests never act on
        # what the person says meanwhile.
        if heard is None and QGuiApplication.platformName() != "offscreen":
            heard = dictations.History()
        self.heard = heard
        self._unsent: list[tuple[dictations.Heard, float, float]] = []  # waiting to be looked at: (heard, from, until)
        self.lost: dictations.Lost | None = None
        # Words for Claude while no chat is on air: the chat put on air for them (its key), the words, until when it
        # may take, whether it was asked yet, and who is told how it goes (words, problem).
        self._for_claude: dict | None = None
        try:
            received.write_next(folder, [])  # files an earlier console left for a voice message: no one sees them
        except OSError:
            pass
        self.meters = meters
        self._shown: tuple | None = None
        self._rows_width = -1  # the chat list's width its rows were made for
        self.setWindowTitle(APP_NAME)
        self.resize(460, 940)

        root = QWidget()
        root.setObjectName("page-content")
        layout = QVBoxLayout(root)
        layout.setContentsMargins(PAGE_MARGIN, 16, PAGE_MARGIN, 14)
        layout.setSpacing(12)
        self.page_layout = layout
        self.compact = False
        self._above_usual: int | None = None  # pixels of the cards above the chat list in the usual room: fit_room()
        self._above_close: int | None = None  # and close together

        self.menu = QMenu(self)
        for text, keys, slot in (("Full screen", "F11", self.toggle_full_screen), (None, None, None),
                                 ("Settings…", "Ctrl+,", self.show_settings), ("Help", "F1", self.show_help),
                                 ("Set up…", "", self.show_setup), ("Welcome tour", "", self.show_welcome),
                                 (None, None, None),
                                 ("Quit", "Ctrl+Q", self.quit)):
            if text is None:
                self.menu.addSeparator()
                continue
            action = self.menu.addAction(text)
            action.setShortcut(QKeySequence(keys))
            action.triggered.connect(slot)
            self.addAction(action)  # the shortcut works while the menu is closed too
        title_row = QHBoxLayout()
        title = QLabel(APP_NAME)
        title.setObjectName("title")
        self.title = title
        title_row.addWidget(title, 1)
        full = QPushButton("⛶")
        full.setProperty("kind", "flat")
        full.setObjectName("titleButton")  # on the video in the light theme, with the title: white (theme.py)
        full.setFixedSize(36, 32)
        full.setToolTip("Full screen (F11): the video, and a bar with the voice heard; nothing to press. Esc "
                        "leaves it.")
        full.setCursor(Qt.CursorShape.PointingHandCursor)
        full.clicked.connect(self.toggle_full_screen)
        title_row.addWidget(full)
        title_row.addWidget(MenuButton(self.menu, "Settings and help"))
        layout.addLayout(title_row)
        self.scene = None  # the full screen's stage while it is up
        self._before_scene: QByteArray | None = None  # the console's size and place when the stage came up
        self.scene_state = SceneState()
        self.scene_file = config_folder() / SCENE_FILE
        self.bar = bar_choice(read_settings(self.scene_file))  # the voice's bar and its size, for the phone too
        self._scene_factory = scene_factory or make_scene
        self._on_air = False
        self._air_since: tuple[str, float] | None = None  # the chat on air, and since when this console has seen it so
        self._record: tuple[str, Path | None] | None = None  # that chat's own record, once found
        self._saying_seen: int | None = None  # the mouth's last sentence passed on to the stage (its number)
        self._saying_timer = QTimer(self)
        self._saying_timer.setInterval(SAYING_LOOK_MS)
        self._saying_timer.timeout.connect(self.pass_saying)
        self.settings: SettingsDialog | None = None
        self.help: HelpDialog | None = None
        self.welcome: WelcomeWindow | None = None
        self.setup: SetupWindow | None = None
        self.sampler = voice_choice.Sampler(folder)  # "Hear Claude", in Settings and the welcome

        self.link = link
        self.phone_card: PhoneCard | None = None
        self.phone_block = None
        if link is not None:
            self.phone_card = PhoneCard(link)
            self.phone_block = block(heading("Phone"), self.phone_card)

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.setSpacing(6)
        self.air_layout = card_layout
        pill_row = QHBoxLayout()
        self.air_pill = QLabel()
        self.air_pill.setProperty("pill", True)
        pill_row.addWidget(self.air_pill)
        pill_row.addStretch(1)
        card_layout.addLayout(pill_row)
        self.air_name = QLabel()
        self.air_name.setObjectName("big")
        self.air_name.setWordWrap(True)
        self.air_name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card_layout.addWidget(self.air_name)
        self.air_doing = QLabel()  # what Claude does in it now: thinking, working, or waiting for the person
        self.air_doing.setObjectName("doing")
        self.air_doing.setWordWrap(True)
        self.air_doing.hide()
        card_layout.addWidget(self.air_doing)
        self.air_folder = QLabel()
        self.air_folder.setObjectName("dim")
        self.air_folder.setWordWrap(True)
        self.air_folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card_layout.addWidget(self.air_folder)
        self.air_when = QLabel()
        self.air_when.setObjectName("caption")
        card_layout.addWidget(self.air_when)
        self.lost_box = LostBox(self)  # words typed where nothing took them, offered to Claude
        card_layout.addWidget(self.lost_box)
        self.air_block = block(heading("Chat on air"), card)

        voices = QFrame()
        voices.setObjectName("card")
        voices_layout = QGridLayout(voices)
        voices_layout.setContentsMargins(16, 12, 16, 12)
        self.voices_layout = voices_layout
        voices_layout.setHorizontalSpacing(12)
        voices_layout.setVerticalSpacing(8)
        voices_layout.setColumnStretch(1, 1)
        self.graphs: dict[str, LevelGraph] = {}
        for row, (voice, name, color) in enumerate(((PERSON, "You", "accent"), (CLAUDE, "Claude", "success"))):
            voices_layout.addWidget(QLabel(name), row, 0)
            self.graphs[voice] = LevelGraph(color)
            voices_layout.addWidget(self.graphs[voice], row, 1)
        self.voices_note = QLabel(NO_METERS_NOTE)  # only when the voices cannot be measured here
        self.voices_note.setObjectName("caption")
        self.voices_note.setWordWrap(True)
        self.voices_note.setVisible(meters is None)
        voices_layout.addWidget(self.voices_note, 2, 0, 1, 2)
        self.dictation = DictationControl(self, config_folder(), key_factory=dictation_key,
                                          recorder=dictation_recorder)
        self.dictation.woke.connect(self._wake_glow)  # the background lights up too
        try:
            voice_choice.settle(folder, self.dictation.settings["language"])  # the mouth speaks the person's language
        except OSError:
            pass
        voices_layout.addWidget(self.dictation.note, 3, 0, 1, 2)
        self.voices_block = block(heading("Voices"), voices)

        mixer = QFrame()
        mixer.setObjectName("card")
        mixer_grid = QGridLayout(mixer)
        mixer_grid.setContentsMargins(16, 12, 16, 12)
        self.mixer_grid = mixer_grid
        mixer_grid.setHorizontalSpacing(12)
        mixer_grid.setVerticalSpacing(10)
        mixer_grid.setColumnStretch(1, 1)
        # The wheel over a slider scrolls the page, as in Settings: scrolling past the mixer changed the voices' and the
        # system's microphone volume (seen 2026-11-27 in a test: Microphone 67 → 37 %). A click or the keys move one.
        self.wheel_guard = WheelGuard(self)
        self.voice_slider, self.voice_value = self._mixer_row(
            mixer_grid, 0, "Claude's voice", read_voice_percent(folder),
            "The volume of Claude's voice only. Every other sound stays as it is.")
        self.mixer_block = block(heading("Mixer"), mixer)
        self._volume_timer = QTimer(self)
        self._volume_timer.setSingleShot(True)
        self._volume_timer.setInterval(VOLUME_WRITE_MS)
        self._volume_timer.timeout.connect(self.save_volume)
        self.voice_slider.valueChanged.connect(self._volume_moved)

        self.sounds = sounds
        self.others_slider = self.others_value = self.mute_off = self.mute_on = self.mixer_problem = None
        if sounds is not None:
            self.others_slider, self.others_value = self._mixer_row(
                mixer_grid, 1, "Other sounds", read_others_percent(folder),
                "How loud other programs stay while Claude speaks on this computer, on their own volume slider's "
                "scale. 100 % leaves them as they are.")
            self._others_timer = QTimer(self)
            self._others_timer.setSingleShot(True)
            self._others_timer.setInterval(VOLUME_WRITE_MS)
            self._others_timer.timeout.connect(self.save_others)
            self.others_slider.valueChanged.connect(self._others_moved)
            mute_row, self.mute_off, self.mute_on = switch_row(
                self, "Mute other sounds while you dictate", read_mute_others(folder), self.save_mute,
                "While Spokenly records, other programs fall silent; each goes back as it was.", width=56)
            mixer_grid.addLayout(mute_row, 2, 0, 1, 3)
            self.mixer_problem = QLabel()  # only when a choice could not be saved
            self.mixer_problem.setObjectName("problem")
            self.mixer_problem.setWordWrap(True)
            self.mixer_problem.hide()
            mixer_grid.addWidget(self.mixer_problem, 3, 0, 1, 3)

        # The microphones the console listens with, each at its system volume (mic_volume.py): the dictation's, and
        # the wake word's while it is another one. Rows made by show_microphones().
        self.mic_rows: list[tuple[str, str, QLabel, QSlider, QLabel]] = []  # (role, name, label, slider, value)
        self._mic_writes: dict[str, int] = {}
        self._mic_timer = QTimer(self)
        self._mic_timer.setSingleShot(True)
        self._mic_timer.setInterval(VOLUME_WRITE_MS)
        self._mic_timer.timeout.connect(self.save_microphones)
        self._mic_look = QTimer(self)
        self._mic_look.setInterval(MIC_LOOK_MS)
        self._mic_look.timeout.connect(self.show_microphones)
        if mic_volume.available():
            self.show_microphones()
            self._mic_look.start()

        self.chat_list = QListWidget()
        self.chat_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.chat_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.chat_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.chat_list.setMinimumHeight(120)
        # A click is a press and a let-go in one place: dragging the window's edge over the list opens nothing.
        self._press: tuple | None = None  # the row pressed, where, and when
        self.chat_list.viewport().installEventFilter(self)
        self.empty = QLabel("No chats yet. Open a chat in the Claude app and it shows up here.")
        self.empty.setObjectName("dim")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.chats_block = block(heading("Chats"), (self.chat_list, 1), (self.empty, 1))

        # The Claude app's routines (routines.py): the card shows only when there are some.
        if routines is None and QGuiApplication.platformName() != "offscreen":
            routines = RoutineWatch()
            routines.start()
        self.routine_watch = routines
        routines_card = QFrame()
        routines_card.setObjectName("card")
        self.routines_layout = QVBoxLayout(routines_card)
        self.routines_layout.setContentsMargins(16, 10, 16, 10)
        self.routines_layout.setSpacing(2)
        self.routines_card = routines_card
        # Its heading folds it to one line, and opens it again (remembered; a short window starts with it folded).
        header = Clickable(self.toggle_routines)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(6)
        self.routines_arrow = QLabel("▾")
        self.routines_arrow.setObjectName("heading")
        header_layout.addWidget(self.routines_arrow)
        header_layout.addWidget(heading("Routines"))
        self.routines_note = Elided()
        self.routines_note.setObjectName("headingNote")
        header_layout.addWidget(self.routines_note, 1)
        self.routines_header = header
        self.routines_folded: bool | None = self._read_chats_file().get("routinesFolded")  # None: not chosen yet
        if not isinstance(self.routines_folded, bool):
            self.routines_folded = None
        self.routines_block = block(header, routines_card)
        self.routines_block.hide()
        self.routine_rows: list[RoutineRow] = []
        self._routines_shape: tuple | None = None

        self.reopener = reopener
        if reopener is not None:  # finds the chat on air in the records already read, never reading them here
            reopener.records = AppRecords(self.records)
        self.autostart_file = autostart_file or autostart.entry_file()
        # Pictures and tests (no screen) never write the real window's place unless given a file of their own.
        self.place_file = place_file if place_file is not None else config_folder() / PLACE_FILE
        self._keep_place = place_file is not None or QGuiApplication.platformName() != "offscreen"
        self._place_timer = QTimer(self)
        self._place_timer.setSingleShot(True)
        self._place_timer.setInterval(PLACE_WRITE_MS)
        self._place_timer.timeout.connect(self.save_place)

        self.columns = QHBoxLayout()
        self.columns.setSpacing(COLUMN_SPACING)
        layout.addLayout(self.columns, 1)
        self.column_count = 0
        self.arrange(columns_for(self.width()))

        # A short window scrolls instead of squeezing the cards into each other; the background stays where it is.
        scroll = QScrollArea()
        scroll.setObjectName("page")
        scroll.setWidget(root)
        self.page = root
        self.scroll = scroll
        self.wheel_guard.scroll = scroll
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        self.backdrop = Backdrop(read_background(self.look), seed=rain_seed)
        backdrop_layout = QVBoxLayout(self.backdrop)
        backdrop_layout.setContentsMargins(0, 0, 0, 0)
        backdrop_layout.addWidget(scroll)
        self.setCentralWidget(self.backdrop)
        self._glass(self.backdrop.shows_something)
        self._over_video()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(REFRESH_MS)
        self.graph_timer = QTimer(self)
        self.graph_timer.timeout.connect(self.move_graphs)
        if meters is not None:
            meters.start()
            self.graph_timer.start(GRAPH_MS)
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: self.refresh(force=True))
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: self.backdrop.restyle())
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: self._over_video())
        self.refresh()

    def set_background(self, kind: str) -> None:
        """The windows' background (backdrop.KINDS), the console's and the conversation's; remembered for the next
        start."""
        self.backdrop.set_kind(kind)
        if self.conversation is not None:
            self.conversation.set_background(self.backdrop.kind)
        self._glass(self.backdrop.shows_something)
        self._over_video()
        try:
            write_background(self.look, self.backdrop.kind)
        except OSError:
            pass  # only a convenience: the next start shows the plain colour

    def _backdrops(self) -> list[Backdrop]:
        """The console's background, and the conversation's once it has been opened."""
        return [self.backdrop] + ([self.conversation.backdrop] if self.conversation is not None else [])

    def _wake_glow(self) -> None:
        for backdrop in self._backdrops():
            backdrop.flash()
        self.scene_state.flash()

    def bar_chosen(self) -> None:
        """Another bar or size in Settings: the conversation window's bar and the phone's change at once."""
        self.bar = bar_choice(read_settings(self.scene_file))
        if self.conversation is not None:
            self.conversation.voice_bar.choose()
        self.refresh(force=True)

    def show_settings(self) -> SettingsDialog:
        if self.settings is None:
            self.settings = SettingsDialog(self)
        self.settings.update_view()
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()
        return self.settings

    def show_setup(self, after=None) -> SetupWindow:
        """The setup window (setup_window.py): by itself the first time the console opens, before the welcome tour
        (`after`), then from the ☰ menu."""
        if self.setup is None or not self.setup.isVisible():
            self.setup = SetupWindow(self, after=after)
        self.setup.show()
        self.setup.raise_()
        self.setup.activateWindow()
        return self.setup

    def show_welcome(self) -> WelcomeWindow:
        """The welcome tour (welcome.py): by itself the first time the console opens, then from the ☰ menu."""
        if self.welcome is None:
            self.welcome = WelcomeWindow(self, config_folder())
        self.welcome.show()
        self.welcome.raise_()
        self.welcome.activateWindow()
        return self.welcome

    def hear_claude(self) -> None:
        """One sentence in Claude's voice as chosen, at the mixer's volume (Settings and the welcome)."""
        problem = self.sampler.play(self.dictation.settings["language"])
        if problem:
            self.dictation.say(problem, problem=True)

    def running_chats(self) -> list[tuple[Project, Entry]]:
        """The chats running now, each with its project, as the list shows them: those that can go on air quietly."""
        return [(project, entry) for project in self._projects for entry in project.chats if entry.running]

    @staticmethod
    def key_of(entry: Entry) -> str | None:
        return chat_key(entry)

    def show_help(self) -> HelpDialog:
        if self.help is None:
            self.help = HelpDialog(self.folder, self)
        self.help.show()
        self.help.raise_()
        self.help.activateWindow()
        return self.help

    def arrange(self, count: int) -> None:
        """Puts the cards in `count` columns side by side. Narrow: one column, as the console always was, the routines
        under the chats. Two: the phone and the chats on the left, the sound and the routines on the right. Three:
        the phone and the routines, the chats, the sound (with no phone, two: the routines go under the sound)."""
        plans = {1: [[self.phone_block, self.air_block, self.voices_block, self.mixer_block, self.chats_block,
                      self.routines_block]],
                 2: [[self.phone_block, self.air_block, self.chats_block],
                     [self.voices_block, self.mixer_block, self.routines_block]],
                 3: [[self.phone_block, self.routines_block], [self.air_block, self.chats_block],
                     [self.voices_block, self.mixer_block]] if self.phone_block is not None else
                    [[self.air_block, self.chats_block], [self.voices_block, self.mixer_block, self.routines_block]]}
        plan = [blocks for blocks in ([b for b in column if b is not None] for column in plans[count]) if blocks]
        self.take_blocks()
        for blocks in plan:
            column = QVBoxLayout()
            column.setSpacing(6 if self.compact else 12)
            for piece in blocks:
                column.addWidget(piece, 1 if piece is self.chats_block else 0)
            if self.chats_block not in blocks:
                column.addStretch(1)  # the cards stay at the top
            self.columns.addLayout(column, 1)
        self.column_count = count

    def take_blocks(self) -> None:
        """Empties the columns: the cards stay where they are until they are put somewhere else (the columns again, or
        full screen's bars)."""
        while self.columns.count():
            column = self.columns.takeAt(0).layout()
            while column.count():
                column.takeAt(0)
            column.deleteLater()

    def bring_forward(self) -> None:
        """The console was started again while it runs: this window in front, or the stage while it is up (the console
        waits hidden behind it, and shown now it would be dealt into the stage's middle)."""
        if self.scene is not None:
            self.scene.requestActivate()
            return
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle_full_screen(self) -> None:
        if self.scene is not None:
            self.leave_scene()
        else:
            self.enter_scene()

    def enter_scene(self) -> None:
        """Full screen: the stage on this window's screen; the console waits hidden behind it, feeding it the voices
        and whether a chat is on air."""
        if self.scene is not None:
            return
        self.save_place()
        self._before_scene = self.saveGeometry()
        self.scene_state = SceneState()
        self.scene_state.on_air = self._on_air
        self.scene_state.routines = self.routine_watch.latest() if self.routine_watch is not None else None
        self.scene_state.save = lambda **changes: write_settings(self.scene_file, **changes)
        self.scene_state.answer = self.answer_from_stage
        self.tell_stage(on_air(self.reader.read()))
        screen = self.stage_screen() or self.screen()
        self.scene = self._scene_factory(self.leave_scene, self.scene_state, read_settings(self.scene_file),
                                         self.backdrop.kind)
        self.scene.open_on(screen)
        self.hide()
        # The backgrounds of the windows on its monitor rest: behind it, a video would hold the full screen back.
        stage_up(True, screen.geometry() if screen is not None else None)
        log.info("full screen: up; the console was %s, %d columns", self._shape(), self.column_count)
        said = read_saying(self.folder / SAYING_FILE)
        self._saying_seen = said[0] if said else None  # only what is said from now on
        self._saying_timer.start()

    def answer_from_stage(self, text: str) -> bool:
        """A choice clicked on the full screen: the person's answer to the chat on air, from this computer; taken back
        when no chat took it within the bridge's own limit, so it never arrives late."""
        request = self.leave_console_request({"kind": "message", "text": text})
        if request is None:
            return False
        QTimer.singleShot(int(INBOX_SECONDS * 1000), lambda: request.unlink(missing_ok=True))
        return True

    def stage_screen(self):
        """The monitor chosen for the full screen in Settings, while it is connected; else None."""
        return monitors.find(chosen_screen(read_settings(self.scene_file)), QGuiApplication.screens())

    def tell_stage(self, top: Chat | None) -> None:
        """The chat on air and what goes with it, for the full screen's instruments: its name and folder, since when
        it is on air, its own record (where they read what Claude does), the phone connected, the wake word."""
        if top is None:
            self._air_since = None
        elif self._air_since is None or self._air_since[0] != top.session_id:
            self._air_since = (top.session_id, time.time())
        if top is not None and (self._record is None or self._record[0] != top.session_id or self._record[1] is None):
            self._record = (top.session_id, transcript.find(top.session_id))
        phone = None
        if self.link is not None:
            connected = self.link.status().connected
            phone = connected[0] if connected else None
        state = self.scene_state
        state.claude = Claude(top.name if top is not None else None, top.folder if top is not None else None,
                              self._air_since[1] if self._air_since is not None else None, phone,
                              bool(self.dictation.wake.listening))
        state.record = self._record[1] if top is not None and self._record is not None else None

    def pass_saying(self) -> None:
        """A sentence the mouth started since the last look goes to the stage, for its subtitles, and to the phones
        whose full screen is open."""
        said = read_saying(self.folder / SAYING_FILE)
        if said is None or said[0] == self._saying_seen:
            return
        self._saying_seen = said[0]
        if self.scene is not None:
            self.scene.say(said[1], said[2])
        if self.link is not None:
            self.link.said(said[1], said[2])

    def leave_scene(self) -> None:
        """Back to the console, as it was: the size and place it had when the stage came up, whatever the desktop did
        with it while it was hidden (its columns with them)."""
        scene, self.scene = self.scene, None
        self._saying_timer.stop()
        if scene is not None:
            log.info("full screen: down; the console is %s, %d columns", self._shape(), self.column_count)
            scene.leave_desktop()  # before the console shows: else the desktop deals it into the stage's middle
            if self._before_scene is not None:
                self.restoreGeometry(self._before_scene)  # maximized too, if it was
                self._before_scene = None
            # First: the stage must never be the last window, or the console would end with it. Shown as restored:
            # not showNormal(), which would take a maximized console out of maximized.
            self.show()
            self.raise_()
            self.activateWindow()
            scene.shut()
            stage_up(False)
            if self.welcome is not None and self.welcome.in_scene:
                self.welcome.back_from_scene()  # the welcome's go at full screen is over
            log.info("full screen: the console back as %s, %d columns", self._shape(), self.column_count)
            QTimer.singleShot(1500, self, lambda: log.info("full screen: the console 1.5 s later: %s, %d columns",
                                                           self._shape(), self.column_count))

    def _shape(self) -> str:
        """The window's size, place and state, for the log."""
        g = self.geometry()
        state = [name for name, flag in (("hidden", not self.isVisible()), ("maximized", self.isMaximized()),
                                         ("minimized", self.isMinimized())) if flag]
        return f"{g.width()}×{g.height()} at {g.x()},{g.y()}" + (f" ({', '.join(state)})" if state else "")

    def list_height(self, chats_wanted: int = FIRST_CHATS) -> int:
        """How tall the chat list must be to show this many chats whole: the first ones listed now, with their
        projects' lines, and room for the rest at a usual chat's height. Never less than the list's own wish while it
        is shown (Qt's 192 pixels for any list): the page keeps it that tall by scrolling, so a window sized for less
        would scroll and go close together. Three chats are 191 pixels on Ubuntu but 166 on Windows, whose letters
        are smaller (measured 2026-11-27: the console opened close together there, showing seven)."""
        rows, chats = 0, 0
        for i in range(self.chat_list.count()):
            if chats >= chats_wanted:
                break
            item = self.chat_list.item(i)
            rows += item.sizeHint().height()
            chats += isinstance(self.chat_list.itemWidget(item), ChatRow)
        rows += (chats_wanted - chats) * CHAT_ROW_GUESS
        needed = rows + 2 * self.chat_list.frameWidth() + 4
        return needed if self.chat_list.isHidden() else max(needed, self.chat_list.sizeHint().height())

    def fit_room(self) -> None:
        """Closer together when the usual room would not show FIRST_CHATS chats whole without scrolling; the usual
        room again once it would. Measured on the window as laid out, and only while nothing scrolls (a scrolling
        page is as tall as its least, which says nothing of the room it needs): the room the cards above the list
        take in each state is noted, and a state found not to fit is not tried again at that height."""
        if not self.isVisible():
            return  # nothing laid out to measure yet
        self.page.layout().activate()  # laid out at the size it has now, before it is measured
        area = self.empty if self.chat_list.isHidden() else self.chat_list  # no chats yet: the line that says so
        scrolls = self.scroll.verticalScrollBar().maximum() > 0
        above = self.page.height() - area.height()
        wanted = self.list_height() - ROOM_SLACK  # a few pixels either way are no reason to change room
        if not self.compact:
            if not scrolls:
                self._above_usual = above
            elif self._above_usual is None or self._above_usual <= self.height() - wanted:
                self._above_usual = self.height() - wanted + 1  # at least this: the usual room did not fit here
            if self.height() < self._above_usual + wanted:
                self.set_compact(True)
            return
        if not scrolls:
            self._above_close = above
        usual = self._above_usual
        if usual is None and self._above_close is not None:
            usual = self._above_close + ROOM_SAVED_GUESS
        if usual is not None and self.height() >= usual + wanted:
            self.set_compact(False)

    def first_size(self, screen_height: int | None = None) -> QSize:
        """The size the console opens at the first time, before the person sized it: one narrow column, as tall as
        shows FIRST_CHATS chats whole, within nine tenths of the screen; closer together when the usual room needs
        more. Uses what fit_room noted of the window as shown. Three chats fit a 1080p screen, closer together
        (measured 2026-11-01: with every card the usual room needs about 1,030 pixels for them)."""
        if screen_height is None:
            screen = self.screen() or QGuiApplication.primaryScreen()
            screen_height = screen.availableGeometry().height() if screen is not None else 1000
        most = int(screen_height * 0.9)
        wanted = self.list_height() + ROOM_SLACK
        if self._above_usual is not None and self._above_usual + wanted <= most:
            return QSize(FIRST_WIDTH, self._above_usual + wanted)
        close = self._above_close if self._above_close is not None else self.page.height() - self.chat_list.height()
        # (the list's own least height while there are no chats: what it would take with them is in `wanted`)
        return QSize(FIRST_WIDTH, min(close + wanted, most))

    def fit_first_time(self, screen_height: int | None = None) -> None:
        """Opens at first_size(): nothing was remembered of the window yet. Called once the window is shown: it is
        laid out first at its width, as tall as the screen allows and in both rooms, so that both are measured."""
        if screen_height is None:
            screen = self.screen() or QGuiApplication.primaryScreen()
            screen_height = screen.availableGeometry().height() if screen is not None else 1000
        most = int(screen_height * 0.9)
        for compact in (True, False):
            self.set_compact(compact)
            self.resize(FIRST_WIDTH, most)
            for _ in range(3):
                QApplication.processEvents()  # laid out at that size; fit_room notes the room each state takes
            self.fit_room()
        self.resize(self.first_size(screen_height))

    def set_compact(self, on: bool) -> None:
        """A window too short for the usual room (fit_room) draws its cards closer together, with smaller titles
        and graphs, so that more fits before it scrolls; a tall one goes back to the usual room."""
        if on == self.compact:
            return
        self.compact = on
        gap = 6 if on else 12
        self.page_layout.setContentsMargins(12 if on else PAGE_MARGIN, 8 if on else 16, 12 if on else PAGE_MARGIN,
                                            8 if on else 14)
        self.page_layout.setSpacing(gap)
        for i in range(self.columns.count()):
            self.columns.itemAt(i).layout().setSpacing(gap)
        for piece in (self.phone_block, self.air_block, self.voices_block, self.mixer_block, self.chats_block,
                      self.routines_block):
            if piece is not None:
                piece.layout().setSpacing(4 if on else 12)
        self.routines_layout.setContentsMargins(*((12, 6, 12, 6) if on else (16, 10, 16, 10)))
        if self.routines_folded is None and self.routine_watch is not None:
            self._show_routines(time.time())  # folded or open with the room, until the person chooses
        self.air_layout.setContentsMargins(*((12, 8, 12, 8) if on else (16, 14, 16, 14)))
        self.air_layout.setSpacing(2 if on else 6)
        self.air_when.setVisible(not on)
        self.voices_layout.setContentsMargins(*((12, 6, 12, 6) if on else (16, 12, 16, 12)))
        self.voices_layout.setVerticalSpacing(4 if on else 8)
        for graph in self.graphs.values():
            graph.setMinimumHeight(30 if on else 44)
        self.mixer_grid.setContentsMargins(*((12, 6, 12, 6) if on else (16, 12, 16, 12)))
        self.mixer_grid.setVerticalSpacing(4 if on else 10)
        if self.phone_card is not None:
            self.phone_card.set_compact(on)
        self.title.setStyleSheet("font-size: 14pt;" if on else "")
        self.air_name.setStyleSheet("font-size: 15pt;" if on else "")

    def eventFilter(self, watched, event) -> bool:
        """The chat list's clicks: a press and a let-go on the same row, without moving between them. And its rows
        made as wide as the list whenever its width changes."""
        if watched is self.chat_list.viewport() and event.type() == QEvent.Type.Resize:
            QTimer.singleShot(0, self, self._fit_rows)
        if watched is self.chat_list.viewport() and event.type() in (QEvent.Type.MouseButtonPress,
                                                                      QEvent.Type.MouseButtonRelease):
            if event.button() == Qt.MouseButton.LeftButton:
                item = self.chat_list.itemAt(event.position().toPoint())
                where = event.globalPosition().toPoint()
                if event.type() == QEvent.Type.MouseButtonPress:
                    self._press = (item, where, time.monotonic())
                else:
                    pressed, self._press = self._press, None
                    if (pressed is not None and item is not None and pressed[0] is item
                            and (where - pressed[1]).manhattanLength() <= CLICK_TRAVEL
                            and time.monotonic() - pressed[2] <= CLICK_SECONDS):
                        self._clicked(item)
        return super().eventFilter(watched, event)

    def save_place(self) -> None:
        self._place_timer.stop()
        if self._keep_place:
            place.save(self, self.place_file)

    def keeps_place(self) -> bool:
        """Whether windows' places are written (never for pictures and tests without a file of their own)."""
        return self._keep_place

    # Closing: with the conversation window open, the console only hides and goes on working

    def show_again(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit(self) -> None:
        """Quit in the menu: ends the console, the conversation window with it."""
        self._quitting = True
        if self.conversation is not None and self.conversation.isVisible():
            self.conversation.close()
        self.close()

    def end(self) -> None:
        """Ends the console, hidden or not: the conversation window, the last one open, was closed."""
        self._quitting = True
        self.close()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self.isVisible():
            self._place_timer.start()

    @staticmethod
    def _glass(on: bool) -> None:
        app = QApplication.instance()
        if app is not None:
            theme.apply(app, glass=on)

    def _over_video(self) -> None:
        """In the light theme a video shows with no veil: the title and the headings on it turn white."""
        over_video(self.backdrop, self.backdrop.shows_video and not theme.is_dark())

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == event.Type.WindowStateChange:
            self.backdrop.sync()  # minimized: the background rests
            log.info("window: %s", self._shape())

    def _mixer_row(self, grid: QGridLayout, row: int, name: str, value: int, tip: str) -> tuple[QSlider, QLabel]:
        """A slider of the mixer, 0-100 %, with its name and its value; the wheel over it scrolls the page."""
        grid.addWidget(QLabel(name), row, 0)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # the wheel never gives it the keys either
        slider.installEventFilter(self.wheel_guard)
        slider.setRange(0, 100)
        slider.setSingleStep(1)
        slider.setPageStep(10)
        slider.setValue(value)
        slider.setToolTip(tip)
        grid.addWidget(slider, row, 1)
        shown = QLabel(f"{value} %")
        shown.setMinimumWidth(shown.fontMetrics().horizontalAdvance("100 %") + 6)
        shown.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(shown, row, 2)
        return slider, shown

    def microphones_in_use(self) -> list[tuple[str, str]]:
        """(role, PipeWire's name) of each microphone the console listens with: the dictation's (the default one unless
        another was chosen), and the wake word's while it listens on another one."""
        control = self.dictation
        default = None
        if control.settings["microphone"] is None or (control.wake_settings["on"] and control.wake_microphone() is None):
            default = mic_volume.default_microphone()
        talk = control.settings["microphone"] or default
        used = [("Microphone", talk)] if talk else []
        if control.wake_settings["on"]:
            listening = control.wake_microphone() or default
            if listening and listening != talk:
                used.append(("Wake word mic", listening))
        return used

    def show_microphones(self) -> None:
        """The microphones' rows in the mixer, as they are now: made again when the microphones changed, else their
        volumes read again, unless one is being moved."""
        if self._mic_look.isActive() and not self.isVisible():
            return
        used = self.microphones_in_use()
        if [(role, name) for role, name, *_ in self.mic_rows] != used:
            self._make_mic_rows(used)
        if any(slider.isSliderDown() for *_, slider, _ in self.mic_rows) or self._mic_writes:
            return
        try:
            nodes = list_nodes()
        except (OSError, subprocess.SubprocessError):
            nodes = []
        for _, name, _, slider, value in self.mic_rows:
            level = mic_volume.read_level(name, nodes=lambda: nodes)
            slider.blockSignals(True)
            slider.setEnabled(level is not None)
            slider.setValue(min(100, level.percent) if level is not None else 0)
            slider.blockSignals(False)
            value.setText("—" if level is None else "Muted" if level.muted else f"{level.percent} %")
            value.setToolTip("Not connected." if level is None else
                             "Muted in the system's sound settings." if level.muted else "")

    def _make_mic_rows(self, used: list[tuple[str, str]]) -> None:
        for _, _, label, slider, value in self.mic_rows:
            for widget in (label, slider, value):
                self.mixer_grid.removeWidget(widget)
                widget.deleteLater()
        names = {m.name: m.description for m in microphones()}
        self.mic_rows = []
        for row, (role, name) in enumerate(used, MIC_FIRST_ROW):
            device = names.get(name, name)
            slider, value = self._mixer_row(
                self.mixer_grid, row, role, 0,
                f"{device}: its own volume, the same as the system's sound settings show. "
                f"{'What you say to Claude.' if role == 'Microphone' else 'Where the console listens for the wake word.'}")
            label = self.mixer_grid.itemAtPosition(row, 0).widget()
            label.setToolTip(device)
            slider.valueChanged.connect(lambda percent, name=name, value=value: self._mic_moved(name, value, percent))
            self.mic_rows.append((role, name, label, slider, value))

    def _mic_moved(self, name: str, value: QLabel, percent: int) -> None:
        value.setText(f"{percent} %")
        value.setToolTip("")
        self._mic_writes[name] = percent
        if not self._mic_timer.isActive():
            self._mic_timer.start()

    def save_microphones(self) -> None:
        self._mic_timer.stop()
        writes, self._mic_writes = self._mic_writes, {}
        for name, percent in writes.items():
            if not mic_volume.write_level(name, percent):
                for _, row_name, _, _, value in self.mic_rows:
                    if row_name == name:
                        value.setText("Not set")
                        value.setToolTip("The microphone's volume could not be changed: is it still connected?")

    def _others_moved(self, value: int) -> None:
        self.others_value.setText(f"{value} %")
        self.others_value.setToolTip("")
        if not self._others_timer.isActive():
            self._others_timer.start()

    def save_others(self) -> None:
        self._others_timer.stop()
        try:
            write_mixer(self.folder, othersWhileClaude=self.others_slider.value())
        except OSError as error:
            self.others_value.setText("Not saved")
            self.others_value.setToolTip(f"The level could not be saved: {error}")

    def save_mute(self, on: bool) -> None:
        try:
            write_mixer(self.folder, muteOthersWhileTalking=on)
        except OSError as error:
            self.mixer_problem.setText(f"Not saved: {error}")
            self.mixer_problem.show()

    def _volume_moved(self, value: int) -> None:
        self.voice_value.setText(f"{value} %")
        self.voice_value.setToolTip("")
        if not self._volume_timer.isActive():
            self._volume_timer.start()

    def save_volume(self) -> None:
        self._volume_timer.stop()
        try:
            write_voice_percent(self.folder, self.voice_slider.value())
        except OSError as error:
            self.voice_value.setText("Not saved")
            self.voice_value.setToolTip(f"The volume could not be saved: {error}")

    def move_graphs(self) -> None:
        """Each graph takes one step: the loudest level measured since the last step, or silence. While Spokenly
        records with the microphone to itself, the person's graph marks the steps instead, and says so (Help tells
        why)."""
        recording = self.meters is not None and self.meters.person_state() == RECORDING
        steps: dict[str, tuple[float, str]] = {}  # each voice's level and colour, for the background's glow
        for voice, graph in self.graphs.items():
            values = self.meters.take(voice) if self.meters is not None else []
            if voice == PERSON and recording and not values:
                graph.push(MARK)
            else:
                graph.push(max(values) if values else 0.0)
            steps[voice] = (max(values) if values else 0.0, graph.color)
        for backdrop in self._backdrops():
            backdrop.step(steps)
        if self.conversation is not None and self.conversation.isVisible():
            self.conversation.voice_bar.step(steps)
        if self.scene is not None:
            self.scene_state.step(steps)
        if self.link is not None:  # a phone's full screen shows them too, and what is said here
            self.link.live(steps.get(CLAUDE, (0.0, ""))[0], steps.get(PERSON, (0.0, ""))[0])
            wanted = self.scene is not None or self.link.staged()
            if wanted and not self._saying_timer.isActive():
                said = read_saying(self.folder / SAYING_FILE)
                self._saying_seen = said[0] if said else None  # only what is said from now on
                self._saying_timer.start()
            elif not wanted and self._saying_timer.isActive():
                self._saying_timer.stop()
        self.graphs[PERSON].set_status("Dictating" if self.dictation.recording else "Recording" if recording else None)

    def closeEvent(self, event) -> None:
        if self.scene is not None:
            scene, self.scene = self.scene, None
            self._saying_timer.stop()
            scene.shut()
            stage_up(False)
        if not self._quitting and self.conversation is not None and self.conversation.isVisible():
            # Closed while the conversation is open: only hidden. The phone, the sounds and the air go on.
            self.save_place()
            event.ignore()
            self.hide()
            return
        if self.isVisible():
            self.save_place()
        if self._volume_timer.isActive():
            self.save_volume()
        if self.sounds is not None and self._others_timer.isActive():
            self.save_others()
        self.graph_timer.stop()
        self.timer.stop()
        if self.catalog_watch is not None:
            self.catalog_watch.stop()
        self.dictation.close()
        if self.meters is not None:
            self.meters.stop()
        if self.sounds is not None:
            self.sounds.release()  # every sound back as it was: nothing ducks them once the console is gone
        if self.phone_card is not None:
            self.phone_card.shutdown()
        super().closeEvent(event)

    def refresh(self, force: bool = False) -> None:
        if self.phone_card is not None:
            self.phone_card.update_view()
        chats = self.reader.read()
        top = on_air(chats)
        projects = group(self.records(), chats, top)
        voice = heard_from(self.folder)
        now = time.time()
        self.doings = self.activity.look([chat.session_id for chat in chats])
        if self.scene is not None:
            self.tell_stage(top)  # each second while the full screen is up: its instruments' chat
        if self._opening is not None and (time.monotonic() > self._opening[1] or any(
                e.on_air and chat_key(e) == self._opening[0] for p in projects for e in p.chats)):
            self._opening = None
        self._projects = projects
        self._show_routines(now)
        self.look_at_dictations(chats, top)
        self.deliver_for_claude()
        if self.reopener is not None:
            # Looking for the Claude app's processes reads every process's command line: every few seconds is enough.
            self._looks = getattr(self, "_looks", -1) + 1
            pids = claude_app_pids() if self._looks % APP_LOOK_EVERY == 0 else None
            self.reopener.look(top.session_id if top is not None else None, len(chats), pids)
            if self.settings is not None and self.settings.isVisible():
                self.settings.update_view()
        shown = (tuple(chats), top, tuple(projects), self.folded, self._opening, voice, theme.is_dark(),
                 time.strftime("%Y%m%d", time.localtime(now)), tuple(sorted(self.doings.items())), self.lost, self.bar)
        if shown == self._shown and not force:
            return
        self._shown = shown
        self._show_air(top, now)
        self.lost_box.show_lost(self.lost)
        self._show_list(projects, now)
        if self.conversation is not None and self.conversation.isVisible() and self.conversation.key is not None:
            self.follow_air(projects)
            self.conversation.set_entry(self.find(self.conversation.key))
        self.graphs[CLAUDE].set_status("On the phone" if voice == PHONE else None)
        if self.link is not None:
            self.link.set_sessions({key: e.bridge_id for p in projects for e in p.chats
                                    if e.bridge_id and (key := chat_key(e))})
            self.link.publish(phone_state(chats, top, voice, projects, self.doings, self.bar))
            self.greet_mechanic(projects)

    def records(self) -> list[Record]:
        """The Claude app's chat records: as its watch last read them, or read now (tests)."""
        if self.catalog_watch is None:
            return self.catalog.read()
        latest = self.catalog_watch.latest()
        return latest if latest is not None else []

    def _show_air(self, top: Chat | None, now: float) -> None:
        self._on_air = self.scene_state.on_air = top is not None
        if top is None:
            self.air_pill.setText("Nothing on air")
            self.air_pill.setProperty("state", "offline")
            self.air_name.setText("No chat is on air")
            self.air_folder.setText("Open a chat in the Claude app, or write or talk to one, and it goes on air.")
            self.air_folder.setVisible(True)
            self.air_when.setText("")
        else:
            self.air_pill.setText("On air")
            self.air_pill.setProperty("state", "online")
            self.air_name.setText(top.name)
            self.air_folder.setText(top.folder or "")
            self.air_folder.setVisible(bool(top.folder))
            self.air_when.setText(f"Last opened or written to at {when(top.last_used, now)}" if top.last_used else "")
        doing = self.doings.get(top.session_id) if top is not None else None
        self.air_doing.setText(chat_status.words(doing))
        self.air_doing.setProperty("state", doing.state if doing is not None else "")
        self.air_doing.setVisible(doing is not None)
        theme.refresh_widget_style(self.air_doing)
        theme.refresh_widget_style(self.air_pill)

    def _show_list(self, projects: list[Project], now: float) -> None:
        scrolled = self.chat_list.verticalScrollBar().value()  # a redraw keeps the list where the person left it
        self.chat_list.clear()
        width = self._rows_width = self.chat_list.viewport().width()
        for project in projects:
            folded = project.key in self.folded
            self._add_row(ProjectRow(project, folded), width)
            if not folded:
                for entry in project.chats:
                    self._add_row(ChatRow(entry, now, self.opening(entry), self.doing_of(entry)), width)
        self.chat_list.verticalScrollBar().setValue(scrolled)
        self.chat_list.setVisible(bool(projects))
        self.empty.setVisible(not projects)

    def _show_routines(self, now: float) -> None:
        """The routines as last read: their card, and the full screen's panel. The rows are made again only when what
        they say changes; their countdowns go on each second."""
        found = self.routine_watch.latest() if self.routine_watch is not None else None
        self.scene_state.routines = found
        found = found or []
        shape = (tuple((r.key, r.name, r.status, r.reason, r.attention, r.schedule, r.chat) for r in found),
                 self.compact, theme.is_dark())
        if shape != self._routines_shape:
            self._routines_shape = shape
            for row in self.routine_rows:
                self.routines_layout.removeWidget(row)
                row.deleteLater()
            self.routine_rows = [RoutineRow(r, now, self.compact, self.open_routine) for r in found]
            for row in self.routine_rows:
                self.routines_layout.addWidget(row)
        else:
            for row, routine in zip(self.routine_rows, found):
                row.update_state(routine, now)
        folded = self.routines_are_folded()
        self.routines_card.setVisible(not folded)
        self.routines_arrow.setText("▸" if folded else "▾")
        self.routines_note.set_full(routines_line(found, now) if folded else "")
        self.routines_header.setToolTip("Shows every routine." if folded else
                                        "Folds the routines to one line: the one that matters most.")
        self.routines_block.setVisible(bool(found))

    def routines_are_folded(self) -> bool:
        """Folded as the person left them; until they choose, folded while the window is short (its close room)."""
        return self.routines_folded if self.routines_folded is not None else self.compact

    def toggle_routines(self) -> None:
        """A click on the routines' heading: folded to one line, or open again; remembered for the next start."""
        self.routines_folded = not self.routines_are_folded()
        self._write_chats_file()
        self._show_routines(time.time())

    def open_routine(self, routine: Routine) -> None:
        """A click on a routine: its last run's chat, in the Claude app."""
        if routine.chat:
            log.info("routines: opening the last run of %s", routine.key)
            self.open_chat(routine.chat)

    def _fit_rows(self) -> None:
        """The rows as wide as the list is now. Rows made before the window had its size (at every start but the first,
        its size comes back after the window is made) kept the width of then: wider than the list, they had what
        they show at their right end cut off, the App tag and a project's count (seen 2026-12-07, and in 0.46.1)."""
        width = self.chat_list.viewport().width()
        if width == self._rows_width:
            return
        self._rows_width = width
        for i in range(self.chat_list.count()):
            item = self.chat_list.item(i)
            row = self.chat_list.itemWidget(item)
            if row is not None:
                item.setSizeHint(QSize(width, row.heightForWidth(width) if row.hasHeightForWidth() else
                                       row.sizeHint().height()))

    def _add_row(self, row: QWidget, width: int) -> None:
        item = QListWidgetItem()
        item.setSizeHint(QSize(width, row.heightForWidth(width) if row.hasHeightForWidth() else
                               row.sizeHint().height()))
        self.chat_list.addItem(item)
        self.chat_list.setItemWidget(item, row)

    def _clicked(self, item: QListWidgetItem) -> None:
        row = self.chat_list.itemWidget(item)
        if isinstance(row, ProjectRow):
            self.fold(row.project.key, row.project.key not in self.folded)
        elif isinstance(row, ChatRow) and row.clickable:
            self.open(row.entry)

    def open(self, entry: Entry) -> None:
        """A click on a chat: its conversation in the conversation window, and the chat on air."""
        key = chat_key(entry)
        if key is None:
            return
        if self.conversation is None:
            self.conversation = ConversationWindow(self)
        self.conversation.show_chat(entry, key)
        self.put_on_air(entry)

    def follow_air(self, projects: list[Project]) -> None:
        """The conversation window shows the chat on air: when the air moves to another chat (a dictation, a message,
        a tap in the phone's list), the window moves with it. Not while a click's chat is on its way to the air
        (put_on_air): the air is still the old chat then, and the window would turn back to it."""
        if self._opening is not None or self.conversation is None:
            return
        on_air = next((e for p in projects for e in p.chats if e.on_air), None)
        key = chat_key(on_air) if on_air is not None else None
        if on_air is None or key is None or key == self.conversation.key:
            return
        log.info("conversation: the air moved to %s: the window follows", on_air.title)
        self.conversation.show_chat(on_air, key, raise_window=False)

    def put_on_air(self, entry: Entry) -> None:
        """A running chat goes on air through the voice bridge, quietly: the Claude app stays as it is. The request
        says it comes from this computer, so Claude's voice stays on its speakers (the phone's own requests send it to
        the phone). One that is not running is opened in the Claude app, which puts it on air (it cannot run
        otherwise). Either way it says so until it is."""
        key = chat_key(entry)
        if entry.on_air or key is None or self.opening(entry):
            return
        if entry.running and entry.bridge_id:
            path = self.leave_console_request({"kind": "air", "chat": entry.bridge_id})
            if path is None:
                return
            # Not taken within the bridge's own limit: taken back, so it never acts on it late.
            QTimer.singleShot(int(INBOX_SECONDS * 1000), lambda: path.unlink(missing_ok=True))
            self._opening = (key, time.monotonic() + OPENING_SECONDS, "air")
        elif entry.app_id is not None:
            self.open_chat(entry.app_id)
            self._opening = (key, time.monotonic() + OPENING_SECONDS, "open")
        else:
            return
        self.refresh(force=True)

    def doing_of(self, entry: Entry | None) -> Doing | None:
        """What Claude does in this chat now, while it runs; None when it is not known."""
        if entry is None or not entry.running or not entry.bridge_id:
            return None
        return self.doings.get(entry.bridge_id)

    # Words for Claude: Spokenly's, the console's own dictation, the lost ones sent

    def look_at_dictations(self, chats: list[Chat], top: Chat | None) -> None:
        """Spokenly's dictations that reached no chat (dictations.py). The Claude mode's are sent to Claude, a chat put
        on air for them when none is; another mode's are offered to Claude for a few minutes (the chat on air's card
        and the conversation window) until a chat gets the person's words, and only for a person who talks to Claude
        through Spokenly (it has a Claude mode). A chat got the person's words when they last used it after these were
        written down (its bridge sets that as it takes them)."""
        clock = time.monotonic()
        # Taken out while they are dealt with: putting a chat on air for one draws the window again, which looks here
        # again, and must not find it still waiting (it would be sent twice).
        pending, self._unsent = self._unsent, []
        if self.heard is not None:
            for heard in self.heard.new():
                if heard.for_claude:
                    pending.append((heard, clock + UNSENT_LOOK, clock + UNSENT_LAST))
                elif self.heard.mode is not None:
                    pending.append((heard, clock + LOST_LOOK, clock + LOST_LOOK))

        def reached(moment: float) -> bool:
            return any(chat.last_used >= moment - 1.0 for chat in chats)

        waiting = []
        for heard, first, last in pending:
            if reached(heard.moment):
                continue
            if clock < first or (heard.for_claude and top is not None and clock < last):
                waiting.append((heard, first, last))
            elif heard.for_claude:
                if top is not None and said_in(top, heard):
                    log.info("dictations: Spokenly's Claude mode reached the chat on air (its transcript has it)")
                    continue
                log.info("dictations: Spokenly's Claude mode reached no chat (%s on air): the console sends it",
                         "one" if top is not None else "none")
                self.pass_on(heard.text)
            else:
                log.info("dictations: words of another mode reached no chat: offered to Claude")
                self.lost = dictations.Lost(heard.text, heard.moment, self.heard.keys if self.heard else None,
                                            clock + LOST_SHOWN)
        self._unsent = waiting + self._unsent
        if self.lost is not None and (clock > self.lost.until or reached(self.lost.moment)):
            self.lost = None

    def send_lost(self) -> None:
        """Send to Claude, for the words Spokenly typed where nothing took them."""
        lost, self.lost = self.lost, None
        if lost is not None:
            self.pass_on(lost.text)
        self.refresh(force=True)

    def pass_on(self, text: str) -> None:
        """Words for Claude, the dictation's line under the voices saying how it goes."""
        outcome = self.send_to_claude(text, self.dictation.say)
        if outcome == "sent":
            self.dictation.say(f"Sent: “{short(text)}”")
        elif outcome == "failed":
            QGuiApplication.clipboard().setText(text)
            self.dictation.say("The console could not pass it on. The words are on the clipboard.", problem=True)

    def dismiss_lost(self) -> None:
        self.lost = None
        self.refresh(force=True)

    def send_to_claude(self, text: str, said=None) -> str:
        """Words for Claude from this computer (the console's own dictation, Spokenly's Claude mode, lost words sent),
        to the chat on air. With none on air a chat goes on air first, the one used last that runs, else the last one
        on air, opened in the Claude app (which starts it if it must), and the words follow once it is: the person's
        rule, these keys are for Claude wherever the chat is and with none open (2026-11-04). `said(words, problem,
        keep)` is told how it goes. Returns "sent", "waiting" (for a chat to come on air) or "failed"."""
        waiting = self._for_claude
        if waiting is not None:
            waiting["texts"].append(text)
            return "waiting"
        if on_air(self.reader.read()) is None:
            target = self.chat_to_wake()
            if target is not None:
                log.info("words for Claude with no chat on air: putting %s on air for them", target.title)
                self._for_claude = {"key": chat_key(target), "texts": [text], "asked": False, "said": said,
                                    "until": time.monotonic() + WAKE_CHAT_SECONDS}
                if said is not None:
                    said(f"No chat was on air: putting “{target.title}” on air for your words…", False, True)
                self.deliver_for_claude()
                return "waiting"
        return "sent" if self._send_words(text, said) else "failed"

    def chat_to_wake(self) -> Entry | None:
        """The chat to put on air for words with none on air: the one used last that runs; else the last one on air
        (as the reopener keeps it); else the one used last that the Claude app can open."""
        entries = [entry for project in self._projects for entry in project.chats]
        running = [entry for entry in entries if entry.running and entry.bridge_id]
        if running:
            return max(running, key=lambda entry: entry.last_used)
        openable = [entry for entry in entries if entry.app_id is not None]
        last = self.reopener.last if self.reopener is not None else None
        kept = next((entry for entry in openable if last is not None and entry.app_id == last.app_id), None)
        return kept or max(openable, key=lambda entry: entry.last_used, default=None)

    def deliver_for_claude(self) -> None:
        """Words waiting for a chat put on air for them: sent once it is; given up after WAKE_CHAT_SECONDS, the words
        put on the clipboard."""
        waiting = self._for_claude
        if waiting is None:
            return
        entry = self.find(waiting["key"])
        said = waiting["said"]
        if entry is not None and entry.on_air:
            self._for_claude = None
            sent = [text for text in waiting["texts"] if self._send_words(text, said)]
            if said is not None and sent:
                said(f"Sent to “{entry.title}”: “{short(sent[-1])}”", False, False)
            return
        if entry is None or time.monotonic() > waiting["until"]:
            self._for_claude = None
            log.warning("words for Claude: no chat came on air for them")
            QGuiApplication.clipboard().setText("\n\n".join(waiting["texts"]))
            if said is not None:
                said("No chat came on air for your words. They are on the clipboard.", True, False)
            return
        if not waiting["asked"]:
            waiting["asked"] = True
            self.put_on_air(entry)

    def _send_words(self, text: str, said=None) -> bool:
        """Leaves the words for the chat on air; taken back when no chat took them within the bridge's own limit, so
        they never arrive late, and put on the clipboard."""
        request = self.leave_console_request({"kind": "message", "text": text})
        if request is None:
            return False
        QTimer.singleShot(int(INBOX_SECONDS * 1000), lambda: self._words_not_taken(request, text, said))
        return True

    @staticmethod
    def _words_not_taken(request: Path, text: str, said=None) -> None:
        try:
            request.unlink()
        except FileNotFoundError:
            return  # a chat took them
        except OSError:
            pass
        QGuiApplication.clipboard().setText(text)
        if said is not None:
            said("No chat took it: is one on air, and the Claude app running? The words are on the clipboard.", True,
                 False)

    def greet_mechanic(self, projects: list[Project]) -> None:
        """A visit of Claude Mechanic began (mechanic.py): its chat, the latest in the Claude Mechanic folder, goes on
        air (opened in the Claude app when it is not running), then gets the visit's first message. Like the phone's
        own requests, these say nothing of where they come from: Claude's voice goes to the phone, where the person is.
        No Mechanic chat: nothing to greet (the phone says how to make one)."""
        greeting = self.link.mechanic.take_greeting()
        if greeting is not None:
            self._mechanic_greeting = [greeting, time.monotonic() + MECHANIC_GREETING_SECONDS, False]
        waiting = self._mechanic_greeting
        if waiting is None:
            return
        home = self.link.mechanic.home
        entry = next((e for p in projects if p.folder and Path(p.folder) == home for e in p.chats), None)
        if entry is None or time.monotonic() > waiting[1]:
            self._mechanic_greeting = None
            return
        if entry.on_air:
            path = self._leave_for_mechanic({"kind": "message", "text": waiting[0]})
            if path is not None:
                QTimer.singleShot(int(INBOX_SECONDS * 1000), lambda: path.unlink(missing_ok=True))
            self._mechanic_greeting = None
        elif not waiting[2]:
            waiting[2] = True
            if entry.running and entry.bridge_id:
                path = self._leave_for_mechanic({"kind": "air", "chat": entry.bridge_id})
                if path is not None:
                    QTimer.singleShot(int(INBOX_SECONDS * 1000), lambda: path.unlink(missing_ok=True))
            elif entry.app_id is not None:
                self.open_chat(entry.app_id)

    def _leave_for_mechanic(self, request: dict) -> Path | None:
        self._air_sequence += 1
        try:
            return leave_request(self.folder / "inbox", request, self._air_sequence, "-mechanic")
        except OSError:
            return None

    def leave_console_request(self, request: dict) -> Path | None:
        """Leaves a request of this console's own for the chats, in the voice bridge's inbox: it says it comes from
        this computer, so Claude's voice stays on its speakers. None when it could not be left."""
        self._air_sequence += 1
        try:
            return leave_request(self.folder / "inbox", {**request, "from": COMPUTER}, self._air_sequence, "-console")
        except OSError:
            return None

    def opening(self, entry: Entry) -> str | None:
        """"open" or "air" while this chat is on its way to the air after a click; else None."""
        if self._opening is None or entry.on_air or self._opening[0] != chat_key(entry):
            return None
        return self._opening[2]

    def find(self, key: str) -> Entry | None:
        return next((e for p in self._projects for e in p.chats if chat_key(e) == key), None)

    def fold(self, key: str, folded: bool) -> None:
        """Folds a project (only its line shows) or opens it again; remembered for the next start."""
        self.folded = self.folded | {key} if folded else self.folded - {key}
        self._write_chats_file()
        self.refresh(force=True)

    def _write_chats_file(self) -> None:
        """What is folded, kept for the next start: the projects, and the routines once the person chose."""
        data = {"folded": sorted(self.folded)}
        if getattr(self, "routines_folded", None) is not None:
            data["routinesFolded"] = self.routines_folded
        try:
            self.chats_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.chats_file.with_name(self.chats_file.name + ".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            temporary.replace(self.chats_file)
        except OSError:
            pass  # only a convenience: it opens as before next time

    def _read_chats_file(self) -> dict:
        try:
            data = json.loads(self.chats_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _read_folded(self) -> frozenset[str]:
        folded = self._read_chats_file().get("folded")
        return frozenset(f for f in folded if isinstance(f, str)) if isinstance(folded, list) else frozenset()

    def rows(self) -> list[ChatRow]:
        """The chats shown, in order (not the projects' lines)."""
        return [row for row in self._widgets() if isinstance(row, ChatRow)]

    def project_rows(self) -> list[ProjectRow]:
        return [row for row in self._widgets() if isinstance(row, ProjectRow)]

    def _widgets(self) -> list[QWidget]:
        return [self.chat_list.itemWidget(self.chat_list.item(i)) for i in range(self.chat_list.count())]

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._press = None  # the window's edge is being dragged: no click on the list comes of it
        count = columns_for(event.size().width())
        if count != self.column_count:
            if self.column_count:
                log.info("columns: %d → %d at %d pixels wide (%s, full screen %s)", self.column_count, count,
                         event.size().width(), "shown" if self.isVisible() else "hidden",
                         "up" if self.scene is not None else "down")
            self.arrange(count)
            QTimer.singleShot(0, self, lambda: self.refresh(force=True))  # once the columns have their width
        if self._shown is not None:  # the rows' heights depend on the width: wrapped names take two lines
            self.refresh(force=True)
        self.fit_room()
        QTimer.singleShot(0, self, self.fit_room)  # again once laid out at the new size
        if self.isVisible():
            self._place_timer.start()


def phone_state(chats: list[Chat], top: Chat | None, voice: str, projects: list[Project] = (),
                doings: dict[str, Doing] | None = None, bar: tuple[str, str] = ("3", "medium")) -> dict:
    """What a connected phone is told: the chat on air, where Claude's voice is heard now ("phone" or "computer"), the
    running chats ("chats", as phone apps before 0.7.0 list them), and every chat by project, as the window shows
    them ("projects": a chat's "id" is the bridge's while it runs, "app" the Claude app's, which opens it, and "key"
    what its conversation is watched by; "place" where it runs, "app" or "terminal"; "doing", while it runs, what
    Claude does in it: its "state" and the "words" for people); and the voice's "bar" chosen in Settings, its
    "number" (scene.BARS) and its "size", for the bar under a conversation)."""
    doings = doings or {}

    def doing(entry: Entry) -> dict | None:
        found = doings.get(entry.bridge_id) if entry.running and entry.bridge_id else None
        return {"state": found.state, "words": chat_status.words(found)} if found is not None else None

    return {"onAir": top.session_id if top is not None else None, "voice": voice,
            "chats": [{"id": chat.session_id, "title": chat.name,
                       "folder": Path(chat.folder).name if chat.folder else "",
                       "onAir": chat is top, "lastUsed": chat.last_used} for chat in chats],
            "projects": [{"name": project.name, "hint": project.hint,
                          "chats": [{"key": chat_key(entry), "id": entry.bridge_id if entry.running else None,
                                     "app": entry.app_id, "title": entry.title, "running": entry.running,
                                     "onAir": entry.on_air, "lastUsed": entry.last_used, "place": entry.place,
                                     "doing": doing(entry)} for entry in project.chats]}
                         for project in projects],
            "bar": {"number": bar[0], "size": bar[1]}}


def said_in(chat: Chat, heard) -> bool:
    """Whether the chat's transcript has these words of the person's, from when Spokenly wrote them down on: a bridge
    that does not tell it took them (0.12.1 and before) took them all the same (2026-11-04: three voice messages sent
    twice, the second time by the console)."""
    path = transcript.find(chat.session_id)
    if path is None:
        return False
    try:
        said = transcript.Transcript(path).last(SAID_LOOK)
    except OSError:
        return False
    words = " ".join(heard.text.split())
    return any(m.who == "you" and m.at >= heard.moment - 2.0 and " ".join(m.text.split()) == words for m in said)


def chat_key(entry: Entry) -> str | None:
    """What the phone calls a chat by, to show its conversation: the Claude app's id, or a running chat's own."""
    return entry.app_id or entry.bridge_id
