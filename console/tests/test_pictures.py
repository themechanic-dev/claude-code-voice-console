"""The pictures of a conversation: a phone's photo shown upright, as its EXIF orientation says, and made small."""

import os
import struct
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a real window, whatever the desktop says

from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402

from voice_console import pictures  # noqa: E402
from voice_console.transcript import Attachment  # noqa: E402


def jpeg(width: int, height: int, orientation: int | None = None) -> bytes:
    """A JPEG as a camera leaves it: its pixels as the sensor saw them, and an EXIF orientation telling how to turn
    them to be seen upright (6: a quarter turn clockwise)."""
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("orange"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "JPG", 90)
    raw = bytes(data)
    if orientation is None:
        return raw
    tiff = b"MM\x00\x2a" + struct.pack(">I", 8) + struct.pack(">H", 1) + \
        struct.pack(">HHIHH", 0x0112, 3, 1, orientation, 0) + struct.pack(">I", 0)
    exif = b"Exif\x00\x00" + tiff
    return raw[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + raw[2:]


class Upright(unittest.TestCase):
    def test_a_phones_photo_is_turned_upright(self):
        with tempfile.TemporaryDirectory() as folder:
            photo = Path(folder) / "IMG_1.jpg"
            photo.write_bytes(jpeg(400, 300, orientation=6))
            image = pictures.load(Attachment(id="f1", name="IMG_1.jpg", picture=True, path=str(photo)))
            self.assertEqual((image.width(), image.height()), (300, 400))
            plain = Path(folder) / "plain.jpg"
            plain.write_bytes(jpeg(400, 300))
            image = pictures.load(Attachment(id="f2", name="plain.jpg", picture=True, path=str(plain)))
            self.assertEqual((image.width(), image.height()), (400, 300))
        pasted = pictures.load(Attachment(id="p", name="Picture", picture=True, data=jpeg(40, 30, orientation=6)))
        self.assertEqual((pasted.width(), pasted.height()), (30, 40))
        self.assertIsNone(pictures.load(Attachment(id="x", name="x.jpg", picture=True, data=b"not a picture")))
        self.assertIsNone(pictures.load(Attachment(id="y", name="y.pdf", picture=False, data=b"%PDF")))


if __name__ == "__main__":
    unittest.main()
