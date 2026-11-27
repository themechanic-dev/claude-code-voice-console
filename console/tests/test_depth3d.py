"""The full screen's 3D without a screen (no OpenGL here): the backgrounds and their depth as shipped, the 3D switch,
the stage choosing its layer, and the camera's drift and lean."""

import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a real window, whatever the desktop says

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from voice_console import depth3d, scene  # noqa: E402

app = QApplication.instance() or QApplication([])

STILLS = ["quantum", "deck", "orbital", "datacenter", "ocean", "lake", "temple", "asteroids", "city"]


def grey_png(width, height, value=128) -> bytes:
    image = QImage(width, height, QImage.Format.Format_Grayscale8)
    image.fill(value)
    data = io.BytesIO()
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    data.write(bytes(raw))
    return data.getvalue()


class Shipped(unittest.TestCase):
    def test_every_still_is_2k_with_its_depth_and_listed_in_settings(self):
        found = scene.stills()
        self.assertEqual(sorted(found), sorted(STILLS))
        names = dict(scene.VIDEOS)
        for kind, still in found.items():
            picture = QImage(str(still.picture))
            self.assertEqual((picture.width(), picture.height()), (2560, 1440), kind)
            width, height, data = depth3d.read_depth(still.depth.read_bytes())
            self.assertEqual((width, height, len(data)), (640, 360, 640 * 360), kind)
            self.assertIn(kind, names)

    def test_the_stills_have_depth_and_the_videos_play_flat(self):
        there = scene.backgrounds()
        self.assertTrue(all(there[kind] for kind in STILLS))
        self.assertFalse(any(there[kind] for kind in ("core", "space", "space2", "network")))
        self.assertNotIn("quantum-loop", there)  # taken out (2026-11-27): it broke up as its camera pulled back
        self.assertNotIn("quantum-loop", dict(scene.VIDEOS))

    def test_the_intros_say_how_many_frames_they_have(self):
        self.assertEqual({kind: video.frames for kind, video in scene.intros().items()},
                         {"supernova": 96, "explosion": 98, "bigbang": 96})


class Choosing(unittest.TestCase):
    def test_3d_is_off_until_chosen(self):
        self.assertFalse(scene.depth_on({}))
        self.assertFalse(scene.depth_on({"depth": "yes"}))
        self.assertTrue(scene.depth_on({"depth": True}))

    def test_a_still_gets_the_3d_layer_flat_without_3d_a_video_with_depth_only_with_it(self):
        still = scene.stills()["temple"]
        flat = scene.SceneWindow(lambda: None, scene.SceneState(), None, None, None, None, still=still)
        self.assertFalse(flat.depth_layer.on)
        self.assertIsNone(flat.layer)
        self.assertIsNone(flat.player)
        self.assertEqual(flat.timer.interval(), 50)
        deep = scene.SceneWindow(lambda: None, scene.SceneState(), None, None, None, None, still=still, depth=True)
        self.assertTrue(deep.depth_layer.on)
        self.assertEqual(deep.timer.interval(), 33)  # thirty a second, for the camera's drift

        class Decoder:
            finished, problem = False, None

            def start(self):
                pass

            def stop(self):
                pass

            def take(self):
                return None

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        depth = Path(folder.name) / "loop-depth.zip"
        with zipfile.ZipFile(depth, "w") as archive:
            for i in range(4):
                archive.writestr(f"{i:04d}.png", grey_png(48, 27, 60 * i))
        loop = scene.Video("loop", Path(folder.name) / "loop.mp4", 2560, 1440, 24, 16, depth)
        as_before = scene.SceneWindow(lambda: None, scene.SceneState(), loop, Decoder(), None, None)
        self.assertIsNone(as_before.depth_layer)
        self.assertIsNotNone(as_before.layer)
        moving = scene.SceneWindow(lambda: None, scene.SceneState(), loop, Decoder(), None, None, depth=True)
        self.assertIsNotNone(moving.depth_layer)
        self.assertIsNone(moving.layer)
        self.assertEqual(len(moving.depth_layer.depth_frames), 16)  # four maps for sixteen frames: mixed between
        self.assertEqual(moving.timer.interval(), 42)
        core = scene.SceneWindow(lambda: None, scene.SceneState(), scene.videos()["core"], Decoder(), None, None,
                                 depth=True)
        self.assertIsNone(core.depth_layer)  # no depth: the video as it always was
        for window in (flat, deep, as_before, moving, core):
            window.shut()

    def test_an_index_lists_only_what_is_there(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.jpg").write_bytes(b"x")
            (root / "stills.json").write_text(json.dumps({"a": {"picture": "a.jpg", "depth": "a-depth.png"},
                                                          "b": {"picture": "b.jpg", "depth": "b-depth.png"},
                                                          "c": {"picture": "c.jpg"}}))
            self.assertEqual(list(scene.stills(root)), ["a"])
            with zipfile.ZipFile(root / "v-depth.zip", "w") as archive:
                archive.writestr("0000.png", grey_png(8, 4))
            (root / "v.mp4").write_bytes(b"x")
            (root / "scene.json").write_text(json.dumps({
                "v": {"file": "v.mp4", "width": 16, "height": 8, "fps": 24, "depth": "v-depth.zip"},
                "w": {"file": "v.mp4", "width": 16, "height": 8, "fps": 24, "depth": "missing.zip"}}))
            found = scene.videos(root)
            self.assertEqual(found["v"].depth, root / "v-depth.zip")
            self.assertIsNone(found["w"].depth)  # a depth that is not there: flat


class Camera(unittest.TestCase):
    def test_it_drifts_slowly_and_leans_in_with_the_voice_gently(self):
        now = [0.0]
        camera = depth3d.Camera(clock=lambda: now[0])
        shift, lean = camera.look(0.0)
        self.assertEqual((shift, lean), ((0.0, depth3d.DRIFT * 0.55 * __import__("math").sin(1.3)), 0.0))
        now[0] = depth3d.DRIFT_PERIODS[0] / 4
        shift, _ = camera.look(0.0)
        self.assertAlmostEqual(shift[0], depth3d.DRIFT)  # a quarter of its period: as far as it goes
        leans = [camera.look(1.0)[1] for _ in range(200)]  # about seven seconds at thirty a second
        self.assertTrue(all(a < b for a, b in zip(leans, leans[1:])))  # in, step by step
        self.assertLess(leans[0], depth3d.LEAN * 0.1)
        self.assertGreater(leans[-1], depth3d.LEAN * 0.9)
        self.assertLessEqual(camera.look(5.0)[1], depth3d.LEAN)  # never further than LEAN

    def test_a_slowed_video_mixes_the_maps_either_side(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "d.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("0000.png", grey_png(4, 2, 0))
                archive.writestr("0001.png", grey_png(4, 2, 200))
            frames = depth3d.DepthFrames(path, 8)  # two maps, eight frames
            self.assertEqual([frames.frame(i)[0] for i in range(9)], [0, 50, 100, 150, 200, 150, 100, 50, 0])
            frames.close()

    def test_a_depth_map_that_cannot_be_read(self):
        self.assertIsNone(depth3d.read_depth(b"not a picture"))
        width, height, data = depth3d.read_depth(grey_png(5, 3, 200))
        self.assertEqual((width, height, data), (5, 3, bytes([200]) * 15))


if __name__ == "__main__":
    unittest.main()
