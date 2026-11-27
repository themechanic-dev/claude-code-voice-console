"""The full screen's instruments: what they show, gathered on threads of their own while the stage is up (scene.py
draws them, instruments_view.py says how), each at its own pace:

- the computer, every second: the processor's load and temperature, the NVIDIA cards' load and temperature (one
  nvidia-smi that reports each second), the memory, the disk of the home folder, the network's speed down and up with
  the last minute of it, and how long the computer has been on (Linux's /proc and /sys; Windows' own counters,
  through psutil, with no processor temperature there);
- what Claude is doing, every second: the tools it used last in the chat on air, read from the end of that chat's own
  record (transcript.py), and whether it is working, thinking or waiting for the person;
- the music playing, every two seconds (MPRIS on the session bus: Linux; Windows' own media sessions, the ones its
  volume flyout shows, through the winrt packages);
- the market, every thirty seconds: a symbol's price, its day's change and its last day hour by hour (Binance's public
  prices; MEXC's when Binance does not answer);
- the weather, every fifteen minutes, for the city chosen in Settings (Open-Meteo: no account, no key);
- the Claude app's routines, every second: what the console's own reading of them says (routines.RoutineWatch, which
  reads them every few seconds on a thread of its own).

Whatever cannot be read here (another system, no network) is None, and its instrument says so or stays out. Nothing is
written anywhere. Settings, in scene.json: "instruments" (corners, strip or off), "show" (each instrument on or off),
"city" and "symbol"."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from voice_console import tls, transcript

log = logging.getLogger(__name__)

CORNERS, STRIP, OFF = "corners", "strip", "off"
LAYOUTS = [(CORNERS, "Corners"), (STRIP, "One line at the top"), (OFF, "Off")]
DEFAULT_LAYOUT = CORNERS
# Each instrument, its name in Settings, and whether it shows before the person chooses.
PANELS = [("computer", "Computer", True), ("clock", "Time and weather", True), ("claude", "What Claude is doing", True),
          ("music", "Music playing", True), ("market", "Market", False), ("routines", "Routines", True)]
DEFAULT_SYMBOL = "BTCUSDT"
COMPUTER_SECONDS, CLAUDE_SECONDS, MUSIC_SECONDS = 1.0, 1.0, 2.0
MARKET_SECONDS, WEATHER_SECONDS = 30.0, 900.0
NET_HISTORY = 60  # seconds of the network's speed
RECENT = 4  # Claude's last tools shown
TAIL_BYTES = 256 * 1024  # of the chat's record read from its end
FETCH_SECONDS = 6
USER_AGENT = "Mozilla/5.0 Voice Console"  # urllib's own is refused by some services (Cloudflare's 1010)
VIRTUAL_NETS = ("lo", "veth", "docker", "br-", "virbr", "vnet")
CPU_SENSORS = {"k10temp": ("Tctl", "Tdie"), "zenpower": ("Tdie", "Tctl"), "coretemp": ("Package id 0",),
               "cpu_thermal": ("",), "acpitz": ("",)}
WEATHER_WORDS = {0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Cloudy", 45: "Fog", 48: "Fog",
                 51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle",
                 57: "Freezing drizzle",
                 61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
                 71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Showers", 81: "Showers",
                 82: "Heavy showers", 85: "Snow showers", 86: "Snow showers", 95: "Thunderstorm", 96: "Thunderstorm",
                 99: "Thunderstorm"}


# What the instruments show

@dataclass
class Card:
    name: str
    load: float | None  # 0-1
    temperature: float | None  # °C


@dataclass
class Computer:
    cpu: float | None = None  # 0-1
    cpu_temperature: float | None = None
    threads: int = 0
    cards: list[Card] = field(default_factory=list)
    memory: tuple[int, int] | None = None  # used, total (bytes)
    disk: tuple[int, int] | None = None
    down: float | None = None  # bytes a second
    up: float | None = None
    downs: list[float] = field(default_factory=list)
    ups: list[float] = field(default_factory=list)
    uptime: float | None = None  # seconds


@dataclass
class Weather:
    city: str
    temperature: float
    code: int
    wind: float  # km/h
    days: list[tuple[str, float, int]]  # the next days: weekday, highest, code

    @property
    def words(self) -> str:
        return WEATHER_WORDS.get(self.code, "")


@dataclass
class Market:
    symbol: str
    price: float
    change: float  # % over a day
    history: list[float]  # the last day, hour by hour


@dataclass
class Music:
    title: str
    artist: str
    position: float | None  # seconds
    length: float | None
    playing: bool


@dataclass
class Activity:
    state: str  # "working", "thinking" or "waiting"
    now: str | None  # what it does now, while it works
    recent: list[tuple[str, str, float]]  # the last tools, newest first: their kind, words, when (epoch seconds)


@dataclass
class Readings:
    computer: Computer = field(default_factory=Computer)
    weather: Weather | None = None
    market: Market | None = None
    music: Music | None = None
    activity: Activity | None = None
    routines: list | None = None  # the Claude app's routines (routines.Routine); None before they were read


# Settings (scene.json)

def chosen_layout(settings: dict) -> str:
    value = settings.get("instruments")
    return value if value in dict(LAYOUTS) else DEFAULT_LAYOUT


def shown(settings: dict) -> set[str]:
    """The instruments switched on."""
    chosen = settings.get("show") if isinstance(settings.get("show"), dict) else {}
    return {key for key, _, default in PANELS if (chosen.get(key) if isinstance(chosen.get(key), bool) else default)}


def chosen_city(settings: dict) -> str:
    city = settings.get("city")
    return city.strip()[:80] if isinstance(city, str) else ""


def chosen_symbol(settings: dict) -> str:
    symbol = settings.get("symbol")
    if isinstance(symbol, str) and symbol.strip().isalnum() and 3 <= len(symbol.strip()) <= 20:
        return symbol.strip().upper()
    return DEFAULT_SYMBOL


# The computer (Linux)

def cpu_times(stat: str) -> tuple[int, int] | None:
    """The processor's idle time and all its time so far, from /proc/stat."""
    for line in stat.splitlines():
        if line.startswith("cpu "):
            numbers = [int(n) for n in line.split()[1:]]
            idle = numbers[3] + (numbers[4] if len(numbers) > 4 else 0)  # idle and waiting for the disk
            return idle, sum(numbers[:8])
    return None


