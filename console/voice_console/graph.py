"""A voice's loudness over the last five seconds, newest on the right, drawn as bars around a middle line. A step
whose loudness is not known but that the voice was heard in (MARK) is drawn as a small mark on the line, and a few
words (status) can stand at the right end."""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from voice_console import theme

HISTORY = 100  # levels shown: five seconds at twenty a second
MARK = -1.0  # a step heard, loudness unknown


class LevelGraph(QWidget):
    def __init__(self, color: str):
        """`color`: the theme colour the bars take ("accent", "success"…), read at each draw so they follow the theme."""
        super().__init__()
        self.color = color
        self.values: deque[float] = deque([0.0] * HISTORY, maxlen=HISTORY)
        self.status: str | None = None
        self.setMinimumHeight(44)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def push(self, value: float) -> None:
        was_silent = not any(self.values)
        self.values.append(MARK if value == MARK else max(0.0, min(1.0, value)))
        if value or not was_silent:  # a silent graph that stays silent is not drawn again
            self.update()

    def set_status(self, text: str | None) -> None:
        if text != self.status:
            self.status = text
            self.update()

    def set_values(self, values: list[float]) -> None:
        self.values.extend(max(0.0, min(1.0, v)) for v in values)
        self.update()

    def paintEvent(self, event) -> None:
        c = theme.colors()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        frame = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(c.border), 1))
        painter.setBrush(QColor(c.view))
        painter.drawRoundedRect(frame, 8, 8)
        pad = 6.0
        inner = frame.adjusted(pad, pad, -pad, -pad)
        middle = inner.center().y()
        painter.setPen(QPen(QColor(c.border), 1))
        painter.drawLine(int(inner.left()), int(middle), int(inner.right()), int(middle))
        step = inner.width() / HISTORY
        half = inner.height() / 2
        painter.setPen(Qt.PenStyle.NoPen)
        color = QColor(getattr(c, self.color))
        for i, value in enumerate(self.values):
            if value == MARK:
                height = 3.0
                painter.setBrush(color)
            elif value > 0:
                height = max(1.0, value * half)
                painter.setBrush(color)
            else:
                continue
            painter.drawRoundedRect(QRectF(inner.left() + i * step, middle - height, max(1.0, step * 0.7),
                                           height * 2), 1, 1)
        if self.status:
            font = painter.font()
            font.setBold(True)
            font.setPointSizeF(font.pointSizeF() * 0.85)
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(inner.adjusted(0, 0, -4, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                             self.status)
        painter.end()
