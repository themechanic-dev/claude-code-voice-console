#!/usr/bin/env python3
"""Claude Mechanic helper __MECH_VERSION__, made by Voice Console for one visit: the Windows helper's twin, for Linux.

    python3 start-claude-mechanic.py

While it runs in its terminal, Claude can look at and use this computer through the phone on the USB cable. Closing the
terminal, or Ctrl+C, ends it: the helper puts back what it changed and deletes itself.

Standard library only, any Python 3.8 or newer. It runs as the person, so that it sees their desktop, and asks once for
administrator rights (a password window, or sudo in the terminal): a no, and it goes on without. With them a small
worker runs as root: it runs the commands Claude asks to run as root, and types and clicks through a virtual keyboard
and pointer of the kernel's (uinput), the one way that works on every Wayland desktop. Without them, clicks and keys
work only on X11 with xdotool. Screenshots come from the tool the desktop has, else its portal.

The protocol is the Windows helper's (mechanic.py): TLS to the phone on the cable, trusting only the certificate whose
fingerprint is written here, then one JSON object per line."""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import pwd
import re
import select
import shutil
import signal
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time

MECH_KEY = "__MECH_KEY__"
MECH_PIN = "__MECH_PIN__"
MECH_PORT = int("__MECH_PORT__") if "__MECH_PORT__".isdigit() else 18766
MECH_VERSION = "__MECH_VERSION__"

# The phone on the cable: the network adapter of a USB tethering (Android's, RNDIS or NCM). MECH_CABLE names another,
# for tests with no phone.
CABLE_DRIVERS = {"rndis_host", "cdc_ncm", "cdc_ether"}
OUTPUT_LIMIT = 1000000  # characters of a command's output, each way, as the Windows helper
CABLE_METRIC = 9000  # the friend's own network stays first: the cable last, put back at the end
ASK_SECONDS = 300  # for the password window
SILENCE_SECONDS = 60  # the console asks every 20 s when idle; a cable pulled out leaves no other trace on this side
INPUT_METHOD_WAKES = 2.0  # IBus's first Ctrl+Shift+U starts its helper program, and until that is up (0.75 s measured
# on a 1.9 GHz Xeon) the next Ctrl+Shift+U is lost: the number comes out as text
TOOL_SECONDS = 25


# Words from the system

def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as file:
            return file.read()
    except OSError:
        return ""


def default_routes(text=None):
    """The default routes in /proc/net/route's text: (interface, gateway, metric), the first one the one used."""
    found = []
    for line in (read_text("/proc/net/route") if text is None else text).splitlines()[1:]:
        fields = line.split()
        if len(fields) < 7 or fields[1] != "00000000" or not int(fields[3], 16) & 2:
            continue
        gateway = socket.inet_ntoa(struct.pack("<L", int(fields[2], 16)))
        found.append((fields[0], gateway, int(fields[6])))
    return sorted(found, key=lambda route: route[2])


def driver_of(interface, root="/sys/class/net"):
    try:
        return os.path.basename(os.readlink(os.path.join(root, interface, "device", "driver")))
    except OSError:
        return ""


def find_phone(routes=None, driver=driver_of, wanted=None):
    """The phone on the cable, (interface, gateway): the USB tethering's adapter, and its gateway is the phone."""
    wanted = os.environ.get("MECH_CABLE") if wanted is None else wanted
    for interface, gateway, _ in (default_routes() if routes is None else routes):
        if interface == wanted or (not wanted and driver(interface) in CABLE_DRIVERS):
            return interface, gateway
    return None


def address_of(interface):
    """The interface's IPv4 address, or None."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        packed = struct.pack("256s", interface.encode("utf-8")[:15])
        return socket.inet_ntoa(fcntl.ioctl(probe.fileno(), 0x8915, packed)[20:24])  # SIOCGIFADDR
    except OSError:
        return None
    finally:
        probe.close()


def own_internet(phone):
    """Whether this computer reaches the internet on a network of its own, not the phone's."""
    for interface, _, _ in default_routes():
        if interface == phone:
            continue
        address = address_of(interface)
        if not address:
            continue
        try:
            with socket.create_connection(("1.1.1.1", 443), 3, source_address=(address, 0)):
                return True
        except OSError:
            continue
    return False


def system_name():
    release = {}
    for line in read_text("/etc/os-release").splitlines():
        if "=" in line:
            name, value = line.split("=", 1)
            release[name] = value.strip().strip('"')
    name = release.get("PRETTY_NAME") or release.get("NAME") or "Linux"
    session = os.environ.get("XDG_SESSION_TYPE") or "no desktop"
    desktop = os.environ.get("XDG_CURRENT_DESKTOP")
    return f"{name} (Linux {os.uname().release}, {desktop + ' on ' if desktop else ''}{session})"


