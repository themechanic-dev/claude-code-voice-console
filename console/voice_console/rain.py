"""Digital rain behind the console's cards: columns of glyphs falling down the window, drawn live, so it never repeats,
stays sharp at any window size and follows the light and dark themes (green on near-black, or deep green on pale mint).

Each column shows at most one falling drop: a bright head and a trail that fades behind it. The glyphs under a trail
change now and then, as in the classic effect. Every glyph is drawn once into a small picture for each shade of its
trail (already toned down towards the background, so the text on top reads well), so a frame is only pictures copied
into place, and only the strips of the window where something moved are drawn again. The rain stops while the window
is minimized or hidden.

The glyphs are half-width katakana, digits and a few signs; a computer without a font for katakana gets digits and
signs only (no empty boxes)."""

from __future__ import annotations

import random
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QWidget

from voice_console import theme

FPS = 12
SHADES = 10  # trail shades, from the head to the faintest end
KATAKANA = [chr(code) for code in range(0xFF66, 0xFF9E)]
OTHERS = list("0123456789") + list(":.=*+-<>|¦")
FONTS = ["Noto Sans Mono CJK JP", "Noto Sans CJK JP", "MS Gothic", "Yu Gothic", "Monospace"]
POINT_SIZE = 12
SPEED = (5.0, 16.0)  # cells per second, slowest and fastest drop
LENGTH = (6, 26)  # cells, shortest and longest trail
PAUSE = (0.2, 3.5)  # seconds a column stays empty between two drops
CHANGE = 0.04  # share of the glyphs on screen that change each frame


@dataclass(frozen=True)
class Palette:
    background: str
    head: str
    trail: str  # the trail's colour at its brightest; it fades towards the background
    veil: float  # how far each glyph is toned down towards the background, so the text on top reads well


DARK = Palette(background="#020604", head="#d9ffe4", trail="#22e35a", veil=0.30)
LIGHT = Palette(background="#f2f9f4", head="#0b4d26", trail="#1e8f48", veil=0.38)


def palette() -> Palette:
    return DARK if theme.is_dark() else LIGHT


class Drop:
    __slots__ = ("head", "speed", "length", "wait")

    def __init__(self, rng: random.Random, rows: int, first: bool = False):
        self.speed = rng.uniform(*SPEED)
        self.length = rng.randint(*LENGTH)
        # The first drops start anywhere on screen, so the window opens already raining.
        self.head = rng.uniform(-rows, rows) if first else -rng.uniform(0, 4)
        self.wait = 0.0


class Rain:
    """The falling, without drawing: which glyph is in each cell, and where each column's drop is. No Qt here."""

    def __init__(self, columns: int, rows: int, glyph_count: int, seed: int | None = None):
        self.rng = random.Random(seed)
        self.columns, self.rows, self.glyph_count = columns, rows, glyph_count
        self.cells = [[self.rng.randrange(glyph_count) for _ in range(rows)] for _ in range(columns)]
        self.drops = [Drop(self.rng, rows, first=True) for _ in range(columns)]

    def span(self, column: int) -> tuple[int, int] | None:
        """The rows a column's trail covers on screen now, first and last; None when nothing shows."""
        drop = self.drops[column]
        if drop.wait > 0:
            return None
        head = int(drop.head)
        top, bottom = max(0, head - drop.length + 1), min(self.rows - 1, head)
        return (top, bottom) if top <= bottom else None

    def step(self, seconds: float) -> list[tuple[int, int, int]]:
        """Moves the rain on; returns what changed on screen, as (column, first row, last row) strips."""
        before = [self.span(column) for column in range(self.columns)]
        moved = []
        for column, drop in enumerate(self.drops):
            if drop.wait > 0:
                drop.wait -= seconds
                if drop.wait <= 0:
                    moved.append(column)
                continue
            head = int(drop.head)
            drop.head += drop.speed * seconds
            if drop.head - drop.length > self.rows:  # the whole trail has left the window: a new drop, after a pause
                fresh = Drop(self.rng, self.rows)
                drop.head, drop.speed, drop.length = fresh.head, fresh.speed, fresh.length
                drop.wait = self.rng.uniform(*PAUSE)
            if int(drop.head) != head or drop.wait > 0:
                moved.append(column)
        dirty = []
        for column in moved:
            spans = [s for s in (before[column], self.span(column)) if s is not None]
            if spans:
                dirty.append((column, min(s[0] for s in spans), max(s[1] for s in spans)))
        for _ in range(max(1, int(self.columns * self.rows * CHANGE))):
            column, row = self.rng.randrange(self.columns), self.rng.randrange(self.rows)
            self.cells[column][row] = self.rng.randrange(self.glyph_count)
            span = self.span(column)
            if span is not None and span[0] <= row <= span[1]:
                dirty.append((column, row, row))
        return dirty

    def visible(self):
        """(column, row, glyph, shade) for every glyph to draw now: shade 0 is a head, SHADES - 1 the faintest."""
        for column, drop in enumerate(self.drops):
            if drop.wait > 0:
                continue
            head = int(drop.head)
            for back in range(drop.length):
                row = head - back
                if 0 <= row < self.rows:
                    shade = 0 if back == 0 else 1 + (back - 1) * (SHADES - 1) // max(1, drop.length - 1)
                    yield column, row, self.cells[column][row], min(shade, SHADES - 1)