def memory(meminfo: str) -> tuple[int, int] | None:
    values = {}
    for line in meminfo.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            values[name] = int(parts[0]) * 1024
    if "MemTotal" not in values or "MemAvailable" not in values:
        return None
    return values["MemTotal"] - values["MemAvailable"], values["MemTotal"]


def network_bytes(dev: str) -> tuple[int, int] | None:
    """Bytes received and sent so far by the computer's own network interfaces (not the virtual ones)."""
    down = up = 0
    found = False
    for line in dev.splitlines()[2:]:
        name, _, rest = line.partition(":")
        name = name.strip()
        numbers = rest.split()
        if not name or len(numbers) < 9 or name.startswith(VIRTUAL_NETS):
            continue
        down += int(numbers[0])
        up += int(numbers[8])
        found = True
    return (down, up) if found else None


def cpu_temperature(hwmon: Path = Path("/sys/class/hwmon")) -> float | None:
    try:
        sensors = sorted(hwmon.iterdir())
    except OSError:
        return None
    for sensor in sensors:
        try:
            name = (sensor / "name").read_text().strip()
        except OSError:
            continue
        labels = CPU_SENSORS.get(name)
        if labels is None:
            continue
        for wanted in labels:
            for number in range(1, 10):
                value = sensor / f"temp{number}_input"
                label = sensor / f"temp{number}_label"
                try:
                    if wanted and (not label.exists() or label.read_text().strip() != wanted):
                        continue
                    return int(value.read_text().strip()) / 1000
                except (OSError, ValueError):
                    continue
    return None


