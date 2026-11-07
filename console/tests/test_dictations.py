"""Spokenly's history, as the console reads it. No Qt."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from voice_console import dictations
from voice_console.dictations import History, claude_mode, keys_for_people

CLAUDE = "F256F30C-B4DE-4AB4-9531-EB7176F489B4"
TYPING = "00000000-0000-4000-8000-000000000001"


def settings(*modes):
    """Spokenly's settings with these modes: (id, name, keys)."""
    items = [{"value": {"id": mode_id, "name": name, "modeWindows": "historyOnly",
                        "shortcutsTauri": [{"id": mode_id, "keys": keys}]}} for mode_id, name, keys in modes]
    return json.dumps({"modes.v2": {"envelope": {"items": items}}})


class Modes(unittest.TestCase):
    def test_the_claude_mode_and_its_keys(self):
        self.assertEqual(claude_mode(settings((TYPING, "", "ctrl+win"), (CLAUDE, " Claude ", "alt_left+super_left"))),
                         (CLAUDE, "alt_left+super_left"))
        self.assertIsNone(claude_mode(settings((TYPING, "", "ctrl+win"))))
        self.assertIsNone(claude_mode("{}"))
        windows_only = json.dumps({"modes.v2": {"envelope": {"items": [
            {"value": {"id": CLAUDE, "name": "claude", "shortcutWindows": {"keys": "ctrl+alt"}}}]}}})
        self.assertEqual(claude_mode(windows_only), (CLAUDE, "ctrl+alt"))

    def test_keys_for_people(self):
        self.assertEqual(keys_for_people("alt_left+super_left"), "Left Alt + Left Super")
        self.assertEqual(keys_for_people("ctrl+win"), "Ctrl + Super")
        self.assertEqual(keys_for_people("ctrl+space"), "Ctrl + Space")


class Heard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "History"
        self.settings = Path(self.tmp.name) / "settings.json"
        self.settings.write_text(settings((TYPING, "", "ctrl+win"), (CLAUDE, "Claude", "alt_left+super_left")),
                                 encoding="utf-8")

    def write(self, day, name, mode, text, moment=None, raw=None):
        folder = self.root / day
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.json"
        path.write_text(raw if raw is not None else json.dumps(
            {"id": name, "content": {"dictation": {"success": {"mode_id": mode, "transcription_text": text,
                                                                "paste_destination": None}}}}), encoding="utf-8")
        if moment is not None:
            os.utime(path, (moment, moment))
        return path

    def test_only_what_is_said_after_the_start_once_each(self):
        self.write("2026-11-04", "old", CLAUDE, "before", moment=900)
        history = History(self.root, self.settings, clock=lambda: 1000)
        self.write("2026-11-04", "a", CLAUDE, " to Claude ", moment=1010)
        self.write("2026-11-04", "b", TYPING, "an email", moment=1020)
        heard = history.new()
        self.assertEqual([(h.text, h.for_claude, h.moment) for h in heard],
                         [("to Claude", True, 1010), ("an email", False, 1020)])
        self.assertEqual(history.keys, "Left Alt + Left Super")
        self.assertTrue(history.uses_claude_mode())
        self.assertEqual(history.new(), [])

    def test_the_newest_two_days_only(self):
        history = History(self.root, self.settings, clock=lambda: 0)
        for day in ("2026-11-02", "2026-11-03", "2026-11-04"):
            self.write(day, day, CLAUDE, day, moment=100)
        self.assertEqual([h.text for h in history.new()], ["2026-11-03", "2026-11-04"])

    def test_the_ai_words_first_and_nothing_empty_or_failed(self):
        history = History(self.root, self.settings, clock=lambda: 0)
        self.write("d", "ai", CLAUDE, "", moment=10, raw=json.dumps({"content": {"dictation": {"success": {
            "mode_id": CLAUDE, "ai_result_text": "tidied", "transcription_text": "raw"}}}}))
        self.write("d", "empty", CLAUDE, "  ", moment=11)
        self.write("d", "failed", CLAUDE, "", moment=12, raw=json.dumps({"content": {"dictation": {"error": "x"}}}))
        self.assertEqual([h.text for h in history.new()], ["tidied"])

    def test_a_file_being_written_is_read_again_a_few_times(self):
        history = History(self.root, self.settings, clock=lambda: 0)
        path = self.write("d", "half", CLAUDE, "", moment=10, raw='{"content": ')
        for _ in range(dictations.PARSE_TRIES - 1):
            self.assertEqual(history.new(), [])
        path.write_text(json.dumps({"content": {"dictation": {"success": {"mode_id": CLAUDE,
                                                                          "transcription_text": "whole"}}}}),
                        encoding="utf-8")
        os.utime(path, (10, 10))
        self.assertEqual([h.text for h in history.new()], ["whole"])
        broken = self.write("d", "broken", CLAUDE, "", moment=11, raw="{")
        for _ in range(dictations.PARSE_TRIES):
            history.new()
        broken.write_text(json.dumps({"content": {"dictation": {"success": {"mode_id": CLAUDE,
                                                                            "transcription_text": "late"}}}}),
                          encoding="utf-8")
        self.assertEqual(history.new(), [])  # given up on

    def test_without_a_claude_mode_nothing_is_for_claude(self):
        self.settings.write_text(settings((TYPING, "", "ctrl+win")), encoding="utf-8")
        history = History(self.root, self.settings, clock=lambda: 0)
        self.write("d", "a", CLAUDE, "hello", moment=10)
        self.assertEqual([h.for_claude for h in history.new()], [False])
        self.assertFalse(history.uses_claude_mode())
        self.assertIsNone(history.keys)

    def test_no_spokenly_at_all(self):
        history = History(Path(self.tmp.name) / "none", Path(self.tmp.name) / "none.json", clock=lambda: 0)
        self.assertEqual(history.new(), [])
        self.assertIsNone(history.mode)


if __name__ == "__main__":
    unittest.main()
