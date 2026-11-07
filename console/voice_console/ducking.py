"""The other sounds around the two voices: muted while the person dictates, lowered while Claude speaks on this
computer, and put back as they were. No Qt here.

Every program that plays sound (a browser playing a video, a music player, a call) is a stream of its own, with its own
volume. While the dictation app records, each of them is muted; while Claude's voice plays, each is lowered to the
share the mixer says, on a volume slider's scale (33 % there is the cube, 3.6 %, of the stream's own volume), and held
there a moment after the last sentence so it does not rise and fall between sentences. Afterwards each goes back
exactly as it was. Claude's voice itself and the dictation app's own sounds are never touched.

The sound server remembers each program's volume for the next time it plays (PipeWire's WirePlumber keeps it in
~/.local/state/wireplumber/stream-properties), so what is changed here must always be put back:
- before a stream is changed, its own volume is written to a file (ducked.json); at the next start, whatever is still
  in it is put back;
- a program that closed while lowered comes back lowered the next time it plays, as the sound server remembered it:
  when a stream of that program appears at exactly the volume set here, its own volume is put back;
- a volume the person changed meanwhile is theirs, and is left as they set it.

The streams and their volumes come from a backend: PipeWire on Linux (below); on Windows, Windows' own per-program
volumes (winaudio.py), behind the same few calls."""

from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from voice_console.levels import CLAUDE_STREAM, DICTATION_APP
from voice_console.mixer import read_mute_others, read_others_percent

log = logging.getLogger(__name__)

HOLD_SECONDS = 1.5  # lowered this long after Claude's last sentence: the gap between two sentences is shorter
PENDING_DAYS = 7  # a program closed while lowered is put back if it plays again within this long
NORMAL, MUTED, LOWERED = "normal", "muted", "lowered"
TOLERANCE = 1e-3  # relative; the sound server keeps volumes as 32-bit floats


@dataclass(frozen=True)
class Stream:
    """A program playing sound now."""
    node_id: int
    serial: str  # never used twice, unlike the id
    app: str


@dataclass(frozen=True)
class Volume:
    volumes: tuple[float, ...]  # one per channel, as the sound server holds them (linear)
    mute: bool

    def same_as(self, other: "Volume | None") -> bool:
        return (other is not None and self.mute == other.mute and len(self.volumes) == len(other.volumes)
                and all(math.isclose(a, b, rel_tol=TOLERANCE, abs_tol=1e-6)
                        for a, b in zip(self.volumes, other.volumes)))

    def to_json(self) -> dict:
        return {"volumes": list(self.volumes), "mute": self.mute}

    @staticmethod
    def from_json(data) -> "Volume | None":
        try:
            volumes = tuple(float(v) for v in data["volumes"])
            mute = data["mute"]
        except (KeyError, TypeError, ValueError):
            return None
        return Volume(volumes, mute) if isinstance(mute, bool) and volumes else None


def share(percent: int) -> float:
    """A slider's percent as a share of the volume: the cube, as volume sliders draw it (so 33 % sounds like a third)."""
    return (max(0, min(100, percent)) / 100) ** 3


