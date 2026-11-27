"""Full screen: a stage for talking to Claude, with nothing to press. The console is where things are set (the chat,
the microphones, the look); the full screen only shows:

- a looping video, high definition (2560×1440), covering the screen;
- at the bottom, in the middle, a bar (one of four, chosen in Settings) with one waveform in it: the voice heard now,
  yours (blue) or Claude's (green), never both, since only one of you talks at a time. It fades in when someone talks
  and out a little after the voices fall silent;
- a glow rising from the middle in the voice's colour, and once when the wake word is heard;
- "OFF AIR" in a corner while no chat is on air; nothing at all while one is;
- with Subtitles on (Settings), what Claude says, moving from right to left along the top of the screen: each sentence
  comes in at the right edge as it is said, at the pace it is said (the mouth tells each sentence and how long it
  plays: saying.json in the bridge's folder), and drifts on to the left;
- the instruments (instruments.py, instruments_view.py), glass panels in the corners or one line along the top, as
  chosen in Settings: the computer, the time and the weather, what Claude is doing, the music, the market;
- the shelves of apps at the left and the right (shelves.py): a click opens one, + adds one, a right click offers to
  take it off. A pencil shows on a panel or a shelf the pointer rests on: clicked, the panel can be dragged elsewhere
  and sized by its corner; Esc or a click outside ends that, and the place is kept (stage_actions.py);
- while the stage is up, the windows that open go tidily into its middle and stay over it, and the keys chosen (↓ ↑)
  deal them like the cards of a card file (the GNOME extension, through stage_actions.py), where the desktop can; when
  the person leaves, they close;
- a question of Claude's with choices (transcript.py), in the chat on air, just above the stage's middle: its words and
  its choices as buttons, as the conversation window shows them. It takes the room it finds there, between the panels
  beside it and over the strip (question_room), and its letters shrink and its buttons wrap to fit (place_question);
  the subtitles step aside while it shows, since it says the same. A click answers, as the person, from this computer;
- a picture that comes in the chat on air (a screenshot Claude took, a picture it sent, one the person sent), in the
  stage's middle for a few seconds, then gone by itself: only while no window of the person's is over the middle.

With an intro chosen (Settings), a cosmic explosion plays first, for a few seconds, and fades into the stage; a click
or a key other than Esc skips it. Esc or F11 leave the full screen; the pointer hides when it rests. Everything else is
done by talking to Claude.

The first time the stage opens, once the intro is over (at once with none), a card in its middle says what the stage is
for and what can be done on it (first_words). A click or any key closes it, Esc and F11 too (they leave the stage only
after that), and it never shows again ("firstWordsRead"). Left up when the stage closes some other way, it shows the
next time.

The video is decoded by a graphics card (decoder.py; the one chosen in Settings, gpus.py) and turned into colour, sized
and veiled by the card that draws the screen, in OpenGL: the processor only passes the frames from one to the other.
Besides the videos there are still pictures (stills.json), and both may come with a depth map: with 3D on (Settings),
the stage draws those in depth, as a slow camera drifts and leans in while someone talks (depth3d.py); a card too slow
for it turns it off there and says so.
Where the card's decoder cannot be used (no GStreamer, another system), the console's own picture loop of the same
video plays instead (backdrop.py), at its lower size.

It opens on the screen chosen in Settings, or on the console's own while that one is not connected. The stage never asks
for its own screen (QWindow.screen()): PySide makes the screen it returns a child of the stage, and a stage collected
later in a cycle by Python's garbage collector hands the screen over to Python, which deletes Qt's own screen while Qt
still uses it — the console crashed so at the next resize (2026-11-03). Each stage is deleted by Qt as soon as it is
shut, never left for the collector.

The scene's settings are kept in scene.json in the console's settings folder: {"card", "bar", "barSize", "video", "depth",
"subtitles", "subtitleSize", "intro", "screen", "instruments", "show", "city", "symbol", "firstWordsRead"}."""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient, QSurfaceFormat, QVector2D, QVector3D)
from PySide6.QtOpenGL import (QOpenGLShader, QOpenGLShaderProgram, QOpenGLTexture, QOpenGLVertexArrayObject,
                              QOpenGLWindow)

from voice_console import decoder as decoding
from voice_console import gpus, pictures, transcript
from voice_console.depth3d import DepthFrames, DepthLayer, Still
from voice_console.backdrop import LOOPS, LOOPS_FOLDER, LoopPlayer
from voice_console.instruments import OFF as NO_INSTRUMENTS
from voice_console.instruments import Gatherer, Readings, chosen_city, chosen_layout, shown
from voice_console.instruments_view import (DESIGN_HEIGHT, EDITABLE, SCALE_LEAST, SCALE_MOST, SHELF_PAD, TILE, Claude,
                                             InstrumentsView, chosen_places)
from voice_console.stage_actions import AREA as STAGE_AREA
from voice_console.stage_actions import DEFAULT_KEYS, KEYS

log = logging.getLogger(__name__)

SCENE_FILE = "scene.json"
BARS_FOLDER = Path(__file__).with_name("scene")
BARS = [("1", "Angular"), ("2", "Angular, double line"), ("3", "Capsule"), ("4", "Capsule, bold")]
DEFAULT_BAR = "3"
SAME = "same"  # the full screen's video: the console's own background, where it has one
VIDEOS = [(SAME, "Same as the background"), ("core", "AI core"), ("space", "Deep space"),
          ("space2", "Deep space II"), ("network", "Neural network"), ("quantum", "Quantum core"), ("deck", "Crystal deck"), ("orbital", "Space station"),
          ("datacenter", "Data center"), ("ocean", "Deep ocean"), ("lake", "Mountain lake"),
          ("temple", "Greek temple"), ("asteroids", "Asteroid field"), ("city", "Night city")]
DEPTH_MARK = " · 3D"  # after the name of a background that has depth, in Settings
SLOW_SHARE = 0.6  # with 3D on, fewer frames than this share of those asked for: the card is too slow for it
SLOW_AFTER_SECONDS = 4.0  # looked at only this long after the stage came (or its intro ended)
NOTE_SECONDS = 6.0  # a note on the stage (the 3D turned off) shows this long
FIRST_CHOICE = ["space", "core", "network"]  # when the background is not a video, the first of these there is
OFF = "off"
INTROS = [(OFF, "Off"), ("supernova", "Supernova"), ("bigbang", "Big Bang"), ("explosion", "Cosmic explosion")]
INTRO_FADE_SECONDS = 0.8  # the intro's last moment and the stage's first, blended
INTRO_WAIT_SECONDS = 3.0  # an intro that gives no frame this long after the stage opened is left out

QUIET = 0.3  # a level this low is no voice (as the dictation reckons)
HISTORY = 56  # steps of the waveform: 2.8 seconds at twenty a second
HOLD_SECONDS = 1.6  # the bar stays this long after the voices fell silent
FADE_IN, FADE_OUT = 0.25, 0.06  # how much the bar's opacity moves in a step
GLOW_FADE = 0.88
GLOW_SHARE = 0.30
VEIL = 0.15  # black over the video, so that the bar and its waveform stand out
# The bar's sizes (Settings): its width as a share of the screen's, unless it would then be taller than the second
# share of the screen's height (the bars' pictures are not all the same shape).
BAR_SIZES = [("small", "Small", 0.24, 0.08), ("medium", "Medium", 0.33, 0.11), ("large", "Large", 0.44, 0.15)]
BAR_BOTTOM = 0.045  # of the screen's height, between the bar and the bottom
CURSOR_REST_MS = 2000
COLORS = {"accent": "#3584e4", "success": "#3fb950"}  # the dark theme's: the stage is always dark
SAYING_FILE = "saying.json"  # the mouth's: the sentence starting now
# The subtitles' sizes (Settings): their letters' height as a share of the screen's.
SUBTITLE_SIZES = [("small", "Small", 0.018), ("medium", "Medium", 0.025), ("large", "Large", 0.034)]
DEFAULT_SIZE = "medium"
SUBTITLE_TOP = 0.05  # of the screen's height, above the subtitles
SUBTITLE_GAP = 1.6  # letters' heights between two sentences
READING_PACE = 5.8  # letters' heights a second: the tape's pace between sentences, whatever the letters' size
PACE_LEAST, PACE_MOST = 0.5, 2.5  # a sentence moves the tape at its own pace, within these shares of READING_PACE
CATCH_UP = 2.0  # words not in yet when their sentence ended: the tape speeds up by this much per screen behind
# A question with choices: looked for this often in the chat on air; its sizes in the design's pixels (DESIGN_HEIGHT).
QUESTION_LOOK_MS = 1000
QUESTION_PX, CHOICE_PX = 30, 26  # the question's letters and its choices'
QUESTION_SMALLEST = 0.6  # how far they shrink to fit the room above the stage's middle
QUESTION_WIDEST = 0.62  # of the screen's width: as wide as the stage's middle, at most
QUESTION_TOP, QUESTION_GAP = 24, 16  # from the top of the screen; from the things around it
ANSWER_HOLD_SECONDS = 20.0  # an answer sent: the question stays away this long, while the chat takes it
# A picture that comes in the chat on air (Claude's screenshot, a file it sent, the person's): shown in the stage's
# middle this long, coming and going over the second number, as large as the share of the middle allows (his choice,
# 2026-11-04: "some seconds, then they close by themselves; only on the full screen").
PICTURE_SECONDS, PICTURE_FADE = 8.0, 0.4
PICTURE_SHARE = 0.92
# The card of the first time (first_words): its words around the lines, and its sizes in the design's pixels.
FIRST_TITLE = "Welcome to the full screen"
FIRST_WHY = ("A stage for talking with Claude: the whole screen for the two of you, nothing in the way, and your work "
             "still within reach.")
