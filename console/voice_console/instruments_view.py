"""How the full screen's instruments look (instruments.py gathers what they show): see-through glass panels, a thin
light edge, drawn for the stage at any size (everything is measured for a 1440-line screen and scaled).

Two layouts, chosen in Settings: "corners" — the computer top left (the processor and each card as a ring, memory and
disk as bars, the network as a minute's graph), the time and the weather top right, what Claude is doing bottom left,
the market and the music bottom right, and the Claude app's routines in a small panel on the right, by the clock or
the market where nothing else stands (only when there are routines); "strip" — one thin line of numbers along the top,
under the subtitles, the next routine among them, with what Claude is doing bottom left. The bar keeps the bottom's middle. The shelves of apps (shelves.py) stand at the
left and the right edges, in the middle.

Every panel and shelf can be moved and sized on the stage (its pencil, scene.py); where the person left each is kept in
scene.json, "places": {name: [left, top, scale]} — left and top as shares of the screen, so a place is the same on any
screen — and the others stand where the layout puts them.

Each panel is drawn into a picture of its own when what it shows changes (about once a second), and the stage only
lays the pictures down at each frame: the card keeps them, so a frame costs next to nothing."""

from __future__ import annotations

import time
from dataclasses import dataclass
from math import cos, pi, sin

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen

from voice_console import routines as routines_words
from voice_console.instruments import CORNERS, STRIP, Readings
from voice_console.routines import FAULT, OFF, RUNNING

DESIGN_HEIGHT = 1440.0  # what the measures below are for
ACCENT = QColor("#3584e4")
SUCCESS = QColor("#3fb950")
WARM = QColor("#f0a43a")
DANGER = QColor("#e5484d")
TEXT = QColor(236, 242, 255)
SOFT = QColor(206, 216, 236)
DIM = QColor(160, 176, 204)
LINE = QColor(255, 255, 255, 34)
RING_COLORS = (ACCENT, SUCCESS, WARM)
KIND_MARKS = {"read": "◉", "edit": "✎", "run": "▶", "search": "⌕", "web": "◍", "other": "•"}
MARGIN, TOP = 48, 138  # from the screen's sides; from its top (under the subtitles)
CORNER_SCALE = 0.85  # the corners' panels, and Claude's, before the person sizes them: room for the shelves between
SHELF_WIDTH, TILE, SHELF_PAD = 112, 84, 14  # a shelf: its width, the room for one app, its edges
SHELF_MIDDLE = 0.585  # of the screen's height: the middle of the room between the corners' panels
SCALE_LEAST, SCALE_MOST = 0.4, 2.0
EDITABLE = ("computer", "clock", "claude", "market", "routines", "strip", "shelf-left", "shelf-right")
ROUTINES_SIZE = (520, 128)  # the routines' small panel: as wide as the clock's and the market's
ROUTINE_DOTS = 12  # dots drawn at most, one for each routine
ROUTINE_COLORS = {RUNNING: SUCCESS, FAULT: DANGER, OFF: DIM}  # waiting: ACCENT
QUOTES = ("USDT", "USDC", "BUSD", "USD", "EUR", "BTC", "ETH")


@dataclass
class Claude:
    """The chat on air, as the console knows it: its name and folder, since when it is on air, the phone connected,
    and whether the wake word is listened for."""
    title: str | None = None
    folder: str | None = None
    since: float | None = None  # epoch seconds
    phone: str | None = None
    wake: bool = False


# Words

def rate(value: float | None) -> str:
    if value is None:
        return "—"
    for unit, size in (("MB/s", 1e6), ("KB/s", 1e3)):
        if value >= size:
            return f"{value / size:.1f} {unit}" if value < size * 100 else f"{value / size:.0f} {unit}"
    return f"{value:.0f} B/s"


def gigabytes(used: int, total: int) -> str:
    if total < 2**40:
        return f"{used / 2**30:.1f} / {total / 2**30:.0f} GB"
    return f"{used / 2**40:.1f} / {total / 2**40:.1f} TB"


def ago(moment: float, now: float) -> str:
    seconds = max(0.0, now - moment)
    if seconds < 45:
        return "now"
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} min"
    return f"{seconds / 3600:.0f} h"


