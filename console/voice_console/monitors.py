"""The computer's monitors, for the full screen: Settings lists them ("Monitor"), and the full screen opens on the one
chosen (window.py), or on the console's own while that one is not connected.

Each is told by what a person knows it by: its make and model, its size in pixels and where it stands among the
others ("top left", "bottom right"), and which is the primary. The make and model are the monitor's own (its
EDID): Qt gives the model, but the maker only as three letters under Wayland, none through XWayland, and a wrong one on
Windows (Qt 6.11 in a VM: "y Ltd" for Red Hat's "RHT", measured 2026-11-04). So the maker's three letters are read from
the system's copy of the EDID: on Linux the kernel's (/sys/class/drm/*/edid, by connector), on Windows the registry's
(Enum/DISPLAY, by model). Without either a monitor keeps its system name ("Display 1", "DP-4").

The choice is kept by the monitor's system name, the same each time it is connected; two monitors under one name (the
same model, where the system names monitors by model) are told apart by where they stand: "name @ x,y". The screens
come as Qt's QScreen or anything with name(), manufacturer(), model(), geometry() and devicePixelRatio()."""

from __future__ import annotations

import glob
import os
import re
import sys

# Makers by the three letters a monitor gives (its PNP id), as they are printed on the monitors themselves.
MAKERS = {"AAC": "AcerView", "ACI": "Asus", "ACR": "Acer", "AOC": "AOC", "APP": "Apple", "AUO": "AU Optronics",
          "AUS": "Asus", "BNQ": "BenQ", "BOE": "BOE", "CMN": "Innolux", "DEL": "Dell", "ENC": "Eizo", "GBT": "Gigabyte",
          "GSM": "LG", "HKC": "HKC", "HPN": "HP", "HWP": "HP", "IVM": "Iiyama", "LEN": "Lenovo", "LGD": "LG",
          "MEI": "Panasonic", "MSI": "MSI", "NEC": "NEC", "PHL": "Philips", "RHT": "Red Hat", "SAM": "Samsung",
          "SDC": "Samsung", "SEC": "Samsung", "SHP": "Sharp", "SNY": "Sony", "TCL": "TCL", "VSC": "ViewSonic",
          "XMI": "Xiaomi"}
EDID_FOLDER = "/sys/class/drm"
WINDOWS_MONITORS = r"SYSTEM\CurrentControlSet\Enum\DISPLAY"
LETTERS = re.compile(r"[A-Z]{3}")


def maker(letters: str) -> str:
    """A maker's short name, from its three letters (those not known stay as they are)."""
    return MAKERS.get(letters, letters)