def nvidia_line(line: str) -> tuple[int, Card] | None:
    """One line of nvidia-smi's report: "0, NVIDIA GeForce GTX 1660 SUPER, 7, 41"."""
    parts = [part.strip() for part in line.split(",")]
    if len(parts) != 4 or not parts[0].isdigit():
        return None

    def number(text: str) -> float | None:
        try:
            return float(text)
        except ValueError:
            return None  # "[N/A]"

    load = number(parts[2])
    name = parts[1].removeprefix("NVIDIA ").removeprefix("GeForce ")
    return int(parts[0]), Card(name, None if load is None else load / 100, number(parts[3]))


class CardWatch:
    """The NVIDIA cards, as one nvidia-smi reports them each second while it runs; nothing without one."""

    def __init__(self, spawn=None):
        self._own = spawn is None
        self._spawn = spawn or (lambda command: subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                                                 text=True))
        self.cards: dict[int, Card] = {}
        self._process = None

    def start(self) -> None:
        if self._own and shutil.which("nvidia-smi") is None:
            return  # no NVIDIA card here
        command = ["nvidia-smi", "--query-gpu=index,name,utilization.gpu,temperature.gpu",
                   "--format=csv,noheader,nounits", "-l", "1"]
        try:
            self._process = self._spawn(command)
        except OSError:
            return
        if self._process is not None:
            threading.Thread(target=self._read, args=(self._process,), name="instruments-cards", daemon=True).start()

    def _read(self, process) -> None:
        for line in process.stdout:
            if self._process is not process:
                return
            read = nvidia_line(line)
            if read is not None:
                self.cards[read[0]] = read[1]

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()


class ComputerWatch:
    """The computer's numbers, one look a second: the processor's load and the network's speed are told from the look
    before."""

    def __init__(self, proc: Path = Path("/proc"), hwmon: Path = Path("/sys/class/hwmon"), home: Path | None = None,
                 cards: CardWatch | None = None, clock=time.monotonic):
        self.proc = proc
        self.hwmon = hwmon
        self.home = home or Path.home()
        self.cards = cards or CardWatch()
        self.clock = clock
        self._cpu: tuple[int, int] | None = None
        self._net: tuple[int, int, float] | None = None
        self.downs: list[float] = []
        self.ups: list[float] = []

    def _read(self, name: str) -> str:
        try:
            return (self.proc / name).read_text()
        except OSError:
            return ""

    def look(self) -> Computer:
        if sys.platform.startswith("win"):
            return self._look_windows()
        computer = Computer(threads=os.cpu_count() or 0)
        times = cpu_times(self._read("stat"))
        if times is not None and self._cpu is not None and times[1] > self._cpu[1]:
            computer.cpu = max(0.0, min(1.0, 1 - (times[0] - self._cpu[0]) / (times[1] - self._cpu[1])))
        self._cpu = times
        computer.cpu_temperature = cpu_temperature(self.hwmon)
        computer.cards = [self.cards.cards[index] for index in sorted(self.cards.cards)]
        computer.memory = memory(self._read("meminfo"))
        try:
            usage = shutil.disk_usage(self.home)
            computer.disk = (usage.used, usage.total)
        except OSError:
            pass
        moved = network_bytes(self._read("net/dev"))
        now = self.clock()
        if moved is not None and self._net is not None and now > self._net[2]:
            seconds = now - self._net[2]
            computer.down = max(0.0, (moved[0] - self._net[0]) / seconds)
            computer.up = max(0.0, (moved[1] - self._net[1]) / seconds)
            self.downs = (self.downs + [computer.down])[-NET_HISTORY:]
            self.ups = (self.ups + [computer.up])[-NET_HISTORY:]
        self._net = (moved[0], moved[1], now) if moved is not None else None
        computer.downs, computer.ups = list(self.downs), list(self.ups)
        uptime = self._read("uptime").split()
        try:
            computer.uptime = float(uptime[0]) if uptime else None
        except ValueError:
            pass
        return computer

    def _look_windows(self, psutil=None) -> Computer:
        """The same numbers from Windows' own counters (psutil, which comes with the console's sound on Windows)."""
        if psutil is None:
            import psutil  # noqa: PLC0415 — Windows only
        computer = Computer(threads=os.cpu_count() or 0)
        times = psutil.cpu_times()
        busy_and_all = (int(times.idle * 1000), int(sum(times) * 1000))
        if self._cpu is not None and busy_and_all[1] > self._cpu[1]:
            computer.cpu = max(0.0, min(1.0, 1 - (busy_and_all[0] - self._cpu[0]) / (busy_and_all[1] - self._cpu[1])))
        self._cpu = busy_and_all
        computer.cards = [self.cards.cards[index] for index in sorted(self.cards.cards)]
        held = psutil.virtual_memory()
        computer.memory = (held.total - held.available, held.total)
        try:
            usage = shutil.disk_usage(self.home)
            computer.disk = (usage.used, usage.total)
        except OSError:
            pass
        counters = psutil.net_io_counters()
        now = self.clock()
        if self._net is not None and now > self._net[2]:
            seconds = now - self._net[2]
            computer.down = max(0.0, (counters.bytes_recv - self._net[0]) / seconds)
            computer.up = max(0.0, (counters.bytes_sent - self._net[1]) / seconds)
            self.downs = (self.downs + [computer.down])[-NET_HISTORY:]
            self.ups = (self.ups + [computer.up])[-NET_HISTORY:]
        self._net = (counters.bytes_recv, counters.bytes_sent, now)
        computer.downs, computer.ups = list(self.downs), list(self.ups)
        computer.uptime = max(0.0, time.time() - psutil.boot_time())
        return computer


