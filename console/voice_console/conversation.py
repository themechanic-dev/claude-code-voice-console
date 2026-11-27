"""The conversation window: one chat's conversation, to read beside the console or alone once the console is closed —
what the person said on the right, Claude's answers on the left, with the pictures and files Claude sent and the
pictures and files the person sent. Nothing is written or said from here: the person talks by voice, as always. It
follows the chat as it goes on (a look a second at what was added to its transcript), and keeps its own size and place.

Files for Claude come in here: dropped on the window, pasted (Ctrl+V: files copied in the file manager, or a picture,
such as a screenshot), or picked with Attach. They wait in a tray at the bottom and go with the next voice message to
this chat while it is on air (received.py lists them for the voice bridge), or at once with Send now. A pasted picture
is kept in the Received folder first.

A right-click on a picture or file saves a copy of it elsewhere (Save as…) or shows it in its folder.

Claude's questions with choices (transcript.py) show their choices as buttons, as the Claude app does: a click sends that
choice to the chat as the person's answer, from this computer (a chat not on air is put on air first, and the answer
goes once it is). Only the newest question the person has not answered yet takes a click. A question with several
answers, or several questions, takes its picks and then Send.

A click on a chat in the console shows it here; the window is one, and shows the chat clicked last. The console's
background (backdrop.py) lies behind it too, the same one, in high definition where it can be (hd_video.py). Its words, messages and pictures grow with the window's width, up to
twice their size, and Ctrl with the mouse wheel or with + and − sizes them further; that is remembered.

The messages have no frame: their words lie on the background itself, each with a soft halo of the opposite shade
around its letters (halo), dark around light words, light around dark ones, so they read over the video's bright parts
as over its dark ones. Who said what shows by the side: the person's on the right, Claude's on the left.

Under the messages, the full screen's bar (VoiceBar: the one chosen in Settings, at the size chosen there) draws the
voice heard now, the person's in blue or Claude's in green, as on the full screen. Beside the chat's name, whether it
runs in the Claude app or in a terminal, as the console's list says."""

from __future__ import annotations

import html
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QGuiApplication, QImage, QKeySequence, QPainter, QPixmap,
                           QShortcut)
from PySide6.QtWidgets import (QDialog, QFileDialog, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QMenu,
                               QMessageBox, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from voice_console import APP_NAME, chat_status, place, pictures, received, scene, theme, transcript
from voice_console.phone import INBOX_SECONDS
from voice_console.catalog import Entry
from voice_console import hd_video
from voice_console.backdrop import Backdrop
from voice_console.scene import read_settings
from voice_console.widgets import over_video, when

if TYPE_CHECKING:
    from voice_console.window import MainWindow

FOLLOW_MS = 1000
KEEP = 200  # messages shown at most; older ones go as new ones come
THUMBNAIL = 360  # the widest a picture is shown in a message
PLACE_KEY = "conversation"  # its size and place, in the same file as the console's
ZOOM_KEY = "conversationZoom"  # and the size the person chose with Ctrl
BASE_WIDTH = 560  # at this width and narrower, everything is at its usual size
MOST_BY_WIDTH = 2.0  # the width makes it at most twice as large
ZOOM_STEP = 0.1
ZOOM_RANGE = (0.6, 2.5)  # what Ctrl may choose, times the usual size
FONT_PT, CAPTION_PT = 10.5, 9.0  # the stylesheet's sizes
TRAY_THUMBNAIL = 40  # a waiting picture's side in the tray
SLOW_SECONDS = 1.0  # showing a chat or a look for new messages that takes longer is written in the log
ANSWER_WAIT_SECONDS = 15.0  # an answer to a chat put on air for it waits this long for the chat to be on air
ONE_ROW_LETTERS = 48  # choices whose names are this long together, and no more than three, go in one row
HALO_BLUR = 8  # how far a message's halo spreads around its letters, in pixels
HALO = {True: QColor(0, 0, 0, 235), False: QColor(255, 255, 255, 230)}  # around light words, around dark ones
BAR_ROOM = (1280, 720)  # a window smaller than this draws the voice bar as if it were this large, within its width
BAR_MARGIN = 16  # the least between the voice bar and the window's sides
PLATE = QColor(0, 0, 0, 170)  # behind the voice bar where nothing dark is (the light theme with no video)

log = logging.getLogger(__name__)


def to_html(text: str) -> str:
    """The little markdown Claude writes, as Qt rich text: paragraphs, lists, headings, **bold**, `code`, code blocks;
    links show their words. Everything else is escaped."""
    out: list[str] = []
    for index, part in enumerate(re.split(r"^```[^\n]*\n?", text, flags=re.MULTILINE)):
        if index % 2 == 1:
            out.append(f"<pre>{html.escape(part.rstrip(chr(10)))}</pre>")
            continue
        listing = None
        for line in part.split("\n"):
            bullet = re.match(r"^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$", line)
            if bullet:
                kind = "ol" if bullet.group(1) else "ul"
                if listing != kind:
                    if listing:
                        out.append(f"</{listing}>")
                    out.append(f"<{kind}>")
                    listing = kind
                out.append(f"<li>{_inline(bullet.group(2))}</li>")
                continue
            if listing:
                out.append(f"</{listing}>")
                listing = None
            if not line.strip():
                continue
            heading = re.match(r"^#{1,6}\s+(.*)$", line)
            out.append(f"<p><b>{_inline(heading.group(1))}</b></p>" if heading else f"<p>{_inline(line)}</p>")
        if listing:
            out.append(f"</{listing}>")
    return "".join(out)


def _inline(text: str) -> str:
    pieces, last = [], 0
    for found in re.finditer(r"\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\([^)]*\)", text):
        pieces.append(html.escape(text[last:found.start()]))
        if found.group(1) is not None:
            pieces.append(f"<b>{html.escape(found.group(1))}</b>")
        elif found.group(2) is not None:
            pieces.append(f"<code>{html.escape(found.group(2))}</code>")
        else:
            pieces.append(html.escape(found.group(3)))
        last = found.end()
    pieces.append(html.escape(text[last:]))
    return "".join(pieces)


def open_file(path: str) -> None:
    """Opens a file with the computer's own app for it."""
    QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def show_in_folder(path: str) -> None:
    """Shows a file in the computer's file manager, picked out in its folder where the file manager can do that."""
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        return
    try:
        from PySide6.QtDBus import QDBusConnection, QDBusInterface
        manager = QDBusInterface("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                                 "org.freedesktop.FileManager1", QDBusConnection.sessionBus())
        if manager.isValid() and not manager.call("ShowItems", [QUrl.fromLocalFile(path).toString()], "").errorName():
            return
    except ImportError:
        pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))  # the folder, at least


