"""The other sounds around the two voices: muted while the person dictates, lowered while Claude speaks on this
computer, and put back as they were. No Qt here.

Every program that plays sound (a browser playing a video, a music player, a call) is a stream of its own, with its own
volume. While the dictation app records, each of them is muted; while Claude's voice plays, each is lowered to the
share the mixer says, on a volume slider's scale (33 % there is the cube, 3.6 %, of the stream's own volume), and held
there a moment after the last sentence so it does not rise and fall between sentences. Afterwards each goes back
exactly as it was. Claude's voice itself and the dictation app's own sounds are never touched.

The sound server remembers each program's volume for the next time it plays (PipeWire's WirePlumber keeps it in
~/.local/state/wireplumber/stream-properties, by program or by the role its sound plays), so what is changed here must
always be put back:
- before a stream is changed, its own volume is written to a file (ducked.json); at the next start, whatever is still
  in it is put back;
- a new stream starts at the volume the sound server remembers for its program, and that can be a volume set here: a
  program with more than one stream (Chrome reads aloud on a mono stream of its own, beside the page's stereo one, and
  starts a new one for each thing it says), or a program that closed while lowered. Every volume set here is kept with
  the volume it was set from, so a stream met at one of them is taken back to that volume: never lowered on top of a
  lowering, on any number of channels, also after the program or the console started again;
- what an earlier console left lowered (0.45.3 and before could leave a program at a third on the slider, or a third of
  a third) is put back the first time each program plays;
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
from voice_console.mixer import DEFAULT_OTHERS_PERCENT, read_mute_others, read_others_percent

log = logging.getLogger(__name__)

HOLD_SECONDS = 1.5  # lowered this long after Claude's last sentence: the gap between two sentences is shorter
REMEMBER_DAYS = 30  # a volume set here is known as this console's for this long after it was last set
KNOWN_MOST = 200  # volumes set here that are kept, the newest
OLD_POWERS = 3  # an earlier console could lower a program on top of its own lowering: up to a third of a third of a third
NORMAL, MUTED, LOWERED = "normal", "muted", "lowered"
TOLERANCE = 1e-3  # relative; the sound server keeps volumes as 32-bit floats, and writes them down with 6 decimals
FLOOR = 1e-6  # absolute: the sound server's file keeps 6 decimals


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
                and all(math.isclose(a, b, rel_tol=TOLERANCE, abs_tol=FLOOR)
                        for a, b in zip(self.volumes, other.volumes)))

    def level(self) -> float | None:
        """The one level all its channels are at; None when they differ."""
        first = self.volumes[0]
        if all(math.isclose(v, first, rel_tol=TOLERANCE, abs_tol=FLOOR) for v in self.volumes):
            return first
        return None

    def matches(self, other: "Volume | None") -> bool:
        """The same volume, also on another number of channels: the sound server gives a program's new mono stream the
        volume it remembers from the program's stereo one."""
        if self.same_as(other):
            return True
        if other is None or self.mute != other.mute:
            return False
        mine, theirs = self.level(), other.level()
        return (mine is not None and theirs is not None
                and math.isclose(mine, theirs, rel_tol=TOLERANCE, abs_tol=FLOOR))

    def on_channels(self, count: int) -> "Volume":
        """This volume for a stream of `count` channels (a stereo volume for a mono stream: its louder channel)."""
        if len(self.volumes) == count:
            return self
        return Volume((max(self.volumes),) * count, self.mute)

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
        # every volume set here, with the stream's own volume it was set from, newest last:
        # [{"app", "own": Volume, "set": Volume, "at"}]. A stream met at one of them was given it by the sound server.
        self._known: list[dict] = []
        # the programs met already: what an earlier console left lowered is looked for once per program
        self._met: set[str] = set()
        # the streams looked at while nothing is changed, found as they should be (only those playing now)
        self._seen: set[str] = set()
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
            self._changed.pop(serial)
            self._save()  # closed while changed: met again at the volume set here, it is known (_known)
        self._seen &= alive
        for stream in streams:
            if mode == NORMAL:
                self._put_back(stream, others_percent)
            else:
                self._change(stream, mode, others_percent)
        self._expire(now)

    def release(self) -> None:
        """Every stream changed now goes back as it was (the console is closing)."""
        for entry in list(self._changed.values()):
            self._put_back(entry["stream"], DEFAULT_OTHERS_PERCENT)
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
            # a stream that played before anything was changed plays at its own volume (the person's, if changed since);
            # only a stream new now can have been given a volume set here
            own = current if stream.serial in self._seen else self._own(stream, current, others_percent)
            entry = {"stream": stream, "own": own, "set": None}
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
        self._remember(stream.app, entry["own"], wanted)  # known before the sound server can give it to another
        if self.backend.write(stream, wanted):
            entry["set"] = wanted
        self._save()

    def _put_back(self, stream: Stream, others_percent: int) -> None:
        entry = self._changed.pop(stream.serial, None)
        if entry is None:
            self._check(stream, others_percent)
            return
        self._seen.add(stream.serial)
        if entry["set"] is not None:
            current = self.backend.read(stream)
            if current is None:  # went away this moment: known when it plays again
                self._save()
                return
            if current.same_as(entry["set"]):
                self.backend.write(stream, entry["own"])
        self._save()

    def _check(self, stream: Stream, others_percent: int) -> None:
        """A stream met while nothing is changed: put back, if the sound server gave it a volume set here (or an earlier
        console left its program lowered). Each stream is looked at once; none, while there is nothing to look for."""
        if stream.serial in self._seen:
            return
        if not self._known and stream.app in self._met:
            self._seen.add(stream.serial)
            return
        current = self.backend.read(stream)
        if current is None:
            return
        self._seen.add(stream.serial)
        own = self._own(stream, current, others_percent)
        if not own.same_as(current) and self.backend.write(stream, own):
            log.info("put back the volume of %s, left lowered", stream.app)

    def _own(self, stream: Stream, current: Volume, others_percent: int) -> Volume:
        """A stream met for the first time: its own volume is what it plays at now, unless that is a volume set here
        (then it is the volume that one was set from) or what an earlier console left lowered."""
        own = self._recognised(stream.app, current)
        if own is None and stream.app not in self._met:
            own = self._left_lowered(current, others_percent)
            if own is not None:
                log.info("%s was left lowered by an earlier console", stream.app)
        if stream.app not in self._met:
            self._met.add(stream.app)
            self._save()
        return current if own is None else own

    def _recognised(self, app: str, current: Volume) -> Volume | None:
        """When `current` is a volume set here, the own volume it was set from, on the stream's channels; followed back
        when that one too was set here."""
        found = None
        volume = current
        for _ in range(OLD_POWERS + 1):
            record = self._record_of(app, volume)
            if record is None:
                break
            record["at"] = self.clock()
            volume = found = record["own"].on_channels(len(current.volumes))
        return found

    def _record_of(self, app: str, volume: Volume) -> dict | None:
        """The volume set here that `volume` is: one set for this program first; then, unless it is this program's own
        volume as it was, one set for any (the sound server remembers by role too, which programs share)."""
        same = [record for record in reversed(self._known) if record["app"] == app]
        for record in same:
            if volume.matches(record["set"]):
                return record
        if any(volume.matches(record["own"]) for record in same):
            return None
        return next((record for record in reversed(self._known) if volume.matches(record["set"])), None)

    @staticmethod
    def _left_lowered(current: Volume, others_percent: int) -> Volume | None:
        """Full volume, when `current` is what an earlier console could leave a program at full volume lowered to: the
        share, or the share of the share (0.45.3 and before lowered a program's new stream once more)."""
        level = current.level()
        if current.mute or level is None or level <= 0:
            return None
        for percent in {DEFAULT_OTHERS_PERCENT, others_percent}:
            part = share(percent)
            if 0 < part < 1 and any(math.isclose(level, part ** power, rel_tol=TOLERANCE, abs_tol=FLOOR)
                                    for power in range(1, OLD_POWERS + 1)):
                return Volume((1.0,) * len(current.volumes), False)
        return None

    def _remember(self, app: str, own: Volume, wanted: Volume) -> None:
        now = self.clock()
        for record in self._known:
            if record["app"] == app and record["set"].same_as(wanted):
                record.update(own=own, at=now)
                break
        else:
            self._known.append({"app": app, "own": own, "set": wanted, "at": now})
            del self._known[:-KNOWN_MOST]

    def _expire(self, now: float) -> None:
        kept = [record for record in self._known if now - record["at"] <= REMEMBER_DAYS * 86400]
        if len(kept) != len(self._known):
            self._known = kept
            self._save()

    # The file: what was changed and is not back yet, and what was set here

    def _save(self) -> None:
        data = {"changed": {serial: {"id": e["stream"].node_id, "app": e["stream"].app, "own": e["own"].to_json(),
                                     "set": e["set"].to_json() if e["set"] is not None else None}
                            for serial, e in self._changed.items()},
                "known": [{"app": r["app"], "own": r["own"].to_json(), "set": r["set"].to_json(), "at": r["at"]}
                          for r in self._known],
                "met": sorted(self._met)}
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.file.with_name(self.file.name + ".tmp")
            temporary.write_text(json.dumps(data), encoding="utf-8")
            os.replace(temporary, self.file)
        except OSError as error:
            log.warning("could not keep what was changed in %s: %s", self.file, error)

    def _load(self) -> None:
        """What an earlier console changed and did not put back: streams still playing are put back at the first look
        (they are met as changed); the rest when their program plays again. A file of 0.45.3 and before kept, instead
        of "known", "pending": {app: {"own", "set", "at"}}, the programs closed while changed."""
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
                if wanted is not None:
                    self._remember(stream.app, own, wanted)
        records = [item for item in (data.get("known") or []) if isinstance(item, dict)]
        pending = data.get("pending")
        if isinstance(pending, dict):
            records += [dict(item, app=app) for app, item in pending.items() if isinstance(item, dict)]
        for item in records:
            own, wanted, at = Volume.from_json(item.get("own")), Volume.from_json(item.get("set")), item.get("at")
            if own is not None and wanted is not None and isinstance(at, (int, float)) and isinstance(
                    item.get("app"), str):
                self._known.append({"app": item["app"], "own": own, "set": wanted, "at": float(at)})
        del self._known[:-KNOWN_MOST]
        met = data.get("met")
        if isinstance(met, list):
            self._met = {app for app in met if isinstance(app, str)}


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