class Ducker:
    """Decides, look after look, what each stream should be, and changes it through the backend. `backend` reads and
    writes a stream's volume: read(stream) -> Volume | None, write(stream, Volume) -> bool. `file`: where what was
    changed is kept until it is put back."""

    def __init__(self, backend, file: Path, clock=time.time):
        self.backend = backend
        self.file = file
        self.clock = clock
        self.mode = NORMAL
        self._hold_until = 0.0
        # serial → {"stream": Stream, "own": Volume, "set": Volume | None}; the streams changed now
        self._changed: dict[str, dict] = {}
        # app → {"own": Volume, "set": Volume, "at"}: programs that closed while changed
        self._pending: dict[str, dict] = {}
        self._load()

    # The look

    def update(self, streams: list[Stream], dictating: bool, claude_speaking: bool, mute_while_dictating: bool,
               others_percent: int) -> None:
        """One look: the person dictating (and whether to mute then), Claude's voice playing here, and the streams that
        play now (Claude's voice and the dictation app's own already left out)."""
        now = self.clock()
        if claude_speaking:
            self._hold_until = now + HOLD_SECONDS
        if dictating and mute_while_dictating:
            mode = MUTED
        elif (claude_speaking or now < self._hold_until) and others_percent < 100:
            mode = LOWERED
        else:
            mode = NORMAL
        if mode != self.mode:
            log.info("other sounds: %s", mode)
        self.mode = mode
        alive = {stream.serial for stream in streams}
        for serial in [s for s in self._changed if s not in alive]:
            self._closed_while_changed(self._changed.pop(serial))
        for stream in streams:
            if mode == NORMAL:
                self._put_back(stream)
            else:
                self._change(stream, mode, others_percent)
        self._expire(now)

    def release(self) -> None:
        """Every stream changed now goes back as it was (the console is closing)."""
        for entry in list(self._changed.values()):
            self._put_back(entry["stream"])
        self.mode = NORMAL

    # One stream

    @staticmethod
    def _wanted(own: Volume, mode: str, others_percent: int) -> Volume:
        if mode == MUTED:
            return Volume(own.volumes, True)
        return Volume(tuple(v * share(others_percent) for v in own.volumes), own.mute)

    def _change(self, stream: Stream, mode: str, others_percent: int) -> None:
        """Muted or lowered. The sound server is asked only when something is to change: a stream met for the first
        time, or the mode or the share changed."""
        entry = self._changed.get(stream.serial)
        if entry is None:
            current = self.backend.read(stream)
            if current is None:
                return
            entry = {"stream": stream, "own": self._own_from_pending(stream, current), "set": None}
            self._changed[stream.serial] = entry
            self._save()  # the stream's own volume is on disk before it is changed
        wanted = self._wanted(entry["own"], mode, others_percent)
        if wanted.same_as(entry["set"]):
            return
        if entry["set"] is not None:
            current = self.backend.read(stream)
            if current is None:
                return
            if not current.same_as(entry["set"]):  # the person changed it meanwhile: theirs from now on
                del self._changed[stream.serial]
                self._save()
                return
        if self.backend.write(stream, wanted):
            entry["set"] = wanted
            self._save()

    def _put_back(self, stream: Stream) -> None:
        entry = self._changed.pop(stream.serial, None)
        if entry is None:
            pending = self._pending.get(stream.app)
            if pending is not None:  # a program that closed while changed, playing again
                current = self.backend.read(stream)
                if current is not None and current.same_as(pending["set"]):
                    self.backend.write(stream, pending["own"])
                    log.info("put back the volume of %s, closed while changed", stream.app)
                if current is not None:
                    del self._pending[stream.app]
                    self._save()
            return
        if entry["set"] is not None:
            current = self.backend.read(stream)
            if current is None:  # went away this moment: put back when it plays again
                self._closed_while_changed(entry)
                return
            if current.same_as(entry["set"]):
                self.backend.write(stream, entry["own"])
        self._save()

    def _own_from_pending(self, stream: Stream, current: Volume) -> Volume:
        """A stream met for the first time: its own volume is what it plays at now, unless it is a program that closed
        while changed and came back at the volume set here: then it is the volume it had before."""
        pending = self._pending.pop(stream.app, None)
        if pending is not None and current.same_as(pending["set"]):
            return pending["own"]
        return current

    def _closed_while_changed(self, entry: dict) -> None:
        if entry["set"] is not None:
            self._pending[entry["stream"].app] = {"own": entry["own"], "set": entry["set"], "at": self.clock()}
        self._save()

    def _expire(self, now: float) -> None:
        old = [app for app, pending in self._pending.items() if now - pending["at"] > PENDING_DAYS * 86400]
        for app in old:
            del self._pending[app]
        if old:
            self._save()

    # The file: what was changed and is not back yet

    def _save(self) -> None:
        data = {"changed": {serial: {"id": e["stream"].node_id, "app": e["stream"].app, "own": e["own"].to_json(),
                                     "set": e["set"].to_json() if e["set"] is not None else None}
                            for serial, e in self._changed.items()},
                "pending": {app: {"own": p["own"].to_json(), "set": p["set"].to_json(), "at": p["at"]}
                            for app, p in self._pending.items()}}
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.file.with_name(self.file.name + ".tmp")
            temporary.write_text(json.dumps(data), encoding="utf-8")
            os.replace(temporary, self.file)
        except OSError as error:
            log.warning("could not keep what was changed in %s: %s", self.file, error)

    def _load(self) -> None:
        """What an earlier console changed and did not put back: streams still playing are put back at the first look
        (they are met as changed); the rest wait for their program to play again."""
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for serial, item in (data.get("changed") or {}).items():
            try:
                stream = Stream(int(item["id"]), str(serial), str(item["app"]))
            except (KeyError, TypeError, ValueError):
                continue
            own, wanted = Volume.from_json(item.get("own")), Volume.from_json(item.get("set"))
            if own is not None:
                self._changed[stream.serial] = {"stream": stream, "own": own, "set": wanted}
        for app, item in (data.get("pending") or {}).items():
            own, wanted = Volume.from_json((item or {}).get("own")), Volume.from_json((item or {}).get("set"))
            at = (item or {}).get("at")
            if own is not None and wanted is not None and isinstance(at, (int, float)):
                self._pending[str(app)] = {"own": own, "set": wanted, "at": float(at)}


