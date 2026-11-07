"""One console at a time, for each person. Started again while it runs (the icon pressed once more, or the login's copy
already there), two of them fought over the phone's port, the dictation key and the wake word (a clean Windows,
2026-11-05). So the first holds a lock in the settings folder for as long as it runs, and listens on a local socket; a
later start asks it to come to the front, and ends. A lock left by a console that crashed or was killed goes by itself:
Qt looks whether the process that holds it still lives."""

from __future__ import annotations

import hashlib
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

LOCK_FILE = "console.lock"
ANSWER_MS = 2000  # how long a later start waits to reach the first


class OneCopy(QObject):
    def __init__(self, folder: Path, parent: QObject | None = None):
        super().__init__(parent)
        self.folder = Path(folder)
        self.lock: QLockFile | None = None
        self.server: QLocalServer | None = None
        self.name = "voice-console-" + hashlib.sha256(str(self.folder).encode("utf-8")).hexdigest()[:16]

    def take(self) -> bool:
        """Whether this is the only console running: the lock is held from here on."""
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = QLockFile(str(self.folder / LOCK_FILE))
        return self.lock.tryLock(0)

    def ask_first(self) -> bool:
        """Asks the console that runs to come to the front; whether it could be reached."""
        socket = QLocalSocket()
        socket.connectToServer(self.name)
        if not socket.waitForConnected(ANSWER_MS):
            return False
        socket.write(b"show\n")
        socket.waitForBytesWritten(ANSWER_MS)
        socket.disconnectFromServer()
        return True

    def listen(self, show) -> bool:
        """From here on, `show()` is called each time a later start asks. Whether it listens."""
        self.server = QLocalServer(self)
        QLocalServer.removeServer(self.name)  # one left by a console that crashed
        if not self.server.listen(self.name):
            return False
        self.server.newConnection.connect(lambda: self._heard(show))
        return True

    def _heard(self, show) -> None:
        socket = self.server.nextPendingConnection()
        if socket is not None:
            socket.disconnected.connect(socket.deleteLater)
            show()