def user_name():
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return str(os.getuid())


def computer_info(phone, admin):
    meminfo = dict(line.split(":", 1) for line in read_text("/proc/meminfo").splitlines() if ":" in line)

    def gigabytes(name):
        try:
            return round(int(meminfo[name].split()[0]) / (1024 ** 2), 1)
        except (KeyError, ValueError, IndexError):
            return None

    cpu = next((line.split(":", 1)[1].strip() for line in read_text("/proc/cpuinfo").splitlines()
                if line.startswith("model name")), "")
    seen, disks = set(), []
    for line in read_text("/proc/mounts").splitlines():
        fields = line.split()
        if len(fields) < 3 or not fields[0].startswith("/dev/") or fields[0] in seen or "/snap/" in fields[1]:
            continue
        seen.add(fields[0])
        mount = fields[1].replace("\\040", " ")
        try:
            usage = shutil.disk_usage(mount)
        except OSError:
            continue
        disks.append({"drive": mount, "device": fields[0], "sizeGB": round(usage.total / 1024 ** 3, 1),
                      "freeGB": round(usage.free / 1024 ** 3, 1)})
    routes = default_routes()
    networks = []
    try:
        names = sorted(os.listdir("/sys/class/net"))
    except OSError:
        names = []
    for name in names:
        if name == "lo":
            continue
        networks.append({"name": name, "driver": driver_of(name), "address": address_of(name),
                         "state": read_text(f"/sys/class/net/{name}/operstate").strip(),
                         "gateway": [route[1] for route in routes if route[0] == name], "phone": name == phone})
    dns = [line.split()[1] for line in read_text("/etc/resolv.conf").splitlines()
           if line.startswith("nameserver") and len(line.split()) > 1]
    try:
        uptime = round(float(read_text("/proc/uptime").split()[0]) / 3600, 1)
    except (IndexError, ValueError):
        uptime = None
    return {"ok": True, "computer": socket.gethostname(), "system": system_name(), "user": user_name(), "admin": admin,
            "uptimeHours": uptime, "cpu": cpu, "memoryGB": gigabytes("MemTotal"),
            "freeMemoryGB": gigabytes("MemAvailable"), "disks": disks, "networks": networks, "dns": dns,
            "ownInternet": own_internet(phone), "helper": MECH_VERSION}


# Commands

def limited(text):
    return text if len(text) <= OUTPUT_LIMIT else text[:OUTPUT_LIMIT] + "\n[... cut: the output was longer]"


