"""Small pieces the window, its cards and its dialogs share: how a moment is written, the coloured dot (or ring) of a
list row, a setting's Off/On row, a card with its heading, the ☰ button, and the guard that keeps the mouse wheel from
changing a list or a slider it only scrolls past."""

from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QFrame, QGraphicsDropShadowEffect, QHBoxLayout,
                               QLabel, QMenu, QPushButton, QSlider, QToolButton, QVBoxLayout, QWidget)


def when(moment: float, now: float | None = None) -> str:
    """A moment as the window shows it: the time today, the day and time before today."""
    now = time.time() if now is None else now
    stamp, today = time.localtime(moment), time.localtime(now)
    if stamp[:3] == today[:3]:
        return time.strftime("%H:%M", stamp)
    return time.strftime("%d/%m %H:%M", stamp)


def dot(color: str, size: int = 12) -> QPixmap:
    pixmap = QPixmap(size * 2, size * 2)  # drawn at twice the size, sharp on a high-density screen
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(2, 2, size - 4, size - 4)
    painter.end()
    return pixmap


def ring(color: str, size: int = 12) -> QPixmap:
    """The dot's outline only: a chat that is not running."""
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(color), 1.5))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QPointF(size / 2, size / 2), (size - 5) / 2, (size - 5) / 2)
    painter.end()
    return pixmap


def switch_row(parent, text: str, on: bool, changed, tip: str = "", width: int = 48):
    """A setting's row: its name, then Off and On, one of them pressed. `changed(on)` runs when one is clicked.
    Gives the row and its two buttons."""
    row = QHBoxLayout()
    row.setSpacing(4)
    name = QLabel(text)
    name.setToolTip(tip)
    row.addWidget(name, 1)
    group = QButtonGroup(parent)
    off_button, on_button = QPushButton("Off"), QPushButton("On")
    for button in (off_button, on_button):
        button.setCheckable(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setMinimumWidth(width)
        group.addButton(button)
        row.addWidget(button)
    (on_button if on else off_button).setChecked(True)
    on_button.clicked.connect(lambda: changed(True))
    off_button.clicked.connect(lambda: changed(False))
    return row, off_button, on_button


def over_video(backdrop: QWidget, on: bool) -> None:
    """A window's background (backdrop.py) showing a video with no veil (the light theme): the title and headings on
    it, outside the cards, turn white by the theme's stylesheet (the backdrop's overVideo), with a soft shadow that
    keeps them readable over the video's bright parts. Off: as the theme has them. The backdrop's, not the window's:
    a dialog the window owns (Settings, Help) is no part of it and keeps the theme's own colours (white on white in
    Settings, 2026-11-03)."""
    if bool(backdrop.property("overVideo")) != on:
        backdrop.setProperty("overVideo", on)
        for widget in (backdrop, *backdrop.findChildren(QWidget)):  # the stylesheet reads the property again
            widget.style().unpolish(widget)
            widget.style().polish(widget)
    for label in backdrop.findChildren(QLabel):
        if label.objectName() not in ("title", "heading", "headingNote"):
            continue
        if on and label.graphicsEffect() is None:
            shadow = QGraphicsDropShadowEffect(label)
            shadow.setBlurRadius(10)
            shadow.setOffset(0, 1)
            shadow.setColor(QColor(0, 0, 0, 210))
            label.setGraphicsEffect(shadow)
        elif not on and label.graphicsEffect() is not None:
            label.setGraphicsEffect(None)


def heading(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("heading")
    return label


def card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 12, 16, 12)
    layout.setSpacing(8)
    return frame, layout


class MenuButton(QToolButton):
    """The ☰ button, as in the Proxmox Controller. The three lines are drawn in the theme's text colour, so they
    follow light and dark."""

    def __init__(self, menu: QMenu, tip: str):
        super().__init__()
        self.setObjectName("menuButton")
        self.setMenu(menu)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setFixedSize(36, 32)
        self.setToolTip(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(self.palette().color(QPalette.ColorRole.ButtonText), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        cx, cy = self.width() / 2, self.height() / 2
        for dy in (-5, 0, 5):
            painter.drawLine(QPointF(cx - 7, cy + dy), QPointF(cx + 7, cy + dy))
        painter.end()


class WheelGuard(QObject):
    """The mouse wheel over a list or a slider of Settings, the welcome or the console's mixer scrolls the page
    (`scroll`, when there is one), never the choice: a list changes with a click only (asked for 2026-11-02, after the
    wheel scrolling down Settings changed the choices it passed over)."""

    def __init__(self, parent: QObject, scroll=None):
        super().__init__(parent)
        self.scroll = scroll

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel:
            if self.scroll is not None:
                QApplication.sendEvent(self.scroll.verticalScrollBar(), event)
            return True
        return False


def guard_wheel(root, scroll=None) -> WheelGuard:
    """Guards every list and slider in `root` from the wheel; a click (or the keys, once clicked) still changes them."""
    guard = WheelGuard(root, scroll)
    for widget in root.findChildren(QComboBox) + root.findChildren(QSlider):
        widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        widget.installEventFilter(guard)
    return guard