def lasting(seconds: float) -> str:
    minutes = int(seconds // 60)
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def price(value: float) -> str:
    if value >= 1000:
        return f"${value:,.0f}"
    if value >= 1:
        return f"${value:,.2f}"
    return f"${value:.5f}"


def pair(symbol: str) -> str:
    for quote in QUOTES:
        if symbol.endswith(quote) and len(symbol) > len(quote):
            return f"{symbol[: -len(quote)]} / {quote}"
    return symbol


def clock_time(seconds: float | None) -> str:
    if seconds is None:
        return ""
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


# Drawing pieces

class Pen:
    """Text and shapes at a scale: every measure is for a 1440-line screen."""

    def __init__(self, painter: QPainter, unit: float):
        self.p = painter
        self.u = unit

    def font(self, size: float, weight=QFont.Weight.Normal, spacing: float = 0.0) -> QFont:
        f = QFont()
        f.setPixelSize(max(6, round(size * self.u)))
        f.setWeight(weight)
        if spacing:
            f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing * self.u)
        return f

    def text(self, x: float, y: float, words: str, size: float, color: QColor = TEXT, weight=QFont.Weight.Normal,
             spacing: float = 0.0, right: bool = False, most: float | None = None) -> float:
        f = self.font(size, weight, spacing)
        metrics = QFontMetricsF(f)
        if most is not None:
            words = metrics.elidedText(words, Qt.TextElideMode.ElideRight, most * self.u)
        width = metrics.horizontalAdvance(words)
        self.p.setFont(f)
        self.p.setPen(color)
        left = x * self.u - (width if right else 0)
        self.p.drawText(QPointF(left, y * self.u + metrics.ascent()), words)
        return width / self.u

    def line(self, x1: float, y: float, x2: float) -> None:
        self.p.setPen(QPen(LINE, 1))
        self.p.drawLine(QPointF(x1 * self.u, y * self.u), QPointF(x2 * self.u, y * self.u))

    def rect(self, x: float, y: float, w: float, h: float) -> QRectF:
        return QRectF(x * self.u, y * self.u, w * self.u, h * self.u)


def round_pen(color: QColor, width: float) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    return pen


def glass(pen: Pen, w: float, h: float, title: str, note: str = "") -> None:
    """A panel's glass: dark and see-through, a thin light edge, a soft line of light along its top, its title."""
    p, u = pen.p, pen.u
    rect = QRectF(0.7, 0.7, w * u - 1.4, h * u - 1.4)
    path = QPainterPath()
    path.addRoundedRect(rect, 22 * u, 22 * u)
    fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    fill.setColorAt(0, QColor(14, 20, 32, 150))
    fill.setColorAt(1, QColor(8, 12, 20, 175))
    p.fillPath(path, fill)
    p.setPen(QPen(QColor(150, 190, 255, 60), max(1.0, 1.4 * u)))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)
    shine = QLinearGradient(rect.topLeft(), rect.topRight())
    shine.setColorAt(0, QColor(120, 180, 255, 0))
    shine.setColorAt(0.5, QColor(120, 180, 255, 120))
    shine.setColorAt(1, QColor(120, 180, 255, 0))
    p.setPen(QPen(shine, max(1.0, 2 * u)))
    p.drawLine(QPointF(30 * u, 1.5), QPointF(w * u - 30 * u, 1.5))
    if title:
        pen.text(28, 22, title, 17, DIM, QFont.Weight.DemiBold, 3.0)
    if note:
        pen.text(w - 28, 22, note, 17, DIM, QFont.Weight.Normal, 1.0, right=True)


def ring(pen: Pen, cx: float, cy: float, radius: float, share: float | None, color: QColor, big: str, small: str,
         under: str) -> None:
    p, u = pen.p, pen.u
    box = pen.rect(cx - radius, cy - radius, 2 * radius, 2 * radius)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(round_pen(QColor(255, 255, 255, 30), 11 * u))
    p.drawArc(box, 225 * 16, -270 * 16)
    if share is not None and share > 0.004:
        glow = QColor(color)
        glow.setAlpha(70)
        p.setPen(round_pen(glow, 20 * u))
        p.drawArc(box, 225 * 16, round(-270 * 16 * min(1.0, share)))
        p.setPen(round_pen(color, 11 * u))
        p.drawArc(box, 225 * 16, round(-270 * 16 * min(1.0, share)))
    p.setFont(pen.font(radius * 0.52, QFont.Weight.Bold))
    p.setPen(TEXT)
    p.drawText(pen.rect(cx - radius, cy - radius * 0.42, 2 * radius, radius * 0.6), Qt.AlignmentFlag.AlignCenter, big)
    p.setFont(pen.font(radius * 0.27, QFont.Weight.DemiBold))
    p.setPen(QColor(190, 204, 230))
    p.drawText(pen.rect(cx - radius, cy + radius * 0.16, 2 * radius, radius * 0.3), Qt.AlignmentFlag.AlignCenter,
               small)
    p.setFont(pen.font(17, QFont.Weight.DemiBold))
    p.setPen(TEXT)
    p.drawText(pen.rect(cx - radius - 40, cy + radius + 6, 2 * radius + 80, 26), Qt.AlignmentFlag.AlignCenter, under)


def meter(pen: Pen, x: float, y: float, width: float, share: float, color: QColor, label: str, value: str) -> None:
    pen.text(x, y, label, 19, DIM)
    pen.text(x + width, y, value, 19, TEXT, QFont.Weight.DemiBold, right=True)
    p = pen.p
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 26))
    track = pen.rect(x, y + 32, width, 8)
    p.drawRoundedRect(track, 4 * pen.u, 4 * pen.u)
    fill = QLinearGradient(track.topLeft(), track.topRight())
    fill.setColorAt(0, color.darker(130))
    fill.setColorAt(1, color.lighter(130))
    p.setBrush(fill)
    p.drawRoundedRect(pen.rect(x, y + 32, width * max(0.0, min(1.0, share)), 8), 4 * pen.u, 4 * pen.u)


