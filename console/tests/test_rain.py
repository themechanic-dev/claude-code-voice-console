"""The digital rain's falling, without a screen: drops, trails, what changes each frame and the glyphs."""

import os
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a real window, whatever the desktop says

from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from voice_console.rain import KATAKANA, LENGTH, OTHERS, SHADES, Rain, glyphs_for  # noqa: E402

app = QApplication.instance() or QApplication([])


class Falling(unittest.TestCase):
    def test_every_glyph_drawn_is_on_screen_with_a_shade(self):
        rain = Rain(30, 40, 50, seed=1)
        for _ in range(200):
            rain.step(1 / 12)
            for column, row, glyph, shade in rain.visible():
                self.assertTrue(0 <= column < 30 and 0 <= row < 40 and 0 <= glyph < 50)
                self.assertTrue(0 <= shade < SHADES)

    def test_a_trail_is_brightest_at_its_head_and_fades_behind_it(self):
        rain = Rain(1, 60, 10, seed=2)
        drop = rain.drops[0]
        drop.head, drop.length, drop.wait = 40.0, 20, 0.0
        shades = {row: shade for _, row, _, shade in rain.visible()}
        self.assertEqual(shades[40], 0)
        self.assertEqual(sorted(shades), list(range(21, 41)))
        self.assertEqual(shades[21], SHADES - 1)
        self.assertTrue(all(shades[row] >= shades[row + 1] for row in range(21, 40) if row + 1 != 40))

    def test_each_frame_says_which_strips_changed(self):
        rain = Rain(20, 30, 10, seed=3)
        for _ in range(100):
            before = {(c, r, g, s) for c, r, g, s in rain.visible()}
            strips = rain.step(1 / 12)
            after = {(c, r, g, s) for c, r, g, s in rain.visible()}
            for column, row, glyph, shade in before ^ after:  # whatever looks different now…
                self.assertTrue(any(c == column and first <= row <= last for c, first, last in strips),
                                (column, row))  # …lies in a strip that is drawn again

    def test_a_drop_that_left_the_window_comes_back_after_a_pause(self):
        rain = Rain(1, 10, 10, seed=4)
        drop = rain.drops[0]
        drop.head, drop.length, drop.wait = 10.0 + LENGTH[1], 5, 0.0
        rain.step(1 / 12)
        self.assertGreater(drop.wait, 0)
        self.assertEqual(list(rain.visible()), [])


class Glyphs(unittest.TestCase):
    def test_digits_and_signs_always_katakana_only_where_the_font_has_them(self):
        glyphs = glyphs_for(QFont())
        self.assertEqual(glyphs[-len(OTHERS):], OTHERS)
        self.assertTrue(set(glyphs[:-len(OTHERS)]) <= set(KATAKANA))


if __name__ == "__main__":
    unittest.main()
