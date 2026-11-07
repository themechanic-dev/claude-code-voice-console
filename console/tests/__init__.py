"""The console's tests. No test reaches the person's own Claude Mechanic folder (mechanic.py): every phone link made
here, with or without a folder of its own, gets a folder that goes when the tests do. And none opens a real window."""

import atexit
import ctypes
import os
import sys
import tempfile

_MECHANIC = tempfile.TemporaryDirectory()
atexit.register(_MECHANIC.cleanup)
os.environ["VOICE_CONSOLE_MECHANIC"] = os.path.join(_MECHANIC.name, "Claude Mechanic")
# And no test ever opens a real window, whatever the desktop's own setting (a console started this desktop's programs
# with QT_QPA_PLATFORM=xcb;wayland once: measured 2026-11-02).
os.environ["QT_QPA_PLATFORM"] = "offscreen"
# A test that crashes the process never brings up Ubuntu's crash window on the person's desktop: not dumpable, the
# system's crash reporter leaves it alone (it did once, 2026-11-03).
if sys.platform.startswith("linux"):
    try:
        ctypes.CDLL("libc.so.6").prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE, 0
    except OSError:
        pass