def save_copy(attachment: transcript.Attachment, parent: QWidget) -> Path | None:
    """Save as…: a copy of a picture or file where the person chooses (their Downloads folder first)."""
    name, _ = attachment.whole()
    downloads = Path.home() / "Downloads"
    start = (downloads if downloads.is_dir() else Path.home()) / name
    chosen, _ = QFileDialog.getSaveFileName(parent, f"Save as — {APP_NAME}", str(start))
    if not chosen:
        return None
    try:
        if attachment.data is not None:
            Path(chosen).write_bytes(attachment.data)
        else:
            shutil.copyfile(attachment.path, chosen)
    except OSError as error:
        QMessageBox.warning(parent, APP_NAME, f"It could not be saved there: {error.strerror or error}")
        return None
    return Path(chosen)


def attachment_menu(attachment: transcript.Attachment, parent: QWidget) -> QMenu:
    """What a right-click on a picture or file offers: Open, Save as…, Show in folder (a pasted picture, which is in
    the transcript only, can only be saved)."""
    menu = QMenu(parent)
    if attachment.path is not None:
        menu.addAction("Open", lambda: open_file(attachment.path))
    menu.addAction("Save as…", lambda: save_copy(attachment, parent))
    if attachment.path is not None:
        menu.addAction("Show in folder", lambda: show_in_folder(attachment.path))
    return menu


