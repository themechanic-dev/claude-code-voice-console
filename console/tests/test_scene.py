"""The full screen's stage without a screen (no OpenGL here): its settings, which video and bar it shows, how the video
covers a screen, the one waveform of the voice heard, the bar coming and going, and the graphics cards it may use."""

import os
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a real window, whatever the desktop says

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QFontMetricsF, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from voice_console import gpus, scene  # noqa: E402

app = QApplication.instance() or QApplication([])


class Settings(unittest.TestCase):
    def test_kept_and_read_back_with_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "scene.json"
            settings = scene.read_settings(file)
            self.assertEqual((scene.chosen_bar(settings), scene.chosen_card(settings), scene.chosen_video(settings)),
                             ("3", "auto", "same"))
            scene.write_settings(file, bar="1")
            scene.write_settings(file, card="nvidia:GPU-x")
            settings = scene.read_settings(file)
            self.assertEqual((scene.chosen_bar(settings), scene.chosen_card(settings)), ("1", "nvidia:GPU-x"))
            file.write_text('{"bar": "9", "video": "fireworks"}')
            settings = scene.read_settings(file)
            self.assertEqual((scene.chosen_bar(settings), scene.chosen_video(settings)), ("3", "same"))
            file.write_text("{")
            self.assertEqual(scene.read_settings(file), {})

    def test_the_video_follows_the_choice_then_the_background_then_the_first_there_is(self):
        there = {"space": 1, "network": 2}
        self.assertEqual(scene.scene_kind("network", "space", there), "network")
        self.assertEqual(scene.scene_kind("same", "network", there), "network")
        self.assertEqual(scene.scene_kind("same", "rain", there), "space")
        self.assertEqual(scene.scene_kind("core", "plain", there), "space")  # not there: the first there is
        self.assertIsNone(scene.scene_kind("same", "plain", {}))

    def test_the_videos_and_the_four_bars_are_there(self):
        found = scene.videos()
        for kind in ("core", "space", "space2", "network"):
            self.assertIn(kind, found)
            self.assertEqual((found[kind].width, found[kind].height, found[kind].fps), (2560, 1440, 24))
        for number, _ in scene.BARS:
            path, inner = scene.bar_room(number)
            self.assertFalse(QImage(str(path)).isNull())
            left, top, right, bottom = inner
            self.assertTrue(0 < left < right < 1 and 0 < top < bottom < 1)
        self.assertIsNone(scene.bar_room("9"))


class Sizes(unittest.TestCase):
    def test_the_bar_and_the_subtitles_come_in_three_sizes_medium_unless_chosen(self):
        self.assertEqual((scene.chosen_size({}, "barSize"), scene.chosen_size({}, "subtitleSize")),
                         ("medium", "medium"))
        self.assertEqual(scene.chosen_size({"barSize": "small"}, "barSize"), "small")
        self.assertEqual(scene.chosen_size({"barSize": "huge"}, "barSize"), "medium")
        widths, letters = {}, {}
        for size, _, _, _ in scene.BAR_SIZES:
            window = scene.SceneWindow(lambda: None, scene.SceneState(), None, None, None, scene.bar_room("3"),
                                       subtitles=True, bar_size=size, subtitle_size=size)
            window.resize(3840, 2160)
            widths[size] = window.bar_rect().width()
            letters[size] = window._subtitle_font().pixelSize()
            rect = window.bar_rect()
            self.assertAlmostEqual(rect.center().x(), 1920)  # in the middle…
            self.assertLess(rect.bottom(), 2160)  # …above the bottom
        self.assertLess(widths["small"], widths["medium"])
        self.assertLess(widths["medium"], widths["large"])
        self.assertEqual(letters, {"small": 39, "medium": 54, "large": 73})


