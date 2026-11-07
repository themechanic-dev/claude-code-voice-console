"""The full screen's video, decoded by a graphics card (GStreamer): frame after frame as raw pictures (NV12: the
brightness at full size, then the colour at half size), which the scene turns into colour on the card that draws the
screen. Decoding is the heavy part; done by a card's own video decoder it takes next to nothing from the processor, and
on a second card (gpus.py) nothing from the card the screens hang on either (measured 2026-11-02 on the GTX 1660 of a
computer whose screens are on an RTX 3060: its decoder at 3 %, the 3060's at 0 %).

Each pass through the video is one gst-launch-1.0 run that writes its frames to a pipe and ends. The next run is
started before the current one ends and waits, ready, so the loop goes on without a pause. Frames are read on a thread
of their own into a short queue; when the queue is full the reading waits, and so does the decoding: the scene takes
one frame each time it draws, at the video's own rate, and nothing is decoded ahead of that but the queue.

An NVIDIA card is chosen by its own id (CUDA_VISIBLE_DEVICES): the decoder then sees that card alone. "Automatic"
leaves the choice of decoder, and card, to GStreamer. Linux: GStreamer's tools must be installed (they are on GNOME
desktops); NVIDIA's decoder needs its "bad" plugins. Windows: GStreamer's own installer (gstreamer.freedesktop.org),
found on the PATH or where it installs itself. Without them the scene shows the console's own picture loop."""

from __future__ import annotations

import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from voice_console.gpus import Card

try:
    import fcntl  # Linux's own: the bigger pipe below
except ImportError:  # Windows has none (the console did not start there without this, measured 2026-11-03)
    fcntl = None

log = logging.getLogger(__name__)

QUEUE_FRAMES = 3
PIPE_SIZE = 1 << 20  # bytes a pipe holds (Linux allows up to 1 MB without asking): fewer reads per frame
F_SETPIPE_SZ = 1031


def tool(name: str, env=os.environ, platform: str = sys.platform) -> str | None:
    """A GStreamer tool ("gst-launch-1.0"): on the PATH, or on Windows where GStreamer's installer puts it (its own
    variable, then the person's and everyone's programs: a console started before the installer ran has the PATH of
    before)."""
    found = shutil.which(name)
    if found or not platform.startswith("win"):
        return found
    folders = [env.get("GSTREAMER_1_0_ROOT_MSVC_X86_64", "")]
    for base in (env.get("LOCALAPPDATA", "") and os.path.join(env["LOCALAPPDATA"], "Programs"),
                 env.get("ProgramFiles", "")):
        if base:
            folders.append(os.path.join(base, "gstreamer", "1.0", "msvc_x86_64"))
    for folder in folders:
        candidate = os.path.join(folder, "bin", f"{name}.exe") if folder else ""
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def available() -> bool:
    return tool("gst-launch-1.0") is not None


def has_element(name: str, run=subprocess.run, timeout: float = 10) -> bool:
    """Whether GStreamer has an element (a decoder) installed."""
    inspect = tool("gst-inspect-1.0")
    if inspect is None:
        return False
    try:
        return run([inspect, "--exists", name], capture_output=True, timeout=timeout).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def frame_size(width: int, height: int) -> int:
    return width * height * 3 // 2


def command(path: Path, card: Card | None, nvidia_decoder: bool) -> tuple[list[str], dict[str, str]]:
    """The gst-launch-1.0 command for one pass through the video, and the environment it runs in. An NVIDIA card is
    decoded on by NVIDIA's decoder, with that card alone in view; otherwise GStreamer chooses."""
    env = dict(os.environ)
    # With forward slashes: gst-launch reads a backslash as an escape, and a Windows path lost all of them
    # ("C:dmvoice-console…", 2026-11-03).
    head = [tool("gst-launch-1.0") or "gst-launch-1.0", "-q", "filesrc", f"location={Path(path).as_posix()}", "!"]
    tail = ["!", "video/x-raw,format=NV12", "!", "fdsink", "fd=1", "sync=false"]
    if card is not None and card.nvidia_id and nvidia_decoder:
        env["CUDA_VISIBLE_DEVICES"] = card.nvidia_id
        return head + ["qtdemux", "!", "h264parse", "!", "nvh264dec"] + tail, env
    return head + ["decodebin", "!", "videoconvert"] + tail, env