class PictureView(QDialog):
    """A picture as large as the screen allows; a click or Esc closes it."""

    def __init__(self, image, name: str, parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle(f"{name} — {APP_NAME}")
        screen = (parent.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        shown = pictures.fit(image, int(min(screen.width(), screen.height()) * 0.9))
        label = QLabel()
        label.setPixmap(QPixmap.fromImage(shown))
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(label)
        self.resize(shown.width(), shown.height())

    def mousePressEvent(self, event) -> None:
        self.accept()


class PictureLabel(QLabel):
    clicked = Signal()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


def halo(label: QLabel, light_words: bool) -> QLabel:
    """A soft halo of the opposite shade around a label's letters, which keeps them readable on any background."""
    glow = QGraphicsDropShadowEffect(label)
    glow.setBlurRadius(HALO_BLUR)
    glow.setOffset(0, 0)
    glow.setColor(HALO[light_words])
    label.setGraphicsEffect(glow)
    return label


class ChoiceBox(QWidget):
    """A message's questions, each with its choices as buttons. One question with one answer is sent at the click;
    otherwise the picks wait for Send. `answer(text)` sends it."""

    def __init__(self, choices: tuple[transcript.Choice, ...], answer, light_words: bool = True):
        super().__init__()
        self.setObjectName("messages-content")  # see-through, inside its bubble
        self.choices = choices
        self.answer = answer
        self.at_once = len(choices) == 1 and not choices[0].many
        self.buttons: list[list[QPushButton]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        for choice in choices:
            question = QLabel(to_html(choice.question))
            question.setTextFormat(Qt.TextFormat.RichText)
            question.setWordWrap(True)
            question.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(halo(question, light_words))
            one_row = len(choice.options) <= 3 and sum(len(o) for o in choice.options) <= ONE_ROW_LETTERS
            rows = QHBoxLayout() if one_row else QVBoxLayout()
            rows.setSpacing(6)
            buttons = []
            for option in choice.options:
                button = QPushButton(option)
                button.setObjectName("choice")
                button.setCheckable(True)
                button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                button.setToolTip("Sends this answer to the chat." if self.at_once else
                                  "Picks it; Send sends your picks.")
                button.clicked.connect(lambda _checked=False, b=button, c=choice: self._picked(b, c))
                rows.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
                buttons.append(button)
            if one_row:
                rows.addStretch(1)
            self.buttons.append(buttons)
            layout.addLayout(rows)
        self.send = QPushButton("Send")
        self.send.setToolTip("Sends your picks to the chat.")
        self.send.clicked.connect(self._send)
        self.send.setVisible(not self.at_once)
        self.send.setEnabled(False)
        layout.addWidget(self.send, 0, Qt.AlignmentFlag.AlignLeft)
        self.note = QLabel()
        self.note.setObjectName("caption")
        self.note.setWordWrap(True)
        self.note.hide()
        layout.addWidget(halo(self.note, light_words))

    def picks(self) -> list[list[str]]:
        return [[b.text() for b in buttons if b.isChecked()] for buttons in self.buttons]

    def _picked(self, button: QPushButton, choice: transcript.Choice) -> None:
        if self.at_once:
            self.answer(button.text())
            return
        if not choice.many and button.isChecked():  # one answer to this question: the others are let go
            for other in self.buttons[self.choices.index(choice)]:
                if other is not button:
                    other.setChecked(False)
        self.send.setEnabled(all(self.picks()))

    def _send(self) -> None:
        if all(self.picks()):
            self.answer(transcript.answer_text(self.choices, self.picks()))

    def set_live(self, live: bool, why: str = "") -> None:
        """Whether it takes a click now; why not, when it is the newest question and still cannot."""
        for buttons in self.buttons:
            for button in buttons:
                button.setEnabled(live)
        self.send.setEnabled(live and all(self.picks()))
        self.note.setText(why)
        self.note.setVisible(bool(why))

    def mark(self, text: str) -> None:
        """The answer that went: its buttons stay checked, the rest let go."""
        for buttons in self.buttons:
            for button in buttons:
                if self.at_once:
                    button.setChecked(button.text() == text)


class Bubble(QFrame):
    """One message: its words, its pictures (a click shows one large) and files (a click opens one), Claude's questions
    with their choices, and when."""

    def __init__(self, message: transcript.Message, viewer, thumbnail: int = THUMBNAIL, answer=None,
                 light_words: bool = True):
        super().__init__()
        self.message = message
        self.thumbnail = thumbnail
        self.light_words = light_words
        self.choice_box: ChoiceBox | None = None
        self.setObjectName("bubble-you" if message.who == "you" else "bubble-claude")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(6)
        if message.text:
            words = QLabel(to_html(message.text))
            words.setTextFormat(Qt.TextFormat.RichText)
            words.setWordWrap(True)
            words.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(halo(words, light_words))
        for attachment in message.attachments:
            layout.addWidget(self._attachment(attachment, viewer))
        if message.choices:
            self.choice_box = ChoiceBox(message.choices, lambda text: answer and answer(self, text), light_words)
            layout.addWidget(self.choice_box)
        if message.at:
            moment = QLabel(when(message.at))
            moment.setObjectName("caption")
            layout.addWidget(halo(moment, light_words))

    def _attachment(self, attachment: transcript.Attachment, viewer) -> QWidget:
        image = pictures.load(attachment) if attachment.picture else None
        if image is not None:
            label = PictureLabel()
            label.setPixmap(QPixmap.fromImage(pictures.fit(image, self.thumbnail)))
            label.setCursor(Qt.CursorShape.PointingHandCursor)
            label.setToolTip(f"{attachment.name}: click to see it large, right-click to save a copy")
            label.clicked.connect(lambda: viewer(image, attachment.name))
            self._with_menu(label, attachment)
            return label
        if attachment.missing:
            gone = QLabel(f"{attachment.name}: not on this computer any more")
            gone.setObjectName("caption")
            return halo(gone, self.light_words)
        button = QPushButton(f"📄  {attachment.name}")
        button.setObjectName("file")
        button.setToolTip(f"{attachment.path}\nOpens it with the computer's own app for it. Right-click to save a "
                          "copy or show it in its folder.")
        button.clicked.connect(lambda: open_file(attachment.path))
        self._with_menu(button, attachment)
        return button

    def _with_menu(self, widget: QWidget, attachment: transcript.Attachment) -> None:
        widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        widget.customContextMenuRequested.connect(
            lambda at: attachment_menu(attachment, self).exec(widget.mapToGlobal(at)))


def local_files(mime) -> list[str]:
    """The files on this computer a drop or the clipboard holds (copied in a file manager, say), written the way this
    computer writes them (Qt gives C:/… on Windows)."""
    if mime is None or not mime.hasUrls():
        return []
    return [os.path.normpath(url.toLocalFile()) for url in mime.urls()
            if url.isLocalFile() and os.path.isfile(url.toLocalFile())]


def keep_picture(image: QImage) -> str | None:
    """A pasted or dropped picture, kept in the Received folder as a PNG: where it is, or None when it could not be."""
    if image.isNull():
        return None
    try:
        path = received.unique(received.day_folder(), time.strftime("Pasted %H.%M.%S.png"))
    except OSError:
        return None
    return str(path) if image.save(str(path), "PNG") else None


class FileCard(QFrame):
    """A file waiting in the tray: a small copy of a picture or the file's kind, its name, and ✕ to leave it out."""

    def __init__(self, path: str, remove):
        super().__init__()
        self.setObjectName("waiting-file")
        self.setToolTip(path)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 2, 4)
        layout.setSpacing(6)
        name = Path(path).name
        mark = QLabel()
        mark.setFixedSize(TRAY_THUMBNAIL, TRAY_THUMBNAIL)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image = pictures.load(transcript.Attachment(id="", name=name, picture=True, path=path)) \
            if Path(path).suffix.lower() in transcript.PICTURE_TYPES else None
        if image is not None:
            mark.setPixmap(QPixmap.fromImage(pictures.fit(image, TRAY_THUMBNAIL)))
        else:
            mark.setText((Path(path).suffix[1:5] or "file").upper())
            mark.setObjectName("file-mark")
        layout.addWidget(mark)
        words = QLabel(name if len(name) <= 28 else name[:25] + "…")
        layout.addWidget(words)
        leave = QPushButton("✕")
        leave.setProperty("kind", "flat")
        leave.setToolTip(f"Leave {name} out")
        leave.setFixedWidth(30)
        leave.clicked.connect(lambda: remove(path))
        layout.addWidget(leave)


LOST_SHOWN_WORDS = 160  # characters of the lost words shown; all of them in the tip


class LostBox(QFrame):
    """Words Spokenly typed where nothing takes them, that no chat received (dictations.py): shown with a button that
    sends them to Claude, until a chat gets the person's words, they are sent or put aside, or a few minutes pass.
    Quiet: no sound, no window of its own. The console's chat on air and the conversation window each have one."""

    def __init__(self, main: "MainWindow"):
        super().__init__()
        self.setObjectName("lost")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 6, 8)
        layout.setSpacing(8)
        self.words = QLabel()
        self.words.setWordWrap(True)
        self.words.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.words, 1)
        self.send = QPushButton("Send to Claude")
        self.send.setToolTip("Sends these words to the chat on air, as if you had said them with Claude's own keys.")
        self.send.clicked.connect(main.send_lost)
        layout.addWidget(self.send, 0, Qt.AlignmentFlag.AlignVCenter)
        self.put_aside = QPushButton("✕")
        self.put_aside.setProperty("kind", "flat")
        self.put_aside.setFixedWidth(30)
        self.put_aside.setToolTip("Leave them: they were not for Claude.")
        self.put_aside.clicked.connect(main.dismiss_lost)
        layout.addWidget(self.put_aside, 0, Qt.AlignmentFlag.AlignVCenter)
        self.hide()

    def show_lost(self, lost) -> None:
        """`lost`: a dictations.Lost, or None."""
        if lost is None:
            self.hide()
            return
        text = lost.text if len(lost.text) <= LOST_SHOWN_WORDS else lost.text[:LOST_SHOWN_WORDS - 1].rstrip() + "…"
        keys = f" Claude's own keys are {lost.keys}." if lost.keys else ""
        self.words.setText(f"Not sent to Claude: Spokenly typed this where the cursor was, and no chat got it.{keys}"
                           f"\n“{text}”")
        self.words.setToolTip(lost.text)
        self.show()