# The network's services

def fetch_json(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with tls.urlopen(request, timeout=FETCH_SECONDS) as answer:
        return json.loads(answer.read().decode("utf-8"))


def weather(city: str, fetch=fetch_json, places: dict | None = None) -> Weather | None:
    """The weather now and the next three days in `city` (Open-Meteo); None when it cannot be told. `places` keeps the
    cities found, so a city is looked up once."""
    places = places if places is not None else {}
    place = places.get(city)
    if place is None:
        found = fetch("https://geocoding-api.open-meteo.com/v1/search?" +
                      urllib.parse.urlencode({"name": city, "count": 1, "format": "json"}))
        results = found.get("results") if isinstance(found, dict) else None
        if not results:
            return None
        place = places[city] = (results[0].get("name") or city, float(results[0]["latitude"]),
                                float(results[0]["longitude"]))
    name, latitude, longitude = place
    told = fetch("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": latitude, "longitude": longitude, "current": "temperature_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max", "timezone": "auto", "forecast_days": 4}))
    current, daily = told["current"], told["daily"]
    days = [(datetime.strptime(day, "%Y-%m-%d").strftime("%a"), float(high), int(code))
            for day, high, code in zip(daily["time"][1:], daily["temperature_2m_max"][1:], daily["weather_code"][1:])]
    return Weather(name, float(current["temperature_2m"]), int(current["weather_code"]),
                   float(current["wind_speed_10m"]), days)


def market(symbol: str, fetch=fetch_json) -> Market | None:
    """A symbol's price, its day's change and its last day hour by hour: Binance's public prices, MEXC's when Binance
    does not answer (its day's change comes as a share, not a percent: measured 2026-11-02)."""
    for host, interval, share in (("https://api.binance.com", "1h", False), ("https://api.mexc.com", "60m", True)):
        try:
            ticker = fetch(f"{host}/api/v3/ticker/24hr?symbol={urllib.parse.quote(symbol)}")
            candles = fetch(f"{host}/api/v3/klines?symbol={urllib.parse.quote(symbol)}&interval={interval}&limit=24")
            change = float(ticker["priceChangePercent"]) * (100 if share else 1)
            return Market(symbol, float(ticker["lastPrice"]), change, [float(candle[4]) for candle in candles])
        except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
            log.info("market: %s did not answer: %s", host, e)
    return None