class Commands:
    """What runs as the person: one at a time, stoppable from the outside when the helper ends."""

    def __init__(self):
        self.child = None

    def run(self, command, seconds):
        process = subprocess.Popen(["bash", "-c", command], cwd=os.path.expanduser("~"), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        self.child = process
        late = False
        try:
            out, err = process.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            late = True
            self.stop()
            out, err = process.communicate()
        self.child = None
        return {"ok": True, "output": limited(out.decode("utf-8", "replace")),
                "errors": limited(err.decode("utf-8", "replace")), "exit": process.returncode, "timedOut": late}

    def stop(self):
        process = self.child
        if process is not None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass


# What runs as root, in a process of its own, sent as text: it holds no key, and root may not read this file where it
# is (a phone's folder, opened by the file manager, is the person's alone). It hears one JSON object per line.
ROOT_WORKER = r'''
import fcntl, json, os, signal, struct, subprocess, sys, time

UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_ABSBIT = 0x40045564, 0x40045565, 0x40045567
UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
ABS_X, ABS_Y = 0, 1
BUTTONS = {"left": 272, "right": 273, "middle": 274}
devices = {}


def event(file, kind, code, value):
    os.write(file, struct.pack("@llHHi", 0, 0, kind, code, value))


def sync(file):
    event(file, EV_SYN, 0, 0)


def device(name, keys, size=None):
    file = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
    fcntl.ioctl(file, UI_SET_EVBIT, EV_KEY)
    fcntl.ioctl(file, UI_SET_EVBIT, EV_SYN)
    for key in keys:
        fcntl.ioctl(file, UI_SET_KEYBIT, key)
    maximum, minimum = [0] * 64, [0] * 64
    if size is not None:
        fcntl.ioctl(file, UI_SET_EVBIT, EV_ABS)
        fcntl.ioctl(file, UI_SET_ABSBIT, ABS_X)
        fcntl.ioctl(file, UI_SET_ABSBIT, ABS_Y)
        maximum[ABS_X], maximum[ABS_Y] = size[0] - 1, size[1] - 1
    os.write(file, struct.pack("80s4HI64i64i64i64i", name.encode(), 3, 0x1d6b, 0x0104, 1, 0, *maximum, *minimum,
                               *([0] * 64), *([0] * 64)))
    fcntl.ioctl(file, UI_DEV_CREATE)
    time.sleep(1.0)  # the desktop takes a moment to adopt a new device
    return file


def drop(name):
    file = devices.pop(name, None)
    if file is not None:
        fcntl.ioctl(file, UI_DEV_DESTROY)
        os.close(file)


def pointer(size):
    if devices.get("size") != size:
        drop("pointer")
    if "pointer" not in devices:
        devices["pointer"] = device("Claude Mechanic pointer", BUTTONS.values(), size)
        devices["size"] = size
    return devices["pointer"]


def keyboard():
    if "keyboard" not in devices:
        devices["keyboard"] = device("Claude Mechanic keyboard", range(1, 248))
    return devices["keyboard"]


def click(c):
    file = pointer((int(c["width"]), int(c["height"])))
    event(file, EV_ABS, ABS_X, int(c["x"]))
    event(file, EV_ABS, ABS_Y, int(c["y"]))
    sync(file)
    time.sleep(0.05)
    for _ in range(2 if c.get("double") else 1):
        for value in (1, 0):
            event(file, EV_KEY, BUTTONS.get(c.get("button"), 272), value)
            sync(file)
            time.sleep(0.04)
        time.sleep(0.06)


def press(c):
    """Combinations of key codes, one after the other: each pressed in its order, let go the other way."""
    file = keyboard()
    for combination in c["combinations"]:
        for code in combination:
            event(file, EV_KEY, code, 1)
            sync(file)
            time.sleep(0.01)
        for code in reversed(combination):
            event(file, EV_KEY, code, 0)
            sync(file)
            time.sleep(0.01)
        time.sleep(0.02)


def run(c):
    process = subprocess.Popen(["bash", "-c", c["command"]], cwd=os.path.expanduser("~"), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    late = False
    try:
        out, err = process.communicate(timeout=c.get("timeout") or 120)
    except subprocess.TimeoutExpired:
        late = True
        os.killpg(process.pid, signal.SIGKILL)
        out, err = process.communicate()
    return {"ok": True, "output": out.decode("utf-8", "replace"), "errors": err.decode("utf-8", "replace"),
            "exit": process.returncode, "timedOut": late}


print(json.dumps({"ready": 1}), flush=True)
for line in sys.stdin:
    c = json.loads(line)
    try:
        if c["op"] == "run":
            answer = run(c)
        elif c["op"] == "click":
            click(c)
            answer = {"ok": True}
        elif c["op"] == "press":
            press(c)
            answer = {"ok": True}
        else:
            answer = {"ok": False, "error": "not a worker's job"}
    except Exception as error:
        answer = {"ok": False, "error": str(error)}
    print(json.dumps(answer), flush=True)
drop("pointer")
drop("keyboard")
'''


class Root:
    """The worker that runs as root, if the person said yes."""

    def __init__(self):
        self.process = None
        self.lock = threading.Lock()
        self.refused = ""

    def start(self, say):
        if os.geteuid() == 0:
            return
        graphical = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        if graphical and shutil.which("pkexec"):
            asking = ["pkexec"]
            say("Asking for the administrator's password, in a window...")
        elif shutil.which("sudo") and sys.stdin.isatty():
            asking = ["sudo", "-p", "Claude Mechanic asks for your password, as administrator: "]
            say("Asking for the administrator's password...")
        else:
            self.refused = "no way to ask for the administrator's password here"
            return
        python = shutil.which("python3") or sys.executable
        try:
            process = subprocess.Popen(asking + [python, "-c", ROOT_WORKER], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        except OSError as error:
            self.refused = str(error)
            return
        ready, _, _ = select.select([process.stdout], [], [], ASK_SECONDS)
        first = process.stdout.readline() if ready else ""
        if '"ready"' in first:
            self.process = process
        else:
            self.refused = "the password was not given"
            process.kill()

    @property
    def here(self):
        return self.process is not None and self.process.poll() is None

    def ask(self, request, seconds):
        with self.lock:
            self.process.stdin.write(json.dumps(request) + "\n")
            self.process.stdin.flush()
            ready, _, _ = select.select([self.process.stdout], [], [], seconds)
            if not ready:
                raise RuntimeError("the worker did not answer in time")
            line = self.process.stdout.readline()
        if not line:
            raise RuntimeError("the worker is gone")
        return json.loads(line)

    def stop(self):
        if self.process is not None:
            try:
                self.process.stdin.close()
                self.process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                self.process.kill()
            self.process = None


# Keeping the friend's own network first

class Metric:
    """A USB adapter would come before Wi-Fi by the system's own measure, and Claude's tests would then show the
    phone's internet and not the friend's. Lowest priority for the cable while the friend has a network of their own,
    put back at the end: NetworkManager's word for it where it runs (the person may say it, no password); else as root,
    by hand."""

    def __init__(self):
        self.interface = None
        self.undo = None

    def keep(self, interface, gateway, root):
        if self.interface == interface:
            return
        routes = default_routes()
        others = [route for route in routes if route[0] != interface]
        ours = next((route for route in routes if route[0] == interface), None)
        if not others or ours is None or ours[2] > min(route[2] for route in others):
            return
        if shutil.which("nmcli") and self._quiet(["nmcli", "device", "modify", interface,
                                                  "ipv4.route-metric", str(CABLE_METRIC)]):
            self.interface = interface
            self.undo = lambda: self._quiet(["nmcli", "device", "modify", interface, "ipv4.route-metric", "-1"])
            return
        if root.here:
            add = f"ip route replace default via {gateway} dev {interface} metric {CABLE_METRIC}"
            remove = f"ip route del default via {gateway} dev {interface} metric {ours[2]}"
            answer = root.ask({"op": "run", "command": f"{add} && {remove}", "timeout": 10}, 15)
            if answer.get("ok") and answer.get("exit") == 0:
                self.interface = interface
                back = (f"ip route replace default via {gateway} dev {interface} metric {ours[2]}; "
                        f"ip route del default via {gateway} dev {interface} metric {CABLE_METRIC}")
                self.undo = lambda: root.here and root.ask({"op": "run", "command": back, "timeout": 10}, 15)

    def restore(self):
        if self.undo is not None:
            try:
                self.undo()
            except (OSError, RuntimeError, ValueError):
                pass
        self.interface = self.undo = None

    @staticmethod
    def _quiet(argv):
        try:
            return subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                  timeout=TOOL_SECONDS).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False


# The screen

PNG_END = b"IEND\xaeB`\x82"


def png_size(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 24:
        return None
    return struct.unpack(">II", data[16:24])


def is_x11():
    return os.environ.get("XDG_SESSION_TYPE") == "x11" or (os.environ.get("DISPLAY") and
                                                           not os.environ.get("WAYLAND_DISPLAY"))


def shot_tools(path):
    """The tools that may take a picture of the whole desktop, as a PNG at `path`, the likely ones first."""
    x11 = [["maim", path], ["scrot", "-o", path], ["import", "-window", "root", path]]
    wayland = [["grim", path]]
    desktop = [["gnome-screenshot", "-f", path], ["spectacle", "-b", "-n", "-o", path]]
    return (x11 + desktop) if is_x11() else (wayland + desktop)


def pictures_folder():
    if shutil.which("xdg-user-dir"):
        try:
            answer = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True, timeout=5)
            if answer.returncode == 0 and answer.stdout.strip():
                return answer.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return os.path.expanduser("~/Pictures")


class ShotPermission:
    """The portal asks once, in a window, whether apps may take screenshots, and answers nothing until someone presses a
    button (Ubuntu 26.04, measured). Whoever started this helper has let Claude see this computer, and may be away from
    the screen: where the desktop holds no answer yet, the answer is given here for the visit and taken away at the end.
    A "no" that someone gave stays, and Claude is told how to ask them."""

    REFUSED = ("This desktop was told to refuse screenshots to apps. If the person agrees, clear that answer and take the "
               "screenshot again: mechanic run 'gdbus call --session --dest org.freedesktop.impl.portal.PermissionStore "
               "--object-path /org/freedesktop/impl/portal/PermissionStore --method "
               "org.freedesktop.impl.portal.PermissionStore.DeletePermission screenshot screenshot \"\"'")

    def __init__(self):
        self.given = False
        self.say = lambda words: None

    @staticmethod
    def _store(method, *arguments):
        done = subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.impl.portal.PermissionStore",
                               "--object-path", "/org/freedesktop/impl/portal/PermissionStore", "--method",
                               "org.freedesktop.impl.portal.PermissionStore." + method, *arguments],
                              capture_output=True, text=True, timeout=10)
        return done.returncode == 0, done.stdout + done.stderr

    def allow(self):
        """False when the desktop holds a "no"; anything else goes on to the portal, which has the last word."""
        try:
            done, words = self._store("Lookup", "screenshot", "screenshot")
            found = re.search(r"''\s*:\s*\['(\w+)'\]", words) if done else None
            if found:
                return found.group(1) != "no"
            if done or "NotFound" in words:
                self.given = self._store("SetPermission", "screenshot", "true", "screenshot", "", "['yes']")[0]
                if self.given:
                    self.say("Screenshots allowed for this visit: taken back at the end.")
        except (OSError, subprocess.SubprocessError):
            pass
        return True

    def restore(self):
        if self.given:
            self.given = False
            try:
                self._store("DeletePermission", "screenshot", "screenshot", "")
            except (OSError, subprocess.SubprocessError):
                pass