def spark(pen: Pen, rect: QRectF, values: list[float], color: QColor, fill: bool = True, top: float | None = None,
          bottom: float = 0.0) -> None:
    if len(values) < 2:
        return
    p = pen.p
    top = top if top is not None else (max(values) or 1.0)
    span = (top - bottom) or 1.0
    points = [QPointF(rect.left() + i * rect.width() / (len(values) - 1),
                      rect.bottom() - max(0.0, min(1.0, (v - bottom) / span)) * rect.height())
              for i, v in enumerate(values)]
    path = QPainterPath(points[0])
    for point in points[1:]:
        path.lineTo(point)
    if fill:
        area = QPainterPath(path)
        area.lineTo(rect.bottomRight())
        area.lineTo(rect.bottomLeft())
        shade = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        tint = QColor(color)
        tint.setAlpha(90)
        shade.setColorAt(0, tint)
        tint.setAlpha(0)
        shade.setColorAt(1, tint)
        p.fillPath(area, shade)
    p.setPen(QPen(color, 2.4 * pen.u))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)


def weather_mark(pen: Pen, cx: float, cy: float, radius: float, code: int) -> None:
    """A small picture of the weather: the sun, a cloud, and rain, snow or lightning under it."""
    p, u = pen.p, pen.u
    center = QPointF(cx * u, cy * u)
    r = radius * u
    if code in (0, 1):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffd166"))
        p.drawEllipse(center, r * 0.55, r * 0.55)
        p.setPen(round_pen(QColor("#ffd166"), 3 * u))
        for i in range(8):
            angle = i * pi / 4
            p.drawLine(QPointF(center.x() + cos(angle) * r * 0.75, center.y() + sin(angle) * r * 0.75),
                       QPointF(center.x() + cos(angle) * r * 0.98, center.y() + sin(angle) * r * 0.98))
        return
    path = QPainterPath()
    path.addEllipse(QPointF(center.x() - r * 0.55, center.y() + r * 0.1), r * 0.55, r * 0.5)
    path.addEllipse(QPointF(center.x() + r * 0.1, center.y() - r * 0.2), r * 0.75, r * 0.7)
    path.addEllipse(QPointF(center.x() + r * 0.75, center.y() + r * 0.15), r * 0.5, r * 0.45)
    path.addRoundedRect(QRectF(center.x() - r * 1.05, center.y() + r * 0.05, r * 2.3, r * 0.6), r * 0.3, r * 0.3)
    if code == 2:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffd166"))
        p.drawEllipse(QPointF(center.x() + r * 0.6, center.y() - r * 0.55), r * 0.45, r * 0.45)
    p.fillPath(path.simplified(), QColor(214, 226, 245) if code < 95 else QColor(150, 160, 185))
    if code >= 51 and code not in (71, 73, 75, 77, 85, 86):
        p.setPen(round_pen(QColor(110, 170, 255), 3 * u))
        for dx in (-0.5, 0.0, 0.5):
            p.drawLine(QPointF(center.x() + dx * r, center.y() + r * 0.9),
                       QPointF(center.x() + dx * r - 6 * u, center.y() + r * 1.3))
    elif code in (71, 73, 75, 77, 85, 86):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(235, 242, 255))
        for dx in (-0.5, 0.0, 0.5):
            p.drawEllipse(QPointF(center.x() + dx * r, center.y() + r * 1.1), 3 * u, 3 * u)
    if code >= 95:
        bolt = QPainterPath(QPointF(center.x(), center.y() + r * 0.6))
        for x, y in ((-0.25, 1.1), (0.05, 1.05), (-0.15, 1.5), (0.3, 0.95), (0.0, 1.0), (0.15, 0.6)):
            bolt.lineTo(QPointF(center.x() + x * r, center.y() + y * r))
        p.fillPath(bolt, QColor("#ffd166"))


# The panels: each is (width, height, draw(pen, readings, claude, now)) for a 1440-line screen

def draw_computer(pen: Pen, readings: Readings, claude: Claude, now: float) -> None:
    computer = readings.computer
    uptime = computer.uptime
    up = f"up {lasting(uptime)}" if uptime is not None else ""
    glass(pen, 600, 600, "COMPUTER", up)
    rings = [(computer.cpu, f"{round(computer.cpu * 100)}%" if computer.cpu is not None else "—",
              f"{computer.cpu_temperature:.0f} °C" if computer.cpu_temperature is not None else "",
              f"CPU · {computer.threads} threads" if computer.threads else "CPU")]
    for card in computer.cards[:2]:
        rings.append((card.load, f"{round(card.load * 100)}%" if card.load is not None else "—",
                      f"{card.temperature:.0f} °C" if card.temperature is not None else "", card.name))
    column = 600 / len(rings)
    for i, (share, big, small, under) in enumerate(rings):
        ring(pen, column * (i + 0.5), 160, 62, share, RING_COLORS[i % 3], big, small, under)
    x, width, y = 32, 536, 290
    if computer.memory is not None:
        used, total = computer.memory
        meter(pen, x, y, width, used / total if total else 0.0, ACCENT, "Memory", gigabytes(used, total))
    if computer.disk is not None:
        used, total = computer.disk
        meter(pen, x, y + 64, width, used / total if total else 0.0, ACCENT, "Disk", gigabytes(used, total))
    y += 140
    pen.text(x, y, "Network", 19, DIM)
    pen.text(x + width, y, f"↓ {rate(computer.down)}    ↑ {rate(computer.up)}", 19, TEXT, QFont.Weight.DemiBold,
             right=True)
    graph = pen.rect(x, y + 36, width, 90)
    top = max(computer.downs + computer.ups + [1.0])
    spark(pen, graph, computer.downs, ACCENT, top=top)
    spark(pen, graph, computer.ups, SUCCESS, fill=False, top=top)