def glyphs_for(font: QFont) -> list[str]:
    """The glyphs this computer can draw in the rain's font: katakana only where the font has them."""
    metrics = QFontMetrics(font)
    katakana = [ch for ch in KATAKANA if metrics.inFontUcs4(ord(ch))]
    return (katakana if len(katakana) > 20 else []) + OTHERS


class RainBackdrop(QWidget):
    """The window's background: the rain, or the theme's plain colour when switched off. The console's content goes
    on top of it, in this widget's layout."""

    def __init__(self, on: bool = True, seed: int | None = None):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._seed = seed
        self.font_ = QFont()
        self.font_.setFamilies(FONTS)
        self.font_.setPointSize(POINT_SIZE)
        self.font_.setStyleHint(QFont.StyleHint.Monospace)
        self.glyphs = glyphs_for(self.font_)
        metrics = QFontMetrics(self.font_)
        self.cell = QSize(max(metrics.horizontalAdvance("0"), max(metrics.horizontalAdvance(g) for g in self.glyphs)),
                          metrics.height())
        self.rain: Rain | None = None
        self._pictures: list[list[QPixmap]] = []
        self._pictures_for: tuple | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(1000 // FPS)
        self.timer.timeout.connect(self._tick)
        self.on = on

    # Switching

    def set_on(self, on: bool) -> None:
        self.on = on
        self.sync()
        self.update()

    def sync(self) -> None:
        """Rains only while on and seen: never while the window is minimized or hidden."""
        window = self.window()
        running = self.on and self.isVisible() and not window.isMinimized()
        if running and not self.timer.isActive():
            self.timer.start()
        elif not running and self.timer.isActive():
            self.timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.sync()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.sync()

    def restyle(self) -> None:
        """The theme changed: new colours at the next frame."""
        self._pictures_for = None
        self.update()

    # Falling

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        columns = max(1, self.width() // self.cell.width() + 1)
        rows = max(1, self.height() // self.cell.height() + 1)
        if self.rain is None or (self.rain.columns, self.rain.rows) != (columns, rows):
            self.rain = Rain(columns, rows, len(self.glyphs), self._seed)

    def _tick(self) -> None:
        if self.rain is None:
            return
        w, h = self.cell.width(), self.cell.height()
        region = QRegion()
        for column, first, last in self.rain.step(1 / FPS):
            region += QRect(column * w, first * h, w, (last - first + 1) * h)
        if not region.isEmpty():
            self.update(region)

    # Drawing

    def _make_pictures(self) -> None:
        """Every glyph in every shade, drawn once: a frame then only copies pictures."""
        p = palette()
        ratio = self.devicePixelRatioF()
        key = (p, ratio)
        if self._pictures_for == key:
            return
        background = QColor(p.background)
        shades = []
        for shade in range(SHADES):
            if shade == 0:
                color = QColor(p.head)
            else:  # from the trail's colour to almost nothing, faster at the start
                fade = 1 - (shade - 1) / (SHADES - 1)
                color = QColor(p.trail)
                color.setAlphaF(max(0.08, fade ** 1.4))
            shades.append(_toned(color, background, p.veil))
        size = QSize(self.cell.width(), self.cell.height())
        pictures = []
        for glyph in self.glyphs:
            row = []
            for color in shades:
                picture = QPixmap(size * ratio)
                picture.setDevicePixelRatio(ratio)
                picture.fill(Qt.GlobalColor.transparent)
                painter = QPainter(picture)
                painter.setFont(self.font_)
                painter.setPen(color)
                painter.drawText(QRect(0, 0, size.width(), size.height()), Qt.AlignmentFlag.AlignCenter, glyph)
                painter.end()
                row.append(picture)
            pictures.append(row)
        self._pictures = pictures
        self._pictures_for = key

    def paintEvent(self, event) -> None:
        p = palette()
        painter = QPainter(self)
        if not self.on:
            painter.fillRect(self.rect(), QColor(theme.colors().window))
            painter.end()
            return
        painter.fillRect(event.rect(), QColor(p.background))
        if self.rain is not None:
            self._make_pictures()
            w, h = self.cell.width(), self.cell.height()
            area = event.region()
            for column, row, glyph, shade in self.rain.visible():
                x, y = column * w, row * h
                if area.intersects(QRect(x, y, w, h)):
                    painter.drawPixmap(QPointF(x, y), self._pictures[glyph][shade])
        painter.end()


def _toned(color: QColor, background: QColor, share: float) -> QColor:
    """A glyph's colour moved `share` of the way towards the background (its see-through kept)."""
    mixed = QColor.fromRgbF(*(c * (1 - share) + b * share for c, b in
                              zip(color.getRgbF()[:3], background.getRgbF()[:3])))
    mixed.setAlphaF(color.alphaF())
    return mixed