class Intro(unittest.TestCase):
    def test_off_until_one_is_chosen_and_listed_from_the_folder(self):
        self.assertEqual(scene.chosen_intro({}), "off")
        self.assertEqual(scene.chosen_intro({"intro": "bigbang"}), "bigbang")
        self.assertEqual(scene.chosen_intro({"intro": "fireworks"}), "off")
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "intro-a.mp4").write_bytes(b"x")
            (Path(folder) / "intros.json").write_text(
                '{"supernova": {"file": "intro-a.mp4", "width": 2560, "height": 1440, "fps": 24},'
                ' "bigbang": {"file": "missing.mp4", "width": 2560, "height": 1440, "fps": 24}}')
            found = scene.intros(Path(folder))
            self.assertEqual(list(found), ["supernova"])  # a file that is not there is left out

    def test_it_plays_first_and_a_click_or_a_key_moves_on_to_the_stage_esc_leaves(self):
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QKeyEvent, QMouseEvent

        class Decoder:
            finished, problem = False, None

            def __init__(self):
                self.stopped = False

            def start(self):
                pass

            def stop(self):
                self.stopped = True

            def take(self):
                return None

        video = scene.Video("space", Path("/v/space-2k.mp4"), 2560, 1440, 24)
        intro = scene.Video("supernova", Path("/v/intro.mp4"), 2560, 1440, 24)
        left = []
        now = [10.0]
        window = scene.SceneWindow(lambda: left.append(1), scene.SceneState(), video, Decoder(), "space", None,
                                   intro=(intro, Decoder()), clock=lambda: now[0])
        self.assertEqual(window.intro_phase, "playing")
        now[0] += 1
        window.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(5, 5), QPointF(5, 5),
                                           Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                           Qt.KeyboardModifier.NoModifier))
        self.assertEqual(window.intro_phase, "fading")
        self.assertEqual(window.intro_since, 11.0)
        window._end_intro()
        self.assertIsNone(window.intro_phase)
        window.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(left, [1])
        # Without the card's decoder there is no intro: the stage at once.
        plain = scene.SceneWindow(lambda: None, scene.SceneState(), None, None, "space", None,
                                  intro=(intro, Decoder()))
        self.assertIsNone(plain.intro_phase)


class Surface(unittest.TestCase):
    def test_the_stage_asks_for_a_stencil_buffer(self):
        """Without one, Qt paints the whole rectangle around a see-through outline (Mesa gives none unasked)."""
        window = scene.SceneWindow(lambda: None, scene.SceneState(), None, None, "space", None)
        self.assertEqual(window.requestedFormat().stencilBufferSize(), 8)


