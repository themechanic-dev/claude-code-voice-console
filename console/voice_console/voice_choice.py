"""Claude's voice as the person chooses it, in Settings and in the welcome: the language its sentences are read in and
a male or female voice. Both are kept in mixer.json beside the voice's volume (mixer.py), where the mouth reads them
(voice/mouth.cjs): a change reaches the next sentence it prepares. Until the person chooses, the voice reads in the
dictation's language, the computer's own until that is chosen too (settle(), when the console starts). "Hear Claude"
plays one sentence in the voice chosen (voice/sample.cjs). No Qt here."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from voice_console.dictation import LANGUAGES
from voice_console.mixer import read_mixer, read_voice_percent, write_mixer

GENDERS = [("male", "Male"), ("female", "Female")]
DEFAULT_GENDER = "male"
VOICE_FOLDER = Path(__file__).resolve().parents[2] / "voice"  # the project's voice/, beside console/
# What "Hear Claude" says, in each language.
SAMPLES = {
    "el-GR": "Γεια σου, είμαι ο Claude. Έτσι ακούγεται η φωνή μου.",
    "en-US": "Hi, I'm Claude. This is how my voice sounds.",
    "en-GB": "Hello, I'm Claude. This is how my voice sounds.",
    "de-DE": "Hallo, ich bin Claude. So klingt meine Stimme.",
    "fr-FR": "Bonjour, je suis Claude. Voici comment sonne ma voix.",
    "es-ES": "Hola, soy Claude. Así suena mi voz.",
    "it-IT": "Ciao, sono Claude. Ecco come suona la mia voce.",
    "pt-PT": "Olá, sou o Claude. É assim que soa a minha voz.",
    "nl-NL": "Hallo, ik ben Claude. Zo klinkt mijn stem.",
    "pl-PL": "Cześć, jestem Claude. Tak brzmi mój głos.",
    "tr-TR": "Merhaba, ben Claude. Sesim böyle duyuluyor.",
    "ru-RU": "Привет, я Claude. Вот так звучит мой голос.",
}


def read_voice(folder: Path, fallback_language: str) -> tuple[str, str]:
    """The language and the gender of Claude's voice; `fallback_language` while none was chosen."""
    data = read_mixer(folder)
    language = data.get("voiceLanguage")
    gender = data.get("voiceGender")
    return (language if language in dict(LANGUAGES) else fallback_language,
            gender if gender in dict(GENDERS) else DEFAULT_GENDER)


def write_voice(folder: Path, language: str | None = None, gender: str | None = None) -> None:
    changes = {}
    if language in dict(LANGUAGES):
        changes["voiceLanguage"] = language
    if gender in dict(GENDERS):
        changes["voiceGender"] = gender
    if changes:
        write_mixer(folder, **changes)


def settle(folder: Path, fallback_language: str) -> None:
    """When the console starts: a voice never chosen is written as the dictation's language, so the mouth (which
    cannot read the console's settings) speaks that, not its own default."""
    if read_mixer(folder).get("voiceLanguage") not in dict(LANGUAGES):
        write_voice(folder, language=fallback_language)


def sample_command(language: str, gender: str, percent: int, voice_folder: Path = VOICE_FOLDER,
                   node: str | None = None) -> list[str] | None:
    """The command that says SAMPLES[language] once; None where it cannot run (no node, no voice folder)."""
    node = node or shutil.which("node")
    script = voice_folder / "sample.cjs"
    if node is None or not script.is_file() or language not in SAMPLES:
        return None
    return [node, str(script), language, gender, str(percent), SAMPLES[language]]


class Sampler:
    """Plays "Hear Claude": one sentence at a time, the one before stopped. `spawn(command)` starts it (a process with
    poll() and terminate())."""

    def __init__(self, folder: Path, spawn=None, voice_folder: Path = VOICE_FOLDER):
        self.folder = folder  # the bridge's state folder, where mixer.json is
        self.voice_folder = voice_folder
        self._spawn = spawn or (lambda command: subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                                                 stdout=subprocess.DEVNULL,
                                                                 stderr=subprocess.DEVNULL))
        self.process = None

    def available(self) -> bool:
        return sample_command("en-US", DEFAULT_GENDER, 100, self.voice_folder) is not None

    @property
    def playing(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def play(self, fallback_language: str) -> str | None:
        """Says the sample in the voice chosen, at its volume; what went wrong, or None."""
        self.stop()
        language, gender = read_voice(self.folder, fallback_language)
        command = sample_command(language, gender, read_voice_percent(self.folder), self.voice_folder)
        if command is None:
            return "Claude's voice cannot be played here."
        try:
            self.process = self._spawn(command)
        except OSError as e:
            return f"Claude's voice could not start: {e}"
        return None

    def stop(self) -> None:
        if self.playing:
            if sys.platform.startswith("win"):
                # Windows ends a program without the ones it started: the sample's player (player.ps1) goes with it.
                try:
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.process.pid)], capture_output=True,
                                   timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
                except (OSError, subprocess.SubprocessError):
                    pass
            self.process.terminate()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None
