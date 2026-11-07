"""Renders the console's window to PNG files, in the light and the dark theme, with made-up chats and a made-up paired
phone, every chat by project: narrow (one column of cards), medium (two) and wide (three), the pairing QR code, Settings
and Help. For checking the look without a window on the screen, and for the documentation.
Nothing is shown and no real file is read; the phone link listens on 127.0.0.1 only, for the moment of the picture.

    .venv/bin/python -I tools/screenshots.py <output folder>
"""

import json
import hashlib
import math
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

from voice_console import theme  # noqa: E402
from voice_console.catalog import AppCatalog  # noqa: E402
from voice_console.phone import PhoneLink  # noqa: E402
from voice_console.window import MainWindow  # noqa: E402

CHATS = {
    "6021bcbf": {"title": "Voice bridge", "cwd": "/home/me/Projects/Voice bridge", "onAir": True, "minutesAgo": 1},
    "7c7dc419": {"title": "Trance AutoDJ project", "cwd": "/home/me/Projects/Auto DJ", "onAir": False,
                 "minutesAgo": 60},
    "aa96fcbb": {"title": "Proxmox Controller", "cwd": "/home/me/Projects/Proxmox Controller", "onAir": False},
}
# Every chat the Claude app keeps, running or not: (its id, the running chat's id or None, title, folder, minutes ago).
RECORDS = [
    ("local_v1", "6021bcbf", "Voice bridge", "/home/me/Projects/Voice bridge", 1),
    ("local_v2", None, "Phone app pairing", "/home/me/Projects/Voice bridge", 300),
    ("local_v3", None, "Console layout", "/home/me/Projects/Voice bridge", 2000),
    ("local_d1", "7c7dc419", "Trance AutoDJ project", "/home/me/Projects/Auto DJ", 60),
    ("local_p1", "aa96fcbb", "Proxmox Controller", "/home/me/Projects/Proxmox Controller", 90),
    ("local_p2", None, "Backups and snapshots", "/home/me/Projects/Proxmox Controller", 4000),
    ("local_s1", None, "Desktop setup", "/home/me/Projects/setup", 1500),
    ("local_s2", None, "Old disk setup", "/media/me/Backup/Projects/setup", 9000),
]


def speech(start: int, stop: int, seed: float) -> list[float]:
    """A made-up loudness that looks like talking between two steps of the graph, and silence around it."""
    values = []
    for i in range(100):
        if start <= i < stop:
            syllables = abs(math.sin(i * 0.9 + seed)) * 0.6 + abs(math.sin(i * 0.23 + seed * 2)) * 0.35
            values.append(min(1.0, 0.15 + syllables * 0.75))
        else:
            values.append(0.0)
    return values


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "sessions").mkdir()
        now = time.time()
        for session_id, chat in CHATS.items():
            data = {key: value for key, value in chat.items() if key != "minutesAgo"}
            if "minutesAgo" in chat:
                data["lastUserAt"] = (now - chat["minutesAgo"] * 60) * 1000
            (folder / "sessions" / f"{session_id}.json").write_text(json.dumps(data), encoding="utf-8")
        (folder / "mixer.json").write_text('{"claudeVoice": 70}', encoding="utf-8")
        records = folder / "app" / "claude-code-sessions" / "account" / "org"
        records.mkdir(parents=True)
        for app_id, bridge_id, title, cwd, minutes in RECORDS:
            data = {"title": title, "cwd": cwd, "lastActivityAt": (now - minutes * 60) * 1000}
            if bridge_id:
                data["cliSessionId"] = bridge_id
            (records / f"{app_id}.json").write_text(json.dumps(data), encoding="utf-8")
        config = folder / "config"
        config.mkdir()
        (config / "phone.json").write_text(json.dumps({"enabled": True, "port": 0, "devices": [
            {"id": "a1b2c3d4", "name": "Galaxy S22", "tokenHash": hashlib.sha256(b"demo").hexdigest(),
             "pairedAt": now - 3 * 86400, "lastSeen": now - 3600}]}), encoding="utf-8")
        for dark in (False, True):
            theme.apply(app, dark=dark)
            link = PhoneLink(config, host="127.0.0.1")
            window = MainWindow(folder, link=link, catalog=AppCatalog(folder / "app"), open_chat=lambda app_id: True,
                                chats_file=folder / "chats.json")
            window.phone_card.addresses = lambda: ["192.168.1.20"]
            window.voices_note.hide()  # (the pictures show a computer that measures the voices)
            window.graphs["you"].set_values(speech(4, 38, 0.3))
            window.graphs["claude"].set_values(speech(46, 97, 1.7))
            theme_name = "dark" if dark else "light"
            window.show()
            for name, size in (("console", (460, 940)), ("console-medium", (1000, 860)),
                               ("console-wide", (1400, 760))):
                window.resize(*size)
                for _ in range(3):
                    app.processEvents()
                path = out / f"{name}-{theme_name}.png"
                window.grab().save(str(path))
                print(path)
            window.phone_card.pair_button.click()
            app.processEvents()
            pairing = out / f"pairing-{theme_name}.png"
            window.phone_card.pairing.grab().save(str(pairing))
            print(pairing)
            window.phone_card.cancel()
            for name, dialog in (("settings", window.show_settings()), ("help", window.show_help())):
                app.processEvents()
                path = out / f"{name}-{theme_name}.png"
                dialog.grab().save(str(path))
                print(path)
                dialog.close()
            window.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
