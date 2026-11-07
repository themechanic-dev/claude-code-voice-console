"""The pictures of a conversation, made smaller for where they are shown: a JPEG no longer than a phone's screen for the
phone, and a picture of the right width for the console's conversation window. QImage only (no window needed), so the
phone link may use it from its own thread. A phone's photo is turned upright as it says it should be (its EXIF
orientation), which QImage alone does not do."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

from voice_console.transcript import Attachment

PHONE_SIDE = 1600  # the longest side of a picture sent to the phone
JPEG_QUALITY = 82
MAX_FILE = 64 << 20  # a picture file larger than this is not read


def load(attachment: Attachment) -> QImage | None:
    """The picture, or None when it is not one, or is gone, or cannot be read."""
    if not attachment.picture:
        return None
    data = attachment.data
    if data is None and attachment.path is not None:
        try:
            with open(attachment.path, "rb") as file:
                data = file.read(MAX_FILE + 1)
        except OSError:
            return None
        if len(data) > MAX_FILE:
            return None
    if data is None:
        return None
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    reader.setAutoTransform(True)  # upright, as the camera said
    image = reader.read()
    return None if image.isNull() else image


def fit(image: QImage, side: int) -> QImage:
    """No longer than `side` either way; a smaller picture stays as it is."""
    if image.width() <= side and image.height() <= side:
        return image
    return image.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def for_phone(attachment: Attachment, side: int = PHONE_SIDE) -> bytes | None:
    """The picture as a JPEG for the phone, transparent parts on white; None when there is none to send."""
    image = load(attachment)
    if image is None:
        return None
    image = fit(image, side)
    if image.hasAlphaChannel():
        flat = QImage(image.size(), QImage.Format.Format_RGB32)
        flat.fill(QColor("white"))
        painter = QPainter(flat)
        painter.drawImage(0, 0, image)
        painter.end()
        image = flat
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "JPG", JPEG_QUALITY):
        return None
    return bytes(data)