class FirstWords(unittest.TestCase):
    def window(self, first_lines, intro=False):
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QKeyEvent, QMouseEvent

        class Decoder:
            finished, problem = False, None

            def start(self):
                pass

            def stop(self):
                pass

            def take(self):
                return None

        self.left, self.saved = [], {}
        state = scene.SceneState()
        state.save = lambda **changes: self.saved.update(changes)
        video = scene.Video("space", Path("/v/space-2k.mp4"), 2560, 1440, 24)
        both = dict(intro=(video, Decoder())) if intro else {}
        window = scene.SceneWindow(lambda: self.left.append(1), state, video, Decoder(), "space", None,
                                   first_lines=first_lines, **both)
        self.click = lambda: window.mousePressEvent(QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(5, 5), QPointF(5, 5), Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        self.key = lambda key: window.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key,
                                                              Qt.KeyboardModifier.NoModifier))
        return window

    def test_a_click_closes_it_for_good_and_the_click_goes_no_further(self):
        window = self.window(scene.first_words())
        self.assertTrue(window.first_words_up())
        window._press_question = lambda *a: self.fail("the click went on to the stage")
        self.click()
        self.assertFalse(window.first_words_up())
        self.assertEqual(self.saved, {"firstWordsRead": True})
        self.assertEqual(self.left, [])

    def test_esc_closes_it_and_only_the_next_esc_leaves(self):
        for key in (Qt.Key.Key_Escape, Qt.Key.Key_F11, Qt.Key.Key_Space):
            window = self.window(scene.first_words())
            self.key(key)
            self.assertFalse(window.first_words_up())
            self.assertEqual(self.saved, {"firstWordsRead": True})
            self.assertEqual(self.left, [])
        self.key(Qt.Key.Key_Escape)
        self.assertEqual(self.left, [1])

    def test_a_key_held_for_dictating_does_not_close_it(self):
        window = self.window(scene.first_words())
        for key in (Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_Super_L, Qt.Key.Key_Shift):
            self.key(key)
        self.assertTrue(window.first_words_up())
        self.assertEqual(self.saved, {})

    def test_it_waits_for_the_intro_and_leaving_during_the_intro_reads_nothing(self):
        window = self.window(scene.first_words(), intro=True)
        self.assertEqual(window.intro_phase, "playing")
        self.assertFalse(window.first_words_up())
        self.click()  # skips the intro, as ever
        self.assertEqual(window.intro_phase, "fading")
        self.assertEqual(self.saved, {})
        self.assertFalse(window.first_words_up())
        window._end_intro()
        self.assertTrue(window.first_words_up())
        window = self.window(scene.first_words(), intro=True)
        self.key(Qt.Key.Key_Escape)
        self.assertEqual(self.left, [1])
        self.assertEqual(self.saved, {})
        self.assertIsNotNone(window.first_lines)  # the next time, then

    def test_read_before_there_is_no_card(self):
        window = self.window(None)
        self.assertFalse(window.first_words_up())
        self.key(Qt.Key.Key_Escape)
        self.assertEqual(self.left, [1])
        self.assertEqual(self.saved, {})

    def test_the_lines_say_what_this_stage_has(self):
        said = dict(scene.first_words())
        self.assertEqual(list(said), ["Talk", "Subtitles", "Apps", "Windows", "Your layout", "Leaving"])
        self.assertIn("Turn on Subtitles", said["Subtitles"])
        self.assertIn("shelves", said["Apps"])
        self.assertIn("Hey Jarvis", said["Talk"])
        self.assertIn("↓\u00a0↑", said["Windows"])
        self.assertIn("Esc or F11", said["Leaving"])
        self.assertNotIn("Turn on", dict(scene.first_words(subtitles=True))["Subtitles"])
        self.assertIn("Page\u00a0Down\u00a0/\u00a0Page\u00a0Up", dict(scene.first_words("pageupdown"))["Windows"])
        self.assertNotIn("shelves", dict(scene.first_words(shelves=False))["Apps"])
        self.assertIn("Your layout", dict(scene.first_words(shelves=False)))
        self.assertIn("Your layout", dict(scene.first_words(panels=False)))
        self.assertNotIn("Your layout", dict(scene.first_words(shelves=False, panels=False)))

    def test_where_the_console_cannot_place_windows_the_card_does_not_say_it_does(self):
        """Linux without the console's GNOME extension (another desktop, or GNOME before the log-out that loads it):
        no dealing, no apps opened by Claude, nothing closed on leaving; before 0.46.1 the card said all three."""
        said = dict(scene.first_words(windows=False))
        self.assertEqual(list(said), ["Talk", "Subtitles", "Apps", "Your layout", "Leaving"])
        self.assertNotIn("Claude opens", said["Apps"])
        self.assertIn("shelves", said["Apps"])
        self.assertEqual(said["Leaving"], "Esc or F11 brings the console back.")
        self.assertEqual(dict(scene.first_words(shelves=False, windows=False))["Apps"],
                         "Browse and work right over the stage: open your apps as usual.")
        from unittest import mock
        from voice_console import windows_helper
        with mock.patch.object(scene.sys, "platform", "linux"):
            with mock.patch.object(windows_helper, "running_version", lambda: None):
                self.assertFalse(scene.places_windows())
            with mock.patch.object(windows_helper, "running_version", lambda: 4):
                self.assertTrue(scene.places_windows())
        with mock.patch.object(scene.sys, "platform", "win32"):
            self.assertTrue(scene.places_windows())

    def test_the_card_fits_every_screen_and_its_words_stay_on_the_card(self):
        lines = scene.first_words()
        for width, height in ((1024, 768), (1280, 720), (1366, 768), (1920, 1080), (2560, 1440), (3840, 2160),
                              (1920, 1200), (5120, 1440), (1080, 1920)):
            place = scene.place_first_words(lines, width, height)
            with self.subTest(screen=(width, height)):
                screen = QRectF(0, 0, width, height)
                self.assertTrue(screen.contains(place.card), place.card)
                for rect, words, font, _, flags in place.pieces:
                    self.assertTrue(place.card.contains(rect), words)
                    drawn = QFontMetricsF(font).boundingRect(rect, flags, words)
                    self.assertLessEqual(drawn.height(), rect.height() + 1, words)
                    self.assertLessEqual(drawn.width(), rect.width() + 1, words)
                    self.assertGreaterEqual(font.pixelSize(), 11)
                downward = [rect for rect, *_ in place.pieces]
                for upper, lower in zip(downward, downward[1:]):
                    self.assertLessEqual(upper.top(), lower.top())
                    if upper.top() != lower.top():  # a heading and its line stand side by side
                        self.assertLessEqual(upper.bottom(), lower.top() + 1, (upper, lower))

    def test_it_is_drawn_with_the_stage_dimmed_behind_it(self):
        image = QImage(1920, 1080, QImage.Format.Format_RGB32)
        image.fill(0xffffffff)
        place = scene.place_first_words(scene.first_words(), 1920, 1080)
        painter = QPainter(image)
        scene.draw_first_words(painter, 1920, 1080, place)
        painter.end()
        self.assertLess(image.pixelColor(2, 2).red(), 255)  # dimmed outside the card
        self.assertGreater(image.pixelColor(2, 2).red(), 100)  # the stage still shows
        middle = place.card.center()
        inside = image.pixelColor(round(place.card.left() + 6), round(middle.y()))
        self.assertLess(inside.red(), 40)  # the card itself is dark, whatever the video