def clock_height(readings: Readings, city: bool) -> float:
    return 380 if city else 200


def draw_clock(pen: Pen, readings: Readings, claude: Claude, now: float, city: bool) -> None:
    moment = time.localtime(now)
    height = clock_height(readings, city)
    # The day without a leading 0 by hand: "%-d" is Linux's own, and Windows refuses it (the full screen fell, 2026-11-03).
    glass(pen, 520, height, f"{time.strftime('%A', moment)} · {moment.tm_mday} {time.strftime('%B', moment)}".upper())
    width = pen.text(26, 48, time.strftime("%H:%M", moment), 108, TEXT, QFont.Weight.Light)
    pen.text(26 + width + 8, 104, time.strftime(":%S", moment), 40, DIM, QFont.Weight.Light)
    if not city:
        return
    y = 196
    pen.line(28, y, 492)
    weather = readings.weather
    if weather is None:
        pen.text(28, y + 40, "Weather: waiting for an answer…", 20, DIM)
        return
    weather_mark(pen, 66, y + 66, 30, weather.code)
    width = pen.text(122, y + 30, f"{weather.temperature:.0f}°", 54, TEXT, QFont.Weight.Light)
    left = 122 + width + 22
    pen.text(left, y + 36, weather.city, 21, TEXT, QFont.Weight.DemiBold, most=492 - left)
    pen.text(left, y + 66, f"{weather.words} · wind {weather.wind:.0f} km/h", 19, DIM, most=492 - left)
    for i, (day, high, _) in enumerate(weather.days[:3]):
        x = 40 + i * 147
        pen.text(x, y + 128, day, 18, DIM)
        pen.text(x + 56, y + 128, f"{high:.0f}°", 18, TEXT, QFont.Weight.DemiBold)


def draw_claude(pen: Pen, readings: Readings, claude: Claude, now: float) -> None:
    on_air = f"on air · {lasting(now - claude.since)}" if claude.title and claude.since else ""
    glass(pen, 640, 420, "CLAUDE", on_air)
    p, u = pen.p, pen.u
    x, right = 28, 612
    if not claude.title:
        pen.text(x, 56, "No chat on air", 30, TEXT, QFont.Weight.DemiBold)
        pen.text(x, 100, "Write or talk to a chat in the Claude app, and it goes on air.", 19, DIM, most=right - x)
    else:
        pen.text(x, 56, claude.title, 30, TEXT, QFont.Weight.DemiBold, most=right - x)
        if claude.folder:
            pen.text(x, 96, claude.folder.rstrip("/").rsplit("/", 1)[-1], 19, DIM, most=right - x)
        activity = readings.activity
        y = 146
        state = activity.state if activity is not None else "waiting"
        color = {"working": SUCCESS, "thinking": ACCENT}.get(state, DIM)
        words = {"working": activity.now if activity is not None and activity.now else "Working",
                 "thinking": "Thinking…"}.get(state, "Waiting for you")
        halo = QColor(color)
        halo.setAlpha(70)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QPointF((x + 9) * u, (y + 14) * u), 13 * u, 13 * u)
        p.setBrush(color)
        p.drawEllipse(QPointF((x + 9) * u, (y + 14) * u), 7 * u, 7 * u)
        pen.text(x + 34, y, words, 23, TEXT, QFont.Weight.DemiBold, most=right - x - 110)
        if state == "working":
            pen.text(right, y + 2, "now", 18, SUCCESS, right=True)
        recent = activity.recent if activity is not None else []
        for i, (kind, words, when) in enumerate(recent[:4]):
            row = y + 50 + i * 38
            pen.text(x + 2, row, KIND_MARKS.get(kind, "•"), 20, ACCENT)
            pen.text(x + 34, row, words, 20, SOFT, most=right - x - 110)
            pen.text(right, row + 2, ago(when, now), 17, DIM, right=True)
    y = 368
    pen.line(x, y - 14, right)
    pen.text(x, y, f"Phone: {claude.phone} connected" if claude.phone else "Phone: not connected", 19, DIM,
             most=300)
    pen.text(right, y, "“Hey Jarvis”: listening" if claude.wake else "Wake word off", 19, DIM, right=True)


def market_music_height(wanted: set[str]) -> float:
    return {frozenset({"market", "music"}): 370, frozenset({"market"}): 240,
            frozenset({"music"}): 170}.get(frozenset(wanted & {"market", "music"}), 0)


