"""The windows' background without a screen: the choice kept, the videos covering any window, one player shared and
resting when no window is seen, and the glow that follows the voices."""

import os
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a real window, whatever the desktop says

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from voice_console import backdrop as backdrop_module  # noqa: E402
from voice_console.backdrop import (GLOW_FLOOR, KINDS, LOOPS, Backdrop, LoopPlayer, cover, loop_file,  # noqa: E402
                                    read_background, read_loop, write_background)

app = QApplication.instance() or QApplication([])


class Choice(unittest.TestCase):
    def test_plain_until_one_is_chosen_and_the_old_rain_switch_still_read(self):
        with tempfile.TemporaryDirectory() as folder:
            look = Path(folder) / "look.json"
            self.assertEqual(read_background(look), "plain")
            for kind, _ in KINDS:
                write_background(look, kind)
                self.assertEqual(read_background(look), kind)
            look.write_text('{"background": "rain"}')  # what the console wrote before 0.19
            self.assertEqual(read_background(look), "rain")
            look.write_text('{"background": "fireworks"}')
            self.assertEqual(read_background(look), "plain")
            look.write_text("{")
            self.assertEqual(read_background(look), "plain")

    def test_every_video_is_there(self):
        for kind in LOOPS:
            path = loop_file(kind)
            self.assertIsNotNone(path, kind)
            frames, fps = read_loop(path)
            self.assertEqual(fps, 12)
            self.assertGreater(len(frames), 80)
            for frame in (frames[0], frames[-1]):
                image = QImage.fromData(frame, "JPG")
                self.assertEqual((image.width(), image.height()), (1280, 720))
        self.assertIsNone(loop_file("rain"))
        self.assertIsNone(loop_file("plain"))


class Cover(unittest.TestCase):
    def test_a_wide_window_cuts_top_and_bottom_a_tall_one_the_sides_and_the_middle_stays(self):
        wide = cover(1280, 720, 2000, 800)
        self.assertEqual((wide.width(), wide.x()), (2000, 0))
        self.assertAlmostEqual(wide.height(), 1125)
        self.assertAlmostEqual(wide.center().y(), 400)
        tall = cover(1280, 720, 460, 1000)
        self.assertEqual((tall.height(), tall.y()), (1000, 0))
        self.assertAlmostEqual(tall.width(), 1280 * 1000 / 720)
        self.assertAlmostEqual(tall.center().x(), 230)


class Playing(unittest.TestCase):
    def window(self, kind):
        window = QWidget()
        window.resize(500, 400)
        backdrop = Backdrop(kind)
        backdrop.setParent(window)
        backdrop.resize(500, 400)
        self.addCleanup(window.close)
        self.addCleanup(backdrop.release)
        return window, backdrop

    def test_one_player_for_every_window_running_while_one_is_seen(self):
        first_window, first = self.window("space")
        second_window, second = self.window("space")
        self.assertIs(first.player, second.player)
        player = first.player
        self.assertFalse(player.running())  # nothing is seen yet
        first_window.show()
        app.processEvents()
        self.assertTrue(player.running())
        second_window.show()
        first_window.showMinimized()
        app.processEvents()
        self.assertTrue(player.running())  # the second window is still seen
        second_window.hide()
        app.processEvents()
        self.assertFalse(player.running())
        first_window.showNormal()
        app.processEvents()
        self.assertTrue(player.running())
        first.set_kind("plain")
        second.set_kind("rain")
        self.assertNotIn("space", LoopPlayer._players)  # nobody shows it: let go
        self.assertTrue(second.on)  # the rain's own switch

    def test_a_missing_or_broken_video_gives_the_plain_colour(self):
        with tempfile.TemporaryDirectory() as folder:
            saved = backdrop_module.LOOPS_FOLDER
            backdrop_module.LOOPS_FOLDER = Path(folder)
            try:
                _, backdrop = self.window("core")
                self.assertEqual(backdrop.kind, "plain")
                self.assertIsNone(backdrop.player)
                (Path(folder) / "core.zip").write_bytes(b"not a zip")
                backdrop.set_kind("core")
                self.assertEqual(backdrop.kind, "plain")
            finally:
                backdrop_module.LOOPS_FOLDER = saved

    def test_a_frame_draws_without_trouble_at_any_size(self):
        window, backdrop = self.window("network")
        window.show()
        for width, height in ((460, 900), (1800, 500), (1, 1)):
            window.resize(width, height)
            backdrop.resize(width, height)
            backdrop.step({"you": (0.9, "accent"), "claude": (0.0, "success")})
            backdrop.repaint()


class FakeUnderlay(QWidget):
    """Stands for the high-definition video (hd_video.HDVideo): what it was asked to do."""

    def __init__(self, backdrop):
        super().__init__(backdrop)
        self.runs, self.released = [], False

    def run(self, on):
        if not self.runs or self.runs[-1] != on:
            self.runs.append(on)

    def release(self):
        self.run(False)
        self.released = True
        self.setParent(None)