shot_permission = ShotPermission()


def portal_shot():
    """The desktop's own way, with no window once it is allowed (ShotPermission), through `gdbus`. The portal's answer
    goes only to the connection that asked, and `gdbus call` has closed by then (measured), so the picture is watched for
    where the desktop saves it, among the person's. It is taken away at once, and one that had that name is put back."""
    if not shutil.which("gdbus"):
        return None
    if not shot_permission.allow():
        raise RuntimeError(ShotPermission.REFUSED)
    path = os.path.join(pictures_folder(), "Screenshot.png")  # the name GNOME writes
    aside = path + ".claude-mechanic"
    kept = os.path.exists(path)
    try:
        if kept:
            os.replace(path, aside)
        options = "{'handle_token': <'mechanic%d'>, 'interactive': <false>}" % int(time.time() * 1000)
        call = subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.portal.Desktop", "--object-path",
                               "/org/freedesktop/portal/desktop", "--method",
                               "org.freedesktop.portal.Screenshot.Screenshot", "", options],
                              capture_output=True, text=True, timeout=TOOL_SECONDS)
        if call.returncode != 0:
            return None
        deadline = time.time() + TOOL_SECONDS
        while time.time() < deadline:
            try:
                with open(path, "rb") as file:
                    data = file.read()
            except OSError:
                data = b""
            if png_size(data) and data.endswith(PNG_END):  # all of it: the desktop may be still writing
                os.unlink(path)
                return data
            time.sleep(0.1)
        return None
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        if kept:
            os.replace(aside, path)