def draw_market_music(pen: Pen, readings: Readings, claude: Claude, now: float, wanted: set[str]) -> None:
    height = market_music_height(wanted)
    x, right = 28, 492
    y = 0
    if "market" in wanted:
        market = readings.market
        glass(pen, 520, height, "MARKET", pair(market.symbol) if market is not None else "")
        if market is None:
            pen.text(x, 64, "Waiting for the prices…", 22, DIM)
        else:
            pen.text(x, 56, price(market.price), 52, TEXT, QFont.Weight.DemiBold)
            rising = market.change >= 0
            pen.text(right, 74, f"{'▲' if rising else '▼'} {abs(market.change):.1f}%", 26,
                     SUCCESS if rising else DANGER, QFont.Weight.DemiBold, right=True)
            spark(pen, pen.rect(x, 132, right - x, 70), market.history, SUCCESS if rising else DANGER,
                  top=max(market.history), bottom=min(market.history))
        y = 226
        if "music" in wanted:
            pen.line(x, y, right)
    else:
        glass(pen, 520, height, "")
        y = -18
    if "music" not in wanted:
        return
    music = readings.music
    pen.text(x, y + 18, "NOW PLAYING" if music is None or music.playing else "PAUSED", 17, DIM,
             QFont.Weight.DemiBold, 3.0)
    if music is None:
        pen.text(x, y + 50, "Nothing playing", 23, DIM)
        return
    words = f"{music.artist} — {music.title}" if music.artist else music.title
    pen.text(x, y + 50, words, 23, TEXT, QFont.Weight.DemiBold, most=right - x)
    if music.length:
        p = pen.p
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 26))
        p.drawRoundedRect(pen.rect(x, y + 92, right - x, 6), 3 * pen.u, 3 * pen.u)
        if music.position is not None:
            p.setBrush(ACCENT)
            share = max(0.0, min(1.0, music.position / music.length))
            p.drawRoundedRect(pen.rect(x, y + 92, (right - x) * share, 6), 3 * pen.u, 3 * pen.u)
        pen.text(x, y + 108, clock_time(music.position), 16, DIM)
        pen.text(right, y + 108, clock_time(music.length), 16, DIM, right=True)


def routine_color(routine) -> QColor:
    return ROUTINE_COLORS.get(routine.status, ACCENT)