FIRST_END = "Click or press any key to begin. This shows only once; all of it is in ☰ → Help."
FIRST_TITLE_PX, FIRST_PX, FIRST_END_PX = 48, 30, 25
FIRST_WIDEST, FIRST_PAD = 1500, 48
FIRST_SMALLEST = 0.6  # how far the letters shrink to fit the stage's middle
FIRST_LEAST = 0.3  # how far they shrink to fit the screen at all
FIRST_UPRIGHT_WIDTH = 0.92  # of a screen taller than wide, whose middle is narrow: the card goes over the shelves
FIRST_FADE = 0.4
# Keys that close nothing alone: they are held for something else (dictating, on Ctrl+Win or Alt+Win).
HELD_KEYS = {Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_AltGr, Qt.Key.Key_Meta,
             Qt.Key.Key_Super_L, Qt.Key.Key_Super_R, Qt.Key.Key_CapsLock, Qt.Key.Key_NumLock}


def read_settings(file: Path) -> dict:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_settings(file: Path, **changes) -> None:
    data = read_settings(file)
    data.update(changes)
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(file.name + ".tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    temporary.replace(file)


def chosen_size(settings: dict, key: str) -> str:
    """The size chosen for the bar ("barSize") or the subtitles ("subtitleSize")."""
    value = settings.get(key)
    return value if value in {name for name, *_ in SUBTITLE_SIZES} else DEFAULT_SIZE


def chosen_screen(settings: dict) -> str:
    """The screen chosen for the full screen, by its name; "" for the console's own."""
    value = settings.get("screen")
    return value if isinstance(value, str) else ""


def shelves_on(settings: dict) -> bool:
    """Whether the stage has its shelves of apps (on until switched off)."""
    return settings.get("shelves_on") is not False


def chosen_bar(settings: dict) -> str:
    value = settings.get("bar")
    return value if value in dict(BARS) else DEFAULT_BAR


def bar_choice(settings: dict) -> tuple[str, str]:
    """The bar and its size chosen in Settings: the full screen's, the conversation window's and the phone's."""
    return chosen_bar(settings), chosen_size(settings, "barSize")


def chosen_card(settings: dict) -> str:
    value = settings.get("card")
    return value if isinstance(value, str) and value else gpus.AUTOMATIC


def subtitles_on(settings: dict) -> bool:
    return settings.get("subtitles") is True


def read_saying(file: Path) -> tuple[int, str, int] | None:
    """The sentence the mouth started last: (its number, its text, how long it plays in ms); None when there is none."""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        return int(data["n"]), str(data["text"]), int(data["ms"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def chosen_intro(settings: dict) -> str:
    value = settings.get("intro")
    return value if value in dict(INTROS) else OFF


def intros(folder: Path = LOOPS_FOLDER) -> dict[str, Video]:
    """The intros there are (backgrounds/intros.json), as videos."""
    return videos(folder, "intros.json")


def chosen_video(settings: dict) -> str:
    value = settings.get("video")
    return value if value in dict(VIDEOS) else SAME


@dataclass(frozen=True)
class Video:
    kind: str
    path: Path
    width: int
    height: int
    fps: int
    frames: int = 0  # how many there are, where the index says (the intros'); 0: not said
    depth: Path | None = None  # its depth, one map a frame (a zip of PNGs), where it has one


def videos(folder: Path = LOOPS_FOLDER, index: str = "scene.json") -> dict[str, Video]:
    """The high-definition videos there are (backgrounds/scene.json; the intros: intros.json)."""
    try:
        listed = json.loads((folder / index).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    found = {}
    for kind, info in listed.items() if isinstance(listed, dict) else ():
        try:
            depth = folder / info["depth"] if isinstance(info.get("depth"), str) else None
            video = Video(kind, folder / info["file"], int(info["width"]), int(info["height"]), int(info["fps"]),
                          int(info.get("frames", 0)), depth if depth is not None and depth.is_file() else None)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if video.path.is_file():
            found[kind] = video
    return found


def stills(folder: Path = LOOPS_FOLDER) -> dict[str, Still]:
    """The still pictures there are for the full screen (backgrounds/stills.json), with their depth maps."""
    try:
        listed = json.loads((folder / "stills.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    found = {}
    for kind, info in listed.items() if isinstance(listed, dict) else ():
        try:
            still = Still(kind, folder / info["picture"], folder / info["depth"])
        except (KeyError, TypeError):
            continue
        if still.picture.is_file():
            found[kind] = still
    return found


def backgrounds() -> dict[str, bool]:
    """Every background the full screen can show (its videos and its still pictures), and whether each has depth."""
    found = {kind: video.depth is not None for kind, video in videos().items()}
    found.update({kind: still.depth.is_file() for kind, still in stills().items()})
    return found


def depth_on(settings: dict) -> bool:
    """3D (Settings): off until chosen, the stage as it always was."""
    return settings.get("depth") is True


def scene_kind(choice: str, background: str, available) -> str | None:
    """Which video the full screen plays: the one chosen, or the console's background when "same" and it is a video,
    else the first of FIRST_CHOICE there is."""
    if choice != SAME and choice in available:
        return choice
    if background in available:
        return background
    return next((kind for kind in FIRST_CHOICE if kind in available), None)


def bar_room(number: str, folder: Path = BARS_FOLDER) -> tuple[Path, tuple[float, float, float, float]] | None:
    """A bar's picture and the room inside it for the waveform (shares of the picture)."""
    try:
        inner = json.loads((folder / "bars.json").read_text(encoding="utf-8"))[number]["inner"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    path = folder / f"bar-{number}.png"
    return (path, tuple(float(v) for v in inner)) if path.is_file() and len(inner) == 4 else None


def question_room(width: float, height: float, obstacles: list[QRectF], floor: float) -> QRectF:
    """The room for a question above the stage's middle: from near the top of the screen down to `floor` (where the
    middle begins), between the panels at its sides; a panel across the screen's middle there (the instruments' strip)
    brings the floor up above it. Centred on the screen where the room allows, and no wider than the middle."""
    u = height / DESIGN_HEIGHT
    gap = QUESTION_GAP * u
    top = QUESTION_TOP * u
    left, right = gap, width - gap
    for rect in sorted(obstacles, key=lambda r: r.top()):
        if rect.isEmpty() or rect.bottom() <= top or rect.top() >= floor:
            continue
        if rect.left() < width / 2 < rect.right():
            floor = max(top, rect.top() - gap)
        elif rect.center().x() < width / 2:
            left = max(left, rect.right() + gap)
        else:
            right = min(right, rect.left() - gap)
    widest = width * QUESTION_WIDEST
    if right - left > widest:
        middle = min(max(width / 2, left + widest / 2), right - widest / 2)
        left, right = middle - widest / 2, middle + widest / 2
    return QRectF(left, top, max(0.0, right - left), max(0.0, floor - top))


@dataclass
class QuestionPlace:
    """Where a question with choices is drawn: each question's words, each choice's button (with the question and
    the choice it is), and Send where several picks are made; at the size that fitted (`scale`)."""
    scale: float
    question_font: QFont
    choice_font: QFont
    words: list[tuple[QRectF, str]]
    buttons: list[tuple[QRectF, int, int, str]]
    send: QRectF | None
    height: float


def _font(pixels: int, weight=QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setPixelSize(pixels)
    font.setWeight(weight)
    return font


def place_question(choices: tuple, room: QRectF, height: float) -> QuestionPlace:
    """The question in its room: its words wrapped to the room's width and its choices in rows, all centred, the
    lowest row just above the room's floor. The letters shrink step by step until it fits, as far as QUESTION_SMALLEST;
    past that it hangs lower than the room."""
    u = height / DESIGN_HEIGHT
    many = not (len(choices) == 1 and not choices[0].many)
    width = max(1.0, room.width())
    wrap = int(Qt.AlignmentFlag.AlignHCenter) | int(Qt.TextFlag.TextWordWrap)
    scale = 1.0
    while True:
        question_font = _font(max(12, round(QUESTION_PX * u * scale)), QFont.Weight.DemiBold)
        choice_font = _font(max(11, round(CHOICE_PX * u * scale)))
        asked, offered = QFontMetricsF(question_font), QFontMetricsF(choice_font)
        letter = choice_font.pixelSize()
        pad, tall, spacing = letter * 0.9, letter * 1.9, letter * 0.5
        y, words, buttons = 0.0, [], []
        for number, choice in enumerate(choices):
            box = asked.boundingRect(QRectF(0, 0, width, 100_000), wrap, choice.question)
            words.append((QRectF(room.left(), y, width, box.height()), choice.question))
            y += box.height() + spacing
            rows, row, used = [], [], 0.0
            for index, label in enumerate(choice.options):
                wide = min(offered.horizontalAdvance(label) + 2 * pad, width)
                if row and used + spacing + wide > width:
                    rows.append((row, used))
                    row, used = [], 0.0
                used += (spacing if row else 0.0) + wide
                row.append((wide, index, label))
            if row:
                rows.append((row, used))
            for row, used in rows:
                x = room.left() + (width - used) / 2
                for wide, index, label in row:
                    buttons.append((QRectF(x, y, wide, tall), number, index, label))
                    x += wide + spacing
                y += tall + spacing
            y += letter * 0.6
        send = None
        if many:
            wide = offered.horizontalAdvance("Send") + 4 * pad
            send = QRectF(room.left() + (width - wide) / 2, y, wide, tall)
            y += tall
        else:
            y -= spacing + letter * 0.6
        if y <= room.height() or scale <= QUESTION_SMALLEST + 1e-9:
            break
        scale = round(scale - 0.1, 2)
    shift = max(room.top(), room.bottom() - y)
    return QuestionPlace(scale, question_font, choice_font, [(r.translated(0, shift), t) for r, t in words],
                         [(r.translated(0, shift), q, c, t) for r, q, c, t in buttons],
                         send.translated(0, shift) if send is not None else None, y)


def first_words(keys: str = DEFAULT_KEYS, subtitles: bool = False, shelves: bool = True,
                panels: bool = True, windows: bool = True) -> list[tuple[str, str]]:
    """The lines of the card of the first time, each with its heading: what this stage has, as it is set now.
    `windows`: whether the console can place the desktop's windows (Windows itself, or GNOME with the console's
    extension running): without it the windows are not dealt, Claude does not open apps, and leaving closes none, so
    the card does not say they do."""
    if windows:
        apps = ("the shelves at the sides open your apps, + adds one, and Claude opens them when you ask" if shelves
                else "Claude opens your apps when you ask")
    else:
        apps = "the shelves at the sides open your apps, and + adds one" if shelves else "open your apps as usual"
    deal = dict(KEYS)[keys].replace(" ", "\u00a0")  # the keys' name stays whole on one line
    lines = [("Talk", "Press your dictation key or say “Hey Jarvis”, then talk. The bar at the bottom shows whose "
                      "voice it is: yours in blue, Claude's in green."),
             ("Subtitles", "What Claude says moves along the top as it is said." if subtitles
              else "Turn on Subtitles in ☰ → Settings to read what Claude says along the top."),
             ("Apps", f"Browse and work right over the stage: {apps}.")]
    if windows:
        lines.append(("Windows", f"They open in the middle and stay in front. With several open, {deal} deal them "
                                 "like cards."))
    if shelves or panels:
        lines.append(("Your layout", "Rest the pointer on a panel or a shelf and click its pencil ✎: drag it "
                                     "anywhere, or size it by its corner."))
    lines.append(("Leaving", "Esc or F11 brings the console back and closes the apps opened here." if windows
                  else "Esc or F11 brings the console back."))
    return lines


def places_windows() -> bool:
    """Whether the console can place the desktop's windows now: on Windows always (in this process); on Linux when the
    console's GNOME extension answers."""
    if sys.platform.startswith("win"):
        return True
    from voice_console import windows_helper
    return windows_helper.running_version() is not None


def _wrapped_height(font: QFont, width: float, flags: int, words: str) -> float:
    return QFontMetricsF(font).boundingRect(QRectF(0, 0, width, 100_000), flags, words).height()


@dataclass
class FirstWordsPlace:
    """Where the card of the first time is drawn, and each piece of its words: where, what, in which letters and
    colour, aligned how."""
    card: QRectF
    pieces: list[tuple[QRectF, str, QFont, str, int]]


def place_first_words(lines: list[tuple[str, str]], width: float, height: float) -> FirstWordsPlace:
    """The card in the stage's middle (STAGE_AREA), as tall as its words: the title, why the stage is there, the lines
    with their headings in a column of their own, and how to close it. The letters shrink step by step until it fits
    the middle, as far as FIRST_SMALLEST; past that, only until it fits the screen, in whose middle it then stands."""
    u = height / DESIGN_HEIGHT
    left, top, share_wide, share_tall = STAGE_AREA
    room = QRectF(width * left, height * top, width * share_wide, height * share_tall)
    card_width = min(room.width() if width >= height else width * FIRST_UPRIGHT_WIDTH, FIRST_WIDEST * u)
    centred = int(Qt.AlignmentFlag.AlignHCenter) | int(Qt.TextFlag.TextWordWrap)
    plain = int(Qt.AlignmentFlag.AlignLeft) | int(Qt.TextFlag.TextWordWrap)
    scale = 1.0
    while True:
        title_font = _font(max(18, round(FIRST_TITLE_PX * u * scale)), QFont.Weight.DemiBold)
        words_font = _font(max(12, round(FIRST_PX * u * scale)))
        head_font = _font(words_font.pixelSize(), QFont.Weight.DemiBold)
        end_font = _font(max(11, round(FIRST_END_PX * u * scale)))
        letter = words_font.pixelSize()
        pad = max(14.0, FIRST_PAD * u * scale)
        inner = max(1.0, card_width - 2 * pad)
        heads = QFontMetricsF(head_font)
        head_width = max(heads.horizontalAdvance(head) for head, _ in lines) + letter
        text_width = max(1.0, inner - head_width)
        y, pieces = pad, []
        for words, font, colour, after in ((FIRST_TITLE, title_font, "#f0f6ff", letter * 0.5),
                                           (FIRST_WHY, words_font, "#c4d0e4", letter * 1.1)):
            tall = _wrapped_height(font, inner, centred, words)
            pieces.append((QRectF(pad, y, inner, tall), words, font, colour, centred))
            y += tall + after
        for head, words in lines:
            tall = _wrapped_height(words_font, text_width, plain, words)
            pieces.append((QRectF(pad, y, head_width, tall), head, head_font, "#8fbcff", plain))
            pieces.append((QRectF(pad + head_width, y, text_width, tall), words, words_font, "#e6ecf8", plain))
            y += tall + letter * 0.55
        y += letter * 0.55
        tall = _wrapped_height(end_font, inner, centred, FIRST_END)
        pieces.append((QRectF(pad, y, inner, tall), FIRST_END, end_font, "#93a1b8", centred))
        y += tall + pad
        if y <= room.height() or (scale <= FIRST_SMALLEST + 1e-9 and y <= height) or scale <= FIRST_LEAST + 1e-9:
            break
        scale = round(scale - 0.1, 2)
    x = (width - card_width) / 2
    top_of_card = max(0.0, (height - y) / 2 if y > room.height() else room.center().y() - y / 2)
    return FirstWordsPlace(QRectF(x, top_of_card, card_width, y),
                           [(rect.translated(x, top_of_card), words, font, colour, flags)
                            for rect, words, font, colour, flags in pieces])


def draw_first_words(painter: QPainter, width: float, height: float, place: FirstWordsPlace,
                     opacity: float = 1.0) -> None:
    """The stage dimmed, and the card over it."""
    painter.save()
    painter.setOpacity(opacity)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.fillRect(QRectF(0, 0, width, height), QColor(0, 0, 0, 130))
    u = height / DESIGN_HEIGHT
    painter.setPen(QPen(QColor(150, 190, 255, 90), max(1.0, 1.5 * u)))
    painter.setBrush(QColor(8, 12, 20, 235))
    painter.drawRoundedRect(place.card, 28 * u, 28 * u)
    for rect, words, font, colour, flags in place.pieces:
        painter.setFont(font)
        painter.setPen(QColor(colour))
        painter.drawText(rect, flags, words)
    painter.restore()


def cover_scale(width: int, height: int, video_width: int, video_height: int) -> tuple[float, float]:
    """How much of the video, along each side, a screen of width × height shows when the video covers it keeping
    its shape: 1 on the side that fits, less on the side that is cut."""
    screen, video = width / max(1, height), video_width / max(1, video_height)
    return (screen / video, 1.0) if screen < video else (1.0, video / screen)


class Wave:
    """The voice heard now, for a bar to draw (the full screen's, the conversation window's): the waveform, whose
    voice it is, and the bar's opacity. step() comes twenty times a second with each voice's level and colour."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.levels: list[float] = [0.0] * HISTORY
        self.speaker_color = "accent"
        self.heard_at: float | None = None
        self.bar = 0.0  # opacity, 0-1

    def step(self, levels: dict[str, tuple[float, str]]) -> None:
        now = self.clock()
        level, color = max(levels.values(), key=lambda value: value[0], default=(0.0, ""))
        if level > QUIET:
            self.speaker_color = color
            self.heard_at = now
        self.levels = self.levels[1:] + [max(0.0, min(1.0, level))]
        wanted = self.heard_at is not None and now - self.heard_at < HOLD_SECONDS
        self.bar = min(1.0, self.bar + FADE_IN) if wanted else max(0.0, self.bar - FADE_OUT)


def bar_size(width: float, height: float, image: QImage, share: float, tallest: float) -> tuple[float, float]:
    """A bar's size in a room `width` × `height`: `share` of its width, unless it would then be taller than `tallest`
    of its height (the bars' pictures are not all the same shape)."""
    wide = width * share
    if not image.isNull():
        wide = min(wide, height * tallest * image.width() / image.height())
    return wide, (wide * image.height() / image.width() if not image.isNull() else wide * 0.16)


def see_through(image: QImage) -> QImage:
    """A bar's picture with its black let through, each pixel as clear as it is dark: it lies over anything as the
    full screen's adds its light to the video (where there is no video under it to add to, a window's)."""
    image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    import numpy
    pixels = numpy.ndarray((image.height(), image.bytesPerLine() // 4, 4), numpy.uint8, image.bits())
    pixels[..., 3] = pixels[..., :3].max(axis=2)  # the colours stay as they are: premultiplied by that clearness
    return image


def draw_bar(painter: QPainter, rect: QRectF, image: QImage, inner: tuple, wave: Wave) -> None:
    """A bar's picture in `rect`, and in the room inside it (`inner`, shares of the picture) the wave's waveform:
    bars as tall as each step's level, in the voice's colour, with a soft halo. The painter's opacity and composition
    are the caller's."""
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    if not image.isNull():
        painter.drawImage(rect, image)
    left, top, right, bottom = inner
    room = QRectF(rect.x() + rect.width() * left, rect.y() + rect.height() * top,
                  rect.width() * (right - left), rect.height() * (bottom - top))
    levels = wave.levels
    step = room.width() / len(levels)
    bar = max(1.5, step * 0.5)
    color = QColor(COLORS.get(wave.speaker_color, COLORS["accent"]))
    middle = room.center().y()
    path = QPainterPath()
    for index, level in enumerate(levels):
        tall = max(2.0, level * room.height())
        x = room.x() + index * step + (step - bar) / 2
        path.addRoundedRect(QRectF(x, middle - tall / 2, bar, tall), bar / 2, bar / 2)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    glow = QColor(color)
    glow.setAlphaF(0.35)
    painter.setPen(QPen(glow, bar * 1.6))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)  # a soft halo around the bars
    core = QColor(color).lighter(135)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(core)
    painter.drawPath(path)


class SceneState(Wave):
    """What the stage shows, without drawing: the waveform of the voice heard, the bar's opacity, the glow, and
    whether a chat is on air. step() comes twenty times a second. No OpenGL here."""

    def __init__(self, clock=time.monotonic):
        super().__init__(clock)
        self.glow = 0.0
        self.glow_color = "accent"
        self.on_air = True
        self.claude = Claude()  # the chat on air, for the instruments
        self.record: Path | None = None  # that chat's own record, where the instruments read what Claude does
        self.routines: list | None = None  # the Claude app's routines as the console last read them (routines.py)
        self.save = lambda **changes: None  # writes the stage's settings (the console's scene.json)
        self.answer = lambda text: False  # sends the person's answer to the chat on air; whether it could

    def step(self, levels: dict[str, tuple[float, str]]) -> None:
        level, color = max(levels.values(), key=lambda value: value[0], default=(0.0, ""))
        if level > QUIET:
            strength = (level - QUIET) / (1 - QUIET)
            if strength >= self.glow * GLOW_FADE:
                self.glow_color = color
            self.glow = max(strength, self.glow * GLOW_FADE)
        else:
            self.glow *= GLOW_FADE
        super().step(levels)
        if self.glow < 0.02:
            self.glow = 0.0

    def flash(self) -> None:
        """The wake word: the glow lights up once, and the bar comes, ready for what is said next."""
        self.glow, self.glow_color = 1.0, "accent"
        self.heard_at = self.clock()


class Ticker:
    """The subtitles' tape, without drawing: sentences one after another, moving from right to left. A sentence is
    added at the right edge as it starts being said (after the one before, if that has not come in whole yet), and
    while it comes in the tape moves at the pace that brings its last word in just as it is said; between sentences,
    at a steady reading pace, which grows with the letters' height (`letter`, in pixels). `width(text)` measures a
    sentence as drawn; positions are in pixels from the left."""

    def __init__(self, width, clock=time.monotonic):
        self.width = width
        self.clock = clock
        self.items: list[list] = []  # [text, x, width]
        self.screen = 1920.0
        self.gap = 60.0
        self.letter = 40.0
        self._entering: tuple[float, float] | None = None  # (pace in px/s, until when) of the sentence coming in
        self._last = clock()

    def add(self, text: str, ms: int) -> None:
        text = " ".join(text.split())
        if not text:
            return
        w = self.width(text)
        x = self.screen if not self.items else max(self.screen, self.items[-1][1] + self.items[-1][2] + self.gap)
        self.items.append([text, x, w])
        reading = READING_PACE * self.letter
        seconds = max(0.5, ms / 1000)
        pace = (x + w - self.screen) / seconds  # all of it in by the time it is said
        self._entering = (max(reading * PACE_LEAST, min(reading * PACE_MOST, pace)), self.clock() + seconds)

    def advance(self, screen_width: float) -> None:
        now = self.clock()
        seconds, self._last = max(0.0, now - self._last), now
        self.screen = screen_width
        if not self.items:
            self._entering = None
            return
        pace = READING_PACE * self.letter
        if self._entering is not None:
            if now < self._entering[1]:
                pace = self._entering[0]
            else:
                self._entering = None
        behind = self.items[-1][1] + self.items[-1][2] - screen_width  # not in yet: catch up
        if self._entering is None and behind > 0:
            pace *= 1 + CATCH_UP * behind / screen_width
        step = pace * seconds
        for item in self.items:
            item[1] -= step
        self.items = [item for item in self.items if item[1] + item[2] > 0]

    @property
    def showing(self) -> bool:
        return bool(self.items)


VERTEX = """#version 130
out vec2 p;
void main() {
    vec2 corner = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    p = corner;
    gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0);
}"""

# NV12 to colour (BT.709, studio range, as the videos are made), the video covering the screen, the veil, the glow.
FRAGMENT = """#version 130
in vec2 p;
out vec4 color;
uniform sampler2D luma;
uniform sampler2D chroma;
uniform vec2 scale;
uniform float aspect;
uniform float veil;
uniform vec3 veilColor;
uniform vec3 glowColor;
uniform float glow;
uniform float opacity;
void main() {
    vec2 uv = vec2(0.5) + (vec2(p.x, 1.0 - p.y) - vec2(0.5)) * scale;
    float y = (texture(luma, uv).r - 16.0 / 255.0) * (255.0 / 219.0);
    vec2 c = (texture(chroma, uv).rg - vec2(128.0 / 255.0)) * (255.0 / 224.0);
    vec3 rgb = vec3(y + 1.5748 * c.y, y - 0.1873 * c.x - 0.4681 * c.y, y + 1.8556 * c.x);
    rgb = mix(clamp(rgb, 0.0, 1.0), veilColor, veil);
    vec2 q = (p - vec2(0.5)) * vec2(aspect, 1.0);
    float r = clamp(1.0 - length(q) / (0.6 * max(aspect, 1.0)), 0.0, 1.0);
    rgb = mix(rgb, glowColor, glow * r * r);
    color = vec4(rgb, opacity);
}"""


class VideoLayer:
    """The video on the card that draws the screen: two textures (brightness, colour) fed each frame, and the shader
    above. Made and used only with the window's OpenGL context current."""

    def __init__(self, width: int, height: int):
        self.width, self.height = width, height
        self.program: QOpenGLShaderProgram | None = None
        self.vao: QOpenGLVertexArrayObject | None = None
        self.luma: QOpenGLTexture | None = None
        self.chroma: QOpenGLTexture | None = None
        self.has_frame = False

    def create(self) -> bool:
        program = QOpenGLShaderProgram()
        if not (program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX)
                and program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, FRAGMENT)
                and program.link()):
            log.warning("scene: the video shader did not build: %s", program.log())
            return False
        self.program = program
        self.vao = QOpenGLVertexArrayObject()
        if not self.vao.create():
            self.vao = None  # an older context draws without one
        self.luma = self._texture(QOpenGLTexture.TextureFormat.R8_UNorm, QOpenGLTexture.PixelFormat.Red,
                                  self.width, self.height)
        self.chroma = self._texture(QOpenGLTexture.TextureFormat.RG8_UNorm, QOpenGLTexture.PixelFormat.RG,
                                    self.width // 2, self.height // 2)
        return True

    @staticmethod
    def _texture(fmt, pixels, width: int, height: int) -> QOpenGLTexture:
        texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
        texture.setFormat(fmt)
        texture.setSize(width, height)
        texture.setMinMagFilters(QOpenGLTexture.Filter.Linear, QOpenGLTexture.Filter.Linear)
        texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
        texture.allocateStorage(pixels, QOpenGLTexture.PixelType.UInt8)
        return texture

    def upload(self, functions, frame) -> None:
        luma_size = self.width * self.height
        functions.glPixelStorei(0x0CF5, 1)  # GL_UNPACK_ALIGNMENT: rows as they come
        self.luma.setData(QOpenGLTexture.PixelFormat.Red, QOpenGLTexture.PixelType.UInt8, frame)
        self.chroma.setData(QOpenGLTexture.PixelFormat.RG, QOpenGLTexture.PixelType.UInt8,
                            bytes(memoryview(frame)[luma_size:]))
        self.has_frame = True

    def draw(self, functions, width: int, height: int, state: SceneState, veil: float = VEIL, glow: bool = True,
             opacity: float = 1.0, veil_color: QColor | None = None, glow_color: QColor | None = None) -> None:
        """Draws the latest frame over the whole place (`width` × `height` device pixels): toned `veil` of the way
        towards `veil_color` (black by default), with the glow of `state` (in `glow_color`, or the stage's colour of
        its voice). `opacity` below 1 blends it over what is there (the intro's end)."""
        program = self.program
        functions.glViewport(0, 0, width, height)
        program.bind()
        program.setUniformValue1i(program.uniformLocation("luma"), 0)
        program.setUniformValue1i(program.uniformLocation("chroma"), 1)
        program.setUniformValue(program.uniformLocation("scale"),
                                QVector2D(*cover_scale(width, height, self.width, self.height)))
        program.setUniformValue1f(program.uniformLocation("aspect"), width / max(1, height))
        program.setUniformValue1f(program.uniformLocation("veil"), veil)
        under = veil_color or QColor(0, 0, 0)
        program.setUniformValue(program.uniformLocation("veilColor"),
                                QVector3D(under.redF(), under.greenF(), under.blueF()))
        tint = glow_color or QColor(COLORS.get(state.glow_color, COLORS["accent"]))
        program.setUniformValue(program.uniformLocation("glowColor"),
                                QVector3D(tint.redF(), tint.greenF(), tint.blueF()))
        program.setUniformValue1f(program.uniformLocation("glow"), state.glow * GLOW_SHARE if glow else 0.0)
        program.setUniformValue1f(program.uniformLocation("opacity"), opacity)
        if opacity < 1.0:
            functions.glEnable(0x0BE2)  # GL_BLEND
            functions.glBlendFunc(0x0302, 0x0303)  # GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA
        functions.glActiveTexture(0x84C0)  # GL_TEXTURE0
        self.luma.bind()
        functions.glActiveTexture(0x84C1)
        self.chroma.bind()
        if self.vao is not None:
            self.vao.bind()
        functions.glDrawArrays(0x0004, 0, 3)  # GL_TRIANGLES: one triangle that covers the screen
        if opacity < 1.0:
            functions.glDisable(0x0BE2)
        if self.vao is not None:
            self.vao.release()
        self.chroma.release()
        functions.glActiveTexture(0x84C0)
        self.luma.release()
        program.release()

    def destroy(self) -> None:
        for texture in (self.luma, self.chroma):
            if texture is not None:
                texture.destroy()
        if self.vao is not None:
            self.vao.destroy()
        self.luma = self.chroma = self.vao = self.program = None


class SceneWindow(QOpenGLWindow):
    """The stage, full screen on the console's screen. `leave()` is called when the person asks to leave (Esc, F11).
    `video`: the high-definition video and the decoder that feeds it (None: the console's picture loop of `kind`)."""

    def __init__(self, leave, state: SceneState, video: Video | None, video_decoder, kind: str | None,
                 bar: tuple[Path, tuple] | None, subtitles: bool = False, bar_size: str = DEFAULT_SIZE,
                 subtitle_size: str = DEFAULT_SIZE, intro: tuple[Video, object] | None = None,
                 instruments: tuple[InstrumentsView, Gatherer | None] | None = None, actions=None,
                 first_lines: list[tuple[str, str]] | None = None, clock=time.monotonic, still: Still | None = None,
                 depth: bool = False):
        super().__init__(QOpenGLWindow.UpdateBehavior.NoPartialUpdate)
        # Asked for by name: Mesa gives none unasked, and then Qt fills the whole rectangle around a see-through outline
        # or a clip (a clean Ubuntu with no NVIDIA card: the first-time card a flat blue square, 2026-11-05).
        surface = QSurfaceFormat.defaultFormat()
        surface.setStencilBufferSize(8)
        self.setFormat(surface)
        self.setTitle("Voice Console")
        self.leave = leave
        self.state = state
        self.video = video
        self.decoder = video_decoder
        self.still = still
        self._still_image: QImage | None = None  # the still, drawn by the painter where the card cannot (made once)
        # The 3D layer (depth3d.py): a still always (flat with 3D off), a video with depth only with 3D on.
        self.depth_layer: DepthLayer | None = None
        if still is not None:
            self.depth_layer = DepthLayer(still=still, on=depth, clock=clock)
        elif depth and video is not None and video_decoder and video.depth is not None:
            try:
                frames = DepthFrames(video.depth, video.frames)
            except (OSError, ValueError) as error:  # (zipfile.BadZipFile is a ValueError's kin: an OSError's not)
                log.warning("3D: %s could not be read: %s", video.depth.name, error)
                frames = None
            if frames is not None:
                self.depth_layer = DepthLayer(video_size=(video.width, video.height), depth=frames, clock=clock)
        self.layer = (VideoLayer(video.width, video.height)
                      if video is not None and video_decoder and self.depth_layer is None else None)
        self.player = (None if self.layer is not None or self.depth_layer is not None else
                       (LoopPlayer.for_kind(kind) if kind else None))
        self.note: tuple[str, float] | None = None  # a note on the stage, and until when
        self.bar_image = QImage(str(bar[0])) if bar is not None else QImage()
        self.bar_inner = bar[1] if bar is not None else (0.1, 0.25, 0.9, 0.75)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        # The video's own rate; a still in 3D at thirty a second, for the camera's drift; else twenty (the bar's).
        self.timer.setInterval(round(1000 / video.fps) if video is not None else
                               33 if self.depth_layer is not None and self.depth_layer.on else 50)
        self.timer.timeout.connect(self.update)
        self.cursor_timer = QTimer(self)
        self.cursor_timer.setSingleShot(True)
        self.cursor_timer.setInterval(CURSOR_REST_MS)
        self.cursor_timer.timeout.connect(self._rest_pointer)
        self.frames_shown = 0
        self.frame_failed = False  # a frame could not be drawn (said once in the log)
        self.subtitles = subtitles
        self.bar_width, self.bar_tallest = next((w, t) for name, _, w, t in BAR_SIZES if name == bar_size)
        self.subtitle_share = next(share for name, _, share in SUBTITLE_SIZES if name == subtitle_size)
        self.ticker = Ticker(self._measure)
        # The intro: its video and decoder, its layer, and where it is ("playing", "fading", or None: over).
        self.clock = clock
        self.intro_decoder = (intro[1] if intro is not None and (self.layer is not None or self.depth_layer is not None)
                              else None)
        self.intro_layer = VideoLayer(intro[0].width, intro[0].height) if self.intro_decoder is not None else None
        self.intro_phase: str | None = "playing" if self.intro_layer is not None else None
        self.intro_since = clock()
        # Its frames shown, and how many it has (0: not known): the blend into the stage begins while its last frames
        # still play, never on its last frame held still (it froze there for 0.8 s before, 2026-11-27).
        self.intro_frames = 0
        self.intro_length = intro[0].frames if intro is not None else 0
        self.intro_fps = intro[0].fps if intro is not None else 24
        # How smoothly it goes, for the log when it closes: frames drawn, the longest pause, the pauses over 0.1 s.
        self._swaps: list[float] = []  # [first, last, count, longest, pauses]
        self.frameSwapped.connect(self._swapped)
        self.instruments, self.gatherer = instruments if instruments is not None else (None, None)
        self.actions = actions  # stage_actions.StageActions: the shelves, the panels' places, the desktop
        self.resting = False  # the pointer rests (hidden): no pencil, no app's name
        self.hovered_panel: tuple | None = None  # (name, rect, unit) under the pointer
        self.editing: str | None = None  # the panel being moved or sized
        self._drag: tuple | None = None  # (what: "move" or "size", where it began, the rect and unit then)
        self._pointer = QPointF(-1, -1)
        # A question of Claude's with choices, in the chat on air: the one shown, the picks made, where it is drawn.
        self.questions = transcript.QuestionWatch()
        self.question: transcript.Message | None = None
        self.picks: list[set[int]] = []
        self.answered: dict[str, float] = {}  # questions answered from here, and when
        self.question_place: QuestionPlace | None = None
        self._question_for: tuple | None = None  # what the place was reckoned for
        self.question_hover: tuple | None = None  # (question, choice) under the pointer, or ("send",)
        self.question_timer = QTimer(self)
        self.question_timer.setInterval(QUESTION_LOOK_MS)
        self.question_timer.timeout.connect(self.look_question)
        # A picture shown in the middle: the picture and when it came; and its copy at the size drawn, for that size.
        self.picture: tuple[QImage, float] | None = None
        self._picture_drawn: tuple[tuple, QImage] | None = None
        # The card of the first time: its lines (None: it is over or was read before), when it came, where it is drawn.
        self.first_lines = first_lines
        self._first_since: float | None = None
        self._first_place: tuple[tuple, FirstWordsPlace] | None = None

    # Coming and going

    def open_on(self, screen) -> None:
        screen = screen or QGuiApplication.primaryScreen()  # never self.screen() (see the top of this file)
        if screen is not None:
            self.setScreen(screen)
            self.setGeometry(screen.geometry())
        self.showFullScreen()
        self.intro_since = self.clock()
        if self.intro_decoder is not None:
            self.intro_decoder.start()
        if self.decoder is not None:
            self.decoder.start()  # its first frames wait, ready, while the intro plays
        if self.player is not None:
            self.player.watch(self, True)
        if self.gatherer is not None:
            self.gatherer.start()
        if self.actions is not None:
            self.actions.stage_on(screen)
        self.timer.start()
        self.cursor_timer.start()
        self.look_question()
        self.question_timer.start()

    def leave_desktop(self) -> None:
        """Tells the desktop the stage is over: called before the console shows again, since the desktop deals every
        window shown while the stage is up into the stage's middle (the console was, at 2380×1555 on a 4K screen:
        three columns where it had one, 2026-11-03). shut() does it too, for a stage closed otherwise."""
        if self.actions is not None:
            self.actions.stage_off()

    def _swapped(self) -> None:
        now = time.monotonic()
        if not self._swaps:
            self._swaps = [now, now, 1, 0.0, 0]
            return
        gap = now - self._swaps[1]
        self._swaps[1] = now
        self._swaps[2] += 1
        self._swaps[3] = max(self._swaps[3], gap)
        self._swaps[4] += gap > 0.1

    def smoothness(self) -> str:
        """How smoothly the stage went: frames drawn a second, video frames, the longest pause and the pauses."""
        if len(self._swaps) < 5 or self._swaps[1] <= self._swaps[0]:
            return "no frames drawn"
        first, last, count, longest, pauses = self._swaps
        return (f"{count} frames drawn in {last - first:.0f} s ({(count - 1) / (last - first):.1f} a second), "
                f"{self.frames_shown} video frames, {pauses} pauses over 0.1 s, the longest {longest * 1000:.0f} ms")

    def shut(self) -> None:
        """Stops the video and lets go of everything the stage holds."""
        log.info("full screen: %s", self.smoothness())
        self.timer.stop()
        self.cursor_timer.stop()
        self.question_timer.stop()
        if self.gatherer is not None:
            self.gatherer.stop()
        if self.actions is not None:
            self.actions.stage_off()
            if self.actions.chooser is not None:
                self.actions.chooser.close()
        if self.decoder is not None:
            self.decoder.stop()
        if self.intro_decoder is not None:
            self.intro_decoder.stop()
        if self.player is not None:
            self.player.leave(self)
            self.player = None
        if self.context() is not None and (self.layer is not None or self.intro_layer is not None
                                           or self.depth_layer is not None):
            self.makeCurrent()
            for layer in (self.layer, self.intro_layer, self.depth_layer):
                if layer is not None and layer.program is not None:
                    layer.destroy()
            self.doneCurrent()
        elif self.depth_layer is not None and self.depth_layer.depth_frames is not None:
            self.depth_layer.depth_frames.close()
        self.layer = self.intro_layer = self.depth_layer = None
        self.close()
        self.deleteLater()  # by Qt, now: never later by the garbage collector (see the top of this file)

    # Drawing

    def initializeGL(self) -> None:
        if self.depth_layer is not None and not self.depth_layer.create():
            log.warning("3D: the card could not draw it: %s flat instead",
                        "the still" if self.still is not None else "the video")
            if self.depth_layer.depth_frames is not None:
                self.depth_layer.depth_frames.close()
            self.depth_layer = None
            if self.still is None and self.video is not None and self.decoder is not None:
                self.layer = VideoLayer(self.video.width, self.video.height)  # the video as it always was
        if self.layer is not None and not self.layer.create():
            self.layer = None  # the picture loop instead, if there is one
            if self.decoder is not None:
                self.decoder.stop()
                self.decoder = None
        if self.intro_layer is not None and ((self.layer is None and self.depth_layer is None)
                                             or not self.intro_layer.create()):
            self._end_intro()

    def paintGL(self) -> None:
        functions = self.context().functions()
        ratio = self.devicePixelRatio()
        width, height = round(self.width() * ratio), round(self.height() * ratio)
        painter = QPainter(self)
        try:
            self._paint(painter, functions, width, height, ratio)
        except Exception:
            # A drawing mistake costs that frame, never the console: an error left out of paintGL with the painter
            # still open ends the whole program (it did on Windows, 2026-11-03).
            if not self.frame_failed:
                log.exception("full screen: a frame could not be drawn")
            self.frame_failed = True
        finally:
            painter.end()

    def _paint(self, painter: QPainter, functions, width: int, height: int, ratio: float) -> None:
        if self.intro_phase is not None:
            self._draw_intro(painter, functions, width, height)
            return
        if self.layer is not None or self.depth_layer is not None:
            painter.beginNativePainting()
            if not self._draw_base(functions, width, height):
                functions.glClearColor(0, 0, 0, 1)
                functions.glClear(0x4000)  # GL_COLOR_BUFFER_BIT
            painter.endNativePainting()
            self._look_at_pace()
        else:
            self._draw_picture(painter)
        if self.instruments is not None:
            readings = self.gatherer.readings() if self.gatherer is not None else Readings()
            self.instruments.draw(painter, self.width(), self.height(), readings, self.state.claude, ratio,
                                  budget=1)  # one panel a frame: never all of them in one (see InstrumentsView.draw)
            self._draw_editing(painter)
        self._draw_bar(painter)
        self._draw_note(painter)
        self._draw_shown_picture(painter)
        self._draw_question(painter)
        self._draw_subtitles(painter)
        self._draw_off_air(painter)
        self._draw_first_words(painter)

    # The card of the first time

    def first_words_up(self) -> bool:
        """Whether the card shows now: never over the intro."""
        return self.first_lines is not None and self.intro_phase is None

    def _draw_first_words(self, painter: QPainter) -> None:
        if not self.first_words_up():
            return
        size = (self.width(), self.height())
        if self._first_place is None or self._first_place[0] != size:
            self._first_place = (size, place_first_words(self.first_lines, *size))
        if self._first_since is None:
            self._first_since = self.clock()
        opacity = min(1.0, (self.clock() - self._first_since) / FIRST_FADE)
        draw_first_words(painter, *size, self._first_place[1], opacity)

    def close_first_words(self) -> None:
        """The card is read, for good."""
        self.first_lines = self._first_place = None
        self.state.save(firstWordsRead=True)
        log.info("full screen: the first words were read")

    # The intro

    def _draw_intro(self, painter: QPainter, functions, width: int, height: int) -> None:
        """The intro at full brightness, then, as it ends, the stage's video blended in over it. Nothing else on the
        screen meanwhile."""
        now = self.clock()
        frame = self.intro_decoder.take()
        if self.instruments is not None:  # their pictures made ready meanwhile, one a frame: none missing after it
            readings = self.gatherer.readings() if self.gatherer is not None else Readings()
            self.instruments.draw(None, self.width(), self.height(), readings, self.state.claude,
                                  self.devicePixelRatio(), budget=1)
        painter.beginNativePainting()
        if frame is not None:
            self.intro_layer.upload(functions, frame)
            self.intro_frames += 1
        blend_frames = round(INTRO_FADE_SECONDS * self.intro_fps)
        if self.intro_phase == "playing" and (
                self.intro_decoder.finished
                or (self.intro_length and self.intro_frames >= self.intro_length - blend_frames)
                or (not self.intro_layer.has_frame and now - self.intro_since > INTRO_WAIT_SECONDS)):
            self.skip_intro()
        if self.intro_layer.has_frame:
            self.intro_layer.draw(functions, width, height, self.state, veil=0.0, glow=False)
        else:
            functions.glClearColor(0, 0, 0, 1)
            functions.glClear(0x4000)
        if self.intro_phase == "fading":
            share = min(1.0, (now - self.intro_since) / INTRO_FADE_SECONDS)
            self._draw_base(functions, width, height, opacity=share)
            if share >= 1.0:
                self._end_intro()
        painter.endNativePainting()

    def skip_intro(self) -> None:
        """From the intro to the stage: the blend begins now."""
        if self.intro_phase == "playing":
            self.intro_phase = "fading"
            self.intro_since = self.clock()

    def _end_intro(self) -> None:
        self.intro_phase = None
        if self.intro_decoder is not None:
            # Stopped on a thread of its own: ending its process and its reading took the stage 0.1 s, a jolt just as
            # the stage's own video took over (2026-11-27).
            threading.Thread(target=self.intro_decoder.stop, name="intro-stop", daemon=True).start()
            self.intro_decoder = None
        if self.intro_layer is not None and self.context() is not None and self.intro_layer.program is not None:
            self.intro_layer.destroy()  # (called while drawing: the context is current)
        self.intro_layer = None

    def _draw_base(self, functions, width: int, height: int, opacity: float = 1.0) -> bool:
        """The stage's video or still (in 3D where it is on), with the video's next frame if one is ready; False when
        there is nothing to draw yet."""
        frame = self.decoder.take() if self.decoder is not None else None
        if self.depth_layer is not None:
            if frame is not None:
                self.depth_layer.upload(functions, frame)
                self.frames_shown += 1
            if not self.depth_layer.has_frame:
                return False
            self.depth_layer.draw(functions, width, height, self.state.glow * GLOW_SHARE,
                                  QColor(COLORS.get(self.state.glow_color, COLORS["accent"])), VEIL, opacity,
                                  voice=self.state.glow)
            return True
        if frame is not None:
            self.layer.upload(functions, frame)
            self.frames_shown += 1
        if not self.layer.has_frame:
            return False
        self.layer.draw(functions, width, height, self.state, opacity=opacity)
        return True

    def _look_at_pace(self) -> None:
        """With 3D on: a card that gives far fewer frames than the stage asks for is too slow for it. The 3D goes off
        there (the stage as it always was), the log and the stage say so. Looked at once a second."""
        layer = self.depth_layer
        now = time.monotonic()
        if layer is None or not layer.on or len(self._swaps) < 5 or now - getattr(self, "_pace_looked", 0.0) < 1.0:
            return
        self._pace_looked = now
        since = getattr(self, "_pace_since", None)
        if since is None:
            self._pace_since = (now, self._swaps[2])
            return
        started, counted = since
        if now - started < SLOW_AFTER_SECONDS:
            return
        asked = (now - started) * 1000 / max(1, self.timer.interval())
        got = self._swaps[2] - counted
        self._pace_since = (now, self._swaps[2])
        if got < asked * SLOW_SHARE:
            layer.on = False
            self.note = ("3D is off: this graphics card is too slow for it.", self.clock() + NOTE_SECONDS)
            log.warning("3D: %d frames drawn of %d asked for: off, too slow for this card", got, round(asked))

    def _draw_note(self, painter: QPainter) -> None:
        if self.note is None or self.clock() > self.note[1]:
            self.note = None
            return
        font = _font(max(14, round(self.height() * 0.018)))
        painter.setFont(font)
        painter.setPen(QColor(236, 242, 255, 230))
        rect = QRectF(0, self.height() * 0.62, self.width(), self.height() * 0.06)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.note[0])

    def _draw_picture(self, painter: QPainter) -> None:
        """Without the card's decoder: the console's picture loop (or the still, flat), veiled and glowing as the video
        would be."""
        painter.fillRect(QRectF(0, 0, self.width(), self.height()), Qt.GlobalColor.black)
        if self.still is not None and self._still_image is None:
            self._still_image = QImage(str(self.still.picture))
        image = (self._still_image if self._still_image is not None else
                 self.player.image() if self.player is not None else QImage())
        if not image.isNull():
            sx, sy = cover_scale(self.width(), self.height(), image.width(), image.height())
            w, h = self.width() / sx, self.height() / sy
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h), image)
        painter.fillRect(QRectF(0, 0, self.width(), self.height()), QColor(0, 0, 0, round(255 * VEIL)))
        if self.state.glow > 0:
            middle = QPointF(self.width() / 2, self.height() / 2)
            gradient = QRadialGradient(middle, max(self.width(), self.height()) * 0.6)
            color = QColor(COLORS.get(self.state.glow_color, COLORS["accent"]))
            color.setAlphaF(self.state.glow * GLOW_SHARE)
            gradient.setColorAt(0, color)
            color.setAlphaF(0)
            gradient.setColorAt(1, color)
            painter.fillRect(QRectF(0, 0, self.width(), self.height()), gradient)

    def bar_rect(self) -> QRectF:
        width, height = bar_size(self.width(), self.height(), self.bar_image, self.bar_width, self.bar_tallest)
        return QRectF((self.width() - width) / 2, self.height() * (1 - BAR_BOTTOM) - height, width, height)

    def _draw_bar(self, painter: QPainter) -> None:
        opacity = self.state.bar
        if opacity <= 0:
            return
        painter.save()
        painter.setOpacity(opacity)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)  # light over the video: black vanishes
        draw_bar(painter, self.bar_rect(), self.bar_image, self.bar_inner, self.state)
        painter.restore()

    # Subtitles

    def say(self, text: str, ms: int) -> None:
        """A sentence Claude starts saying now, playing for `ms`: onto the subtitles' tape, if they are on."""
        if self.subtitles:
            self.ticker.screen = float(self.width())
            self.ticker.letter = float(self._subtitle_font().pixelSize())
            self.ticker.gap = self.ticker.letter * SUBTITLE_GAP
            self.ticker.add(text, ms)

    def _subtitle_font(self) -> QFont:
        font = QFont()
        font.setPixelSize(max(14, round(self.height() * self.subtitle_share)))
        font.setWeight(QFont.Weight.DemiBold)
        return font

    def _measure(self, text: str) -> float:
        return QFontMetricsF(self._subtitle_font()).horizontalAdvance(text)

    def _draw_subtitles(self, painter: QPainter) -> None:
        if not self.subtitles:
            return
        self.ticker.advance(float(self.width()))
        if not self.ticker.showing or self.question_place is not None:
            return  # a question shows in their place, saying the same
        font = self._subtitle_font()
        size = font.pixelSize()
        top = self.height() * SUBTITLE_TOP
        band = QRectF(0, top - size * 0.6, self.width(), size * 2.6)
        painter.save()
        shade = QLinearGradient(band.topLeft(), band.bottomLeft())  # a soft dark band: the words read on any video
        shade.setColorAt(0.0, QColor(0, 0, 0, 0))
        shade.setColorAt(0.5, QColor(0, 0, 0, 120))
        shade.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(band, shade)
        painter.setFont(font)
        baseline = top + QFontMetricsF(font).ascent()
        for text, x, _ in self.ticker.items:
            painter.setPen(QColor(0, 0, 0, 170))
            painter.drawText(QPointF(x + size * 0.06, baseline + size * 0.06), text)
            painter.setPen(QColor(240, 246, 255))
            painter.drawText(QPointF(x, baseline), text)
        painter.restore()

    def _off_air_font(self) -> QFont:
        font = QFont()
        font.setPixelSize(round(max(14.0, self.height() * 0.018)))
        font.setBold(True)
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 115)
        return font

    def off_air_rect(self) -> QRectF:
        font = self._off_air_font()
        size = float(font.pixelSize())
        width = QFontMetricsF(font).horizontalAdvance("OFF AIR") + size * 2.2
        height = size * 2.0
        margin = self.height() * 0.035
        return QRectF(self.width() - margin - width, margin, width, height)

    def _draw_off_air(self, painter: QPainter) -> None:
        if self.state.on_air:
            return
        font = self._off_air_font()
        size = float(font.pixelSize())
        painter.save()
        painter.setFont(font)
        text = "OFF AIR"
        rect = self.off_air_rect()
        height = rect.height()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#e5484d"), max(1.5, size * 0.12)))
        painter.setBrush(QColor(0, 0, 0, 140))
        painter.drawRoundedRect(rect, height / 2, height / 2)
        painter.setPen(QColor("#ff8a8d"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    # A question with choices

    def look_question(self) -> None:
        """The chat on air's open question now: a new one is shown with no picks; one answered from here stays away
        while the chat takes the answer."""
        question = self.questions.look(self.state.record)
        if self.questions.new_pictures and self.intro_phase is None:
            self.show_picture(self.questions.new_pictures[-1])  # several at once: the newest
        now = self.clock()
        self.answered = {key: at for key, at in self.answered.items() if now - at < ANSWER_HOLD_SECONDS}
        if question is not None and question.id in self.answered:
            question = None
        if (question.id if question else None) != (self.question.id if self.question else None):
            self.question = question
            self.picks = [set() for _ in question.choices] if question is not None else []
            self.question_hover = None
            self.question_place = None

    # A picture in the middle

    def show_picture(self, attachment: transcript.Attachment) -> bool:
        """A picture that came in the chat on air: shown in the stage's middle for PICTURE_SECONDS, in the place of one
        still showing; not while a window of the person's is over the middle (stage_actions.middle_free). Whether it
        shows."""
        if self.actions is not None and not self.actions.middle_free():
            log.info("full screen: a picture came, a window is in the middle: not shown")
            return False
        image = pictures.load(attachment)
        if image is None or image.isNull():
            return False
        self.picture = (image, self.clock())
        self._picture_drawn = None
        return True

    def picture_rect(self, image: QImage) -> QRectF:
        """Where the picture is drawn: as large as PICTURE_SHARE of the stage's middle allows, in its middle."""
        left, top, width, height = STAGE_AREA
        room = QRectF(self.width() * left, self.height() * top, self.width() * width, self.height() * height)
        scale = min(room.width() * PICTURE_SHARE / max(1, image.width()),
                    room.height() * PICTURE_SHARE / max(1, image.height()))
        w, h = image.width() * scale, image.height() * scale
        return QRectF(room.center().x() - w / 2, room.center().y() - h / 2, w, h)

    def picture_opacity(self) -> float:
        """How much the picture shows now: coming in, shown, going; 0 once its time is over."""
        if self.picture is None:
            return 0.0
        age = self.clock() - self.picture[1]
        if age >= PICTURE_SECONDS:
            return 0.0
        return max(0.0, min(1.0, age / PICTURE_FADE, (PICTURE_SECONDS - age) / PICTURE_FADE))

    def _draw_shown_picture(self, painter: QPainter) -> None:
        if self.picture is None:
            return
        opacity = self.picture_opacity()
        if opacity <= 0 and self.clock() - self.picture[1] >= PICTURE_SECONDS:
            self.picture = self._picture_drawn = None
            return
        image = self.picture[0]
        rect = self.picture_rect(image)
        ratio = self.devicePixelRatio()
        size = (round(rect.width() * ratio), round(rect.height() * ratio))
        if self._picture_drawn is None or self._picture_drawn[0] != size:  # made once at the size drawn
            self._picture_drawn = (size, image.scaled(size[0], size[1], Qt.AspectRatioMode.IgnoreAspectRatio,
                                                      Qt.TransformationMode.SmoothTransformation))
        radius = max(6.0, rect.height() * 0.02)
        painter.save()
        painter.setOpacity(opacity)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        for spread, alpha in ((18, 40), (9, 70), (3, 110)):  # a soft shadow around it, over the video
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(rect.adjusted(-spread, -spread, spread, spread), radius + spread, radius + spread)
        frame = QPainterPath()
        frame.addRoundedRect(rect, radius, radius)
        painter.setClipPath(frame)
        painter.drawImage(rect, self._picture_drawn[1])
        painter.restore()

    def obstacles(self) -> list[QRectF]:
        """What the question must not cover: the panels and shelves on the stage, and OFF AIR while it shows."""
        rects = []
        if self.instruments is not None:
            rects = [QRectF(rect) for _, rect, _ in self.instruments.layout_places(self.width(), self.height())]
        if not self.state.on_air:
            rects.append(self.off_air_rect())
        return rects

    def _place_question(self) -> QuestionPlace | None:
        if self.question is None or self.intro_phase is not None:
            return None
        obstacles = self.obstacles()
        key = (self.question.id, self.width(), self.height(),
               tuple((r.x(), r.y(), r.width(), r.height()) for r in obstacles))
        if key != self._question_for or self.question_place is None:
            room = question_room(self.width(), self.height(), obstacles, self.height() * STAGE_AREA[1])
            self.question_place = place_question(self.question.choices, room, self.height())
            self._question_for = key
        return self.question_place

    def _draw_question(self, painter: QPainter) -> None:
        place = self.question_place = self._place_question()
        if place is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        wrap = int(Qt.AlignmentFlag.AlignHCenter) | int(Qt.TextFlag.TextWordWrap)
        for rect, words in place.words:
            self._halo_text(painter, rect, wrap, words, place.question_font)
        painter.setFont(place.choice_font)
        metrics = QFontMetricsF(place.choice_font)
        letter = place.choice_font.pixelSize()
        for rect, number, index, label in place.buttons:
            picked = index in self.picks[number]
            hovered = self.question_hover == (number, index) and not self.resting
            self._button(painter, rect, metrics.elidedText(label, Qt.TextElideMode.ElideRight, rect.width() - letter),
                         picked, hovered, True)
        if place.send is not None:
            ready = all(self.picks)
            self._button(painter, place.send, "Send", False, self.question_hover == ("send",) and not self.resting,
                         ready)
        painter.restore()

    @staticmethod
    def _halo_text(painter: QPainter, rect: QRectF, flags: int, text: str, font: QFont) -> None:
        """Light words with a dark halo around their letters: they read over the video's bright parts too."""
        painter.setFont(font)
        reach = max(1.0, font.pixelSize() * 0.06)
        painter.setPen(QColor(0, 0, 0, 120))
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)):
            painter.drawText(rect.translated(dx * reach, dy * reach), flags, text)
        painter.setPen(QColor(240, 246, 255))
        painter.drawText(rect, flags, text)

    @staticmethod
    def _button(painter: QPainter, rect: QRectF, label: str, picked: bool, hovered: bool, ready: bool) -> None:
        radius = rect.height() / 2
        accent = QColor(COLORS["accent"])
        if picked:
            fill, edge = QColor(accent.red(), accent.green(), accent.blue(), 225), accent.lighter(130)
        elif hovered and ready:
            fill, edge = QColor(30, 52, 92, 225), accent.lighter(120)
        else:
            fill, edge = QColor(14, 20, 32, 205), QColor(150, 190, 255, 120 if ready else 50)
        painter.setPen(QPen(edge, max(1.0, rect.height() * 0.04)))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, radius, radius)
        painter.setPen(QColor(240, 246, 255) if ready else QColor(240, 246, 255, 110))
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), label)

    def _question_at(self, point: QPointF) -> tuple | None:
        place = self.question_place
        if place is None:
            return None
        for rect, number, index, _ in place.buttons:
            if rect.contains(point):
                return number, index
        if place.send is not None and place.send.contains(point):
            return ("send",)
        return None

    def _press_question(self, point: QPointF, event) -> bool:
        """A click on the question's buttons: one question with one answer is sent at once; otherwise a pick (one per
        question unless it takes several), and Send sends them once every question has one. True when it was theirs."""
        found = self._question_at(point)
        if found is None or event.button() != Qt.MouseButton.LeftButton or self.question is None:
            return False
        choices = self.question.choices
        if found == ("send",):
            if all(self.picks):
                picks = [[choices[n].options[i] for i in sorted(chosen)] for n, chosen in enumerate(self.picks)]
                self._send_answer(transcript.answer_text(choices, picks))
            return True
        number, index = found
        if len(choices) == 1 and not choices[0].many:
            self.picks = [{index}]
            self._send_answer(choices[0].options[index])
            return True
        chosen = self.picks[number]
        if index in chosen:
            chosen.discard(index)
        elif choices[number].many:
            chosen.add(index)
        else:
            self.picks[number] = {index}
        return True

    def _send_answer(self, text: str) -> None:
        if self.question is None or self.state.answer(text) is False:
            return
        self.answered[self.question.id] = self.clock()
        self.question = None
        self.question_place = None
        self.picks = []

    # Moving and sizing the panels

    def _unit(self) -> float:
        return self.height() / DESIGN_HEIGHT

    def pencil(self, rect: QRectF) -> tuple[QPointF, float]:
        """Where a panel's pencil is: its middle and its radius."""
        u = self._unit()
        return QPointF(rect.right() - 28 * u, rect.top() + 28 * u), 20 * u

    def handle(self, rect: QRectF) -> tuple[QPointF, float]:
        """Where the corner that sizes the panel being edited is."""
        u = self._unit()
        return QPointF(rect.right() - 16 * u, rect.bottom() - 16 * u), 16 * u

    @staticmethod
    def _within(point: QPointF, place: tuple[QPointF, float]) -> bool:
        center, radius = place
        return (point.x() - center.x()) ** 2 + (point.y() - center.y()) ** 2 <= (radius * 1.3) ** 2

    def _place_of(self, name: str) -> tuple[str, QRectF, float] | None:
        return next((p for p in self.instruments.layout_places(self.width(), self.height()) if p[0] == name), None)

    def start_editing(self, name: str) -> None:
        if name in EDITABLE:
            self.editing = name

    def stop_editing(self) -> None:
        if self.editing is not None:
            self.editing = None
            self._drag = None
            if self.actions is not None:
                self.actions.save_places()

    def _draw_editing(self, painter: QPainter) -> None:
        u = self._unit()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = QColor(COLORS["accent"])
        if self.editing is not None:
            place = self._place_of(self.editing)
            if place is not None:
                rect = place[1]
                pen = QPen(accent, max(1.5, 2 * u), Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(-4 * u, -4 * u, 4 * u, 4 * u), 24 * u, 24 * u)
                center, radius = self.handle(rect)
                painter.setPen(QPen(QColor(255, 255, 255), max(1.0, 1.5 * u)))
                painter.setBrush(accent)
                painter.drawEllipse(center, radius, radius)
                font = QFont()
                font.setPixelSize(max(11, round(17 * u)))
                painter.setFont(font)
                hint = "Drag to move · the corner to size · Esc when done"
                width = QFontMetricsF(font).horizontalAdvance(hint) + 28 * u
                above = rect.top() - 44 * u if rect.top() > 60 * u else rect.bottom() + 12 * u
                box = QRectF(rect.left(), above, width, 32 * u)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(8, 12, 20, 200))
                painter.drawRoundedRect(box, 16 * u, 16 * u)
                painter.setPen(QColor(236, 242, 255))
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, hint)
        elif self.hovered_panel is not None and not self.resting:
            center, radius = self.pencil(self.hovered_panel[1])
            painter.setPen(QPen(QColor(150, 190, 255, 140), max(1.0, 1.4 * u)))
            painter.setBrush(QColor(14, 20, 32, 210))
            painter.drawEllipse(center, radius, radius)
            font = QFont()
            font.setPixelSize(max(11, round(22 * u)))
            painter.setFont(font)
            painter.setPen(QColor(236, 242, 255))
            painter.drawText(QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius),
                             Qt.AlignmentFlag.AlignCenter, "✎")
        hovered = self.instruments.hovered
        if hovered is not None and self.editing is None and not self.resting:
            apps = self.instruments.shelves.get(hovered[0], [])
            place = self._place_of(f"shelf-{hovered[0]}")
            if place is not None and hovered[1] < len(apps):
                name, rect, unit = place
                middle = rect.top() + (SHELF_PAD + hovered[1] * TILE + TILE / 2) * unit
                font = QFont()
                font.setPixelSize(max(11, round(19 * u)))
                font.setWeight(QFont.Weight.DemiBold)
                painter.setFont(font)
                words = apps[hovered[1]].name
                width = QFontMetricsF(font).horizontalAdvance(words) + 32 * u
                left = rect.right() + 12 * u if hovered[0] == "left" else rect.left() - 12 * u - width
                box = QRectF(left, middle - 20 * u, width, 40 * u)
                painter.setPen(QPen(QColor(150, 190, 255, 90), max(1.0, u)))
                painter.setBrush(QColor(8, 12, 20, 215))
                painter.drawRoundedRect(box, 20 * u, 20 * u)
                painter.setPen(QColor(236, 242, 255))
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, words)
        painter.restore()

    # The keys and the pointer

    def keyPressEvent(self, event) -> None:
        if self.first_words_up() and event.key() not in HELD_KEYS:
            self.close_first_words()
            return
        if event.key() == Qt.Key.Key_Escape and self.editing is not None:
            self.stop_editing()
            return
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_F11):
            self.leave()
            return
        if self.intro_phase == "playing":
            self.skip_intro()
            return
        direction = self.actions.direction(event.key()) if self.actions is not None else None
        if direction is not None:
            self.actions.cycle(direction)
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if self.intro_phase is not None:
            self.skip_intro()
            return
        if self.first_words_up():
            self.close_first_words()
            return
        point = event.position()
        if self._press_question(point, event):
            return
        if self.instruments is not None:
            if self._press(point, event):
                return
        super().mousePressEvent(event)

    def _press(self, point: QPointF, event) -> bool:
        """A click on the stage's panels and shelves; True when it was theirs."""
        width, height = self.width(), self.height()
        if self.editing is not None:
            place = self._place_of(self.editing)
            if place is not None and event.button() == Qt.MouseButton.LeftButton:
                name, rect, unit = place
                if self._within(point, self.handle(rect)):
                    self._drag = ("size", point, QRectF(rect), unit)
                    return True
                if rect.contains(point):
                    self._drag = ("move", point, QRectF(rect), unit)
                    return True
            self.stop_editing()
            return True
        found = self.instruments.hit(point.x(), point.y(), width, height)
        if found is None:
            return False
        if event.button() == Qt.MouseButton.LeftButton and self._within(point, self.pencil(found[1])):
            self.start_editing(found[0])
            return True
        shelf = self.instruments.shelf_hit(point.x(), point.y(), width, height)
        if shelf is None or self.actions is None:
            return True
        side, index = shelf
        count = len(self.instruments.shelves.get(side, []))
        if event.button() == Qt.MouseButton.RightButton:
            menu = self.actions.menu_for(side, index)
            if menu is not None:
                menu.exec(event.globalPosition().toPoint())
        elif event.button() == Qt.MouseButton.LeftButton:
            if index < count:
                self.actions.open_app(side, index)
            else:
                self.actions.add_app(side, near=self)
        return True

    def mouseMoveEvent(self, event) -> None:
        self.unsetCursor()
        self.resting = False
        self.cursor_timer.start()
        point = event.position()
        self._pointer = point
        self.question_hover = self._question_at(point)
        if self.instruments is not None:
            width, height = self.width(), self.height()
            if self._drag is not None and self.editing is not None:
                what, start, rect, unit = self._drag
                dx, dy = point.x() - start.x(), point.y() - start.y()
                if what == "move":
                    self.instruments.keep(self.editing, rect.translated(dx, dy), unit, width, height)
                else:
                    grow = (rect.height() + dy) / rect.height() if self.editing == "strip" else max(
                        (rect.width() + dx) / rect.width(), (rect.height() + dy) / rect.height())
                    base = height / DESIGN_HEIGHT
                    new_unit = max(SCALE_LEAST * base, min(SCALE_MOST * base, unit * grow))
                    self.instruments.keep(self.editing, rect, new_unit, width, height)
            else:
                self.hovered_panel = self.instruments.hit(point.x(), point.y(), width, height)
                self.instruments.hovered = self.instruments.shelf_hit(point.x(), point.y(), width, height)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag is not None:
            self._drag = None
            if self.actions is not None:
                self.actions.save_places()
            return
        super().mouseReleaseEvent(event)

    def _rest_pointer(self) -> None:
        if self._drag is not None:
            return
        self.resting = True
        self.setCursor(QCursor(Qt.CursorShape.BlankCursor))

    def closeEvent(self, event) -> None:
        self.timer.stop()
        super().closeEvent(event)


