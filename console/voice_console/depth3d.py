"""The full screen's 3D: a picture, or the stage's video, with a depth map of it (white near, black far), drawn by the
card as a slow virtual camera drifts: each point of the picture moves by its depth, near things more than far ones,
and covers what is behind it (the shader marches from near to far and takes the first thing it meets). While someone
talks the camera leans in a little, with the voice's glow. With 3D off a picture is drawn flat, as it is.

The depth maps were made once with Depth Anything V2 (design/3d), small and ready: a picture's is 640×360, a video's is
one 480×270 map for each of its frames, in a zip beside it. No Qt widgets here; the OpenGL parts are used only with the
stage's context current.

Measured 2026-11-27 (RTX 3060, the right screen at 1080p): the march's 48 steps cost nothing the stage notices. A card
too slow for it is seen by the stage (fewer frames than it asks for) and the 3D is turned off there (scene.py)."""

from __future__ import annotations

import logging
import math
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from PySide6.QtGui import QColor, QImage, QVector2D, QVector3D
from PySide6.QtOpenGL import QOpenGLShader, QOpenGLShaderProgram, QOpenGLTexture, QOpenGLVertexArrayObject

log = logging.getLogger(__name__)

STEPS = 48  # the march's steps from near to far
FOCUS = 0.35  # the depth that stays still: nearer moves one way, further the other
# Slow enough to go almost unnoticed: a background that sways all the time tires the eye (the person's words,
# 2026-11-27, after seeing it at 23 seconds a sway).
DRIFT = 0.02  # how far the camera drifts, at the nearest depth (a share of the picture)
DRIFT_PERIODS = (59.0, 83.0)  # seconds: across, and up and down (never quite the same path twice)
LEAN = 0.025  # how far the camera leans in at the voice's fullest glow
LEAN_EASE = 0.015  # of the way to the glow each frame: a slow breath of a few seconds, not a jump
ZOOM_3D = 1.07  # the picture a little larger than the screen, so that its edges never show as it moves

VERTEX = """#version 130
out vec2 p;
void main() {
    vec2 corner = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    p = corner;
    gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0);
}"""

# Each pixel shows the nearest point of the picture that the camera's move brings there: marched from near to far.
FRAGMENT = """#version 130
in vec2 p;
out vec4 color;
uniform sampler2D picture;
uniform sampler2D luma;
uniform sampler2D chroma;
uniform sampler2D depth;
uniform int nv12;
uniform vec2 scale;
uniform float zoom;
uniform vec2 shift;
uniform float lean;
uniform float focus;
uniform int steps;
uniform float aspect;
uniform float veil;
uniform vec3 veilColor;
uniform vec3 glowColor;
uniform float glow;
uniform float opacity;
vec3 source(vec2 uv) {
    if (nv12 == 1) {
        float y = (texture(luma, uv).r - 16.0 / 255.0) * (255.0 / 219.0);
        vec2 c = (texture(chroma, uv).rg - vec2(128.0 / 255.0)) * (255.0 / 224.0);
        return clamp(vec3(y + 1.5748 * c.y, y - 0.1873 * c.x - 0.4681 * c.y, y + 1.8556 * c.x), 0.0, 1.0);
    }
    return texture(picture, uv).rgb;
}
vec2 moved(vec2 uv, float layer) {
    return vec2(0.5) + (uv - vec2(0.5)) / (1.0 + lean * (layer - focus)) - shift * (layer - focus);
}
void main() {
    vec2 uv = vec2(0.5) + (vec2(p.x, 1.0 - p.y) - vec2(0.5)) * scale / zoom;
    vec2 hit = uv;
    if (steps > 0) {
        vec2 before = moved(uv, 1.0);
        float gapBefore = texture(depth, before).r - 1.0;
        hit = moved(uv, 0.0);
        if (gapBefore >= 0.0) {
            hit = before;
        } else {
            for (int i = 1; i <= 64; i++) {
                if (i > steps) break;
                float layer = 1.0 - float(i) / float(steps);
                vec2 at = moved(uv, layer);
                float gap = texture(depth, at).r - layer;
                if (gap >= 0.0) {
                    hit = mix(before, at, gapBefore / (gapBefore - gap));
                    break;
                }
                before = at;
                gapBefore = gap;
            }
        }
        hit = clamp(hit, vec2(0.0), vec2(1.0));
    }
    vec3 rgb = mix(source(hit), veilColor, veil);
    vec2 q = (p - vec2(0.5)) * vec2(aspect, 1.0);
    float r = clamp(1.0 - length(q) / (0.6 * max(aspect, 1.0)), 0.0, 1.0);
    rgb = mix(rgb, glowColor, glow * r * r);
    color = vec4(rgb, opacity);
}"""


@dataclass(frozen=True)
class Still:
    """A still picture for the full screen, and its depth map."""
    kind: str
    picture: Path
    depth: Path