def take_shot():
    work = tempfile.mkdtemp(prefix="claude-mechanic-")
    path = os.path.join(work, "shot.png")
    try:
        for tool in shot_tools(path):
            if not shutil.which(tool[0]):
                continue
            try:
                done = subprocess.run(tool, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      stdin=subprocess.DEVNULL, timeout=TOOL_SECONDS)
            except (OSError, subprocess.SubprocessError):
                continue
            if done.returncode == 0 and os.path.exists(path):
                with open(path, "rb") as file:
                    data = file.read()
                if png_size(data):
                    return data
    finally:
        shutil.rmtree(work, ignore_errors=True)
    data = portal_shot()
    if data and png_size(data):
        return data
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise RuntimeError("No desktop here: this terminal is not on one. `mechanic run` works.")
    raise RuntimeError("No way to take a screenshot here: no tool for it, and the desktop's portal said no.")


# Keys: the codes of the kernel's keyboard, and the names of X's

CODE_ROWS = (("1234567890-=", 2), ("qwertyuiop[]", 16), ("asdfghjkl;'`", 30), ("\\", 43), ("zxcvbnm,./", 44))
SHIFT_ROWS = (("!@#$%^&*()_+", 2), ("QWERTYUIOP{}", 16), ('ASDFGHJKL:"~', 30), ("|", 43), ("ZXCVBNM<>?", 44))
SHIFT, CTRL, ALT, SUPER = 42, 29, 56, 125
SPECIAL = {"ENTER": (28, "Return"), "~": (28, "Return"), "TAB": (15, "Tab"), "ESC": (1, "Escape"),
           "ESCAPE": (1, "Escape"), "BS": (14, "BackSpace"), "BKSP": (14, "BackSpace"), "BACKSPACE": (14, "BackSpace"),
           "DEL": (111, "Delete"), "DELETE": (111, "Delete"), "INS": (110, "Insert"), "INSERT": (110, "Insert"),
           "UP": (103, "Up"), "DOWN": (108, "Down"), "LEFT": (105, "Left"), "RIGHT": (106, "Right"),
           "HOME": (102, "Home"), "END": (107, "End"), "PGUP": (104, "Page_Up"), "PGDN": (109, "Page_Down"),
           "SPACE": (57, "space"), "SUPER": (125, "super"), "LWIN": (125, "super"), "WIN": (125, "super")}
SPECIAL.update({f"F{n}": (58 + n, f"F{n}") for n in range(1, 11)})
SPECIAL.update({"F11": (87, "F11"), "F12": (88, "F12")})
MODIFIERS = {"^": (CTRL, "ctrl"), "%": (ALT, "alt"), "+": (SHIFT, "shift")}


