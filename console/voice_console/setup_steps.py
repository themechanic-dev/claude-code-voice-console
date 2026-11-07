"""Setting Voice Console up on a computer: the parts that make all of it work, each looked at and put in place from one
window (setup_window.py), the first time the console opens and from ☰ → Set up… afterwards. Every part is ticked to
begin with: install everything (recommended), the person's wish (2026-11-04); a part left unticked is not put in
place, and can be later from the same window. No Qt here.

The parts that need something outside the console:
- the voice bridge (probe/spokenly-bridge), named in Claude Code's settings (~/.claude/settings.json) as a plugin from a
  folder of this computer: the Claude app loads it into every chat at its next start;
- Claude's voice, which needs Node.js (Linux: the system's package; Windows: the copy the installer brings);
- the full screen's video in high definition, which needs GStreamer with an H.264 decoder: on Linux its packages, through
  the system's own password window (pkexec apt-get); on Windows GStreamer's own installer, downloaded, checked and run
  for this person alone (no administrator needed);
- the desk command and, on GNOME, the extension (windows_helper.py).
The others are the console's own switches (the dictation key, "Hey Jarvis", the phone link, starting at login), which
the window sets through the console itself."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from voice_console import decoder, tls, windows_helper

DONE, MISSING, UNSUPPORTED = "done", "missing", "unsupported"
SETUP_FILE = "setup.json"  # in the console's settings folder: {"seen": true} once the setup window was gone through
SETTINGS_COPY = ".before-voice-console"  # Claude Code's settings as they were, kept once beside them

GSTREAMER_FIRST_LOOK = 900  # seconds for GStreamer's first look over its plugins after it is installed (install_video)
GSTREAMER_URL = "https://gstreamer.freedesktop.org/data/pkg/windows/1.28.2/msvc/gstreamer-1.0-msvc-x86_64-1.28.2.exe"
GSTREAMER_SHA256 = "6dd72c370efa0dc4e1098940da36a4d591fd687579faf77a3c055d3aa30e6752"  # measured 2026-11-03 and -04
# Inno Setup's own switches: no windows, no questions, no restart; for this person alone, in their own programs folder
# (decoder.tool looks there), so no administrator's password is asked.
GSTREAMER_SWITCHES = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/CURRENTUSER"]
LINUX_VIDEO_PACKAGES = ["gstreamer1.0-tools", "gstreamer1.0-plugins-good", "gstreamer1.0-plugins-bad",
                        "gstreamer1.0-libav"]
LINUX_VOICE_PACKAGES = ["nodejs"]
# Decoders GStreamer turns the video's H.264 into pictures with: NVIDIA's, the processor's (libav), VA-API's, Windows'.
H264_DECODERS = ("nvh264dec", "avdec_h264", "vah264dec", "d3d11h264dec", "d3d12h264dec", "openh264dec")
CHUNK = 1 << 20
DOWNLOAD_TRIES, DOWNLOAD_WAIT = 6, 3  # a broken download goes on from where it stopped, so often, after so many seconds


@dataclass(frozen=True)
class State:
    status: str  # DONE, MISSING or UNSUPPORTED
    words: str  # for people: what is there, or what is missing


# Where things are


def app_root() -> Path:
    """The folder Voice Console is in: an installed copy's, or this repository's (the console's package is in
    <root>/console/voice_console, the voice in <root>/voice, the bridge in <root>/probe/spokenly-bridge)."""
    return Path(__file__).resolve().parents[2]


def bridge_folder(root: Path | None = None) -> Path:
    return (root if root is not None else app_root()) / "probe" / "spokenly-bridge"


def claude_settings_file(env=os.environ) -> Path:
    """Claude Code's settings, as the Claude app's own Claude Code reads them: CLAUDE_CONFIG_DIR, else ~/.claude."""
    configured = env.get("CLAUDE_CONFIG_DIR")
    return (Path(configured) if configured else Path.home() / ".claude") / "settings.json"


def seen(folder: Path) -> bool:
    try:
        return json.loads((folder / SETUP_FILE).read_text(encoding="utf-8")).get("seen") is True
    except (OSError, ValueError, AttributeError):
        return False


def mark_seen(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{SETUP_FILE}.tmp"
    temporary.write_text(json.dumps({"seen": True}), encoding="utf-8")
    temporary.replace(folder / SETUP_FILE)


# The voice bridge


def bridge_names(folder: Path) -> tuple[str, str]:
    """The bridge's marketplace and plugin, by the names its own folder gives them."""
    data = json.loads((folder / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    return data["name"], data["plugins"][0]["name"]


def _same(path, folder: Path) -> bool:
    if not isinstance(path, str) or not path:
        return False
    return os.path.normcase(os.path.realpath(path)) == os.path.normcase(os.path.realpath(folder))


def _read_settings(file: Path) -> dict:
    """Claude Code's settings; none yet is an empty set. ValueError when they cannot be read (never written over)."""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise ValueError(str(error)) from None
    if not isinstance(data, dict):
        raise ValueError("not a set of settings")
    return data


def bridge_state(folder: Path | None = None, settings: Path | None = None) -> State:
    folder = folder if folder is not None else bridge_folder()
    settings = settings if settings is not None else claude_settings_file()
    try:
        market, plugin = bridge_names(folder)
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return State(UNSUPPORTED, "This copy of Voice Console has no voice bridge.")
    try:
        data = _read_settings(settings)
    except ValueError:
        return State(MISSING, "Claude Code's settings could not be read.")
    markets = data.get("extraKnownMarketplaces") if isinstance(data.get("extraKnownMarketplaces"), dict) else {}
    source = (markets.get(market) or {}).get("source") if isinstance(markets.get(market), dict) else None
    plugins = data.get("enabledPlugins") if isinstance(data.get("enabledPlugins"), dict) else {}
    if (isinstance(source, dict) and source.get("source") == "directory" and _same(source.get("path"), folder)
            and plugins.get(f"{plugin}@{market}") is True):
        return State(DONE, "In the Claude app's settings: every chat hears you and speaks.")
    return State(MISSING, "Not in the Claude app's settings yet: chats would not hear you or speak.")


def install_bridge(folder: Path | None = None, settings: Path | None = None) -> str | None:
    """Names the bridge in Claude Code's settings, all the others kept as they are (a copy of them as they were is
    kept once beside them). The Claude app loads it at its next start. A problem, or None."""
    folder = folder if folder is not None else bridge_folder()
    settings = settings if settings is not None else claude_settings_file()
    try:
        market, plugin = bridge_names(folder)
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return "This copy of Voice Console has no voice bridge."
    try:
        data = _read_settings(settings)
    except ValueError as error:
        return f"Claude Code's settings could not be read ({error}); they were left as they are."
    markets = data.get("extraKnownMarketplaces")
    data["extraKnownMarketplaces"] = markets = markets if isinstance(markets, dict) else {}
    markets[market] = {"source": {"source": "directory", "path": str(folder)}}
    plugins = data.get("enabledPlugins")
    data["enabledPlugins"] = plugins = plugins if isinstance(plugins, dict) else {}
    plugins[f"{plugin}@{market}"] = True
    try:
        settings.parent.mkdir(parents=True, exist_ok=True)
        copy = settings.with_name(settings.name + SETTINGS_COPY)
        if settings.exists() and not copy.exists():
            shutil.copy2(settings, copy)
        temporary = settings.with_name(f".{settings.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, settings)
    except OSError as error:
        return f"Claude Code's settings could not be written: {error.strerror or error}"
    return None


# Claude's voice: Node.js


def node_path(env=os.environ, platform: str = sys.platform, root: Path | None = None) -> str | None:
    """The node Claude's voice runs with: on the PATH; on Windows also the copy the installer brings, or where Node's own
    installer puts it."""
    found = shutil.which("node")
    if found:
        return found
    if platform.startswith("win"):
        for candidate in ((root if root is not None else app_root()) / "node" / "node.exe",
                          Path(env.get("ProgramFiles") or "C:/Program Files") / "nodejs" / "node.exe"):
            if candidate.is_file():
                return str(candidate)
    return None


def voice_state(find=node_path) -> State:
    if find() is not None:
        return State(DONE, "Node.js is here: Claude speaks.")
    return State(MISSING, "Claude's voice needs Node.js.")


def install_voice(platform: str = sys.platform, run=subprocess.run) -> str | None:
    if platform.startswith("linux"):
        return apt_install(LINUX_VOICE_PACKAGES, run=run)
    return "Install Node.js (its LTS) from nodejs.org, then open this window again."


# The full screen's video in high definition: GStreamer


def video_state(available=decoder.available, has=decoder.has_element) -> State:
    if not available():
        return State(MISSING, "GStreamer is not here: the full screen plays a lighter copy of the video.")
    if not has("h264parse") or not any(has(name) for name in H264_DECODERS):
        return State(MISSING, "GStreamer has no H.264 decoder: the full screen plays a lighter copy of the video.")
    return State(DONE, "GStreamer plays the full screen's video in high definition.")


def install_video(progress=lambda words: None, platform: str = sys.platform, run=subprocess.run,
                  fetch=tls.urlopen, folder: Path | None = None, look=decoder.has_element) -> str | None:
    if platform.startswith("linux"):
        progress("Your system asks for your password to install GStreamer's packages…")
        return apt_install(LINUX_VIDEO_PACKAGES, run=run)
    if not platform.startswith("win"):
        return "Install GStreamer from gstreamer.freedesktop.org."
    work = Path(tempfile.mkdtemp(prefix="voice-console-", dir=folder))
    installer = work / Path(GSTREAMER_URL).name
    try:
        problem = download(GSTREAMER_URL, installer, GSTREAMER_SHA256, progress, fetch)
        if problem:
            return problem
        progress("Installing GStreamer… (a minute or two)")
        try:
            done = run([str(installer), *GSTREAMER_SWITCHES], capture_output=True, timeout=1800)
        except (OSError, subprocess.SubprocessError) as error:
            return f"GStreamer's installer could not run: {error}"
        if done.returncode != 0:
            return f"GStreamer's installer stopped (code {done.returncode})."
        # Its first look over its plugins, done here and not by the window's check (10 s) or the full screen's start:
        # on a clean Windows it took over two minutes, every plugin checked by Defender (measured 2026-11-04).
        progress("GStreamer looks over its plugins for the first time… (a few minutes)")
        look("h264parse", timeout=GSTREAMER_FIRST_LOOK)
        return None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def download(url: str, path: Path, sha256: str, progress=lambda words: None,
             fetch=tls.urlopen, wait=time.sleep) -> str | None:
    """Downloads `url` to `path`, saying how far it got, and keeps it only when it is the file expected. A connection
    that breaks goes on from where it stopped: with an error, or without a word, as a server that closes early leaves
    urllib's read (a clean Windows got a short file and called it the wrong one, 2026-11-05)."""
    digest = hashlib.sha256()
    got, total, said = 0, 0, -1
    problem = None
    try:
        file = open(path, "wb")
    except OSError as error:
        return f"GStreamer could not be downloaded: {error}"
    with file:
        for attempt in range(DOWNLOAD_TRIES):
            if attempt:
                wait(DOWNLOAD_WAIT)
            problem = None
            try:
                target = urllib.request.Request(url, headers={"Range": f"bytes={got}-"}) if got else url
                with fetch(target, timeout=60) as answer:
                    if got and getattr(answer, "status", 206) != 206:  # it does not go on: from the beginning
                        file.seek(0)
                        file.truncate()
                        digest, got = hashlib.sha256(), 0
                    total = total or int(answer.headers.get("Content-Length") or 0)
                    while chunk := answer.read(CHUNK):
                        file.write(chunk)
                        digest.update(chunk)
                        got += len(chunk)
                        percent = got * 100 // total if total else -1
                        if percent != said:
                            said = percent
                            progress(f"Downloading GStreamer… {percent} %" if total else
                                     f"Downloading GStreamer… {got >> 20} MB")
            except (OSError, http.client.HTTPException) as error:
                problem = getattr(error, "reason", None) or error
            if problem is None and got >= total:
                break
    if got == 0 and problem is not None:
        path.unlink(missing_ok=True)
        return f"GStreamer could not be downloaded: {problem}"
    if got < total:
        path.unlink(missing_ok=True)
        return (f"GStreamer's download kept breaking, at {got * 100 // total} % in the end"
                f"{f' ({problem})' if problem else ''}; press Install again.")
    if problem is not None:  # no size was told: what came cannot be taken as whole
        path.unlink(missing_ok=True)
        return f"GStreamer could not be downloaded: {problem}"
    if digest.hexdigest() != sha256:
        path.unlink(missing_ok=True)
        return "GStreamer's download was not the file expected; nothing was installed."
    return None


# The desk command, and on GNOME the extension


def desk_state(supported=windows_helper.supported, state=windows_helper.state,
               launcher=windows_helper.default_launcher) -> State:
    if not supported():
        return State(UNSUPPORTED, "Not on this desktop (it needs GNOME on Linux, or Windows).")
    command = launcher()
    if command is None or not command.is_file():
        return State(MISSING, "Claude cannot open or move this desktop's apps and windows yet (no desk command).")
    now = state()
    if now == windows_helper.RUNNING:
        return State(DONE, "Claude can open, move and close this desktop's apps and windows.")
    if now == windows_helper.WAITING:
        return State(DONE, "In place: it starts at your next login.")
    return State(MISSING, "Claude cannot open or move this desktop's apps and windows yet.")


# On Linux: the system's packages, through its own password window


def apt_install(packages: list[str], run=subprocess.run) -> str | None:
    """Installs Debian or Ubuntu packages, the system asking for the person's password in its own window (pkexec). The
    package lists are refreshed only when a package is not found."""
    if shutil.which("apt-get") is None and run is subprocess.run:
        return "Install these with your system's package manager: " + ", ".join(packages) + "."
    names = " ".join(packages)
    script = (f"export DEBIAN_FRONTEND=noninteractive; apt-get install -y {names} || "
              f"(apt-get update && apt-get install -y {names})")
    try:
        done = run(["pkexec", "sh", "-c", script], capture_output=True, text=True, timeout=1800)
    except (OSError, subprocess.SubprocessError) as error:
        return f"The packages could not be installed: {error}"
    if done.returncode in (126, 127):
        return "The password was not given: nothing was installed."
    if done.returncode != 0:
        last = (done.stderr or done.stdout or "").strip().splitlines()[-1:] or [""]
        return f"The packages could not be installed: {last[0]}"
    return None
