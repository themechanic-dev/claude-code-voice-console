"""A window's background video in high definition (the full screen's own 2560×1440 loops), decoded by the graphics card
chosen for the full screen (decoder.py, gpus.py) and drawn by the card that draws the screen, under the window's
content: an OpenGL widget at the bottom of the backdrop (backdrop.py), its content above it. The content is not drawn
again for each frame of the video, as it is over the picture loop: the desktop lays the two together.

As the picture loop does, it is toned with the theme's own colour (so the text reads in the light theme as in the
dark) and glows with the voices; it runs only while its window is seen. Where it cannot run (no GStreamer, no OpenGL,
Qt's offscreen platform in tests), make() gives None and the backdrop keeps its picture loop."""

from __future__ import annotations

import logging
from types import SimpleNamespace

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from voice_console import decoder as decoding
from voice_console import scene, theme

log = logging.getLogger(__name__)

VEIL = {True: 0.28, False: 0.0}  # as the picture loop's (backdrop.VEIL): dark theme, light theme


def make(kind: str, backdrop, settings: dict):
    """The high-definition video of a kind under `backdrop`, or None where it cannot run."""
    if QGuiApplication.platformName() in ("offscreen", "minimal") or not decoding.available():
        return None
    video = scene.videos().get(kind)
    if video is None:
        return None
    video_decoder = decoding.LoopDecoder(video.path, video.width, video.height, scene.video_decoder_card(settings),
                                         nvidia_decoder=decoding.has_element("nvh264dec"))
    return HDVideo(backdrop, video, video_decoder)


class HDVideo(QOpenGLWidget):
    """The video, at the bottom of `backdrop`; run(on) starts and stops it; release() lets go of everything."""

    def __init__(self, backdrop, video: scene.Video, video_decoder):
        super().__init__(backdrop)
        self.backdrop = backdrop
        self.video = video
        self.decoder = video_decoder
        self.layer = scene.VideoLayer(video.width, video.height)
        self.running = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(round(1000 / video.fps))
        self.timer.timeout.connect(self.update)

    def run(self, on: bool) -> None:
        if on == self.running:
            return
        self.running = on
        if on:
            self.decoder.start()
            self.timer.start()
        else:
            self.timer.stop()
            self.decoder.stop()  # the last frame stays drawn; the next start begins the loop again

    def release(self) -> None:
        self.run(False)
        if self.layer is not None and self.context() is not None:
            self.makeCurrent()
            self.layer.destroy()
            self.doneCurrent()
        self.layer = None
        self.setParent(None)
        self.deleteLater()

    def initializeGL(self) -> None:
        if self.layer is None or not self.layer.create():
            log.warning("background video: OpenGL could not draw it: back to the picture loop")
            QTimer.singleShot(0, self.backdrop, self.backdrop.hd_failed)

    def paintGL(self) -> None:
        functions = self.context().functions()
        ratio = self.devicePixelRatio()
        width, height = round(self.width() * ratio), round(self.height() * ratio)
        c = theme.colors()
        window = QColor(c.window)
        if self.layer is None or self.layer.program is None:
            functions.glClearColor(window.redF(), window.greenF(), window.blueF(), 1)
            functions.glClear(0x4000)
            return
        frame = self.decoder.take() if self.running else None
        if frame is not None:
            self.layer.upload(functions, frame)
        if not self.layer.has_frame:
            functions.glClearColor(window.redF(), window.greenF(), window.blueF(), 1)
            functions.glClear(0x4000)
            return
        voices = self.backdrop.voices
        loudest = max(voices, key=voices.get, default=None)
        strength = voices.get(loudest, 0.0) if loudest is not None else 0.0
        glow = QColor(getattr(c, self.backdrop.colors.get(loudest, "accent"))) if loudest else None
        self.layer.draw(functions, width, height, SimpleNamespace(glow=min(1.0, strength), glow_color="accent"),
                        veil=VEIL[theme.is_dark()], veil_color=window, glow_color=glow)