class Question(unittest.TestCase):
    """A question of Claude's with choices, just above the stage's middle, in the room the panels leave."""

    def test_the_room_between_the_panels_and_above_the_strip(self):
        from PySide6.QtCore import QRectF
        width, height = 1920, 1080
        floor = height * 0.11
        free = scene.question_room(width, height, [], floor)
        self.assertAlmostEqual(free.width(), width * scene.QUESTION_WIDEST)  # no wider than the middle
        self.assertAlmostEqual(free.center().x(), width / 2)
        self.assertAlmostEqual(free.bottom(), floor)
        # A panel at each top corner: the room lies between them, centred where it can be.
        corners = [QRectF(36, 103, 382, 400), QRectF(1530, 103, 354, 300)]
        room = scene.question_room(width, height, corners, floor)
        self.assertGreaterEqual(room.left(), 418)
        self.assertLessEqual(room.right(), 1530)
        # The strip across the top: the room ends above it.
        strip = [QRectF(36, 103, 1848, 69)]
        self.assertLess(scene.question_room(width, height, strip, floor).bottom(), 103)
        # Panels below the floor (the shelves, the bottom corners) leave it as it is.
        self.assertEqual(scene.question_room(width, height, [QRectF(0, 400, 300, 300)], floor), free)

    def test_it_shrinks_and_wraps_to_fit(self):
        from PySide6.QtCore import QRectF
        from voice_console.transcript import Choice
        one = (Choice("Bring Calculator to the front?", ("Yes, show it", "No, leave it")),)
        roomy = scene.place_question(one, QRectF(400, 26, 1100, 400), 1080)
        self.assertEqual(roomy.scale, 1.0)
        self.assertIsNone(roomy.send)  # one question, one answer: a click sends it
        rows = {round(rect.y()) for rect, *_ in roomy.buttons}
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(max(r.bottom() for r, *_ in roomy.buttons), 426, delta=1)  # just above the floor
        tight = scene.place_question(one, QRectF(400, 26, 1100, 60), 1080)
        self.assertLess(tight.scale, 1.0)
        self.assertLessEqual(tight.height, 60)
        narrow = scene.place_question(one, QRectF(800, 26, 240, 400), 1080)
        self.assertEqual(len({round(rect.y()) for rect, *_ in narrow.buttons}), 2)  # a row each
        several = scene.place_question((Choice("Which?", ("A", "B"), many=True), Choice("When?", ("Now", "Later"))),
                                       QRectF(400, 26, 1100, 400), 1080)
        self.assertIsNotNone(several.send)
        self.assertEqual(len(several.words), 2)

    def test_a_click_answers_the_chat_on_air(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QMouseEvent
        from voice_console.transcript import Choice, Message
        sent = []
        state = scene.SceneState()
        state.answer = lambda text: sent.append(text) is None
        now = [100.0]
        window = scene.SceneWindow(lambda: None, state, None, None, "space", None, clock=lambda: now[0])
        window.resize(1920, 1080)

        def click(rect):
            point = rect.center()
            window.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, point, point, Qt.MouseButton.LeftButton,
                                               Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))

        window.question = Message("a1", "claude", "", 0, choices=(Choice("Go?", ("Yes", "No")),))
        window.picks = [set()]
        place = window.question_place = window._place_question()
        click(place.buttons[1][0])
        self.assertEqual(sent, ["No"])
        self.assertIsNone(window.question)
        self.assertIn("a1", window.answered)  # stays away while the chat takes it
        window.question = Message("a2", "claude", "", 0, choices=(
            Choice("Which?", ("A", "B"), many=True), Choice("When?", ("Now", "Later"))))
        window.picks = [set(), set()]
        place = window.question_place = window._place_question()
        click(place.buttons[0][0])
        click(place.buttons[1][0])
        click(place.send)
        self.assertEqual(sent, ["No"])  # "When?" has no pick yet
        click(place.buttons[3][0])
        click(place.buttons[2][0])  # one answer to "When?": the other is let go
        click(place.send)
        self.assertEqual(sent, ["No", "Which? — A, B\nWhen? — Now"])
        window.shut()