class HighDefinition(unittest.TestCase):
    def window(self, kind, hd):
        window = QWidget()
        window.resize(500, 400)
        backdrop = Backdrop(kind, hd=hd)
        backdrop.setParent(window)
        backdrop.resize(500, 400)
        self.addCleanup(window.close)
        self.addCleanup(backdrop.release)
        return window, backdrop

    def test_under_the_content_running_while_seen_and_let_go_for_another_kind(self):
        made = []

        def hd(kind, parent):
            made.append(FakeUnderlay(parent))
            return made[-1]

        window, backdrop = self.window("space", hd)
        underlay = backdrop.underlay
        self.assertIs(underlay, made[0])
        self.assertIsNone(backdrop.player)  # no picture loop decoded beside it
        backdrop.set_kind("space")  # the same again: nothing new
        self.assertEqual(len(made), 1)
        self.assertFalse(any(underlay.runs))  # nothing is seen yet
        window.show()
        app.processEvents()
        self.assertTrue(underlay.runs[-1])
        backdrop.resize(900, 300)
        self.assertEqual(underlay.geometry(), backdrop.rect())
        window.showMinimized()
        app.processEvents()
        self.assertFalse(underlay.runs[-1])
        window.showNormal()
        app.processEvents()
        self.assertTrue(underlay.runs[-1])
        backdrop_module.stage_up(True)  # the full screen up: the video rests, the window still seen
        self.assertFalse(underlay.runs[-1])
        backdrop_module.stage_up(False)
        self.assertTrue(underlay.runs[-1])
        # The full screen on another monitor: this window is seen beside it, its video goes on.
        middle = window.geometry().center()
        elsewhere = QRect(middle.x() + 5000, 0, 1920, 1080)
        backdrop_module.stage_up(True, elsewhere)
        self.assertTrue(underlay.runs[-1])
        backdrop_module.stage_up(False)
        backdrop_module.stage_up(True, QRect(middle.x() - 100, middle.y() - 100, 1920, 1080))  # on its monitor: rests
        self.assertFalse(underlay.runs[-1])
        backdrop_module.stage_up(False)
        self.assertTrue(underlay.runs[-1])
        backdrop.set_kind("rain")
        self.assertTrue(underlay.released)
        self.assertIsNone(backdrop.underlay)
        self.assertTrue(backdrop.on)
        card = QWidget(backdrop)  # the window's content, there before the video
        backdrop.set_kind("network")
        self.assertEqual(len(made), 2)
        self.assertEqual(backdrop.kind, "network")
        widgets = [child for child in backdrop.children() if isinstance(child, QWidget)]
        self.assertLess(widgets.index(made[1]), widgets.index(card))  # under the content
        backdrop.release()
        self.assertTrue(made[1].released)

    def test_where_it_cannot_run_or_fails_the_picture_loop_plays(self):
        _, backdrop = self.window("core", lambda kind, parent: None)  # no GStreamer, no OpenGL…
        self.assertIsNone(backdrop.underlay)
        self.assertIsNotNone(backdrop.player)
        self.assertEqual(backdrop.kind, "core")
        made = []

        def hd(kind, parent):
            made.append(FakeUnderlay(parent))
            return made[-1]

        _, backdrop = self.window("core", hd)
        backdrop.hd_failed()  # OpenGL could not draw it
        self.assertTrue(made[0].released)
        self.assertIsNone(backdrop.underlay)
        self.assertIsNotNone(backdrop.player)
        self.assertEqual(backdrop.kind, "core")
        backdrop.set_kind("space")
        self.assertEqual(len(made), 1)  # not tried again in this window

    def test_the_rain_and_the_plain_colour_never_ask_for_it(self):
        asked = []
        _, backdrop = self.window("rain", lambda kind, parent: asked.append(kind))
        backdrop.set_kind("plain")
        self.assertEqual(asked, [])

    def test_offscreen_there_is_no_high_definition_video(self):
        from voice_console import hd_video
        self.assertIsNone(hd_video.make("space", QWidget(), {}))


class Glow(unittest.TestCase):
    def test_follows_a_louder_voice_at_once_fades_slowly_and_ignores_a_quiet_room(self):
        backdrop = Backdrop("plain")
        backdrop.step({"you": (0.25, "accent"), "claude": (0.0, "success")})
        self.assertEqual(backdrop.voices, {"you": 0.0, "claude": 0.0})  # a quiet room: no glow
        backdrop.step({"you": (1.0, "accent"), "claude": (0.0, "success")})
        self.assertEqual(backdrop.voices["you"], 1.0)
        backdrop.step({"you": (0.0, "accent"), "claude": (0.0, "success")})
        self.assertTrue(0.5 < backdrop.voices["you"] < 1.0)
        for _ in range(60):  # three seconds of silence
            backdrop.step({"you": (0.0, "accent"), "claude": (0.0, "success")})
        self.assertEqual(backdrop.voices["you"], 0.0)

    def test_the_wake_word_lights_it_once_and_it_fades(self):
        backdrop = Backdrop("plain")
        backdrop.flash()
        self.assertEqual(backdrop.voices["wake"], 1.0)
        for _ in range(60):
            backdrop.step({})
        self.assertLess(backdrop.voices["wake"], GLOW_FLOOR)


if __name__ == "__main__":
    unittest.main()