def char_code(char):
    """The key code of a character on a US keyboard, and whether it needs Shift; None when it has none."""
    if char == " ":
        return 57, False
    if char == "\n":
        return 28, False
    if char == "\t":
        return 15, False
    for rows, shift in ((CODE_ROWS, False), (SHIFT_ROWS, True)):
        for row, first in rows:
            at = row.find(char)
            if at >= 0:
                return first + at, shift
    return None


def parse_keys(keys):
    """Keys as Windows' SendKeys writes them ({ENTER} ^c %{F4} +{TAB}, ^(ac)): a list of ([modifiers], key), each key a
    single character or the name of one in SPECIAL."""
    combos, modifiers, at, group = [], [], 0, None
    while at < len(keys):
        char = keys[at]
        at += 1
        if char in MODIFIERS:
            modifiers.append(char)
            continue
        if char == "(":
            group = list(modifiers)
            continue
        if char == ")":
            group, modifiers = None, []
            continue
        if char == "{":
            end = keys.find("}", at + 1)  # {}} is a brace itself
            if end < 0:
                raise ValueError(f"A {{ with no }} in: {keys}")
            name, _, times = keys[at:end].partition(" ")
            at = end + 1
            count = int(times) if times.isdigit() else 1
            key = name.upper() if name.upper() in SPECIAL else name
            if key not in SPECIAL and len(key) != 1:
                raise ValueError(f"A key not known here: {{{name}}}")
        else:
            key, count = ("ENTER" if char == "~" else char), 1
        for _ in range(count):
            combos.append((list(group if group is not None else modifiers), key))
        if group is None:
            modifiers = []
    return combos


def combination_codes(modifiers, key):
    """A combination as key codes, on a US keyboard."""
    codes = [MODIFIERS[m][0] for m in modifiers]
    if key in SPECIAL:
        return codes + [SPECIAL[key][0]]
    found = char_code(key)
    if found is None:
        raise ValueError(f"The key \"{key}\" is not on a US keyboard.")
    return codes + ([SHIFT] if found[1] and SHIFT not in codes else []) + [found[0]]


def xdotool_key(modifiers, key):
    name = SPECIAL[key][1] if key in SPECIAL else key
    return "+".join([MODIFIERS[m][1] for m in modifiers] + [name])


NO_HANDS = ("This needs administrator rights on this desktop, and the helper has none (or xdotool, on X11). Look with "
            "`mechanic shot`; `mechanic run` does the work, or ask the person to click.")


