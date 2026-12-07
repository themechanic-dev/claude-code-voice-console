"""Python's automatic garbage collection, done by the main thread only, between two of its events.

Python starts a collection by itself on whichever thread has just made enough new objects. Since 0.46.0 the chat
records and the routines are read on threads of their own, and those make the most, so the collections came to start
there. With Python 3.14 a collection also walks the stacks of the other threads. And PySide6 frees a wrapper first and
then lets go of the GIL while its C++ object is destroyed: after painter.setPen(QPen(...)) the main thread's stack
still holds the freed pen for that moment. A collection on another thread then met it, its memory already a string of
the chat records, and the console ended with SIGSEGV: nine times from 28/11 to 05/12/2026, after 11 minutes to a day
(read from the core of 05/12 and made again in seconds, 07/12/2026). Between two events of the main thread no wrapper
is half destroyed. So the automatic collection is off, and the main thread collects as soon as as much has been made
as would have started one."""

from __future__ import annotations

import gc
import logging
import sys

from PySide6.QtCore import QObject, QTimer

LOOK_MS = 250  # how often the main thread looks at the count of new objects

log = logging.getLogger(__name__)


def due(count: tuple[int, ...], threshold: tuple[int, ...], version: tuple[int, ...] = tuple(sys.version_info[:2])
        ) -> int | None:
    """The collection Python would have started by itself now (the generation for gc.collect), or None.
    3.14 and later: the young objects and a step through the old ones (generation 1), once the young count passed the
    first threshold. Before: the oldest generation whose count passed its threshold. (Python itself also skips the
    full one while few objects wait to be looked at again; that count is not shown, so here it comes a little more
    often: once in a hundred.)"""
    if count[0] <= threshold[0]:
        return None
    if version >= (3, 14):
        return 1
    generation = 0
    for older in (1, 2):
        if threshold[older] and count[older] > threshold[older]:
            generation = older
    return generation


class MainThreadCollector(QObject):
    """Turns Python's automatic collection off and collects on the main thread instead, every LOOK_MS when due.
    Made on the main thread, before the threads that read the records start. stop() gives the collection back to
    Python."""

    def __init__(self, every_ms: int = LOOK_MS, parent: QObject | None = None):
        super().__init__(parent)
        self.threshold = gc.get_threshold()
        self.collections = 0
        gc.disable()
        self._timer = QTimer(self)
        self._timer.setInterval(every_ms)
        self._timer.timeout.connect(self.look)
        self._timer.start()
        log.info("garbage collection on the main thread, every %d ms when due", every_ms)

    def look(self) -> None:
        generation = due(gc.get_count(), self.threshold)
        if generation is not None:
            gc.collect(generation)
            self.collections += 1

    def stop(self) -> None:
        self._timer.stop()
        gc.enable()
