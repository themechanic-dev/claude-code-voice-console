"""`desk` without a desktop: what it asks the GNOME extension, how it reads gdbus's answers, what it prints, and what
it says when the extension is not there."""

import json
import subprocess
import unittest

from voice_console import desk


class Answer:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


def gdbus_says(value):
    """gdbus's answer for a JSON value: GVariant's text form of one string."""
    return Answer("(" + repr(json.dumps(value, ensure_ascii=False)) + ",)\n")


class Calls(unittest.TestCase):
    def test_the_answer_is_read_from_gdbus_and_the_method_named_in_full(self):
        seen = []

        def run(argv, **kwargs):
            seen.append(argv)
            return gdbus_says([{"id": 5, "title": "Τίτλος με 'εισαγωγικά' και \\ "}])

        answer = desk.call("Windows", run=run)
        self.assertEqual(answer[0]["title"], "Τίτλος με 'εισαγωγικά' και \\ ")
        self.assertEqual(seen[0][:3], ["gdbus", "call", "--session"])
        self.assertIn("store.themechanic.VoiceConsole.Windows.Windows", seen[0])

    def test_without_the_extension_it_says_how_to_put_it_in_place(self):
        def run(argv, **kwargs):
            return Answer(stderr="Error: GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown: The name is not "
                                 "activatable", returncode=1)

        with self.assertRaises(desk.DeskError) as caught:
            desk.call("Windows", run=run)
        self.assertIn("log out and in once", str(caught.exception))

        def broken(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, 10)

        with self.assertRaises(desk.DeskError):
            desk.call("Windows", run=broken)

    def test_strings_go_as_gvariant_text(self):
        self.assertEqual(desk.text_arg('Fire"fox'), '"Fire\\"fox"')


class Commands(unittest.TestCase):
    def setUp(self):
        self.asked = []
        self.answers = {
            "Monitors": [{"index": 0, "x": 0, "y": 0, "width": 3840, "height": 2160, "primary": True},
                         {"index": 1, "x": 3840, "y": 0, "width": 1920, "height": 1080, "primary": False}],
            "Windows": [{"id": 7, "app": "Firefox", "title": "Start", "monitor": 1, "focused": True,
                         "minimized": False, "maximized": True, "fullscreen": False}],
            "Apps": [{"id": "firefox_firefox.desktop", "name": "Firefox"}],
            "Open": {"ok": True, "app": "Firefox", "appId": "firefox_firefox.desktop"},
            "Act": {"ok": True, "window": {"id": 7, "app": "Firefox", "title": "Start", "monitor": 0}},
        }

    def caller(self, method, *args):
        self.asked.append((method, args))
        return self.answers[method]

    def test_each_command_asks_the_extension_and_says_it_plainly(self):
        code, out = desk.run(["screens"], self.caller)
        self.assertEqual(code, 0)
        self.assertIn("0  3840×2160 at 0,0  (primary)", out)
        code, out = desk.run(["windows"], self.caller)
        self.assertEqual(out, "7  Firefox — Start  [screen 1, in front, maximized]")
        code, out = desk.run(["apps", "fire"], self.caller)
        self.assertEqual(self.asked[-1], ("Apps", ('"fire"',)))
        code, out = desk.run(["open", "Firefox"], self.caller)
        self.assertEqual(out, "Opened Firefox.")
        code, out = desk.run(["screen", "7", "0"], self.caller)
        self.assertEqual(self.asked[-1], ("Act", ("7", '"monitor"', "0")))
        self.assertIn("[screen 0]", out)
        code, out = desk.run(["close", "7"], self.caller)
        self.assertEqual(self.asked[-1], ("Act", ("7", '"close"', "0")))
        code, out = desk.run(["windows", "--json"], self.caller)
        self.assertEqual(json.loads(out)[0]["id"], 7)

    def test_mistakes_are_said_and_nothing_is_asked(self):
        for argv in (["focus"], ["focus", "Firefox"], ["screen", "7"], ["open"], ["sideways", "7"]):
            before = len(self.asked)
            code, out = desk.run(argv, self.caller)
            self.assertEqual(code, 2, argv)
            self.assertEqual(len(self.asked), before)
        self.answers["Act"] = {"ok": False, "error": "no window 9"}
        code, out = desk.run(["focus", "9"], self.caller)
        self.assertEqual((code, out), (1, "no window 9"))
        code, out = desk.run(["help"], self.caller)
        self.assertEqual(code, 0)
        self.assertIn("desk windows", out)


class Printing(unittest.TestCase):
    def test_utf8_into_a_pipe_whatever_the_code_page(self):
        import os
        import sys
        script = ("import sys; from voice_console import desk; "
                  "desk.run = lambda argv: (0, '0  1024×768  Λήψεις'); sys.exit(desk.main())")
        done = subprocess.run([sys.executable, "-c", script], capture_output=True,
                              env={**os.environ, "PYTHONIOENCODING": "cp1253"})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.decode("utf-8").strip(), "0  1024×768  Λήψεις")


if __name__ == "__main__":
    unittest.main()
