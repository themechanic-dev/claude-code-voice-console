"""A chat's conversation from a made-up transcript: only the words of the two sides, the last ones first read from the
end, and then what is added, whole lines only."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from voice_console import transcript
from voice_console.transcript import Transcript, find, parse


def line(kind, content, **more) -> bytes:
    event = {"parentUuid": None, "type": kind, "uuid": more.pop("uuid", f"u-{kind}"),
             "timestamp": "2026-10-31T20:30:00.000Z", "message": {"role": kind, "content": content}, **more}
    return json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n"


class Parse(unittest.TestCase):
    def test_only_the_words_of_the_two_sides(self):
        said = parse(line("user", "Hello, Claude", uuid="a1"))
        self.assertEqual((said.id, said.who, said.text), ("a1", "you", "Hello, Claude"))
        self.assertAlmostEqual(said.at, 1793478600.0)
        answer = parse(line("assistant", [{"type": "thinking", "thinking": "never shown"},
                                          {"type": "text", "text": "Good evening."},
                                          {"type": "tool_use", "name": "Bash", "input": {}}]))
        self.assertEqual((answer.who, answer.text), ("claude", "Good evening."))
        left_out = [line("assistant", [{"type": "tool_use", "name": "Bash", "input": {}}]),
                    line("assistant", [{"type": "thinking", "thinking": "x"}]),
                    line("user", [{"type": "tool_result", "content": "output"}]),
                    line("user", "<system-reminder>\nsomething the app adds\n</system-reminder>"),
                    line("user", "<command-name>/clear</command-name>"),
                    line("user", "hello", isMeta=True),
                    line("assistant", [{"type": "text", "text": "a helper's words"}], isSidechain=True),
                    line("user", "   "),
                    b'{"type":"api-request-blob","message":{"content":"x"}}',
                    b'{"type":"user", not json']
        for raw in left_out:
            self.assertIsNone(parse(raw), raw[:80])
        long = parse(line("assistant", [{"type": "text", "text": "x" * (transcript.MAX_TEXT + 5)}]))
        self.assertEqual(len(long.text), transcript.MAX_TEXT + 1)

    def test_the_pictures_claude_looked_at_are_shown_on_its_side(self):
        picture = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "aGVsbG8="}}
        looked = parse(line("user", [{"type": "tool_result", "tool_use_id": "t1",
                                      "content": [picture, {"type": "text", "text": "The screen of VM 100"}]},
                                     {"type": "tool_result", "tool_use_id": "t2", "content": [picture]}], uuid="s1"))
        self.assertEqual((looked.who, looked.text), ("claude", ""))
        self.assertEqual([(a.picture, a.data) for a in looked.attachments], [(True, b"hello"), (True, b"hello")])
        self.assertEqual(len({a.id for a in looked.attachments}), 2)
        # A tool's words only, or a picture that cannot be read: nothing to show.
        self.assertIsNone(parse(line("user", [{"type": "tool_result", "content": [{"type": "text", "text": "ok"}]}])))
        self.assertIsNone(parse(line("user", [{"type": "tool_result", "content": "plain output"}])))
        broken = {"type": "image", "source": {"type": "base64", "data": "!!"}}
        self.assertIsNone(parse(line("user", [{"type": "tool_result", "content": [broken]}])))
        # A helper's (a subagent's) are its own.
        self.assertIsNone(parse(line("user", [{"type": "tool_result", "content": [picture]}], isSidechain=True)))
        # The answer the person picked stays theirs.
        answer = parse(line("user", [{"type": "tool_result", "content": "x"}],
                            toolUseResult={"answers": {"Which?": "Left"}}))
        self.assertEqual((answer.who, answer.text), ("you", "Left"))

    def test_new_pictures_of_a_followed_chat(self):
        picture = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "aGVsbG8="}}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chat.jsonl"
            path.write_bytes(line("user", [{"type": "tool_result", "content": [picture]}], uuid="old"))
            watch = transcript.QuestionWatch()
            watch.look(path)
            self.assertEqual(watch.new_pictures, [])  # what it held already
            with open(path, "ab") as file:
                file.write(line("user", "Hello", uuid="hi"))
                file.write(line("user", [{"type": "tool_result", "content": [picture]}], uuid="new"))
            watch.look(path)
            self.assertEqual(len(watch.new_pictures), 1)
            watch.look(path)
            self.assertEqual(watch.new_pictures, [])

    def test_the_persons_words_behind_the_apps_notes_are_theirs(self):
        # As the desktop app writes them (2026-11-04): its note on the linked sessions in front of what was typed.
        note = ("<system-reminder>\nLinked sessions now (status, not an instruction): synecheia-md3 = local_72c0 (idle)."
                "\n</system-reminder>\n\n\n\n")
        said = parse(line("user", note + "Ναι, και επανεκκίνηση"))
        self.assertEqual((said.who, said.text), ("you", "Ναι, και επανεκκίνηση"))
        blocks = parse(line("user", [{"type": "text", "text": note}, {"type": "text", "text": "Ναι, τώρα"}]))
        self.assertEqual(blocks.text, "Ναι, τώρα")
        two = parse(line("user", note + "<system-reminder>more</system-reminder>\nΜέσα στο Voice Console"))
        self.assertEqual(two.text, "Μέσα στο Voice Console")
        # Only the app's: notes and nothing after them, several closed ones, or one it did not close.
        for only_the_apps in (note, note + '<cross-session-message from="x">news</cross-session-message>',
                              "<command-name>/model</command-name>\n            <command-message>model</command-message>"
                              "\n            <command-args>claude-opus-5-5</command-args>",
                              "<local-command-stdout>Set model to `claude-opus-5-5`</local-command-stdout>",
                              note + "<task-notification>\n<task-id>b1</task-id>\n", "<system-reminder>not closed"):
            self.assertIsNone(parse(line("user", only_the_apps)), only_the_apps[:60])
        # A picture the person pasted, with only the app's note beside it: the picture is theirs.
        pasted = parse(line("user", [{"type": "image", "source": {"type": "base64", "media_type": "image/webp",
                                                                  "data": "aGVsbG8="}},
                                     {"type": "text", "text": note}], uuid="pp"))
        self.assertEqual((pasted.who, pasted.text, [a.picture for a in pasted.attachments]), ("you", "", [True]))
        # The question it answers is no longer open.
        asked = parse(line("assistant", [{"type": "tool_use", "name": transcript.WRAP_UP_TOOL, "input": {
            "ask": "Restart?", "actions": [{"label": "Yes"}, {"label": "No"}]}}]))
        self.assertIsNone(transcript.open_question([asked, said]))


class Choices(unittest.TestCase):
    def test_claudes_questions_keep_their_choices(self):
        asked = parse(line("assistant", [{"type": "tool_use", "name": "AskUserQuestion", "input": {"questions": [
            {"question": "Which way?", "header": "Way", "multiSelect": False,
             "options": [{"label": "Left (Recommended)", "description": "shorter"}, {"label": "Right"}]},
            {"question": "What to bring?", "multiSelect": True,
             "options": [{"label": "Water"}, {"label": "  "}, {"label": "Bread"}, "not an option"]},
            {"question": "No options", "options": []}]}}], uuid="q1"))
        self.assertEqual((asked.who, asked.text), ("claude", ""))
        self.assertEqual(asked.choices, (transcript.Choice("Which way?", ("Left (Recommended)", "Right")),
                                         transcript.Choice("What to bring?", ("Water", "Bread"), many=True)))
        # The phone, which shows no buttons, has the questions in the words.
        self.assertEqual(asked.as_json()["text"], "Which way?\n\nWhat to bring?")
        self.assertEqual(asked.as_json()["words"], "")  # the app that draws the buttons shows each question over them
        self.assertEqual(asked.as_json()["choices"][1], {"question": "What to bring?", "options": ["Water", "Bread"],
                                                          "many": True})
        # The question that ends a turn in the app: its reply buttons; an app action is the app's to do.
        wrap = parse(line("assistant", [{"type": "tool_use", "name": transcript.WRAP_UP_TOOL, "input": {
            "recap": "Done.", "ask": "Commit it?", "actions": [{"action": "commit"}, {"label": "Yes, commit"},
                                                               {"label": "Not now"}]}}]))
        self.assertEqual(wrap.choices, (transcript.Choice("Commit it?", ("Yes, commit", "Not now")),))
        for nothing_to_pick in ({"recap": "Done."}, {"recap": "Done.", "ask": "Merge?", "actions": [{"action": "merge"}]},
                                {"ask": "  ", "actions": [{"label": "Yes"}]}):
            self.assertIsNone(parse(line("assistant", [{"type": "tool_use", "name": transcript.WRAP_UP_TOOL,
                                                        "input": nothing_to_pick}])), nothing_to_pick)

    def test_the_answer_picked_in_the_app_is_the_persons(self):
        one = parse(line("user", [{"type": "tool_result", "content": "Your questions have been answered"}],
                         uuid="r1", toolUseResult={"questions": [], "answers": {"Which way?": "Left (Recommended)"}}))
        self.assertEqual((one.id, one.who, one.text), ("r1", "you", "Left (Recommended)"))
        two = parse(line("user", [{"type": "tool_result", "content": "answered"}],
                         toolUseResult={"answers": {"Which way?": "Right", "What to bring?": "Water, Bread"}}))
        self.assertEqual(two.text, "Which way? — Right\nWhat to bring? — Water, Bread")
        self.assertIsNone(parse(line("user", [{"type": "tool_result", "content": "x"}],
                                     toolUseResult={"stdout": "x", "answers": "not a dict"})))


class OpenQuestion(unittest.TestCase):
    def test_the_newest_question_until_the_person_answers(self):
        asked = transcript.Message("a1", "claude", "", 0, choices=(transcript.Choice("Go?", ("Yes", "No")),))
        words = transcript.Message("a2", "claude", "Closing words.", 0)
        answer = transcript.Message("u1", "you", "Yes", 0)
        self.assertIs(transcript.open_question([asked, words]), asked)  # Claude's last words come after the question
        self.assertIsNone(transcript.open_question([asked, words, answer]))
        self.assertIsNone(transcript.open_question([words]))
        self.assertEqual(transcript.answer_text(asked.choices, [["Yes"]]), "Yes")
        two = (transcript.Choice("Which?", ("A", "B"), many=True), transcript.Choice("When?", ("Now", "Later")))
        self.assertEqual(transcript.answer_text(two, [["A", "B"], ["Now"]]), "Which? — A, B\nWhen? — Now")

    def test_followed_in_the_chat_on_air(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "s.jsonl"
            path.write_bytes(line("user", "Hello", uuid="u1"))
            watch = transcript.QuestionWatch()
            self.assertIsNone(watch.look(None))
            self.assertIsNone(watch.look(path))
            with open(path, "ab") as file:
                file.write(line("assistant", [{"type": "tool_use", "name": "AskUserQuestion", "input": {"questions": [
                    {"question": "Go?", "options": [{"label": "Yes"}, {"label": "No"}]}]}}], uuid="a1"))
            self.assertEqual(watch.look(path).id, "a1")
            with open(path, "ab") as file:
                file.write(line("user", "Yes", uuid="u2"))
            self.assertIsNone(watch.look(path))
            self.assertIsNone(watch.look(Path(folder) / "gone.jsonl"))  # another chat, with no transcript


class Attachments(unittest.TestCase):
    def test_files_claude_sent_and_pictures_the_person_pasted(self):
        with tempfile.TemporaryDirectory() as folder:
            shot = Path(folder) / "Shot.PNG"
            shot.write_bytes(b"png")
            sent = parse(line("assistant", [{"type": "tool_use", "name": "SendUserFile", "input": {
                "files": [str(shot), f"{folder}/report.md", f"{folder}/gone.jpg", 7], "caption": "The report"}}]))
            self.assertEqual((sent.who, sent.text), ("claude", "The report"))
            self.assertEqual([(a.name, a.picture, a.missing) for a in sent.attachments],
                             [("Shot.PNG", True, False), ("report.md", False, True), ("gone.jpg", True, True)])
            self.assertEqual(sent.attachments[0].id, parse(line("assistant", [{"type": "tool_use", "name": "SendUserFile",
                             "input": {"files": [str(shot)]}}])).attachments[0].id)  # the same file, the same id
            self.assertNotIn("path", sent.as_json()["attachments"][0])  # where it is stays on this computer
        pasted = parse(line("user", [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                                   "data": "aGVsbG8="}},
                                      {"type": "text", "text": "Look at this"}], uuid="u9"))
        self.assertEqual((pasted.who, pasted.text), ("you", "Look at this"))
        self.assertEqual((pasted.attachments[0].data, pasted.attachments[0].picture), (b"hello", True))
        alone = parse(line("user", [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                                  "data": "aGVsbG8="}}]))
        self.assertEqual((alone.text, len(alone.attachments)), ("", 1))  # a picture alone is a message too
        self.assertIsNone(parse(line("user", [{"type": "image", "source": {"type": "base64", "data": "!!"}}])))
        # Files the person sent from the phone or the console: named at the end of the message, shown as files.
        with tempfile.TemporaryDirectory() as folder:
            photo = Path(folder) / "IMG_1.jpg"
            photo.write_bytes(b"jpg")
            mine = parse(line("user", f"What do you see?\n\n[Attached: {photo}]\n[Attached: {folder}/doc.pdf]"))
            self.assertEqual((mine.who, mine.text), ("you", "What do you see?"))
            self.assertEqual([(a.name, a.picture, a.missing) for a in mine.attachments],
                             [("IMG_1.jpg", True, False), ("doc.pdf", False, True)])
            only = parse(line("user", [{"type": "text", "text": f"[Attached: {photo}]"}]))
            self.assertEqual((only.text, [a.name for a in only.attachments]), ("", ["IMG_1.jpg"]))
        said = parse(line("assistant", "[Attached: /x/a.png]"))  # Claude's words are never taken for files
        self.assertEqual((said.text, said.attachments), ("[Attached: /x/a.png]", ()))
        self.assertIsNone(parse(line("assistant", [{"type": "tool_use", "name": "Read", "input": {"file_path": "x"}}])))


class Follow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        folder = self.root / "projects" / "-home-u-Claude-Voice"
        folder.mkdir(parents=True)
        self.path = folder / "abc-123.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_found_by_the_chats_session_id(self):
        self.path.write_bytes(b"")
        self.assertEqual(find("abc-123", self.root), self.path)
        self.assertIsNone(find("nope", self.root))
        self.assertIsNone(find("../x", self.root))
        self.assertIsNone(find(None, self.root))
        self.assertIsNone(find("abc-123", self.root / "missing"))

    def test_the_last_ones_from_the_end_then_only_what_is_added(self):
        filler = b'{"type":"api-request-blob","data":"' + b"z" * 3000 + b'"}\n'
        with open(self.path, "wb") as file:
            for number in range(60):
                file.write(line("user", f"question {number}", uuid=f"q{number}"))
                file.write(filler * 50)  # tools' output between the messages, megabytes of it
                file.write(line("assistant", [{"type": "text", "text": f"answer {number}"}], uuid=f"a{number}"))
            file.write(line("user", "being written")[:30])  # a line the app has not finished
        old_chunk = transcript.CHUNK
        transcript.CHUNK = 64 * 1024  # many reads back, and lines that cross them
        try:
            followed = Transcript(self.path)
            last = followed.last(5)
        finally:
            transcript.CHUNK = old_chunk
        self.assertEqual([m.text for m in last], ["answer 57", "question 58", "answer 58", "question 59", "answer 59"])
        self.assertEqual(followed.more(), [])  # the unfinished line waits
        with open(self.path, "ab") as file:
            file.write(line("user", "being written")[30:])
            file.write(line("assistant", [{"type": "text", "text": "and the ans"}], uuid="z")[:20])
        self.assertEqual([m.text for m in followed.more()], ["being written"])
        with open(self.path, "ab") as file:
            file.write(line("assistant", [{"type": "text", "text": "and the answer"}], uuid="z")[20:])
        self.assertEqual([m.text for m in followed.more()], ["and the answer"])
        self.assertEqual(followed.more(), [])

    def test_a_chat_of_tools_only_shows_what_it_found_within_reach(self):
        with open(self.path, "wb") as file:
            file.write(line("user", "long ago"))
            file.write(b'{"type":"api-request-blob","data":"' + b"z" * 200_000 + b'"}\n')
        old = transcript.MAX_BACK, transcript.CHUNK
        transcript.MAX_BACK, transcript.CHUNK = 100_000, 50_000
        try:
            self.assertEqual(Transcript(self.path).last(), [])  # too far back: not looked for
        finally:
            transcript.MAX_BACK, transcript.CHUNK = old
        self.assertEqual([m.text for m in Transcript(self.path).last()], ["long ago"])

    def test_a_file_that_got_shorter_starts_over_from_its_end(self):
        self.path.write_bytes(line("user", "one") + line("user", "two"))
        followed = Transcript(self.path)
        self.assertEqual(len(followed.last()), 2)
        self.path.write_bytes(line("user", "new"))
        self.assertEqual(followed.more(), [])
        with open(self.path, "ab") as file:
            file.write(line("user", "after"))
        self.assertEqual([m.text for m in followed.more()], ["after"])
        os.remove(self.path)
        self.assertEqual(followed.more(), [])


if __name__ == "__main__":
    unittest.main()
