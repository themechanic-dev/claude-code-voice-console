"""Keeping a phone's port 5555 open, with a made-up adb: nothing reaches a real phone."""

import unittest

from voice_console.phone import at_home
from voice_console.phone_adb import QUIET_SECONDS, PortKeeper, keep_open, wireless_ports

MDNS = """List of discovered mdns services
adb-R5CX12345AB-zQOdFR (2)\t_adb-tls-connect._tcp\t192.168.1.42:35891
adb-R5CX12345AB-zQOdFR\t_adb-tls-connect._tcp\t192.168.1.42:45551
adb-OTHER\t_adb-tls-connect._tcp\t192.168.1.43:40000
adb-R5CX12345AB-zQOdFR\t_adb-tls-pairing._tcp\t192.168.1.42:37000
"""


class FakeAdb:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def __call__(self, args):
        self.calls.append(" ".join(args))
        return self.answers.get(" ".join(args), "")


class KeepingThePortOpen(unittest.TestCase):
    def test_the_announced_ports_of_that_phone_only_newest_first(self):
        self.assertEqual(wireless_ports(MDNS, "192.168.1.42"), [45551, 35891])
        self.assertEqual(wireless_ports(MDNS, "192.168.1.200"), [])

    def test_an_open_port_is_left_alone(self):
        adb = FakeAdb({"connect 192.168.1.42:5555": "already connected to 192.168.1.42:5555"})
        self.assertEqual(keep_open("192.168.1.42", adb, wait=lambda s: None), "open")
        self.assertEqual(adb.calls, ["connect 192.168.1.42:5555"])

    def test_a_closed_port_is_opened_again_through_wireless_debugging(self):
        answers = {"connect 192.168.1.42:5555": "failed to connect to '192.168.1.42:5555': Connection refused",
                   "mdns services": MDNS,
                   "connect 192.168.1.42:45551": "failed to connect to '192.168.1.42:45551': Connection refused",
                   "connect 192.168.1.42:35891": "connected to 192.168.1.42:35891",
                   "-s 192.168.1.42:35891 tcpip 5555": "restarting in TCP mode port: 5555"}
        adb = FakeAdb(answers)
        opened = {"done": False}

        def wait(seconds):  # adbd restarts on 5555 meanwhile
            opened["done"] = True
            answers["connect 192.168.1.42:5555"] = "connected to 192.168.1.42:5555"

        self.assertEqual(keep_open("192.168.1.42", adb, wait=wait), "opened")
        self.assertIn("-s 192.168.1.42:35891 tcpip 5555", adb.calls)

    def test_without_wireless_debugging_it_stays_closed(self):
        adb = FakeAdb({"mdns services": "List of discovered mdns services\n"})
        self.assertEqual(keep_open("192.168.1.42", adb, wait=lambda s: None), "closed")
        self.assertEqual(adb.calls.count("mdns services"), 6)  # looked a few times while it may be starting

    def test_wireless_debugging_that_starts_a_moment_later_is_waited_for(self):
        answers = {"mdns services": "List of discovered mdns services\n",
                   "connect 192.168.1.42:35891": "connected to 192.168.1.42:35891"}
        adb = FakeAdb(answers)
        waits = []

        def wait(seconds):
            waits.append(seconds)
            if len(waits) == 2:  # the phone's wireless debugging comes up
                answers["mdns services"] = MDNS
            if seconds == 3 and "-s 192.168.1.42:35891 tcpip 5555" in adb.calls:
                answers["connect 192.168.1.42:5555"] = "connected to 192.168.1.42:5555"

        self.assertEqual(keep_open("192.168.1.42", adb, wait=wait), "opened")

    def test_looked_at_once_in_a_while_and_only_with_adb(self):
        looked, now = [], [0.0]
        keeper = PortKeeper(keep=looked.append, clock=lambda: now[0], available=lambda: True)  # adb here or not
        keeper._look = lambda address: looked.append(address)  # no thread in the test
        import threading
        original = threading.Thread

        class Inline:
            def __init__(self, target, args, **_):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)

        threading.Thread = Inline
        try:
            keeper.phone_at_home("192.168.1.42")
            keeper.phone_at_home("192.168.1.42")
            now[0] += QUIET_SECONDS + 1
            keeper.phone_at_home("192.168.1.42")
            PortKeeper(keep=looked.append, available=lambda: False).phone_at_home("192.168.1.42")
        finally:
            threading.Thread = original
        self.assertEqual(looked, ["192.168.1.42", "192.168.1.42"])

    def test_only_home_network_addresses_count(self):
        self.assertTrue(at_home("192.168.1.42"))
        self.assertTrue(at_home("10.0.0.7"))
        self.assertFalse(at_home("100.99.88.77"))  # Tailscale
        self.assertFalse(at_home("127.0.0.1"))
        self.assertFalse(at_home("8.8.8.8"))
        self.assertFalse(at_home("fe80::1"))
        self.assertFalse(at_home(""))


if __name__ == "__main__":
    unittest.main()
