"""The windows' background, chosen in Settings: the theme's plain colour (the default), the digital rain (rain.py), or
one of three looping videos (backgrounds/: a holographic core, deep space, a neural network; made in
design/backgrounds/v2). The console's content goes on top of it, in the backdrop's layout.

A video covers the window and keeps its shape: what does not fit is cut at the edges, the middle stays. In the dark
theme a veil of the theme's own colour lies over it, so the text on top reads well. In the light theme it shows as it
is, with no veil (the person's choice, 2026-11-03: a light veil washed it out): the cards stay light, and what lies on
the video outside them, the title and the headings, turns white (widgets.over_video). While a voice is
heard, a glow rises from the middle of the window in that voice's colour (the graphs' colours: you blue, Claude green),
and the wake word lights it once.

A video is its frames as JPEG pictures in a zip (design/backgrounds/v2/make_assets.py), 12 a second: Qt decodes JPEG
on every system with no video library, at half the processor time of an animated WebP (measured 02/11/2026). One
player per video serves every window that shows it (the console's and the conversation's): it reads the zip once, keeps
it in memory (6-19 MB), decodes one frame at a time, and rests while none of those windows is seen.

While the full screen is up (stage_up), the background of every window on its monitor rests, whether it stands behind
the full screen or not: a video the graphics card draws into a window the full screen covers waits about a second for
each frame on NVIDIA's driver (XWayland), and the full screen with it, as both are drawn on the same thread. Measured
2026-11-03: a conversation window left behind the full screen took its video down to one frame a second. A window on
another monitor is seen, and its video goes on (2026-11-04: the full screen on its own monitor, the conversation's video
stood still beside it); one moved onto the full screen's monitor rests. Where windows' places are not known (Wayland
itself), every window's background rests."""

from __future__ import annotations

import json
import weakref
import zipfile
from pathlib import Path

import shiboken6

from PySide6.QtCore import QBuffer, QByteArray, QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QImage, QImageReader, QPainter, QPixmap, QRadialGradient

from voice_console import theme
from voice_console.rain import RainBackdrop

LOOK_FILE = "look.json"  # in the settings folder: the background chosen
PLAIN = "plain"
RAIN = "rain"
LOOPS_FOLDER = Path(__file__).with_name("backgrounds")
# What Settings offers, in its order: the kind kept in look.json, and the name the person reads.
KINDS = [(PLAIN, "Off"), (RAIN, "Digital rain"), ("core", "AI core"), ("space", "Deep space"),
         ("space2", "Deep space II"), ("network", "Neural network")]
LOOPS = {"core", "space", "space2", "network"}
VEIL = {True: 0.28, False: 0.0}  # how much of the theme's window colour lies over a video, dark and light
GLOW_SHARE = 0.30  # the strongest glow, as see-through colour at the middle
GLOW_FADE = 0.88  # a step without a louder voice keeps this much of the glow (twenty steps a second)
GLOW_FLOOR = 0.02  # below this the glow is gone
GLOW_QUIET = 0.3  # a level this low (a quiet room, as the dictation reckons) makes no glow
WAKE_GLOW = 1.0
FAST_DECODE = 49  # Qt's JPEG reader decodes the fast way below 50

_backdrops: "weakref.WeakSet[Backdrop]" = weakref.WeakSet()  # every window's background, for stage_up()
_stage: dict = {"up": False, "area": None}  # the full screen's monitor, while it is up (None: not known)


def stage_up(on: bool, area: QRect | None = None) -> None:
    """The full screen came up (True) on the monitor `area` covers, or went (False): the backgrounds of the windows on
    that monitor rest while it is up."""
    _stage["up"] = on
    _stage["area"] = QRect(area) if on and area is not None else None
    for backdrop in list(_backdrops):
        if shiboken6.isValid(backdrop):
            backdrop.sync()


def read_background(file: Path) -> str:
    """The background chosen: plain until the person chooses one (a look.json of before 0.19 says "rain" or "plain")."""
    try:
        value = json.loads(file.read_text(encoding="utf-8")).get("background")
    except (OSError, ValueError, AttributeError):
        return PLAIN
    return value if value in dict(KINDS) else PLAIN


