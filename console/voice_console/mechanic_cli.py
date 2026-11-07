"""mechanic: Claude's hands on a friend's computer, through Claude Mechanic (mechanic.py).

    mechanic status | info | shot
    mechanic run 'COMMAND' [-t SECONDS] [--root]
    mechanic click X Y [--right | --middle] [--double]
    mechanic type 'TEXT' | keys 'KEYS'
    mechanic put LOCAL REMOTE | get REMOTE LOCAL
    mechanic end

Talks to the running Voice Console on its socket; the console passes it on, through the phone, to the helper on the
friend's computer. Standard library only: it runs from anywhere, with any Python 3.10 or newer."""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from pathlib import Path

SOCKET_NAME = "mechanic.sock"


def config_folder() -> Path:
    """The console's settings folder, as phone.py finds it."""
    if os.environ.get("VOICE_CONSOLE_CONFIG"):
        return Path(os.environ["VOICE_CONSOLE_CONFIG"])
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "voice-console"


def call(request: dict, seconds: float | None) -> dict:
    path = config_folder() / SOCKET_NAME
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.settimeout(10)
        connection.connect(str(path))
    except OSError:
        connection.close()
        return {"ok": False, "error": "Voice Console is not running, or its Phone switch is off: Claude Mechanic "
                                      "goes through the phone link."}
    with connection:
        connection.settimeout(seconds)
        connection.sendall((json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            piece = connection.recv(1 << 16)
            if not piece:
                break
            data += piece
    try:
        answer = json.loads(data)
    except ValueError:
        return {"ok": False, "error": "The console closed the connection without an answer."}
    return answer if isinstance(answer, dict) else {"ok": False, "error": "The console's answer was not understood."}


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="mechanic", description="Claude Mechanic: work on the friend's computer.")
    commands = top.add_subparsers(dest="op", required=True)
    commands.add_parser("status", help="whether a computer is connected, and which")
    commands.add_parser("info", help="the computer: system, user, disks, network, internet")
    run = commands.add_parser("run", help="Windows: PowerShell, as administrator; Linux: bash, as the person")
    run.add_argument("command")
    run.add_argument("--root", action="store_true", help="Linux: as root, if the friend gave the password")
    run.add_argument("-t", "--timeout", type=int, default=120, help="seconds before it is stopped (120)")
    commands.add_parser("shot", help="a screenshot, saved in the visit's folder")
    click = commands.add_parser("click", help="click at a point of the screenshot")
    click.add_argument("x", type=int)
    click.add_argument("y", type=int)
    which = click.add_mutually_exclusive_group()
    which.add_argument("--right", action="store_true")
    which.add_argument("--middle", action="store_true")
    click.add_argument("--double", action="store_true")
    typing = commands.add_parser("type", help="type text, any language")
    typing.add_argument("text")
    keys = commands.add_parser("keys", help="press keys, as Windows SendKeys writes them: {ENTER} ^c %%{F4}")
    keys.add_argument("keys")
    put = commands.add_parser("put", help="copy a file from here to there")
    put.add_argument("local")
    put.add_argument("remote")
    get = commands.add_parser("get", help="copy a file from there to here")
    get.add_argument("remote")
    get.add_argument("local")
    commands.add_parser("end", help="end the visit: the helper puts back what it changed and deletes itself")
    return top


def request_for(args) -> tuple[dict, float | None]:
    """The request, and how long to wait for its answer (a question on the phone may come first: two minutes)."""
    asking = 180
    if args.op == "run":
        root = {"root": True} if args.root else {}
        return {"op": "run", "command": args.command, "timeout": args.timeout, **root}, args.timeout + 60 + asking
    if args.op == "click":
        button = "right" if args.right else "middle" if args.middle else "left"
        return {"op": "click", "x": args.x, "y": args.y, "button": button, "double": args.double}, 60 + asking
    if args.op == "type":
        return {"op": "type", "text": args.text}, 120 + asking
    if args.op == "keys":
        return {"op": "keys", "keys": args.keys}, 60 + asking
    if args.op == "put":
        return {"op": "put", "local": str(Path(args.local).resolve()), "remote": args.remote}, None
    if args.op == "get":
        local = Path(args.local)
        if local.is_dir():
            local = local / Path(args.remote.replace("\\", "/")).name
        return {"op": "get", "remote": args.remote, "local": str(local.resolve())}, None
    return {"op": args.op}, 120 + asking


def show(op: str, answer: dict) -> int:
    if not answer.get("ok"):
        print(f"mechanic: {answer.get('error') or 'it did not work.'}", file=sys.stderr)
        return 1
    if op == "status":
        if not answer.get("connected"):
            phones = answer.get("phones")
            print("No computer is connected." + ("" if phones else " No phone is connected to the console either."))
        else:
            print(f"Connected: {answer.get('computer')} — {answer.get('system')}, user {answer.get('user')}, "
                  f"administrator: {'yes' if answer.get('admin') else 'no'}, its own internet: "
                  f"{'yes' if answer.get('internet') else 'no'}")
            print(f"Visit notes: {answer.get('visit')}")
        if answer.get("askEach"):
            print("Each command waits for the person's yes on the phone.")
    elif op == "info":
        info = {k: v for k, v in answer.items() if k not in ("ok", "id")}
        print(json.dumps(info, ensure_ascii=False, indent=2))
    elif op == "run":
        output, errors = answer.get("output") or "", answer.get("errors") or ""
        if output:
            sys.stdout.write(output if output.endswith("\n") else output + "\n")
        if errors:
            sys.stderr.write(errors if errors.endswith("\n") else errors + "\n")
        if answer.get("timedOut"):
            print("mechanic: stopped, it took longer than its time.", file=sys.stderr)
        code = answer.get("exit")
        return code if isinstance(code, int) and 0 <= code < 256 else 1
    elif op == "shot":
        print(f"{answer.get('path')}  ({answer.get('width')}×{answer.get('height')}; click takes its pixels)")
    elif op in ("put", "get"):
        print(f"{answer.get('bytes')} bytes → {answer.get('path')}")
    elif op == "end":
        print("The visit ended.")
    else:
        print("Done.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    request, seconds = request_for(args)
    try:
        answer = call(request, seconds)
    except TimeoutError:
        answer = {"ok": False, "error": "No answer in time. Look with `mechanic status`."}
    except OSError as error:
        answer = {"ok": False, "error": f"The connection to the console broke: {error}"}
    return show(args.op, answer)


if __name__ == "__main__":
    sys.exit(main())
