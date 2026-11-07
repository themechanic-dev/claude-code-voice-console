"""A QR code drawn by the window itself: black squares on white with the quiet border scanners need, whole pixels
per square so it stays sharp, in the light and the dark theme alike."""

from __future__ import annotations

import segno
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

QUIET = 4  # squares of white around the code, as the standard asks


class QrCode(QWidget):
    def __init__(self, size: int = 184):
        super().__init__()
        self.setFixedSize(size, size)
        self.text = ""
        self.matrix: tuple = ()

    def set_text(self, text: str) -> None:
        self.text = text
        self.matrix = segno.make(text, error="m", micro=False).matrix if text else ()
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ffffff"))
        painter.drawRoundedRect(QRectF(self.rect()), 8, 8)
        count = len(self.matrix)
        if count:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            scale = max(1, min(self.width(), self.height()) // (count + 2 * QUIET))
            left = (self.width() - count * scale) // 2
            top = (self.height() - count * scale) // 2
            painter.setBrush(QColor("#000000"))
            for y, row in enumerate(self.matrix):
                for x, dark in enumerate(row):
                    if dark:
                        painter.drawRect(left + x * scale, top + y * scale, scale, scale)
        painter.end()