def write_background(file: Path, kind: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(file.name + ".tmp")
    temporary.write_text(json.dumps({"background": kind}), encoding="utf-8")
    temporary.replace(file)


def loop_file(kind: str) -> Path | None:
    """The video of a kind; None for the plain colour and the rain, and when the file is missing."""
    if kind not in LOOPS:
        return None
    path = LOOPS_FOLDER / f"{kind}.zip"
    return path if path.is_file() else None


def read_loop(path: Path) -> tuple[list[bytes], int]:
    """A video's frames (each a JPEG picture, in their order) and how many it shows a second; ([], 0) when the file
    cannot be read."""
    try:
        with zipfile.ZipFile(path) as bundle:
            fps = int(json.loads(bundle.read("loop.json"))["fps"])
            frames = [bundle.read(name) for name in sorted(bundle.namelist()) if name.endswith(".jpg")]
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        return [], 0
    return (frames, fps) if frames and fps > 0 else ([], 0)


def poster(kind: str) -> QImage | None:
    """A video's first frame, read alone (the welcome's picture of it); None when there is none."""
    path = loop_file(kind)
    if path is None:
        return None
    try:
        with zipfile.ZipFile(path) as bundle:
            first = min((name for name in bundle.namelist() if name.endswith(".jpg")), default=None)
            data = bundle.read(first) if first is not None else b""
    except (OSError, KeyError, zipfile.BadZipFile):
        return None
    image = QImage()
    return image if data and image.loadFromData(data) else None


def decode(frame: bytes) -> QImage:
    """A frame as a picture, decoded the fast way (Qt's JPEG reader below quality 50: a quarter less processor time,
    measured 02/11/2026; the difference does not show under the veil)."""
    buffer = QBuffer()
    buffer.setData(QByteArray(frame))
    buffer.open(QBuffer.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer, b"jpg")
    reader.setQuality(FAST_DECODE)
    return reader.read()


class LoopPlayer(QObject):
    """Plays one video, for every backdrop that shows it: it runs while at least one of them is seen."""

    _players: dict[str, "LoopPlayer"] = {}

    @classmethod
    def for_kind(cls, kind: str) -> "LoopPlayer | None":
        path = loop_file(kind)
        if path is None:
            return None
        player = cls._players.get(kind)
        if player is None:
            frames, fps = read_loop(path)
            if not frames:
                return None
            player = cls._players[kind] = LoopPlayer(kind, frames, fps)
        return player

    def __init__(self, kind: str, frames: list[bytes], fps: int):
        super().__init__()
        self.kind = kind
        self.watchers: dict[int, tuple["Backdrop", bool]] = {}  # each backdrop showing it, and whether it is seen
        self.frames = frames
        self.index = 0
        self.current = decode(frames[0])  # a first frame to draw before it plays
        self.timer = QTimer(self)
        self.timer.setInterval(round(1000 / fps))
        self.timer.timeout.connect(self._next)

    def watch(self, backdrop: "Backdrop", seen: bool) -> None:
        self.watchers[id(backdrop)] = (backdrop, seen)
        self._run()

    def leave(self, backdrop: "Backdrop") -> None:
        self.watchers.pop(id(backdrop), None)
        self._run()
        if not self.watchers:  # nobody shows it any more: let go of its frames
            self.timer.stop()
            self.frames = []
            LoopPlayer._players.pop(self.kind, None)
            self.deleteLater()

    def running(self) -> bool:
        return self.timer.isActive()

    def image(self) -> QImage:
        return self.current

    def _run(self) -> None:
        wanted = any(seen for _, seen in self.watchers.values())
        try:
            if wanted and not self.timer.isActive():
                self.timer.start()
            elif not wanted and self.timer.isActive():
                self.timer.stop()
        except RuntimeError:  # the app is ending and Qt has let go of the timer already
            pass

    def _next(self) -> None:
        self.index = (self.index + 1) % len(self.frames)
        image = decode(self.frames[self.index])
        if not image.isNull():
            self.current = image
        for key, (backdrop, seen) in list(self.watchers.items()):
            if seen:
                try:
                    backdrop.update()
                except RuntimeError:  # its window is gone without saying so
                    self.watchers.pop(key, None)


class Backdrop(RainBackdrop):
    """The background of a window: `kind` is one of KINDS. The rain is RainBackdrop's own; a video comes from the
    player of its kind, shared with the other windows, or, given `hd(kind, backdrop)`, from a high-definition video
    the graphics card draws under the window's content (hd_video.py; None where it cannot: then the player)."""

    def __init__(self, kind: str = PLAIN, seed: int | None = None, hd=None):
        super().__init__(kind == RAIN, seed=seed)
        self.setObjectName("backdrop")  # the theme's look over a video reaches only what lies on it (widgets.over_video)
        self.kind = PLAIN
        self.player: LoopPlayer | None = None
        self._hd = hd
        self.underlay = None  # the high-definition video under the content, while there is one
        self.voices: dict[str, float] = {}  # each voice's glow now, 0-1
        self.colors: dict[str, str] = {}  # each voice's theme colour ("accent"…)
        # The frame as drawn last (video, veil and glow, at this size), and what it was drawn for: the window's other
        # redraws between two frames (the graphs, twenty a second) only copy their piece of it.
        self._picture: QPixmap | None = None
        self._picture_for: tuple | None = None
        _backdrops.add(self)
        self.set_kind(kind)

    @property
    def shows_video(self) -> bool:
        """One of the videos: in the light theme, the window's title and headings turn white over it."""
        return self.kind in LOOPS

    @property
    def shows_something(self) -> bool:
        """Anything other than the plain colour: the cards then let it show through a little."""
        return self.kind != PLAIN

    def set_kind(self, kind: str) -> None:
        if kind not in dict(KINDS):
            kind = PLAIN
        if kind == self.kind and self.underlay is not None:
            return
        self._drop_underlay()
        underlay = self._hd(kind, self) if self._hd is not None and kind in LOOPS else None
        player = None if underlay is not None else LoopPlayer.for_kind(kind)
        if player is None and underlay is None and kind in LOOPS:
            kind = PLAIN  # its video is missing: the plain colour rather than a black window
        if self.player is not None and self.player is not player:
            self.player.leave(self)
        self.kind, self.player, self.underlay = kind, player, underlay
        if underlay is not None:
            underlay.setGeometry(self.rect())
            underlay.lower()  # under every card
            underlay.show()
        self._picture = self._picture_for = None
        self.set_on(kind == RAIN)  # the rain's own switch; sync() and a redraw follow

    def covered(self) -> bool:
        """Whether the full screen is up on this window's monitor: the window's middle is on it."""
        if not _stage["up"]:
            return False
        area = _stage["area"]
        if area is None or QGuiApplication.platformName().startswith("wayland"):
            return True
        return area.contains(self.window().geometry().center())

    def sync(self) -> None:
        super().sync()  # the rain's timer
        resting = self.covered()
        if resting and self.timer.isActive():
            self.timer.stop()  # the rain rests too
        seen = self.isVisible() and not self.window().isMinimized() and not resting
        if self.player is not None:
            self.player.watch(self, seen)
        if self.underlay is not None:
            self.underlay.run(seen)

    def release(self) -> None:
        """The window goes for good: the shared player no longer draws for it, the high-definition video stops."""
        if self.player is not None:
            self.player.leave(self)
            self.player = None
        self._drop_underlay()

    def _drop_underlay(self) -> None:
        if self.underlay is not None:
            underlay, self.underlay = self.underlay, None
            underlay.release()

    def hd_failed(self) -> None:
        """The high-definition video could not be drawn here: the picture loop instead."""
        if self.underlay is None:
            return
        kind, self._hd = self.kind, None  # not tried again in this window
        self.kind = PLAIN
        self.set_kind(kind)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.underlay is not None:
            self.underlay.setGeometry(self.rect())

    # The voices

    def step(self, levels: dict[str, tuple[float, str]]) -> None:
        """One step of the voices, twenty a second: each voice's loudest level since the last step (0-1) and its theme
        colour ("accent"…). The glow follows a louder voice at once and fades slowly; it is drawn with the video's next
        frame, so it never makes the window draw more often."""
        strengths = {}
        for voice, (level, color) in levels.items():
            self.colors[voice] = color
            strengths[voice] = max(0.0, (level - GLOW_QUIET) / (1 - GLOW_QUIET))
        for voice in set(self.voices) | set(strengths):
            glow = max(strengths.get(voice, 0.0), self.voices.get(voice, 0.0) * GLOW_FADE)
            self.voices[voice] = glow if glow >= GLOW_FLOOR else 0.0

    def flash(self, color: str = "accent") -> None:
        """The wake word was heard: the glow lights up once, in that colour, and fades with the steps."""
        self.colors["wake"] = color
        self.voices["wake"] = WAKE_GLOW

    # Drawing

    def paintEvent(self, event) -> None:
        if self.underlay is not None:
            return  # the high-definition video covers it all
        if self.player is None:
            super().paintEvent(event)
            return
        ratio = self.devicePixelRatioF()
        key = (id(self.player), self.player.index, self.width(), self.height(), ratio, theme.is_dark())
        if self._picture_for != key:
            self._picture = self._draw_picture(ratio)
            self._picture_for = key
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._picture)  # Qt copies only the part being redrawn
        painter.end()

    def _draw_picture(self, ratio: float) -> QPixmap:
        """The current frame covering the window, the veil over it, and the glow."""
        picture = QPixmap(QSize(max(1, self.width()), max(1, self.height())) * ratio)
        picture.setDevicePixelRatio(ratio)
        painter = QPainter(picture)
        image = self.player.image()
        if image.isNull():
            painter.fillRect(self.rect(), Qt.GlobalColor.black)
        else:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(cover(image.width(), image.height(), self.width(), self.height()), image)
        c = theme.colors()
        veil = QColor(c.window)
        veil.setAlphaF(VEIL[theme.is_dark()])
        painter.fillRect(self.rect(), veil)
        self._glow(painter, c)
        painter.end()
        return picture

    def _glow(self, painter: QPainter, c) -> None:
        loudest = max(self.voices, key=self.voices.get, default=None)
        if loudest is None or self.voices[loudest] <= 0:
            return
        middle = QPointF(self.width() / 2, self.height() / 2)
        gradient = QRadialGradient(middle, max(self.width(), self.height()) * 0.6)
        color = QColor(getattr(c, self.colors.get(loudest, "accent")))
        color.setAlphaF(min(1.0, self.voices[loudest]) * GLOW_SHARE)
        gradient.setColorAt(0.0, color)
        color.setAlphaF(0.0)
        gradient.setColorAt(1.0, color)
        painter.fillRect(self.rect(), gradient)


def cover(width: int, height: int, into_width: int, into_height: int) -> QRectF:
    """Where a picture of width × height goes to cover a place of into_width × into_height, keeping its shape:
    centred, what does not fit cut at the edges."""
    scale = max(into_width / width, into_height / height)
    w, h = width * scale, height * scale
    return QRectF((into_width - w) / 2, (into_height - h) / 2, w, h)