class Cover(unittest.TestCase):
    def test_wider_screens_cut_top_and_bottom_narrower_ones_the_sides(self):
        self.assertEqual(scene.cover_scale(2560, 1440, 2560, 1440), (1.0, 1.0))
        x, y = scene.cover_scale(3840, 1600, 2560, 1440)  # wider than the video
        self.assertEqual(x, 1.0)
        self.assertAlmostEqual(y, (2560 / 1440) / (3840 / 1600))
        x, y = scene.cover_scale(1080, 1920, 2560, 1440)  # a screen on its side
        self.assertEqual(y, 1.0)
        self.assertAlmostEqual(x, (1080 / 1920) / (2560 / 1440))


class Stage(unittest.TestCase):
    def setUp(self):
        self.now = [100.0]
        self.state = scene.SceneState(clock=lambda: self.now[0])

    def step(self, you=0.0, claude=0.0, seconds=0.05):
        self.now[0] += seconds
        self.state.step({"you": (you, "accent"), "claude": (claude, "success")})

    def test_one_waveform_of_whoever_talks_and_the_bar_comes_and_goes(self):
        self.step(you=0.2)  # a quiet room: nothing
        self.assertEqual(self.state.bar, 0.0)
        for _ in range(4):
            self.step(you=0.8)
        self.assertEqual(self.state.bar, 1.0)
        self.assertEqual(self.state.speaker_color, "accent")
        self.assertEqual(self.state.levels[-1], 0.8)
        self.assertEqual(len(self.state.levels), scene.HISTORY)
        for _ in range(3):
            self.step(claude=0.7)  # Claude answers: the same waveform, in Claude's colour
        self.assertEqual(self.state.speaker_color, "success")
        self.assertEqual(self.state.levels[-1], 0.7)
        self.step(seconds=scene.HOLD_SECONDS - 0.2)
        self.assertEqual(self.state.bar, 1.0)  # silent a moment: it stays
        for _ in range(30):
            self.step()
        self.assertEqual(self.state.bar, 0.0)  # silent a while: it has faded out
        self.assertEqual(self.state.glow, 0.0)

    def test_the_wake_word_lights_the_glow_and_brings_the_bar(self):
        self.state.flash()
        self.assertEqual(self.state.glow, 1.0)
        self.step()
        self.assertGreater(self.state.bar, 0)

    def test_a_wave_alone_is_the_stages_waveform_without_the_glow(self):
        wave = scene.Wave(clock=lambda: self.now[0])
        for you, claude in ((0.8, 0.0), (0.0, 0.7), (0.1, 0.2)):
            self.step(you, claude)
            wave.step({"you": (you, "accent"), "claude": (claude, "success")})
            self.assertEqual((wave.levels, wave.speaker_color, wave.bar),
                             (self.state.levels, self.state.speaker_color, self.state.bar))
        self.assertFalse(hasattr(wave, "glow"))
        wave.step({})  # no voices measured: silence
        self.assertEqual(wave.levels[-1], 0.0)

    def test_a_bars_picture_lets_its_black_through_and_keeps_its_light(self):
        picture = QImage(3, 1, QImage.Format.Format_RGB32)
        for x, colour in enumerate((0x000000, 0x00ffee, 0x204060)):
            picture.setPixel(x, 0, 0xff000000 | colour)
        clear = scene.see_through(picture)
        self.assertEqual([clear.pixelColor(x, 0).alpha() for x in range(3)], [0, 255, 0x60])
        self.assertEqual(clear.pixelColor(1, 0).name(), "#00ffee")
        bar = scene.see_through(QImage(str(scene.bar_room("3")[0])))
        self.assertEqual(bar.pixelColor(0, 0).alpha(), 0)  # its corner is black: clear

    def test_a_bars_size_is_a_share_of_the_width_unless_too_tall(self):
        image = QImage(1800, 264, QImage.Format.Format_RGB32)
        self.assertEqual(scene.bar_size(1000, 1000, image, 0.33, 0.11), (330, 330 * 264 / 1800))
        wide, tall = scene.bar_size(1000, 100, image, 0.33, 0.11)  # a low room: as tall as allowed
        self.assertAlmostEqual(tall, 11)
        self.assertAlmostEqual(wide, 11 * 1800 / 264)

    def test_a_card_is_listed_by_its_own_id(self):
        class Result:
            returncode = 0
            stdout = ("GPU-f654, NVIDIA GeForce GTX 1660 SUPER, Disabled\n"
                      "GPU-8b90, NVIDIA GeForce RTX 3060, Enabled\n")
        found = gpus.cards(run=lambda *a, **k: Result())
        self.assertEqual([c.key for c in found], ["nvidia:GPU-f654", "nvidia:GPU-8b90"])
        self.assertEqual(found[0].nvidia_id, "GPU-f654")
        self.assertEqual(found[0].describe(), "NVIDIA GeForce GTX 1660 SUPER (no screen on it)")
        self.assertTrue(found[1].screens)

        def fails(*a, **k):
            raise OSError("no tool")
        self.assertEqual(gpus.cards(run=fails), [])