# The music playing (Windows: its media sessions)

def windows_music(manager=None) -> Music | None:
    """What Windows says is playing: the session it shows as the current one (a browser's video, a music app)."""
    import asyncio  # noqa: PLC0415
    from datetime import datetime, timezone  # noqa: PLC0415

    async def read():
        if manager is None:
            from winrt.windows.media.control import (  # noqa: PLC0415 — Windows only
                GlobalSystemMediaTransportControlsSessionManager as Manager)
            sessions = await Manager.request_async()
        else:
            sessions = manager
        session = sessions.get_current_session()
        if session is None:
            return None
        properties = await session.try_get_media_properties_async()
        playing = int(session.get_playback_info().playback_status) == 4  # Playing
        timeline = session.get_timeline_properties()
        length = timeline.end_time.total_seconds() if timeline.end_time is not None else None
        position = timeline.position.total_seconds() if timeline.position is not None else None
        if playing and position is not None and timeline.last_updated_time is not None:
            updated = timeline.last_updated_time
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
            position += max(0.0, (datetime.now(timezone.utc) - updated).total_seconds())
        if length is not None and length <= 0:
            length, position = None, None
        return Music(str(properties.title or ""), str(properties.artist or properties.album_artist or ""),
                     min(position, length) if position is not None and length else position, length, playing)

    try:
        return asyncio.run(read())
    except Exception:  # noqa: BLE001 — no package, no session, or one that went: nothing shown
        log.debug("music: Windows did not say", exc_info=True)
        return None


# The music playing (Linux: MPRIS)

def music(bus) -> Music | None:
    """What a player on the session bus plays now: the one playing, else the first paused one."""
    if bus is None:
        return None
    try:
        names = [n for n in bus.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                     "ListNames", seconds=2)[0] if n.startswith("org.mpris.MediaPlayer2.")]
    except Exception:  # noqa: BLE001 — no bus, or one that does not answer: no music shown
        return None
    found = []
    for name in names:
        try:
            values = bus.call(name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties", "GetAll", "s",
                              ("org.mpris.MediaPlayer2.Player",), seconds=2)[0]
        except Exception:  # noqa: BLE001 — a player that refuses (a sandboxed one) is left out
            continue
        meta = values.get("Metadata") or {}
        title = meta.get("xesam:title") or ""
        if not title:
            continue
        artists = meta.get("xesam:artist") or []
        length = meta.get("mpris:length")
        position = values.get("Position")
        artist = ", ".join(str(a) for a in artists) if isinstance(artists, list) else str(artists)
        found.append(Music(str(title), artist,
                           position / 1e6 if isinstance(position, int) and position >= 0 else None,
                           length / 1e6 if isinstance(length, int) and length > 0 else None,
                           values.get("PlaybackStatus") == "Playing"))
    return next((m for m in found if m.playing), found[0] if found else None)


# What Claude is doing (the chat on air's record)

def _short(text: str, most: int = 48) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= most else text[: most - 1].rstrip() + "…"