def read_edid(data: bytes) -> tuple[str, str]:
    """A monitor's maker's three letters and its model's name, from its EDID; ("", "") for what is not one."""
    if len(data) < 128 or data[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return "", ""
    code = (data[8] << 8) | data[9]
    letters = "".join(chr(((code >> shift) & 31) + 64) for shift in (10, 5, 0))
    model = ""
    for at in range(54, 126, 18):  # the four descriptors; 0xFC is the monitor's name
        if data[at:at + 3] == b"\0\0\0" and data[at + 3] == 0xFC:
            model = data[at + 5:at + 18].split(b"\n")[0].decode("ascii", "replace").strip()
    return letters, model


def kernel_monitors(folder: str = EDID_FOLDER) -> dict[str, tuple[str, str]]:
    """Linux: each connected monitor's (maker, model), by its connector's name, also as desktops write it ("HDMI-A-2"
    is "HDMI-2" under GNOME)."""
    found: dict[str, tuple[str, str]] = {}
    for path in sorted(glob.glob(os.path.join(folder, "card*-*", "edid"))):
        place = os.path.dirname(path)
        try:
            with open(os.path.join(place, "status")) as status:
                if status.read().strip() != "connected":
                    continue
            with open(path, "rb") as edid:
                letters, model = read_edid(edid.read())
        except OSError:
            continue
        if not letters:
            continue
        connector = os.path.basename(place).split("-", 1)[1]
        for name in (connector, re.sub(r"^HDMI-A-", "HDMI-", connector)):
            found.setdefault(name, (letters, model))
    return found


def windows_monitors(registry=None) -> dict[str, tuple[str, str]]:
    """Windows: the (maker, model) of each monitor the computer has had, by its model's name, from the EDID Windows
    keeps of it; a name that two makers' monitors share is left out. `registry`: winreg, or what tests give."""
    if registry is None:
        import winreg as registry
    found: dict[str, tuple[str, str]] = {}
    shared = set()
    try:
        monitors = registry.OpenKey(registry.HKEY_LOCAL_MACHINE, WINDOWS_MONITORS)
    except OSError:
        return {}
    with monitors:
        for kind in _subkeys(registry, monitors):
            try:
                with registry.OpenKey(monitors, kind) as each:
                    for instance in _subkeys(registry, each):
                        try:
                            with registry.OpenKey(each, instance + "\\Device Parameters") as parameters:
                                letters, model = read_edid(bytes(registry.QueryValueEx(parameters, "EDID")[0]))
                        except OSError:
                            continue
                        if not letters or not model:
                            continue
                        if found.get(model, (letters,))[0] != letters:
                            shared.add(model)
                        found[model] = (letters, model)
            except OSError:
                continue
    return {model: made for model, made in found.items() if model not in shared}


def _subkeys(registry, key) -> list[str]:
    names = []
    while True:
        try:
            names.append(registry.EnumKey(key, len(names)))
        except OSError:
            return names


def where(geometry, everything) -> str:
    """Where a monitor stands among all of them: "top left", "right", "middle"; "" when it is the only one."""
    left = min(g.x() for g in everything)
    top = min(g.y() for g in everything)
    width = max(g.x() + g.width() for g in everything) - left
    height = max(g.y() + g.height() for g in everything) - top
    across = down = ""
    if width > geometry.width():
        share = (geometry.x() + geometry.width() / 2 - left) / width
        across = "left" if share < 1 / 3 else "right" if share > 2 / 3 else "middle"
    if height > geometry.height():
        share = (geometry.y() + geometry.height() / 2 - top) / height
        down = "top" if share < 1 / 3 else "bottom" if share > 2 / 3 else ""
    if down and across == "middle":
        return down
    return " ".join(part for part in (down, across) if part)


def keys(screens) -> list[str]:
    """What the setting keeps for each screen: its name, or "name @ x,y" where another one has the same name."""
    names = [screen.name() for screen in screens]
    found = []
    for screen in screens:
        if names.count(screen.name()) > 1:
            found.append(f"{screen.name()} @ {screen.geometry().x()},{screen.geometry().y()}")
        else:
            found.append(screen.name())
    return found


def find(key: str, screens):
    """The screen kept as `key` while it is connected (also one kept by its name alone); else None."""
    if not key:
        return None
    for screen, its_key in zip(screens, keys(screens)):
        if its_key == key:
            return screen
    return next((screen for screen in screens if screen.name() == key.split(" @ ")[0]), None)


def describe(screens, primary=None, known: dict[str, tuple[str, str]] | None = None) -> list[tuple[str, str]]:
    """Each screen's key and its words: "Samsung — 3840×2160, middle, primary". `known`: the system's (maker, model)
    of its monitors, by connector or model (kernel_monitors, windows_monitors)."""
    if known is None:
        known = (kernel_monitors() if sys.platform.startswith("linux")
                 else windows_monitors() if sys.platform == "win32" else {})
    everything = [screen.geometry() for screen in screens]
    found = []
    for screen, key in zip(screens, keys(screens)):
        model = screen.model().strip()
        letters = screen.manufacturer().strip()
        if not LETTERS.fullmatch(letters):
            letters = ""  # a maker's name as Qt looks it up: wrong on Windows
        system = known.get(screen.name()) or known.get(model) or ("", "")
        letters, model = letters or system[0], model or system[1]
        made = maker(letters) if letters else ""
        rest = model[len(made):]
        if made and model.lower().startswith(made.lower()) and (not rest or rest[0] in " -_"):
            model = rest.strip(" -_")  # "SAMSUNG" by Samsung: once
        named = " ".join(part for part in (made, model) if part)
        if not named:
            number = re.fullmatch(r"\\\\\.\\DISPLAY(\d+)", screen.name())
            named = f"Display {number.group(1)}" if number else screen.name()
        size = screen.geometry().size() * screen.devicePixelRatio()
        details = [f"{size.width()}×{size.height()}", where(screen.geometry(), everything)]
        if (primary is not None and len(screens) > 1 and screen.name() == primary.name()
                and screen.geometry() == primary.geometry()):
            details.append("primary")
        found.append((key, f"{named} — {', '.join(part for part in details if part)}"))
    return found