def make_scene(leave, state: SceneState, settings: dict, background: str):
    """The stage as chosen in Settings: its video on the chosen card when the card's decoder can be used, else the
    console's picture loop of the same video."""
    available = videos()
    pictures_there = stills()
    kind = scene_kind(chosen_video(settings), background, {**available, **pictures_there})
    still = pictures_there.get(kind) if kind else None
    video = available.get(kind) if kind and still is None else None
    video_decoder = None
    if video is not None and decoding.available():
        card = video_decoder_card(settings)
        video_decoder = decoding.LoopDecoder(video.path, video.width, video.height, card,
                                             nvidia_decoder=decoding.has_element("nvh264dec"))
    loop_kind = kind if kind in LOOPS else background
    intro = None
    chosen = intros().get(chosen_intro(settings))
    if chosen is not None and (video_decoder is not None or (still is not None and decoding.available())):
        intro = (chosen, decoding.LoopDecoder(chosen.path, chosen.width, chosen.height, video_decoder_card(settings),
                                              nvidia_decoder=decoding.has_element("nvh264dec"), loop=False))
    from voice_console import shelves as shelves_module
    from voice_console import stage_actions
    layout = chosen_layout(settings)
    wanted = shown(settings) if layout != NO_INSTRUMENTS else set()
    apps = shelves_module.installed() if shelves_on(settings) else []
    theme = shelves_module.icon_theme() if apps else None
    on_shelves = stage_actions.shelf_apps(shelves_module.chosen_shelves(settings, apps), apps, theme) if apps else {}
    view = InstrumentsView(layout if wanted else NO_INSTRUMENTS, wanted, city=bool(chosen_city(settings)),
                           places=chosen_places(settings), shelves=on_shelves)
    gatherer = None
    if wanted:
        bus = None
        if sys.platform.startswith("linux"):
            from voice_console.session_bus import SessionBus
            bus = SessionBus  # the music playing (MPRIS)
        gatherer = Gatherer(settings, claude=lambda: state.record, bus_factory=bus, routines=lambda: state.routines)
    actions = stage_actions.StageActions(settings, state.save, view, apps, theme)
    first_lines = None
    if settings.get("firstWordsRead") is not True:
        first_lines = first_words(actions.keys, subtitles_on(settings), bool(apps), bool(wanted), places_windows())
    return SceneWindow(leave, state, video if video_decoder else None, video_decoder, loop_kind,
                       bar_room(chosen_bar(settings)), subtitles=subtitles_on(settings),
                       bar_size=chosen_size(settings, "barSize"), subtitle_size=chosen_size(settings, "subtitleSize"),
                       intro=intro, instruments=(view, gatherer), actions=actions, first_lines=first_lines,
                       still=still, depth=depth_on(settings))


def video_decoder_card(settings: dict):
    """The card chosen for the full screen's video (gpus.Card), or None: automatic."""
    key = chosen_card(settings)
    return next((c for c in gpus.cards() if c.key == key), None) if key != gpus.AUTOMATIC else None