def describe(name: str, data: dict) -> tuple[str, str, str]:
    """A tool Claude used, for people: its kind (read, edit, run, search, web, other), what it did, and what it is
    doing while it runs."""
    data = data if isinstance(data, dict) else {}
    base = Path(str(data.get("file_path") or data.get("notebook_path") or "")).name

    if name == "Read":
        return "read", f"Read {base}", f"Reading {base}"
    if name in ("Edit", "MultiEdit", "NotebookEdit"):
        return "edit", f"Edited {base}", f"Editing {base}"
    if name == "Write":
        return "edit", f"Wrote {base}", f"Writing {base}"
    if name == "Bash":
        words = _short(data.get("description") or (str(data.get("command") or "a command").split() or ["a command"])[0])
        return "run", words, words
    if name == "Grep":
        pattern = _short(data.get("pattern") or "", 28)
        return "search", f"Searched for “{pattern}”", f"Searching for “{pattern}”"
    if name == "Glob":
        pattern = _short(data.get("pattern") or "", 28)
        return "search", f"Looked for {pattern}", f"Looking for {pattern}"
    if name == "WebSearch":
        query = _short(data.get("query") or "", 28)
        return "web", f"Searched the web for “{query}”", f"Searching the web for “{query}”"
    if name == "WebFetch":
        host = urllib.parse.urlparse(str(data.get("url") or "")).netloc or "a web page"
        return "web", f"Read {host}", f"Reading {host}"
    if name in ("Agent", "Task"):
        words = _short(data.get("description") or "a task", 36)
        return "other", f"Helper: {words}", f"Helper: {words}"
    if name.startswith("mcp__"):
        tool = name.rsplit("__", 1)[-1].replace("_", " ")
        return "other", f"Used {tool}", f"Using {tool}"
    return "other", f"Used {name}", f"Using {name}"


QUIET_TOOLS = {"TodoWrite", "ToolSearch", "mcp__ccd_turn__update_plan", "mcp__ccd_turn__wrap_up"}
# What Claude Code writes as the person's message when they stop a turn (seen 2026-11-04 in this computer's records).
INTERRUPTED = "[Request interrupted by user"


def _apps_note_only(content) -> bool:
    """Whether a message on the person's side holds only the app's notes (<task-notification>, <system-reminder>…)."""
    if isinstance(content, list):
        content = "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return isinstance(content, str) and bool(content.strip()) and transcript.persons_words(content) is None


def _interrupted(content) -> bool:
    """Whether the person's message is the note of a turn they stopped."""
    if isinstance(content, str):
        return content.startswith(INTERRUPTED)
    return any(isinstance(b, dict) and b.get("type") == "text" and str(b.get("text") or "").startswith(INTERRUPTED)
               for b in content) if isinstance(content, list) else False


def _moment(value) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def activity(path: Path | None, tail: int = TAIL_BYTES) -> Activity | None:
    """What Claude does in the chat whose record is `path`: from the record's end, its last tools and its state. None
    when the record cannot be read, or its end holds no message whole (one line longer than `tail`: a big picture). A
    turn the person stopped (Esc, or the app's Stop) waits for them."""
    if path is None:
        return None
    try:
        with open(path, "rb") as file:
            file.seek(0, os.SEEK_END)
            size = file.tell()
            file.seek(max(0, size - tail))
            raw = file.read()
    except OSError:
        return None
    lines = raw.split(b"\n")
    if size > tail:
        lines = lines[1:]  # the first may be cut
    tools: list[tuple[str, str, str, str, float]] = []  # id, kind, past, present, when
    done: set[str] = set()
    state = "waiting"
    seen = False
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("isSidechain") or entry.get("type") not in ("assistant", "user"):
            continue
        seen = True
        message = entry.get("message") or {}
        content = message.get("content")
        when = _moment(entry.get("timestamp"))
        if entry["type"] == "user":
            blocks = content if isinstance(content, list) else []
            results = [b.get("tool_use_id") for b in blocks if isinstance(b, dict) and b.get("type") == "tool_result"]
            done.update(results)
            if not results and _apps_note_only(content):
                # The app's own note, not the person's words: after a restart the app wrote one (a background task's
                # news) and no turn followed, and the chat said Thinking for good (2026-11-07). A turn it does start
                # shows by Claude's own entries.
                continue
            # The person wrote, or a tool answered: Claude goes on. Unless the person stopped it.
            state = "waiting" if _interrupted(content) else "thinking"
            continue
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                if block.get("name") in QUIET_TOOLS:
                    continue
                kind, past, present = describe(str(block.get("name")), block.get("input"))
                tools.append((str(block.get("id")), kind, past, present, when))
                state = "working"
            elif block.get("type") == "text" and message.get("stop_reason") == "end_turn":
                state = "waiting"
            elif block.get("type") in ("text", "thinking"):
                state = "thinking"
    if not seen:
        return None
    now = running = None
    if state == "working":
        running = next((t for t in reversed(tools) if t[0] not in done), None)
        if running is not None:
            now = running[3]
        else:
            state = "thinking"
    recent = [(kind, past, when) for tool_id, kind, past, _, when in reversed(tools)
              if running is None or tool_id != running[0]][:RECENT]  # the one running is said apart
    return Activity(state, now, recent)