def read_depth(data: bytes) -> tuple[int, int, bytes] | None:
    """A depth map (a grey PNG) as its width, height and one byte a point; None when it cannot be read."""
    image = QImage.fromData(data)
    if image.isNull():
        return None
    image = image.convertToFormat(QImage.Format.Format_Grayscale8)
    width, height = image.width(), image.height()
    line = image.bytesPerLine()
    raw = bytes(image.constBits())
    return width, height, b"".join(raw[row * line: row * line + width] for row in range(height))


class DepthFrames:
    """A video's depth, read from its zip as it is needed: a map for each of its frames, or, for a video slowed down
    after its depth was made (`frames` more than the maps), a map for every few frames, those between mixed from the
    two either side. (The quantum core's loop, the first video with depth, was taken out on 2026-11-27: slowed down
    fifteen times, its camera's pulling back blurred and broke up. The way stays for a loop that holds up.)"""

    def __init__(self, path: Path, frames: int = 0):
        self.archive = zipfile.ZipFile(path)
        self.names = sorted(name for name in self.archive.namelist() if name.endswith(".png"))
        first = read_depth(self.archive.read(self.names[0])) if self.names else None
        self.size = (first[0], first[1]) if first else (1, 1)
        self.frames = max(frames, len(self.names))
        self._read: dict[int, np.ndarray] = {}  # the maps last read, by their number

    def __len__(self) -> int:
        return self.frames

    def _map(self, number: int) -> np.ndarray | None:
        number %= len(self.names)
        if number not in self._read:
            found = read_depth(self.archive.read(self.names[number]))
            if found is None or (found[0], found[1]) != self.size:
                return None
            if len(self._read) > 4:
                self._read.clear()
            self._read[number] = np.frombuffer(found[2], np.uint8).reshape(self.size[1], self.size[0])
        return self._read[number]

    def frame(self, index: int) -> bytes | None:
        if not self.names:
            return None
        where = (index % self.frames) * len(self.names) / self.frames
        first, share = int(where), where - int(where)
        before = self._map(first)
        if before is None:
            return None
        if share < 1e-6:
            return before.tobytes()
        after = self._map(first + 1)
        if after is None:
            return before.tobytes()
        return (before * (1 - share) + after * share).round().astype(np.uint8).tobytes()

    def close(self) -> None:
        self.archive.close()