class OtherSounds:
    """The ducker and the mixer's settings together, for the meters to call at every look (in their own thread)."""

    def __init__(self, folder: Path, ducker: Ducker, streams=None):
        """`folder`: the bridge's state folder, where the mixer's settings are. `streams(nodes)`: the programs playing,
        from what the meters saw (PipeWire's nodes by default; Windows' sessions, winaudio.playing_streams)."""
        self.folder = folder
        self.ducker = ducker
        self.streams = streams or playing_streams

    def look(self, nodes, dictating: bool, claude_speaking: bool) -> None:
        self.ducker.update(self.streams(nodes), dictating, claude_speaking, read_mute_others(self.folder),
                           read_others_percent(self.folder))

    def release(self) -> None:
        self.ducker.release()


def playing_streams(nodes) -> list[Stream]:
    """The programs playing sound, from the nodes the meters list (levels.Node): every audio output stream but Claude's
    voice and the dictation app's own sounds."""
    streams = []
    for node in nodes:
        app = node.app
        serial = node.props.get("object.serial")
        if (node.kind != "Stream/Output/Audio" or not serial or app == CLAUDE_STREAM
                or DICTATION_APP in app.lower() or not node.node_id.isdigit()):
            continue
        streams.append(Stream(int(node.node_id), serial, app or node.name))
    return streams


# PipeWire (Linux)

class PipeWire:
    """Reads a stream's volume with pw-dump and changes it with pw-cli. A stream that went away answers None."""

    def read(self, stream: Stream) -> Volume | None:
        try:
            result = subprocess.run(["pw-dump", str(stream.node_id)], capture_output=True, text=True, timeout=3)
            # pw-dump gives every object whose id OR any property is that number: a client with object.serial 83
            # comes before node 83 (GNOME's volume control, 02/11). Only the object with that id is the stream.
            node = next(item for item in json.loads(result.stdout) if item.get("id") == stream.node_id)
            if str(node["info"]["props"].get("object.serial")) != stream.serial:
                return None  # the id now belongs to another object
            props = node["info"]["params"]["Props"][0]
            return Volume(tuple(float(v) for v in props["channelVolumes"]), bool(props["mute"]))
        except (OSError, subprocess.SubprocessError, ValueError, LookupError, TypeError, StopIteration):
            return None

    def write(self, stream: Stream, volume: Volume) -> bool:
        values = ", ".join(f"{v:.6f}" for v in volume.volumes)
        param = f"{{ channelVolumes: [ {values} ], mute: {'true' if volume.mute else 'false'} }}"
        try:
            result = subprocess.run(["pw-cli", "set-param", str(stream.node_id), "Props", param],
                                    capture_output=True, text=True, timeout=3)
        except (OSError, subprocess.SubprocessError):
            return False
        return result.returncode == 0
