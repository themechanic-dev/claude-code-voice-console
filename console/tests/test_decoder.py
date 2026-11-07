"""The full screen's video decoder without GStreamer: the command for each card, frames read whole from pass after
pass with the next pass waiting ready, the reading held back by a full queue, and every pass ended on stop."""

import io
import time
import unittest
from pathlib import Path

from voice_console import decoder
from voice_console.gpus import Card

SIZE = decoder.frame_size(8, 4)  # 48 bytes a frame


class FakePass:
    """One pass: `frames` frames of its own number, given out in odd-sized pieces, then the end."""

    def __init__(self, number, frames):
        self.stdout = io.BufferedReader(io.BytesIO(bytes([number % 256]) * (SIZE * frames)), buffer_size=7)
        self.ended = False

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.ended = True


class Commands(unittest.TestCase):
    def test_an_nvidia_card_alone_in_view_or_gstreamer_chooses(self):
        card = Card("nvidia:GPU-1660", "GTX 1660", False)
        cmd, env = decoder.command(Path("/v/space.mp4"), card, nvidia_decoder=True)
        self.assertIn("nvh264dec", cmd)
        self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "GPU-1660")
        self.assertEqual(cmd[-3:], ["fdsink", "fd=1", "sync=false"])
        self.assertIn("location=/v/space.mp4", cmd)
        cmd, env = decoder.command(Path("/v/space.mp4"), None, nvidia_decoder=True)
        self.assertIn("decodebin", cmd)
        self.assertNotIn("nvh264dec", cmd)
        cmd, _ = decoder.command(Path("/v/space.mp4"), card, nvidia_decoder=False)  # no NVIDIA decoder installed
        self.assertIn("decodebin", cmd)


class Looping(unittest.TestCase):
    def test_pass_after_pass_without_a_gap_and_all_ended_on_stop(self):
        started = []

        def spawn(cmd, env):
            started.append(FakePass(len(started) + 1, frames=5))
            return started[-1]

        d = decoder.LoopDecoder(Path("/v/x.mp4"), 8, 4, spawn=spawn)
        d.start()
        got = []
        deadline = time.monotonic() + 5
        while len(got) < 12 and time.monotonic() < deadline:
            frame = d.take()
            if frame is not None:
                got.append(frame)
            else:
                time.sleep(0.005)
        self.assertEqual(len(got), 12)
        self.assertTrue(all(len(frame) == SIZE for frame in got))
        self.assertEqual([frame[0] for frame in got], [1] * 5 + [2] * 5 + [3] * 2)  # pass after pass, in order
        self.assertGreaterEqual(len(started), 3)  # the next pass was always there, waiting
        d.stop()
        self.assertTrue(all(p.ended for p in started))

    def test_the_reading_waits_while_the_queue_is_full(self):
        started = []

        def spawn(cmd, env):
            started.append(FakePass(len(started) + 1, frames=50))
            return started[-1]

        d = decoder.LoopDecoder(Path("/v/x.mp4"), 8, 4, spawn=spawn)
        d.start()
        time.sleep(0.3)
        self.assertEqual(d._frames.qsize(), decoder.QUEUE_FRAMES)  # nothing decoded ahead but the queue
        self.assertEqual(d.passes, 0)
        d.stop()

    def test_played_once_it_gives_its_frames_and_is_finished(self):
        started = []

        def spawn(cmd, env):
            started.append(FakePass(len(started) + 1, frames=4))
            return started[-1]

        d = decoder.LoopDecoder(Path("/v/intro.mp4"), 8, 4, spawn=spawn, loop=False)
        d.start()
        got = []
        deadline = time.monotonic() + 5
        while not d.finished and time.monotonic() < deadline:
            frame = d.take()
            if frame is not None:
                got.append(frame[0])
            else:
                time.sleep(0.005)
        self.assertTrue(d.finished)
        self.assertEqual(got, [1, 1, 1, 1])
        self.assertEqual(len(started), 1)  # no second pass waiting
        d.stop()

    def test_a_video_that_gives_nothing_stops_trying(self):
        d = decoder.LoopDecoder(Path("/v/x.mp4"), 8, 4, spawn=lambda cmd, env: FakePass(1, frames=0))
        d.start()
        deadline = time.monotonic() + 3
        while d.problem is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(d.problem, "the video could not be decoded")
        d.stop()



class Tools(unittest.TestCase):
    def test_on_windows_found_where_gstreamers_installer_puts_it(self):
        import tempfile
        from unittest import mock
        from voice_console import decoder
        with tempfile.TemporaryDirectory() as local, mock.patch.object(decoder.shutil, "which", lambda name: None):
            env = {"LOCALAPPDATA": local}
            self.assertIsNone(decoder.tool("gst-launch-1.0", env, "win32"))
            folder = Path(local, "Programs", "gstreamer", "1.0", "msvc_x86_64", "bin")
            folder.mkdir(parents=True)
            (folder / "gst-launch-1.0.exe").write_bytes(b"")
            self.assertEqual(decoder.tool("gst-launch-1.0", env, "win32"), str(folder / "gst-launch-1.0.exe"))
            self.assertIsNone(decoder.tool("gst-launch-1.0", env, "linux"))  # Linux: the PATH only


    def test_a_windows_path_reaches_gstreamer_with_forward_slashes(self):
        from pathlib import PureWindowsPath
        from voice_console import decoder
        cmd, _ = decoder.command(PureWindowsPath(r"C:\dm\voice console\core-2k.mp4"), None, False)
        self.assertIn("location=C:/dm/voice console/core-2k.mp4", cmd)


if __name__ == "__main__":
    unittest.main()
