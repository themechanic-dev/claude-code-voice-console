"""Recording on Windows, where there is no PipeWire (pw-record). Run as a program of its own (command() gives it), it
records a microphone through PortAudio (the sounddevice package, which brings PortAudio with it on Windows) and
writes what it hears to its standard output as pw-record does on Linux: 16-bit samples, mono, at the rate asked. So
the wake word, the dictation and the microphone check read it the same way on every system. Windows' own shared-mode
audio (WASAPI) turns the microphone's rate and channels into those.

Also the microphones Windows has (levels.microphones on Windows), by the names Windows gives them, which a setting
keeps. Run by its file, not as part of the package: it needs nothing of the console's but this file."""

from __future__ import annotations

import argparse
import os
import sys

BLOCKS_A_SECOND = 50  # 20 ms at a time: what comes out comes out soon


def _sounddevice():
    import sounddevice  # noqa: PLC0415 — Windows only, and only where recording is asked for
    return sounddevice


def _wasapi(sd) -> int | None:
    """PortAudio's number for Windows' own audio (WASAPI): full names, and the rate turned for us."""
    for number, api in enumerate(sd.query_hostapis()):
        if "WASAPI" in api["name"]:
            return number
    return None


def _inputs(sd) -> list[tuple[str, int]]:
    api = _wasapi(sd)
    return [(device["name"], number) for number, device in enumerate(sd.query_devices())
            if device["max_input_channels"] > 0 and device["hostapi"] == api]


def microphones() -> list[str]:
    """The microphones' names, in Windows' order; none where PortAudio cannot be loaded."""
    try:
        return [name for name, _ in _inputs(_sounddevice())]
    except (ImportError, OSError):
        return []


def available() -> bool:
    return bool(microphones())


def command(target: str | None, rate: int) -> list[str]:
    """The program that records `target` (a microphone's name; None: Windows' default one) at `rate`."""
    return ([sys.executable, os.path.abspath(__file__), "--rate", str(rate)] +
            (["--device", target] if target else []))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Records a microphone to standard output (16-bit, mono).")
    parser.add_argument("--rate", type=int, default=16000)
    parser.add_argument("--device", help="the microphone's name; Windows' default one without it")
    args = parser.parse_args(argv)
    sd = _sounddevice()
    api = _wasapi(sd)
    device = next((number for name, number in _inputs(sd) if name == args.device), None)
    if device is None and api is not None:  # the default one, or the one asked for is not there
        device = sd.query_hostapis(api)["default_input_device"]
    settings = sd.WasapiSettings(auto_convert=True) if api is not None else None
    block = max(1, args.rate // BLOCKS_A_SECOND)
    out = sys.stdout.buffer
    with sd.RawInputStream(device=device, samplerate=args.rate, channels=1, dtype="int16", blocksize=block,
                           extra_settings=settings) as stream:
        while True:
            data, _ = stream.read(block)
            try:
                out.write(data)
                out.flush()
            except OSError:  # the reader went: the recording is over
                return 0


if __name__ == "__main__":
    sys.exit(main())
