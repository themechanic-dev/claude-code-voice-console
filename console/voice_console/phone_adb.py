"""Keeping a phone's debugging port open while "Let Claude work on this phone" is on, so Claude, on this computer, can
reach the phone from anywhere (through Tailscale) and install, remove and run apps on it. No Qt here.

Android's wireless debugging closes as soon as the phone leaves its Wi-Fi, and its port changes each time; the older
fixed port (adb tcpip 5555) keeps working on mobile data too, until the phone restarts (measured 2026-10-31 on a Galaxy
S22). Only a computer that reaches the phone over debugging can open it. So when the phone connects to the console
from the home network with the switch on, the console checks port 5555 and, if it is closed (the phone restarted),
opens it again through wireless debugging, found on the network by its own announcement (adb mdns). Needs Android's
platform tools (adb) on this computer; without them nothing happens. At most once every few minutes for a phone."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import threading
import time

log = logging.getLogger(__name__)

PORT = 5555
QUIET_SECONDS = 60.0  # one look per phone address this often at most (a phone reconnecting after a restart is looked at)
_MDNS_LINE = re.compile(r"\s_adb-tls-connect\._tcp\s+(\d{1,3}(?:\.\d{1,3}){3}):(\d+)\s*$")


def run(args: list[str], timeout: float = 15.0) -> str:
    """adb's answer, stdout and stderr together; empty when it could not run."""
    try:
        done = subprocess.run(["adb", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout + done.stderr


def connected(answer: str) -> bool:
    return "connected to" in answer and "failed" not in answer and "unable" not in answer


def wireless_ports(mdns: str, address: str) -> list[int]:
    """The wireless debugging ports a phone at this address announces (newest first, as adb lists them last)."""
    ports = [int(m.group(2)) for line in mdns.splitlines() if (m := _MDNS_LINE.search(line)) and m.group(1) == address]
    return list(reversed(dict.fromkeys(ports)))


MDNS_LOOKS = 6  # wireless debugging may still be starting (the phone app switches it on as it connects)
MDNS_WAIT_SECONDS = 3.0


def keep_open(address: str, adb=run, wait=time.sleep) -> str:
    """Makes sure the phone at this home address listens on port 5555; says what it found or did."""
    if connected(adb(["connect", f"{address}:{PORT}"])):
        return "open"
    for look in range(MDNS_LOOKS):
        if look:
            wait(MDNS_WAIT_SECONDS)
        for port in wireless_ports(adb(["mdns", "services"]), address):
            if not connected(adb(["connect", f"{address}:{port}"])):
                continue  # an old announcement: the port changed since
            adb(["-s", f"{address}:{port}", "tcpip", str(PORT)])
            wait(3)
            if connected(adb(["connect", f"{address}:{PORT}"])):
                return "opened"
    return "closed"


class PortKeeper:
    """Called by the phone link when a phone says the switch is on and it connected from the home network; looks in a
    thread of its own, at most once every QUIET_SECONDS for an address."""

    def __init__(self, keep=keep_open, available=lambda: shutil.which("adb") is not None, clock=time.monotonic):
        self.keep = keep
        self.available = available
        self.clock = clock
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def phone_at_home(self, address: str) -> None:
        if not self.available():
            return
        now = self.clock()
        with self._lock:
            if address in self._last and now - self._last[address] < QUIET_SECONDS:
                return
            self._last[address] = now
        threading.Thread(target=self._look, args=(address,), name="phone-port", daemon=True).start()

    def _look(self, address: str) -> None:
        result = self.keep(address)
        log.info("phone at %s, port %s: %s", address, PORT, result)