class VoiceBar(QWidget):
    """The full screen's bar, under the messages: the bar and its size chosen in Settings (scene.json), the voice
    heard now in it (scene.Wave), fading in when someone talks and out a little after. Its strip keeps its room while
    no one talks, so the bar never lies over the words. step() comes twenty times a second while the window shows."""

    def __init__(self, settings_file: Path):
        super().__init__()
        self.settings_file = settings_file
        self.wave = scene.Wave()
        self.image = QImage()
        self.inner = (0.1, 0.25, 0.9, 0.75)
        self.share, self.tallest = 0.33, 0.11
        self.room = QSize(BASE_WIDTH, 760)  # the window's size, which the bar's is reckoned from
        self.dark_behind = True  # the background is dark (else a dark plate goes behind the bar)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.choose()

    def choose(self) -> None:
        """The bar and its size as chosen in Settings now."""
        settings = read_settings(self.settings_file)
        found = scene.bar_room(scene.chosen_bar(settings))
        self.image = scene.see_through(QImage(str(found[0]))) if found is not None else QImage()
        self.inner = found[1] if found is not None else (0.1, 0.25, 0.9, 0.75)
        size = scene.chosen_size(settings, "barSize")
        self.share, self.tallest = next((w, t) for name, _, w, t in scene.BAR_SIZES if name == size)
        self.fit(self.room)

    def fit(self, room: QSize) -> None:
        """The window's size now: the bar's strip as tall as the bar is at it."""
        self.room = QSize(room)
        self.setFixedHeight(math.ceil(self.bar_size()[1]))
        self.update()

    def bar_size(self) -> tuple[float, float]:
        """As on the full screen, of the window as if it were at least BAR_ROOM, and never wider than it."""
        wide, tall = scene.bar_size(max(self.room.width(), BAR_ROOM[0]), max(self.room.height(), BAR_ROOM[1]),
                                    self.image, self.share, self.tallest)
        most = max(0, self.room.width() - 2 * BAR_MARGIN)
        return (most, tall * most / wide) if wide > most else (wide, tall)

    def step(self, levels: dict[str, tuple[float, str]]) -> None:
        shown = self.wave.bar
        self.wave.step(levels)
        if shown > 0 or self.wave.bar > 0:
            self.update()

    def paintEvent(self, event) -> None:
        if self.wave.bar <= 0:
            return
        wide, tall = self.bar_size()
        rect = QRectF((self.width() - wide) / 2, (self.height() - tall) / 2, wide, tall)
        painter = QPainter(self)
        try:
            painter.setOpacity(self.wave.bar)
            if not self.dark_behind:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(PLATE)
                painter.drawRoundedRect(rect, tall / 2, tall / 2)
            scene.draw_bar(painter, rect, self.image, self.inner, self.wave)
        finally:
            painter.end()