def draw_routines(pen: Pen, found: list, now: float) -> None:
    """The routines, small: the one that matters most (running, else in trouble, else the next to start; the list
    comes in that order) with how long it has run or when it starts, and a dot for each routine under it."""
    w, h = ROUTINES_SIZE
    running = sum(r.status == RUNNING for r in found)
    on = sum(r.status != OFF for r in found)
    note = f"{running} running" if running else (f"{on} of {len(found)} on" if on != len(found) else
                                                 f"{len(found)}")
    glass(pen, w, h, "ROUTINES", note)
    p, u = pen.p, pen.u
    x, right = 28, w - 28
    focus = found[0] if found else None
    if focus is None or focus.status == OFF:
        pen.text(x, 54, "All routines are off" if found else "No routines", 23, DIM, QFont.Weight.DemiBold)
    else:
        color = routine_color(focus)
        y = 54
        halo = QColor(color)
        halo.setAlpha(70)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QPointF((x + 9) * u, (y + 14) * u), 13 * u, 13 * u)
        p.setBrush(color)
        p.drawEllipse(QPointF((x + 9) * u, (y + 14) * u), 7 * u, 7 * u)
        state = "needs a look" if focus.status == FAULT else routines_words.state_words(focus, now)
        taken = pen.text(right, y + 2, state, 21, SUCCESS if focus.status == RUNNING else
                         DANGER if focus.status == FAULT else TEXT, QFont.Weight.DemiBold, right=True)
        pen.text(x + 34, y, focus.name, 23, TEXT, QFont.Weight.DemiBold, most=right - x - 34 - taken - 16)
    y = 100
    shown = found[:ROUTINE_DOTS]
    for i, routine in enumerate(shown):
        center = QPointF((x + 7 + i * 22) * u, y * u)
        color = routine_color(routine)
        if routine.status == OFF:
            p.setPen(QPen(color, max(1.0, 1.6 * u)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(center, 5.5 * u, 5.5 * u)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawEllipse(center, 6.5 * u, 6.5 * u)
    after = x + len(shown) * 22 + 10
    if len(found) > len(shown):
        after += pen.text(after, y - 11, f"+{len(found) - len(shown)}", 16, DIM) + 10
    if focus is not None:
        words = focus.reason if focus.status == FAULT else focus.schedule
        pen.text(right, y - 11, words, 16, SOFT if focus.status == FAULT else DIM, right=True, most=right - after - 6)


def strip_items(readings: Readings, wanted: set[str], city: bool, now: float) -> list[tuple[str, str]]:
    items = []
    computer = readings.computer
    if "computer" in wanted:
        cpu = f"{round(computer.cpu * 100)}%" if computer.cpu is not None else "—"
        temperature = f"  {computer.cpu_temperature:.0f}°" if computer.cpu_temperature is not None else ""
        items.append(("CPU", cpu + temperature))
        for card in computer.cards[:2]:
            load = f"{round(card.load * 100)}%" if card.load is not None else "—"
            items.append((card.name.upper(), load + (f"  {card.temperature:.0f}°" if card.temperature is not None
                                                     else "")))
        if computer.memory is not None:
            items.append(("MEMORY", gigabytes(*computer.memory)))
        items.append(("NETWORK", f"↓ {rate(computer.down)}  ↑ {rate(computer.up)}"))
    if "market" in wanted and readings.market is not None:
        market = readings.market
        items.append((pair(market.symbol).split(" /")[0],
                      f"{price(market.price)}  {'▲' if market.change >= 0 else '▼'}{abs(market.change):.1f}%"))
    if "clock" in wanted:
        if city and readings.weather is not None:
            weather = readings.weather
            items.append((weather.city.upper(), f"{weather.temperature:.0f}°  {weather.words.lower()}"))
        items.append(("TIME", time.strftime("%H:%M", time.localtime(now))))
    if "music" in wanted and readings.music is not None:
        items.append(("NOW PLAYING" if readings.music.playing else "PAUSED", readings.music.title))
    if "routines" in wanted and readings.routines and readings.routines[0].status != OFF:
        focus = readings.routines[0]
        state = "needs a look" if focus.status == FAULT else routines_words.state_words(focus, now)
        items.append(("ROUTINE", f"{focus.name}  {state}"))
    return items


def draw_strip(pen: Pen, width: float, items: list[tuple[str, str]]) -> None:
    """The numbers side by side, each as wide as it needs and the room left shared out; elided when there is none."""
    glass(pen, width, 92, "")
    if not items:
        return
    names = QFontMetricsF(pen.font(15, QFont.Weight.DemiBold, 2.0))
    values = QFontMetricsF(pen.font(24, QFont.Weight.DemiBold))
    needs = [max(names.horizontalAdvance(name), values.horizontalAdvance(value)) / pen.u + 52
             for name, value in items]
    spare = (width - sum(needs)) / len(items)
    columns = [need + spare for need in needs] if spare >= 0 else [need * width / sum(needs) for need in needs]
    x = 0.0
    for i, ((name, value), column) in enumerate(zip(items, columns)):
        pen.text(x + 26, 16, name, 15, DIM, QFont.Weight.DemiBold, 2.0, most=column - 36)
        pen.text(x + 26, 42, value, 24, TEXT, QFont.Weight.DemiBold, most=column - 36)
        if i:
            pen.p.setPen(QPen(LINE, 1))
            pen.p.drawLine(QPointF(x * pen.u, 18 * pen.u), QPointF(x * pen.u, 74 * pen.u))
        x += column


@dataclass
class ShelfApp:
    id: str
    name: str
    icon: QImage


def chosen_places(settings: dict) -> dict[str, tuple[float, float, float]]:
    """Where the person left each panel: left and top as shares of the screen, and its scale."""
    kept = settings.get("places") if isinstance(settings.get("places"), dict) else {}
    places = {}
    for name, value in kept.items():
        if name in EDITABLE and isinstance(value, list) and len(value) == 3 and all(
                isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            x, y, scale = value
            places[name] = (max(0.0, min(1.0, float(x))), max(0.0, min(1.0, float(y))),
                            max(SCALE_LEAST, min(SCALE_MOST, float(scale))))
    return places


def shelf_height(count: int) -> float:
    return SHELF_PAD * 2 + count * TILE + TILE * 0.72  # its apps, then the + that adds one


def draw_shelf(pen: Pen, apps: list[ShelfApp], hovered: int | None) -> None:
    height = shelf_height(len(apps))
    glass(pen, SHELF_WIDTH, height, "")
    p, u = pen.p, pen.u
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    for index, app in enumerate(apps):
        top = SHELF_PAD + index * TILE
        if index == hovered:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 34))
            p.drawRoundedRect(pen.rect(10, top + 2, SHELF_WIDTH - 20, TILE - 4), 16 * u, 16 * u)
        if not app.icon.isNull():
            p.drawImage(pen.rect((SHELF_WIDTH - 60) / 2, top + (TILE - 60) / 2, 60, 60), app.icon)
        else:
            p.setFont(pen.font(30, QFont.Weight.Bold))
            p.setPen(TEXT)
            p.drawText(pen.rect(0, top, SHELF_WIDTH, TILE), Qt.AlignmentFlag.AlignCenter, app.name[:1].upper())
    top = SHELF_PAD + len(apps) * TILE
    add = len(apps) == hovered
    p.setPen(QPen(QColor(255, 255, 255, 120 if add else 60), 1.6 * u, Qt.PenStyle.DashLine))
    p.setBrush(QColor(255, 255, 255, 30 if add else 0))
    p.drawRoundedRect(pen.rect(30, top + 8, SHELF_WIDTH - 60, TILE * 0.72 - 16), 12 * u, 12 * u)
    p.setFont(pen.font(26, QFont.Weight.Light))
    p.setPen(TEXT if add else DIM)
    p.drawText(pen.rect(0, top, SHELF_WIDTH, TILE * 0.72), Qt.AlignmentFlag.AlignCenter, "+")


class InstrumentsView:
    """The instruments and the shelves on the stage: `layout` (corners or strip), the instruments switched on, whether
    a city is set for the weather, where the person left each (`places`, see chosen_places), and the apps on each
    shelf. draw() lays them down; each is drawn again only when what it shows changes."""

    def __init__(self, layout: str, wanted: set[str], city: bool, places: dict | None = None,
                 shelves: dict[str, list[ShelfApp]] | None = None, clock=time.time):
        self.layout = layout
        self.wanted = set(wanted)
        self.city = city
        self.kept = dict(places or {})
        self.shelves = {side: list(apps) for side, apps in (shelves or {}).items()}
        self.clock = clock
        self.hovered: tuple[str, int] | None = None  # a shelf's app (or its +) under the pointer: ("left", index)
        self.has_routines = False  # the Claude app has routines, as last read: their panel stands only then
        self._cache: dict[str, tuple[tuple, QImage, float]] = {}  # name: (what it shows, its picture, when drawn)

    def names(self) -> list[str]:
        """What stands on the stage, in the order drawn (the last on top)."""
        out = []
        if self.layout == STRIP and self.wanted - {"claude"}:
            out.append("strip")
        elif self.layout == CORNERS:
            out += [name for name in ("computer", "clock") if name in self.wanted]
            if market_music_height(self.wanted):
                out.append("market")
            if "routines" in self.wanted and self.has_routines:
                out.append("routines")
        if "claude" in self.wanted and self.layout in (CORNERS, STRIP):
            out.append("claude")
        out += [f"shelf-{side}" for side in ("left", "right") if side in self.shelves]
        return out

    def design_size(self, name: str, width: float, height: float, scale: float) -> tuple[float, float]:
        """A panel's size for a 1440-line screen at scale 1."""
        if name == "computer":
            return 600, 600
        if name == "clock":
            return 520, clock_height(Readings(), self.city)
        if name == "market":
            return 520, market_music_height(self.wanted)
        if name == "claude":
            return 640, 420
        if name == "routines":
            return ROUTINES_SIZE
        if name == "strip":
            return (width / (height / DESIGN_HEIGHT) - 2 * MARGIN) / scale, 92
        return SHELF_WIDTH, shelf_height(len(self.shelves.get(name.split("-", 1)[1], [])))

    def _default(self, name: str, width: float, height: float) -> tuple[float, float, float]:
        """Where the layout puts a panel: its left and top in pixels, and its scale."""
        base = height / DESIGN_HEIGHT
        scale = 1.0 if name in ("strip", "shelf-left", "shelf-right") else CORNER_SCALE
        w, h = (v * base * scale for v in self.design_size(name, width, height, scale))
        right, bottom = width - MARGIN * base - w, height - MARGIN * base - h
        x, y = {"computer": (MARGIN * base, TOP * base), "clock": (right, TOP * base), "market": (right, bottom),
                "claude": (MARGIN * base, bottom), "strip": (MARGIN * base, TOP * base),
                "shelf-left": (MARGIN * base, height * SHELF_MIDDLE - h / 2),
                "shelf-right": (right, height * SHELF_MIDDLE - h / 2)}[name]
        if self.layout == STRIP and name.startswith("shelf-"):
            y = height / 2 - h / 2
        return x, y, scale

    def layout_places(self, width: float, height: float) -> list[tuple[str, QRectF, float]]:
        """Where each panel and shelf goes on a screen of this size, in its own pixels, with its unit (the pixels of
        one of the design's)."""
        out = []
        base = height / DESIGN_HEIGHT
        routines_at = None
        for name in self.names():
            if name == "routines" and name not in self.kept:
                routines_at = len(out)  # placed once the others are: where none of them stands
                continue
            if name in self.kept:
                x_share, y_share, scale = self.kept[name]
                x, y = x_share * width, y_share * height
            else:
                x, y, scale = self._default(name, width, height)
            unit = base * scale
            w, h = (v * unit for v in self.design_size(name, width, height, scale))
            x = max(0.0, min(width - w, x))
            y = max(0.0, min(height - h, y))
            out.append((name, QRectF(x, y, w, h), unit))
        if routines_at is not None:
            out.insert(routines_at, self._routines_place(width, height, out))
        return out

    def _routines_place(self, width: float, height: float,
                        others: list[tuple[str, QRectF, float]]) -> tuple[str, QRectF, float]:
        """Where the routines' panel goes before the person moves it: under the clock, else above the market, else
        left of the clock (each where the person left it, at its size), the first of these where no other panel or
        shelf stands; under the clock when none is free."""
        base = height / DESIGN_HEIGHT
        rects = {name: (rect, unit) for name, rect, unit in others}
        clock, market = rects.get("clock"), rects.get("market")
        gap = 24 * base
        edge = width - MARGIN * base

        def size(unit: float) -> tuple[float, float]:
            return ROUTINES_SIZE[0] * unit, ROUTINES_SIZE[1] * unit

        spots = []  # (left, top, unit)
        if clock is not None:
            w, h = size(clock[1])
            spots.append((clock[0].right() - w, clock[0].bottom() + gap, clock[1]))
        else:
            w, h = size(base * CORNER_SCALE)
            spots.append((edge - w, TOP * base, base * CORNER_SCALE))
        if market is not None:
            w, h = size(market[1])
            spots.append((market[0].right() - w, market[0].top() - gap - h, market[1]))
        else:
            w, h = size(base * CORNER_SCALE)
            spots.append((edge - w, height - MARGIN * base - h, base * CORNER_SCALE))
        if clock is not None:
            w, h = size(clock[1])
            spots.append((clock[0].left() - gap - w, clock[0].top(), clock[1]))
        placed = []
        for x, y, unit in spots:
            w, h = size(unit)
            rect = QRectF(max(0.0, min(width - w, x)), max(0.0, min(height - h, y)), w, h)
            placed.append((rect, unit))
            room = rect.adjusted(-gap / 2, -gap / 2, gap / 2, gap / 2)
            if not any(room.intersects(other) for _, other, _ in others):
                return "routines", rect, unit
        return "routines", placed[0][0], placed[0][1]

    def keep(self, name: str, rect: QRectF, unit: float, width: float, height: float) -> None:
        """The person moved or sized a panel: kept as shares of the screen, and its scale."""
        scale = max(SCALE_LEAST, min(SCALE_MOST, unit / (height / DESIGN_HEIGHT)))
        self.kept[name] = (round(rect.x() / width, 4), round(rect.y() / height, 4), round(scale, 3))

    def hit(self, x: float, y: float, width: float, height: float) -> tuple[str, QRectF, float] | None:
        """The panel or shelf under a point, the one on top first."""
        for name, rect, unit in reversed(self.layout_places(width, height)):
            if rect.contains(x, y):
                return name, rect, unit
        return None

    def shelf_hit(self, x: float, y: float, width: float, height: float) -> tuple[str, int] | None:
        """The app (its index) or the + (the index after the last app) under a point, on which shelf."""
        found = self.hit(x, y, width, height)
        if found is None or not found[0].startswith("shelf-"):
            return None
        name, rect, unit = found
        side = name.split("-", 1)[1]
        index = int((y - rect.y()) / unit - SHELF_PAD) // TILE
        count = len(self.shelves.get(side, []))
        return (side, index) if 0 <= index <= count else None

    def draw(self, painter: QPainter | None, width: float, height: float, readings: Readings, claude: Claude,
             ratio: float = 1.0, budget: int | None = None) -> None:
        """Lays the panels and shelves down, each drawn again when what it shows changed. `budget`: how many may be
        drawn again this time at most (None: all); the others keep their last picture a few frames more, so that the
        stage's frame where everything changes (each second) costs one panel, not all of them (at 4K they took 16-60
        ms together, more than a frame of the video, 2026-11-27). The one never drawn goes first, then the one whose
        size changed (the one being sized), then the one drawn longest ago. With no `painter`, the pictures are only
        made ready (during the intro, so that none is missing when the stage comes)."""
        now = self.clock()
        self.has_routines = bool(readings.routines)
        data = (id(readings), int(now), claude.title, claude.phone, claude.wake)
        places = self.layout_places(width, height)
        stale = []
        for order, (name, rect, unit) in enumerate(places):
            if name.startswith("shelf-"):
                side = name.split("-", 1)[1]
                hovered = self.hovered[1] if self.hovered is not None and self.hovered[0] == side else None
                shown = (tuple(app.id for app in self.shelves.get(side, [])), hovered)
            else:
                shown = data
            key = (shown, round(rect.width(), 2), round(rect.height(), 2), ratio)
            cached = self._cache.get(name)
            if cached is None or cached[0] != key:
                rank = 0 if cached is None else (1 if cached[0][1:] != key[1:] else 2)
                stale.append((rank, cached[2] if cached is not None else 0.0, order, name, rect, unit, key))
        stale.sort()
        for rank, _, _, name, rect, unit, key in stale[:budget]:
            self._cache[name] = (key, self._picture(name, rect, unit, readings, claude, now, width, height, ratio),
                                 time.monotonic())
        if painter is None:
            return
        for name, rect, unit in places:
            cached = self._cache.get(name)
            if cached is not None:
                painter.drawImage(rect, cached[1])

    def _picture(self, name: str, rect: QRectF, unit: float, readings: Readings, claude: Claude, now: float,
                 width: float, height: float, ratio: float) -> QImage:
        picture = QImage(QSize(max(1, round(rect.width() * ratio)), max(1, round(rect.height() * ratio))),
                         QImage.Format.Format_ARGB32_Premultiplied)
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        pen = Pen(painter, unit)
        if name == "computer":
            draw_computer(pen, readings, claude, now)
        elif name == "clock":
            draw_clock(pen, readings, claude, now, self.city)
        elif name == "claude":
            draw_claude(pen, readings, claude, now)
        elif name == "market":
            draw_market_music(pen, readings, claude, now, self.wanted)
        elif name == "routines":
            draw_routines(pen, readings.routines or [], now)
        elif name == "strip":
            draw_strip(pen, rect.width() / unit, strip_items(readings, self.wanted, self.city, now))
        else:
            side = name.split("-", 1)[1]
            hovered = self.hovered[1] if self.hovered is not None and self.hovered[0] == side else None
            draw_shelf(pen, self.shelves.get(side, []), hovered)
        painter.end()
        return picture