# Gathering

class Gatherer:
    """Gathers what the instruments switched on show, on two threads (the network's services apart, so a slow answer
    never holds the computer's numbers back) while started. `claude()`: the record of the chat on air (a Path), or
    None; `routines()`: the Claude app's routines as last read (routines.RoutineWatch.latest). readings() gives the
    latest."""

    def __init__(self, settings: dict, claude=lambda: None, fetch=fetch_json, bus_factory=None,
                 computer: ComputerWatch | None = None, clock=time.monotonic, routines=lambda: None):
        self.wanted = shown(settings)
        self.city = chosen_city(settings)
        self.symbol = chosen_symbol(settings)
        self.claude = claude
        self.routines = routines
        self.fetch = fetch
        self.bus_factory = bus_factory
        self.computer = computer or ComputerWatch()
        self.clock = clock
        self._readings = Readings()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._places: dict = {}

    def start(self) -> None:
        if self._threads:
            return
        self._stop.clear()
        if "computer" in self.wanted:
            self.computer.cards.start()
        for target, name in ((self._near, "instruments"), (self._far, "instruments-net")):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        self.computer.cards.stop()
        self._threads = []

    def readings(self) -> Readings:
        with self._lock:
            return self._readings

    def _set(self, **changes) -> None:
        with self._lock:
            values = dict(self._readings.__dict__)
            values.update(changes)
            self._readings = Readings(**values)

    def _near(self) -> None:
        """The computer, Claude and the routines each second, the music every two."""
        bus = None
        last_music = -MUSIC_SECONDS
        while not self._stop.is_set():
            started = self.clock()
            try:
                changes = {}
                if "computer" in self.wanted:
                    changes["computer"] = self.computer.look()
                if "claude" in self.wanted:
                    changes["activity"] = activity(self.claude())
                if "routines" in self.wanted:
                    changes["routines"] = self.routines()
                if "music" in self.wanted and started - last_music >= MUSIC_SECONDS:
                    last_music = started
                    if bus is None and self.bus_factory is not None:
                        try:
                            bus = self.bus_factory()
                        except Exception:  # noqa: BLE001 — no session bus: no music shown
                            self.wanted.discard("music")
                    changes["music"] = windows_music() if sys.platform.startswith("win") else music(bus)
                self._set(**changes)
            except Exception:  # noqa: BLE001 — one bad look never ends the instruments
                log.warning("instruments: a look failed", exc_info=True)
            self._stop.wait(max(0.1, COMPUTER_SECONDS - (self.clock() - started)))
        if bus is not None:
            try:
                bus.close()
            except Exception:  # noqa: BLE001
                pass

    def _far(self) -> None:
        """The market and the weather, at their own slow pace."""
        next_market = next_weather = 0.0
        while not self._stop.is_set():
            now = self.clock()
            if "market" in self.wanted and now >= next_market:
                next_market = now + MARKET_SECONDS
                self._set(market=market(self.symbol, self.fetch))
            if "clock" in self.wanted and self.city and now >= next_weather:
                next_weather = now + WEATHER_SECONDS
                try:
                    self._set(weather=weather(self.city, self.fetch, self._places))
                except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
                    next_weather = now + 60  # tried again sooner
                    log.info("weather: no answer for %s: %s", self.city, e)
            self._stop.wait(1.0)