class Camera:
    """The virtual camera: its slow drift, and its lean in while someone talks (the stage's glow, 0 to 1)."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.started = clock()
        self.leaning = 0.0

    def look(self, glow: float) -> tuple[tuple[float, float], float]:
        """Where it is now: its shift (a share of the picture, at the nearest depth) and its lean."""
        t = self.clock() - self.started
        across, up = DRIFT_PERIODS
        shift = (DRIFT * math.sin(2 * math.pi * t / across), DRIFT * 0.55 * math.sin(2 * math.pi * t / up + 1.3))
        self.leaning += (max(0.0, min(1.0, glow)) - self.leaning) * LEAN_EASE
        return shift, LEAN * self.leaning


class DepthLayer:
    """A picture or a video with its depth, on the card that draws the screen. `still`: a picture (its file), or
    `video_size`: the video's (width, height), its frames given one by one (NV12, as decoder.py gives them) with
    `depth` (DepthFrames) beside it. `on`: 3D, else drawn flat."""

    def __init__(self, still: Still | None = None, video_size: tuple[int, int] | None = None,
                 depth: DepthFrames | None = None, on: bool = True, clock=time.monotonic):
        self.still = still
        self.video_size = video_size
        self.depth_frames = depth
        self.on = on and (still is not None or depth is not None)  # a video with no depth is drawn flat
        self.camera = Camera(clock)
        self.program: QOpenGLShaderProgram | None = None
        self.vao: QOpenGLVertexArrayObject | None = None
        self.textures: dict[str, QOpenGLTexture] = {}
        self.size = (1, 1)  # the picture's or the video's
        self.has_frame = False
        self.frame_index = -1

    def create(self) -> bool:
        program = QOpenGLShaderProgram()
        if not (program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX)
                and program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, FRAGMENT)
                and program.link()):
            log.warning("3D: the shader did not build: %s", program.log())
            return False
        self.program = program
        self.vao = QOpenGLVertexArrayObject()
        if not self.vao.create():
            self.vao = None
        if self.still is not None:
            image = QImage(str(self.still.picture)).convertToFormat(QImage.Format.Format_RGBA8888)
            if image.isNull():
                log.warning("3D: %s could not be read", self.still.picture.name)
                return False
            self.size = (image.width(), image.height())
            texture = self._texture(QOpenGLTexture.TextureFormat.RGBA8_UNorm, QOpenGLTexture.PixelFormat.RGBA,
                                    *self.size)
            texture.setData(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.UInt8, image.constBits())
            self.textures["picture"] = texture
            depth = None
            try:
                depth = read_depth(self.still.depth.read_bytes())
            except OSError:
                pass
            if depth is None:
                self.on = False  # no depth: flat
                depth = (1, 1, b"\x00")
            self.textures["depth"] = self._texture(QOpenGLTexture.TextureFormat.R8_UNorm,
                                                   QOpenGLTexture.PixelFormat.Red, depth[0], depth[1])
            self.textures["depth"].setData(QOpenGLTexture.PixelFormat.Red, QOpenGLTexture.PixelType.UInt8, depth[2])
            self.has_frame = True
        else:
            width, height = self.video_size
            self.size = (width, height)
            self.textures["luma"] = self._texture(QOpenGLTexture.TextureFormat.R8_UNorm,
                                                  QOpenGLTexture.PixelFormat.Red, width, height)
            self.textures["chroma"] = self._texture(QOpenGLTexture.TextureFormat.RG8_UNorm,
                                                    QOpenGLTexture.PixelFormat.RG, width // 2, height // 2)
            dw, dh = self.depth_frames.size if self.depth_frames is not None else (1, 1)
            self.textures["depth"] = self._texture(QOpenGLTexture.TextureFormat.R8_UNorm,
                                                   QOpenGLTexture.PixelFormat.Red, dw, dh)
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
        """A video's next frame, and its depth: the frames come in order, each once, so they are counted."""
        width, height = self.size
        functions.glPixelStorei(0x0CF5, 1)  # GL_UNPACK_ALIGNMENT: rows as they come
        self.textures["luma"].setData(QOpenGLTexture.PixelFormat.Red, QOpenGLTexture.PixelType.UInt8, frame)
        self.textures["chroma"].setData(QOpenGLTexture.PixelFormat.RG, QOpenGLTexture.PixelType.UInt8,
                                        bytes(memoryview(frame)[width * height:]))
        self.frame_index += 1
        if self.on and self.depth_frames is not None and len(self.depth_frames):
            depth = self.depth_frames.frame(self.frame_index)
            if depth is not None:
                self.textures["depth"].setData(QOpenGLTexture.PixelFormat.Red, QOpenGLTexture.PixelType.UInt8,
                                               depth)
        self.has_frame = True

    def draw(self, functions, width: int, height: int, glow: float, glow_color: QColor, veil: float,
             opacity: float = 1.0, veil_color: QColor | None = None, voice: float = 0.0) -> None:
        """Draws it over the whole place (`width` × `height` device pixels), covering it as the video does: veiled,
        with the voice's `glow` from the middle; the camera leans in with `voice` (0 to 1)."""
        from voice_console.scene import cover_scale  # (scene imports this module)
        program = self.program
        shift, lean = self.camera.look(voice)
        on = self.on
        functions.glViewport(0, 0, width, height)
        program.bind()
        for unit, name in enumerate(("picture", "luma", "chroma", "depth")):
            program.setUniformValue1i(program.uniformLocation(name), unit)
        program.setUniformValue1i(program.uniformLocation("nv12"), 0 if self.still is not None else 1)
        program.setUniformValue(program.uniformLocation("scale"), QVector2D(*cover_scale(width, height, *self.size)))
        program.setUniformValue1f(program.uniformLocation("zoom"), ZOOM_3D if on else 1.0)
        program.setUniformValue(program.uniformLocation("shift"), QVector2D(*(shift if on else (0.0, 0.0))))
        program.setUniformValue1f(program.uniformLocation("lean"), lean if on else 0.0)
        program.setUniformValue1f(program.uniformLocation("focus"), FOCUS)
        program.setUniformValue1i(program.uniformLocation("steps"), STEPS if on else 0)
        program.setUniformValue1f(program.uniformLocation("aspect"), width / max(1, height))
        program.setUniformValue1f(program.uniformLocation("veil"), veil)
        under = veil_color or QColor(0, 0, 0)
        program.setUniformValue(program.uniformLocation("veilColor"),
                                QVector3D(under.redF(), under.greenF(), under.blueF()))
        program.setUniformValue(program.uniformLocation("glowColor"),
                                QVector3D(glow_color.redF(), glow_color.greenF(), glow_color.blueF()))
        program.setUniformValue1f(program.uniformLocation("glow"), glow)
        program.setUniformValue1f(program.uniformLocation("opacity"), opacity)
        if opacity < 1.0:
            functions.glEnable(0x0BE2)  # GL_BLEND
            functions.glBlendFunc(0x0302, 0x0303)  # GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA
        bound = []
        for unit, name in enumerate(("picture", "luma", "chroma", "depth")):
            texture = self.textures.get(name)
            if texture is not None:
                functions.glActiveTexture(0x84C0 + unit)  # GL_TEXTURE0 + unit
                texture.bind()
                bound.append((unit, texture))
        if self.vao is not None:
            self.vao.bind()
        functions.glDrawArrays(0x0004, 0, 3)  # one triangle that covers the screen
        if self.vao is not None:
            self.vao.release()
        if opacity < 1.0:
            functions.glDisable(0x0BE2)
        for unit, texture in reversed(bound):
            functions.glActiveTexture(0x84C0 + unit)
            texture.release()
        functions.glActiveTexture(0x84C0)
        program.release()

    def destroy(self) -> None:
        for texture in self.textures.values():
            texture.destroy()
        self.textures = {}
        if self.vao is not None:
            self.vao.destroy()
        if self.depth_frames is not None:
            self.depth_frames.close()
        self.vao = self.program = None