class LoopDecoder:
    """Decodes a video over and over into frames of `size` bytes (just once with `loop` False: the full screen's
    intro). take() gives the next frame, or None when none is ready yet; `finished` says a video played once has
    given all its frames. `spawn(command, env)` starts one pass (subprocess by default; tests give their own)."""

    def __init__(self, path: Path, width: int, height: int, card: Card | None = None, nvidia_decoder: bool = True,
                 spawn=None, loop: bool = True):
        self.path = path
        self.size = frame_size(width, height)
        self.cmd, self.env = command(path, card, nvidia_decoder)
        self._spawn = spawn or self._start
        self._frames: queue.Queue[bytearray] = queue.Queue(maxsize=QUEUE_FRAMES)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._running: list = []  # the passes started and not yet reaped: the current one, and the next, waiting
        self.passes = 0
        self.problem: str | None = None
        self.loop = loop
        self._read_all = threading.Event()  # played once: every frame is in the queue or taken

    def start(self) -> None:
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._read, name="scene-video", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            running, self._running = self._running, []
        for process in running:
            _end(process)
        while True:  # a reading that waits on the full queue goes on and sees the stop
            try:
                self._frames.get_nowait()
            except queue.Empty:
                break
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None

    def take(self) -> bytearray | None:
        try:
            return self._frames.get_nowait()
        except queue.Empty:
            return None

    @property
    def finished(self) -> bool:
        """A video played once (or one that could not be decoded) has nothing more to give."""
        return (self._read_all.is_set() or self.problem is not None) and self._frames.empty()

    def _start(self, cmd, env):
        process = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   stdin=subprocess.DEVNULL)
        if fcntl is not None:
            try:
                fcntl.fcntl(process.stdout.fileno(), F_SETPIPE_SZ, PIPE_SIZE)
            except OSError:
                pass  # only fewer reads per frame
        return process

    def _next_pass(self):
        with self._lock:
            if self._stop.is_set():
                return None
            process = self._spawn(self.cmd, self.env)
            self._running.append(process)
            return process

    def _read(self) -> None:
        current = self._next_pass()
        waiting = self._next_pass() if self.loop else None
        while current is not None and not self._stop.is_set():
            frames = self._pass(current)
            with self._lock:
                if current in self._running:
                    self._running.remove(current)
            _end(current)
            if self._stop.is_set():
                break
            if frames == 0:  # a pass that gave nothing: the decoder cannot play this here
                self.problem = "the video could not be decoded"
                log.warning("scene video: %s gave no frames", self.path.name)
                break
            self.passes += 1
            if not self.loop:
                self._read_all.set()
                break
            current, waiting = waiting, self._next_pass()
        if waiting is not None:
            _end(waiting)

    def _pass(self, process) -> int:
        """Reads one pass's frames into the queue; how many there were."""
        count = 0
        stream = process.stdout
        while not self._stop.is_set():
            frame = bytearray(self.size)
            view = memoryview(frame)
            got = 0
            while got < self.size:
                n = stream.readinto(view[got:])
                if not n:
                    return count  # the pass is over (a part frame at its end is left out)
                got += n
            while not self._stop.is_set():
                try:
                    self._frames.put(frame, timeout=0.2)
                    break
                except queue.Full:
                    continue
            count += 1
        return count


def _end(process) -> None:
    """Ends one pass that this decoder started (its own process, nothing else)."""
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    if process.stdout is not None:
        try:
            process.stdout.close()
        except OSError:
            pass