def input_method_runs():
    """IBus, on a GNOME desktop as it comes: it takes any character by its number."""
    try:
        return subprocess.run(["pgrep", "-x", "-u", str(os.getuid()), "ibus-daemon"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class Hands:
    """Clicks and keys: xdotool on X11 if it is there, else through the root worker."""

    def __init__(self, root):
        self.root = root
        self.size = None  # the last screenshot's: what the pointer's numbers are of
        self.input_method_awake = False  # this visit has typed a letter through it, so it has woken

    def _xdotool(self):
        return bool(is_x11() and shutil.which("xdotool"))

    def click(self, c):
        x, y = int(c["x"]), int(c["y"])
        button = c.get("button") or "left"
        if self._xdotool():
            number = {"left": "1", "middle": "2", "right": "3"}.get(button, "1")
            subprocess.run(["xdotool", "mousemove", str(x), str(y), "click"] +
                           (["--repeat", "2", "--delay", "60"] if c.get("double") else []) + [number],
                           check=True, timeout=TOOL_SECONDS)
            return {"ok": True}
        if not self.root.here:
            raise RuntimeError(NO_HANDS)
        if self.size is None:
            self.size = png_size(take_shot())
        return self.root.ask({"op": "click", "x": x, "y": y, "button": button, "double": bool(c.get("double")),
                              "width": self.size[0], "height": self.size[1]}, 30)

    def type(self, text):
        if self._xdotool():
            subprocess.run(["xdotool", "type", "--delay", "30", "--", text], check=True, timeout=len(text) / 10 + 30)
            return {"ok": True}
        if not self.root.here:
            raise RuntimeError(NO_HANDS)
        chars = [(char, char_code(char)) for char in text.replace("\r", "")]
        if not all(found for _, found in chars) and not input_method_runs():
            return self._paste(text)
        combos = []
        first_letter_ends = None
        for char, found in chars:
            if found:
                combos.append(([SHIFT] if found[1] else []) + [found[0]])
            else:  # the input method's own way, and the friend's clipboard stays: Ctrl+Shift+U, the number, space
                combos.append([CTRL, SHIFT, char_code("u")[0]])
                combos.extend([char_code(digit)[0]] for digit in "%x" % ord(char))
                combos.append([char_code(" ")[0]])
                if first_letter_ends is None:
                    first_letter_ends = len(combos)
        if first_letter_ends is not None and not self.input_method_awake:
            answer = self.root.ask({"op": "press", "combinations": combos[:first_letter_ends]},
                                   first_letter_ends / 10 + 30)
            if not answer.get("ok"):
                return answer
            time.sleep(INPUT_METHOD_WAKES)
            self.input_method_awake = True
            combos = combos[first_letter_ends:]
        answer = self.root.ask({"op": "press", "combinations": combos}, len(combos) / 10 + 30)
        if answer.get("ok"):
            answer["note"] = "Typed as on a US keyboard: with another layout active the letters differ; look first."
        return answer

    def _paste(self, text):
        """Letters no US key has, with no input method to take them: through the clipboard, if the system has a tool."""
        for tool in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            if not shutil.which(tool[0]):
                continue
            if subprocess.run(tool, input=text.encode("utf-8"), timeout=10).returncode == 0:
                time.sleep(0.2)
                return self.root.ask({"op": "press", "combinations": [[CTRL, char_code("v")[0]]]}, 30)
        raise RuntimeError("Letters that are not on a US keyboard need wl-copy, xclip or xsel on this computer "
                           "(or `mechanic put` a file with them).")

    def keys(self, keys):
        combos = parse_keys(keys)
        if self._xdotool():
            subprocess.run(["xdotool", "key", "--delay", "30"] + [xdotool_key(*combo) for combo in combos], check=True,
                           timeout=TOOL_SECONDS)
            return {"ok": True}
        if not self.root.here:
            raise RuntimeError(NO_HANDS)
        return self.root.ask({"op": "press", "combinations": [combination_codes(*combo) for combo in combos]}, 60)


# Files

def full_path(path):
    return os.path.abspath(os.path.expandvars(os.path.expanduser(path)))


def put_file(c):
    path = full_path(c["path"])
    data = base64.b64decode(c["data"])
    at = int(c.get("at") or 0)
    if at == 0:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        mode = "wb"
    else:
        size = os.path.getsize(path)
        if size != at:
            raise RuntimeError(f"The file there is {size} bytes, not {at}.")
        mode = "ab"
    with open(path, mode) as file:
        file.write(data)
    return {"ok": True, "path": path}


def get_file(c):
    path = full_path(c["path"])
    total = os.path.getsize(path)
    with open(path, "rb") as file:
        file.seek(int(c.get("at") or 0))
        data = file.read(int(c.get("size") or 0))
    return {"ok": True, "total": total, "data": base64.b64encode(data).decode("ascii")}


# The helper

class Helper:
    def __init__(self):
        self.stopping = threading.Event()
        self.ended = False
        self.refused = None
        self.tcp = None
        self.write_lock = threading.Lock()
        self.tls = None
        self.commands = Commands()
        self.root = Root()
        self.hands = Hands(self.root)
        self.metric = Metric()
        self.phone = None
        self.said = None
        shot_permission.say = self.say

    def say(self, words):
        if words != self.said:
            self.said = words
            print(f"[{time.strftime('%H:%M:%S')}] {words}", flush=True)

    def send(self, value):
        data = (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)) + "\n"
        with self.write_lock:
            self.tls.sendall(data.encode("utf-8"))

    def connect(self, gateway):
        """The connection to the console, through the phone. Only the console's own certificate: its fingerprint is
        written in this helper, and nothing is said before it is checked."""
        tcp = socket.create_connection((gateway, MECH_PORT), 5)
        tcp.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        tls = context.wrap_socket(tcp, server_hostname="Voice Console")
        if hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest() != MECH_PIN:
            tls.close()
            raise ConnectionError("That was not this person's console.")
        tls.settimeout(SILENCE_SECONDS)
        self.tcp = tls
        return tls

    def do(self, c):
        op = c.get("op")
        if op == "ping":
            return {"ok": True}
        if op == "info":
            self.say("Now: reading the computer's details")
            return computer_info(self.phone, self.root.here or os.geteuid() == 0)
        if op == "run":
            words = " ".join(str(c.get("command")).split())
            self.say(f"Now: running{' as administrator' if c.get('root') else ''}: {words[:200]}")
            seconds = int(c.get("timeout") or 120)
            if c.get("root") and os.geteuid() != 0:
                if not self.root.here:
                    raise RuntimeError(f"No administrator rights here: {self.root.refused or 'the person said no'}.")
                answer = self.root.ask({"op": "run", "command": c["command"], "timeout": seconds}, seconds + 20)
                if answer.get("ok"):
                    answer["output"], answer["errors"] = limited(answer["output"]), limited(answer["errors"])
                return answer
            return self.commands.run(c["command"], seconds)
        if op == "shot":
            self.say("Now: taking a screenshot")
            data = take_shot()
            self.hands.size = png_size(data)
            return {"ok": True, "width": self.hands.size[0], "height": self.hands.size[1], "left": 0, "top": 0,
                    "png": base64.b64encode(data).decode("ascii")}
        if op == "click":
            self.say(f"Now: clicking at {c.get('x')}, {c.get('y')}")
            return self.hands.click(c)
        if op == "type":
            self.say("Now: typing")
            return self.hands.type(c["text"])
        if op == "keys":
            self.say(f"Now: pressing keys: {c.get('keys')}")
            return self.hands.keys(c["keys"])
        if op == "put":
            self.say(f"Now: receiving a file: {c.get('path')}")
            return put_file(c)
        if op == "get":
            self.say(f"Now: sending a file: {c.get('path')}")
            return get_file(c)
        if op == "end":
            self.ended = True
            self.stopping.set()
            return {"ok": True}
        return {"ok": False, "error": f"This helper does not know '{op}'."}

    def serve(self, tls):
        self.tls = tls
        reader = tls.makefile("rb", buffering=65536)
        self.send({"hello": 1, "key": MECH_KEY, "computer": socket.gethostname(), "system": system_name(),
                   "user": user_name(), "admin": self.root.here or os.geteuid() == 0,
                   "internet": own_internet(self.phone), "helper": MECH_VERSION})
        first = reader.readline()
        if not first:
            raise ConnectionError("The phone closed the connection.")
        answer = json.loads(first)
        if answer.get("refused"):
            self.refused = str(answer["refused"])
            return
        self.say("Connected. Claude can see and use this computer while this window is open. Close it, or Ctrl+C, to "
                 "end." + ("" if self.root.here or os.geteuid() == 0 else
                           " (Without administrator rights: some fixes will not work.)"))
        while not self.stopping.is_set():
            line = reader.readline()
            if not line:
                break
            c = json.loads(line)
            try:
                result = self.do(c)
            except Exception as error:  # a command that failed is Claude's to read, never the visit's end
                result = {"ok": False, "error": str(error)}
            result["id"] = c.get("id")
            self.send(result)
            self.said = None

    def run(self):
        if os.geteuid() == 0 and os.environ.get("SUDO_USER"):
            print("Start it without sudo: it runs as you, to see your desktop, and asks for the password itself.")
            return 2
        lock = None
        try:
            lock = open(os.path.join(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir(),
                                     f"claude-mechanic-{os.getuid()}.lock"), "w")
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("Claude Mechanic is already running on this computer.")
            return 1
        sys.stdout.write("\033]0;Claude Mechanic\007")
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, self.closing)
        print("Claude Mechanic")
        self.root.start(self.say)
        if not self.root.here and os.geteuid() != 0:
            self.say(f"Running without administrator rights ({self.root.refused}): some fixes will not work.")
        try:
            while not self.stopping.is_set() and not self.refused:
                found = find_phone()
                if not found:
                    self.say("Waiting for the phone. On the phone: Voice Console, Settings, Claude Mechanic, "
                             "Turn on USB tethering.")
                    self.stopping.wait(2)
                    continue
                self.phone, gateway = found
                self.metric.keep(self.phone, gateway, self.root)
                self.say("Connecting through the phone...")
                try:
                    self.serve(self.connect(gateway))
                except (OSError, ValueError, ConnectionError, ssl.SSLError) as error:
                    if not self.stopping.is_set():
                        self.say(f"The connection dropped. Trying again... ({error})")
                finally:
                    if self.tcp is not None:
                        try:
                            self.tcp.close()
                        except OSError:
                            pass
                    self.tcp = self.tls = None
                if not self.stopping.is_set() and not self.refused:
                    self.stopping.wait(3)
            if self.refused:
                self.say(self.refused)
        finally:
            self.finish()
        return 0

    def closing(self, number=None, frame=None):
        """The person closed the terminal, or pressed Ctrl+C."""
        self.stopping.set()
        tls = self.tls
        if tls is not None and not self.ended:
            try:
                self.send({"event": "closing"})
            except (OSError, ValueError):
                pass
        self.commands.stop()
        tcp = self.tcp
        if tcp is not None:
            try:
                tcp.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def finish(self):
        """Put back what was changed, then go: nothing of the helper stays on this computer."""
        self.metric.restore()
        shot_permission.restore()
        self.root.stop()
        if self.refused:
            return
        try:
            os.unlink(os.path.abspath(__file__))
        except OSError:
            pass
        print("Claude Mechanic has ended, and removed itself. You can close this window.", flush=True)


if __name__ == "__main__":
    sys.exit(Helper().run())