class Subtitles(unittest.TestCase):
    def setUp(self):
        self.now = [10.0]
        self.ticker = scene.Ticker(width=lambda text: 10.0 * len(text), clock=lambda: self.now[0])
        self.ticker.screen, self.ticker.gap, self.ticker.letter = 1000.0, 50.0, 20.0  # reading: 116 px a second

    def run_for(self, seconds, step=0.05):
        for _ in range(round(seconds / step)):
            self.now[0] += step
            self.ticker.advance(1000.0)

    def test_a_sentence_comes_in_at_the_right_edge_as_it_is_said_then_drifts_left_and_goes(self):
        self.ticker.add("x" * 60, 3000)  # 600 px, said in 3 s
        text, x, w = self.ticker.items[0]
        self.assertEqual((x, w), (1000.0, 600.0))
        self.run_for(3.0)
        self.assertAlmostEqual(self.ticker.items[0][1] + 600, 1000.0, delta=15)  # all of it in as it ends
        self.run_for(20)
        self.assertFalse(self.ticker.showing)  # off the left edge: gone

    def test_the_next_sentence_follows_after_a_gap_and_a_backlog_is_caught_up(self):
        self.ticker.add("a" * 60, 1000)  # faster than the tape's most pace: it cannot all come in as it is said
        self.ticker.add("b" * 20, 1000)
        first, second = self.ticker.items
        self.assertEqual(second[1], first[1] + first[2] + 50.0)
        self.run_for(1.0)
        self.assertGreater(self.ticker.items[-1][1] + self.ticker.items[-1][2], 1000.0)  # behind the voice…
        self.run_for(4.0)
        self.assertLessEqual(self.ticker.items[-1][1] + self.ticker.items[-1][2], 1000.0)  # caught up

    def test_blank_sentences_and_spaces(self):
        self.ticker.add("   ", 500)
        self.assertFalse(self.ticker.showing)
        self.ticker.add("Γεια   σου\n κόσμε", 500)
        self.assertEqual(self.ticker.items[0][0], "Γεια σου κόσμε")

    def test_the_mouths_sentence_and_the_switch(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "saying.json"
            self.assertIsNone(scene.read_saying(file))
            file.write_text('{"text": "Καλημέρα.", "at": 1, "ms": 900, "n": 4}', encoding="utf-8")
            self.assertEqual(scene.read_saying(file), (4, "Καλημέρα.", 900))
            file.write_text('{"text": "half')
            self.assertIsNone(scene.read_saying(file))
        self.assertFalse(scene.subtitles_on({}))
        self.assertTrue(scene.subtitles_on({"subtitles": True}))


if __name__ == "__main__":
    unittest.main()