class ConversationWindow(QWidget):
    def __init__(self, main: "MainWindow"):
        super().__init__(None)  # a window of its own: it stays when the console is closed
        self.main = main
        self.entry: Entry | None = None
        self.key: str | None = None
        self.followed: transcript.Transcript | None = None
        self.messages: list[transcript.Message] = []  # those shown, to draw again at another size
        self.waiting: list[str] = []  # files for the next message, in the tray
        self._listed: list[str] = []  # those listed for the voice bridge now (received.NEXT_FILE)
        self._tray_shown: list[str] | None = None
        self.note = ""  # what went wrong with them, said in the tray
        self._answered: set[str] = set()  # the questions answered from here (their messages' ids)
        self._answer_waiting: tuple[str, float] | None = None  # an answer for when the chat is on air, and until when
        self.light_words = theme.is_dark()  # the messages' words are light (on the dark theme, or over a video)
        self.setWindowTitle(f"Conversation — {APP_NAME}")
        self.setAcceptDrops(True)
        self.resize(BASE_WIDTH, 760)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # The console's background: in high definition, decoded by the full screen's graphics card, where it can be.
        self.backdrop = Backdrop(main.backdrop.kind,
                                 hd=lambda kind, parent: hd_video.make(kind, parent, read_settings(main.scene_file)))
        outer.addWidget(self.backdrop)
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: self.backdrop.restyle())
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: self._over_video())
        layout = QVBoxLayout(self.backdrop)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        top = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("heading")
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.addWidget(self.title)
        self.place_tag = QLabel()  # App or Terminal, as in the console's list
        self.place_tag.setObjectName("tag")
        top.addWidget(self.place_tag)
        top.addStretch(1)
        self.pill = QLabel()
        self.pill.setProperty("pill", True)
        top.addWidget(self.pill)
        self.air_button = QPushButton()
        self.air_button.clicked.connect(lambda: self.entry is not None and self.main.put_on_air(self.entry))
        top.addWidget(self.air_button)
        attach = QPushButton("📎 Attach")
        attach.setToolTip("Files for Claude: they go with your next voice message. You can also drop files on this "
                          "window, or paste them (Ctrl+V), a screenshot too.")
        attach.clicked.connect(self.choose_files)
        top.addWidget(attach)
        console = QPushButton("Console")
        console.setToolTip("Shows the console again.")
        console.clicked.connect(self.main.show_again)
        top.addWidget(console)
        layout.addLayout(top)
        self.doing = QLabel()  # what Claude does in this chat now, while it runs (chat_status.py)
        self.doing.setObjectName("doing")
        self.doing.hide()
        layout.addWidget(self.doing)
        self.lost_box = LostBox(main)
        layout.addWidget(self.lost_box)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("messages")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.viewport().installEventFilter(self)  # Ctrl with the wheel sizes the words
        content = QWidget()
        content.setObjectName("messages-content")
        self.content = content
        self.rows = QVBoxLayout(content)
        self.rows.setContentsMargins(0, 0, 6, 0)
        self.rows.setSpacing(10)
        self.rows.addStretch(1)
        self.scroll.setWidget(content)
        self.scroll.verticalScrollBar().rangeChanged.connect(self._keep_at_end)
        self._at_end = True
        layout.addWidget(self.scroll, 1)
        self.empty = QLabel()
        self.empty.setObjectName("dim")
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty)
        self.voice_bar = VoiceBar(main.scene_file)
        self.voice_bar.setVisible(main.meters is not None)  # no voice is measured here: no room kept for it
        layout.addWidget(self.voice_bar)
        layout.addWidget(self._make_tray())
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.follow)
        self._place_timer = QTimer(self)
        self._place_timer.setSingleShot(True)
        self._place_timer.setInterval(800)
        self._place_timer.timeout.connect(self.save_place)
        chosen = place.read(main.place_file).get(ZOOM_KEY)
        self.zoom_chosen = min(max(chosen, ZOOM_RANGE[0]), ZOOM_RANGE[1]) if isinstance(chosen, (int, float)) else 1.0
        self.zoom = 0.0  # the size things are drawn at now; set below
        self._zoom_timer = QTimer(self)
        self._zoom_timer.setSingleShot(True)
        self._zoom_timer.setInterval(120)  # while the window is being dragged larger, drawn again only now and then
        self._zoom_timer.timeout.connect(self.apply_zoom)
        for keys, step in (((QKeySequence.StandardKey.ZoomIn, "Ctrl+="), 1), ((QKeySequence.StandardKey.ZoomOut,), -1),
                           (("Ctrl+0",), 0)):
            for key in keys:
                QShortcut(QKeySequence(key), self, lambda s=step: self.choose_zoom(s))
        QShortcut(QKeySequence(QKeySequence.StandardKey.Paste), self, self.paste)
        place.restore(self, main.place_file, PLACE_KEY)
        self.apply_zoom()
        self._over_video()

    # What is shown

    def show_chat(self, entry: Entry, key: str, raise_window: bool = True) -> None:
        """Shows this chat's conversation: its last messages, then each new one. `raise_window`: False when the window
        is already shown and only its chat changes (the window follows the chat on air): it is not raised or focused."""
        if key != self.key:
            started = time.monotonic()
            self.key = key
            self._clear()
            self.messages = []
            self._answer_waiting = None
            path = transcript.find(entry.bridge_id)
            self.followed = transcript.Transcript(path) if path is not None else None
            messages = []
            if self.followed is not None:
                try:
                    messages = self.followed.last()
                except OSError:
                    self.followed = None
            self._at_end = True
            self._add(messages)
            self.timer.start(FOLLOW_MS)
            log.info("conversation: %s shown, %d messages, in %.2f s%s", entry.title, len(messages),
                     time.monotonic() - started, "" if self.followed is not None else " (no transcript found)")
        self.set_entry(entry)
        if raise_window:
            self.show()
            self.raise_()
            self.activateWindow()

    def set_entry(self, entry: Entry | None) -> None:
        """The chat as the console lists it now: on air, running, or gone."""
        self.entry = entry
        name = entry.title if entry is not None else (self.title.text() or "Conversation")
        self.title.setText(name)
        self.setWindowTitle(f"{name} — {APP_NAME}")
        if entry is not None:
            self.place_tag.setText("Terminal" if entry.place == "terminal" else "App")
            self.place_tag.setProperty("place", entry.place)
            self.place_tag.setToolTip("Runs in a terminal (claude on the command line)." if entry.place == "terminal"
                                      else "A chat of the Claude app.")
            theme.refresh_widget_style(self.place_tag)
        self.place_tag.setVisible(entry is not None)
        opening = entry is not None and self.main.opening(entry)
        word, state = (("Gone", "offline") if entry is None else ("On air", "online") if entry.on_air else
                       ("Opening…", "unknown") if opening else
                       ("Running", "offline") if entry.running else ("Not running", "offline"))
        self.pill.setText(word)
        self.pill.setProperty("state", state)
        theme.refresh_widget_style(self.pill)
        can = entry is not None and not entry.on_air and not opening and (entry.running or entry.app_id is not None)
        self.air_button.setVisible(can)
        self.air_button.setText("Put it on air" if entry is not None and entry.running else "Open it")
        self.air_button.setToolTip("" if entry is None or entry.running else
                                   "It opens in the Claude app, which puts it on air.")
        doing = self.main.doing_of(entry) if entry is not None and entry.running else None
        self.doing.setText(chat_status.words(doing))
        self.doing.setProperty("state", doing.state if doing is not None else "")
        theme.refresh_widget_style(self.doing)
        self.doing.setVisible(doing is not None)
        self.lost_box.show_lost(self.main.lost)
        self._say_when_empty()
        self._list_waiting()
        self._show_tray()
        self._send_waiting_answer()
        self._live_choices()

    def follow(self) -> None:
        self._list_waiting()
        if self._answer_waiting is not None:  # the chat may never come on air: the wait ends
            self._send_waiting_answer()
            if self._answer_waiting is None:
                self._live_choices()
        if self.followed is not None:
            started = time.monotonic()
            self._at_end = self._is_at_end()
            added = self.followed.more()
            self._add(added)
            took = time.monotonic() - started
            if took > SLOW_SECONDS:
                log.warning("conversation: a look for new messages took %.2f s (%d added)", took, len(added))

    def _add(self, messages: list[transcript.Message]) -> None:
        self.messages = (self.messages + messages)[-KEEP:]
        for message in messages:
            row = QHBoxLayout()
            bubble = Bubble(message, self._view_picture, int(THUMBNAIL * self.zoom), self._answer, self.light_words)
            bubble.setMaximumWidth(self._bubble_width())
            if message.who == "you":
                row.addStretch(1)
                row.addWidget(bubble)
            else:
                row.addWidget(bubble)
                row.addStretch(1)
            self.rows.insertLayout(self.rows.count() - 1, row)  # before the stretch at the end
        while self.rows.count() - 1 > KEEP:
            self._remove(self.rows.takeAt(0))
        self._say_when_empty()
        self._live_choices()

    def bubbles(self) -> list[Bubble]:
        found = []
        for i in range(self.rows.count()):
            row = self.rows.itemAt(i).layout()
            if row is not None:
                found += [row.itemAt(j).widget() for j in range(row.count())
                          if isinstance(row.itemAt(j).widget(), Bubble)]
        return found

    # Answers to Claude's questions

    def _live_choices(self) -> None:
        """Only the newest question takes a click, and only until the person answers (a message of theirs after it,
        or an answer from here), and while the chat runs."""
        bubbles = self.bubbles()
        question = transcript.open_question([bubble.message for bubble in bubbles])
        live = next((b for b in reversed(bubbles) if b.message is question), None)
        if live is not None and (live.message.id in self._answered or self._answer_waiting is not None):
            live = None
        entry = self.entry
        why = ("" if entry is not None and entry.running else
               "Open this chat in the Claude app to answer here." if entry is not None and entry.app_id is not None
               else "This chat is not running: it cannot be answered from here.")
        for bubble in self.bubbles():
            if bubble.choice_box is not None:
                is_live = bubble is live
                bubble.choice_box.set_live(is_live and not why, why if is_live else "")

    def _answer(self, bubble: Bubble, text: str) -> None:
        """A choice clicked: sent to this chat as the person's answer, at once while it is on air; else the chat is put
        on air first and the answer goes once it is (sent before, the chat on air until then would take it)."""
        entry = self.entry
        if entry is None or not entry.running or not text:
            return
        self._answered.add(bubble.message.id)
        if bubble.choice_box is not None:
            bubble.choice_box.mark(text)
        if entry.on_air:
            self._send_answer(text)
        else:
            self._answer_waiting = (text, time.monotonic() + ANSWER_WAIT_SECONDS)
            self.main.put_on_air(entry)
        self._live_choices()

    def _send_waiting_answer(self) -> None:
        if self._answer_waiting is None or self.entry is None:
            return
        text, until = self._answer_waiting
        if self.entry.on_air:
            self._answer_waiting = None
            self._send_answer(text)
        elif time.monotonic() > until:
            self._answer_waiting = None
            self._answered.clear()  # it did not go: the question takes a click again
            log.warning("conversation: the chat did not come on air for the answer")

    def _send_answer(self, text: str) -> None:
        request = self.main.leave_console_request({"kind": "message", "text": text})
        if request is None:
            log.warning("conversation: the answer could not be passed on")
            self._answered.clear()
            self._live_choices()
            return
        QTimer.singleShot(int(INBOX_SECONDS * 1000), lambda: self._answer_not_taken(request))

    def _answer_not_taken(self, request: Path) -> None:
        """No chat took the answer within the bridge's own limit: taken back, and the question takes a click again."""
        try:
            request.unlink()
        except FileNotFoundError:
            return  # a chat took it
        except OSError:
            pass
        log.warning("conversation: no chat took the answer")
        self._answered.clear()
        self._live_choices()

    def _say_when_empty(self) -> None:
        none = not self.bubbles()
        self.empty.setVisible(none)
        self.empty.setText("" if not none else
                           "This chat's conversation is not on this computer." if self.followed is None else
                           "No messages to show yet.")

    def _clear(self) -> None:
        while self.rows.count() > 1:
            self._remove(self.rows.takeAt(0))

    @staticmethod
    def _remove(item) -> None:
        row = item.layout()
        if row is None:
            return
        while row.count():
            widget = row.takeAt(0).widget()
            if widget is not None:
                widget.hide()  # gone from sight at once, not only once Qt deletes it
                widget.deleteLater()
        row.deleteLater()

    def _view_picture(self, image, name: str) -> None:
        PictureView(image, name, self).exec()

    # Files for the next message

    def _make_tray(self) -> QFrame:
        self.tray = QFrame()
        self.tray.setObjectName("card")
        box = QVBoxLayout(self.tray)
        box.setContentsMargins(10, 8, 10, 8)
        box.setSpacing(6)
        self.tray_files = QHBoxLayout()
        self.tray_files.setSpacing(6)
        holder = QWidget()
        holder.setObjectName("messages-content")  # see-through, as the messages are
        holder.setLayout(self.tray_files)
        strip = QScrollArea()
        strip.setObjectName("messages")
        strip.setWidgetResizable(True)
        strip.setFrameShape(QFrame.Shape.NoFrame)
        strip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        strip.setFixedHeight(TRAY_THUMBNAIL + 34)  # room for the cards and, when they do not fit, the scroll bar
        strip.viewport().setAutoFillBackground(False)
        strip.setWidget(holder)
        box.addWidget(strip)
        row = QHBoxLayout()
        self.tray_words = QLabel()
        self.tray_words.setObjectName("dim")
        self.tray_words.setWordWrap(True)
        row.addWidget(self.tray_words, 1)
        clear = QPushButton("Clear")
        clear.setToolTip("Leaves them all out.")
        clear.clicked.connect(lambda: self.set_waiting([]))
        row.addWidget(clear)
        self.send_now = QPushButton("Send now")
        self.send_now.setToolTip("Sends them to this chat now, without a voice message.")
        self.send_now.clicked.connect(self.send_waiting)
        row.addWidget(self.send_now)
        box.addLayout(row)
        self.tray.hide()
        return self.tray

    def choose_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, f"Attach files — {APP_NAME}", str(Path.home()))
        self.attach(paths)

    def paste(self) -> None:
        """Ctrl+V: files copied in a file manager, or a picture (a screenshot)."""
        clipboard = QGuiApplication.clipboard()
        paths = local_files(clipboard.mimeData())
        if not paths and clipboard.mimeData() is not None and clipboard.mimeData().hasImage():
            kept = keep_picture(clipboard.image())
            paths = [kept] if kept else []
            if not kept:
                self.note = "The picture could not be kept on this computer."
        self.attach(paths)

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if local_files(mime) or mime.hasImage():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        mime = event.mimeData()
        paths = local_files(mime)
        if not paths and mime.hasImage():
            kept = keep_picture(QImage(mime.imageData()))
            paths = [kept] if kept else []
        event.acceptProposedAction()
        self.attach(paths)

    def attach(self, paths: list[str]) -> None:
        """Files picked, dropped or pasted: into the tray, each once, MAX_FILES at most. Each written the way this
        computer writes it, so that one file picked (C:/… from Qt on Windows) and dropped is still one."""
        waiting = list(self.waiting)
        for path in map(os.path.normpath, paths):
            if path in waiting:
                continue
            if len(waiting) >= received.MAX_FILES:
                self.note = f"{received.MAX_FILES} files at most in one message: the rest were left out."
                break
            waiting.append(path)
        self.set_waiting(waiting)

    def set_waiting(self, paths: list[str]) -> None:
        if not paths:
            self.note = ""
        self.waiting = list(paths)
        self._list_waiting()
        self._show_tray()

    def _list_waiting(self) -> None:
        """Lists the waiting files for the voice bridge while this chat is on air, so they go with the next voice
        message to it; else the list goes (a voice message to another chat takes none). A list that went while it was
        listed was taken: the files went with a voice message."""
        state = self.main.folder
        if self._listed and not received.read_next(state):
            taken, self._listed = self._listed, []
            self.waiting = [p for p in self.waiting if p not in taken]
            self.note = ""
            self._show_tray()
        wanted = list(self.waiting) if self.waiting and self.entry is not None and self.entry.on_air else []
        if wanted == self._listed:
            return
        try:
            received.write_next(state, wanted)
        except OSError:
            self.note = "The files could not be listed for the voice bridge."
            wanted = []
        self._listed = wanted

    def send_waiting(self) -> None:
        """Send now: the waiting files go to this chat at once, as a message from this computer."""
        if not self.waiting or self.entry is None or not self.entry.on_air:
            return
        paths = list(self.waiting)
        self.set_waiting([])
        request = self.main.leave_console_request({"kind": "message", "text": received.attached_text("", paths)})
        if request is None:
            self.note = "The console could not pass them on."
            self.set_waiting(paths)
            return
        QTimer.singleShot(int(INBOX_SECONDS * 1000), lambda: self._not_taken(request, paths))

    def _not_taken(self, request: Path, paths: list[str]) -> None:
        """No chat took them within the bridge's own limit: taken back, and back in the tray."""
        try:
            request.unlink()
        except FileNotFoundError:
            return  # a chat took them
        except OSError:
            pass
        self.set_waiting(paths + [p for p in self.waiting if p not in paths])
        self.note = "No chat took them. Is the Claude app running?"
        self._show_tray()

    def _show_tray(self) -> None:
        self.tray.setVisible(bool(self.waiting))
        if not self.waiting:
            self._tray_shown = []
            return
        if self.waiting != self._tray_shown:
            while self.tray_files.count():
                widget = self.tray_files.takeAt(0).widget()
                if widget is not None:
                    widget.hide()
                    widget.deleteLater()
            for path in self.waiting:
                self.tray_files.addWidget(FileCard(path, lambda gone: self.set_waiting(
                    [p for p in self.waiting if p != gone])))
            self.tray_files.addStretch(1)
            self._tray_shown = list(self.waiting)
        on_air = self.entry is not None and self.entry.on_air
        count = len(self.waiting)
        files = "This file goes" if count == 1 else f"These {count} files go"
        self.tray_words.setObjectName("problem" if self.note else "dim")
        theme.refresh_widget_style(self.tray_words)
        self.tray_words.setText(self.note or (f"{files} with your next voice message to this chat." if on_air else
                                              "Put this chat on air to send them to it."))
        self.send_now.setEnabled(on_air)

    # Size: with the window's width, and as chosen with Ctrl

    def zoom_for(self, width: int) -> float:
        by_width = min(max(width / BASE_WIDTH, 1.0), MOST_BY_WIDTH)
        return round(by_width * self.zoom_chosen, 2)

    def apply_zoom(self) -> None:
        """Draws the messages at the size the window's width and the person's choice ask for, if it changed."""
        zoom = self.zoom_for(self.width())
        if abs(zoom - self.zoom) < 0.04:
            return
        self.zoom = zoom
        self.content.setStyleSheet(f"QLabel, QPushButton {{ font-size: {FONT_PT * zoom:.1f}pt; }} "
                                   f"QLabel#caption {{ font-size: {CAPTION_PT * zoom:.1f}pt; }}")
        self._redraw()

    def _redraw(self) -> None:
        """The messages drawn again (at another size, or with another halo), the reader left where they were."""
        at_end = self._is_at_end()
        shown = self.messages
        self._clear()
        self.messages = []
        self._at_end = at_end
        self._add(shown)

    def choose_zoom(self, step: int) -> None:
        """Ctrl with + or −, or with the wheel: one step larger or smaller; Ctrl+0: back to the usual size."""
        chosen = 1.0 if step == 0 else self.zoom_chosen + step * ZOOM_STEP
        self.zoom_chosen = round(min(max(chosen, ZOOM_RANGE[0]), ZOOM_RANGE[1]), 2)
        if self.main.keeps_place():
            try:
                place.write(self.main.place_file, **{ZOOM_KEY: self.zoom_chosen})
            except OSError:
                pass  # only a convenience: the usual size next time
        self.apply_zoom()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            steps = event.angleDelta().y()
            if steps:
                self.choose_zoom(1 if steps > 0 else -1)
            return True
        return super().eventFilter(watched, event)

    def _bubble_width(self) -> int:
        return max(240, int(self.scroll.viewport().width() * 0.85))

    def set_background(self, kind: str) -> None:
        self.backdrop.set_kind(kind)
        self._over_video()

    def _over_video(self) -> None:
        """In the light theme a video shows with no veil: the title on it turns white, as the console's, and so do the
        messages' words; their halo turns dark around light words and light around dark ones."""
        on_video = self.backdrop.shows_video and not theme.is_dark()
        over_video(self.backdrop, on_video)
        light = theme.is_dark() or on_video
        self.voice_bar.dark_behind = light
        if light != self.light_words:
            self.light_words = light
            if self.zoom:  # drawn already: drawn again with the other halo
                self._redraw()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.backdrop.sync()  # minimized: the background rests

    # Staying at the newest message while the person is there

    def _is_at_end(self) -> bool:
        bar = self.scroll.verticalScrollBar()
        return bar.value() >= bar.maximum() - 40

    def _keep_at_end(self, _minimum: int, maximum: int) -> None:
        if self._at_end:
            self.scroll.verticalScrollBar().setValue(maximum)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.voice_bar.fit(event.size())
        width = self._bubble_width()
        for bubble in self.bubbles():
            bubble.setMaximumWidth(width)
        if abs(self.zoom_for(event.size().width()) - self.zoom) >= 0.04:
            self._zoom_timer.start()
        if self.isVisible():
            self._place_timer.start()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self.isVisible():
            self._place_timer.start()
            self.backdrop.sync()  # onto the full screen's monitor, or off it: the video rests, or goes on

    def save_place(self) -> None:
        self._place_timer.stop()
        if self.main.keeps_place():
            place.save(self, self.main.place_file, PLACE_KEY)

    def closeEvent(self, event) -> None:
        if self.isVisible():
            self.save_place()
        self.set_waiting([])  # files no one sees waiting go with no voice message
        self.timer.stop()
        self.key = None
        self.followed = None
        self._clear()
        if not self.main.isVisible():
            self.main.end()  # the console was closed before: the last window goes, and the console ends with it
        super().closeEvent(event)
