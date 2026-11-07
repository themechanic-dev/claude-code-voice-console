"""A chat's conversation, as the phone and the console show it: what the person said and what Claude answered in words,
with the pictures and files between them: the ones Claude sent the person (its SendUserFile tool), the pictures the
person pasted, and the files the person sent from the console or the phone (named at the end of the message,
received.py), and the pictures Claude looked at (the screenshots it took, the picture files it read), on its side.
Read from the transcript Claude Code keeps of every chat, <Claude's folder>/projects/<folder>/<session id>.jsonl, one
JSON line per event. Claude's thinking, its other tools and their words, and what the app adds on its own (reminders,
commands, the notes it puts in front of what the person wrote) are left out.

Claude's questions with choices are kept, with their choices, for the console to show as buttons: those it asks with its
AskUserQuestion tool, and the question with buttons that ends a turn in the desktop app (its wrap_up tool). The answer
the person picked in the app comes as theirs. No Qt here.

Transcripts grow to hundreds of megabytes, nearly all of it tools' output, so only their end is read: back from the
end until LAST messages are found or MAX_BACK bytes were read; after that, only what was added."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import mimetypes
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from voice_console.received import split_attached

LAST = 40  # messages shown when a chat is opened
CHUNK = 1 << 20  # read back from the end this much at a time
MAX_BACK = 64 << 20  # and no further than this: a chat of tools only shows what it found
MAX_TEXT = 20_000  # characters of one message, past which it is cut
SESSION_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
ADDED = re.compile(r"^\s*<([a-z][a-z0-9-]*)[\s>]")  # <system-reminder>, <command-name>, <task-notification>…
# One such note whole, from its start to its end. The app puts notes of its own in front of what the person wrote (a
# <system-reminder> naming the linked sessions, 2026-11-04: "Ναι, και επανεκκίνηση" behind one was left out, and the
# question it answered stayed open on the full screen); the words after them are the person's.
ADDED_NOTE = re.compile(r"^\s*<([a-z][a-z0-9-]*)[\s>][\s\S]*?</\1>")
SAID = re.compile(rb'"type"\s*:\s*"(?:user|assistant)"')
PICTURE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
                 ".webp": "image/webp", ".bmp": "image/bmp"}
MAX_FILES = 20  # files of one message, past which the rest are left out
ASK_TOOL = "AskUserQuestion"
WRAP_UP_TOOL = "mcp__ccd_turn__wrap_up"  # the desktop app's end of a turn: a recap, and a question with buttons
MAX_CHOICES = 8  # choices of one question, past which the rest are left out


def claude_folder() -> Path:
    """Claude Code's own folder: CLAUDE_CONFIG_DIR when set, else ~/.claude."""
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(configured) if configured else Path.home() / ".claude"


def find(session_id: str | None, root: Path | None = None) -> Path | None:
    """The transcript of the chat the bridge knows by `session_id`, or None when there is none."""
    if not session_id or not SESSION_ID.match(session_id):
        return None
    projects = (root if root is not None else claude_folder()) / "projects"
    try:
        folders = [entry.path for entry in os.scandir(projects) if entry.is_dir()]
    except OSError:
        return None
    for folder in folders:
        path = Path(folder) / f"{session_id}.jsonl"
        if path.is_file():
            return path
    return None


@dataclass(frozen=True)
class Attachment:
    """A file Claude sent the person or the person sent Claude, or a picture the person pasted. A file is read from
    where it is on this computer when it is shown (it may be gone by then); a pasted picture is in the transcript
    itself."""
    id: str  # what a phone asks for it by
    name: str
    picture: bool  # shown as a picture; else as a card with the file's name
    path: str | None = None
    data: bytes | None = field(default=None, repr=False)  # a pasted picture's own bytes
    media: str | None = None  # and its kind, as the transcript says (image/png…)

    @property
    def missing(self) -> bool:
        return self.data is None and (self.path is None or not os.path.isfile(self.path))

    def as_json(self) -> dict:
        return {"id": self.id, "name": self.name, "picture": self.picture, "missing": self.missing}

    def whole(self) -> tuple[str, str]:
        """The name and media type it is kept under elsewhere (the phone, Save as): a pasted picture, which has no
        file name, is named by its kind."""
        if self.data is not None:
            media = self.media or "image/png"
            return "Picture" + (mimetypes.guess_extension(media) or ""), media
        return self.name, mimetypes.guess_type(self.name)[0] or "application/octet-stream"


@dataclass(frozen=True)
class Choice:
    """A question of Claude's and what it offers to answer it with."""
    question: str
    options: tuple[str, ...]
    many: bool = False  # several may be picked

    def as_json(self) -> dict:
        return {"question": self.question, "options": list(self.options), "many": self.many}


@dataclass(frozen=True)
class Message:
    id: str
    who: str  # "you" or "claude"
    text: str
    at: float  # seconds since the epoch; 0 when not known
    attachments: tuple[Attachment, ...] = ()
    choices: tuple[Choice, ...] = ()  # Claude's questions in it, each with its choices

    def as_json(self) -> dict:
        """For the phone: the questions are in its text too, so an app that shows no buttons shows them; "words" is
        the message's own words, without them, for the app that shows each question over its buttons."""
        text = "\n\n".join(part for part in (self.text, *(c.question for c in self.choices)) if part)
        return {"id": self.id, "who": self.who, "text": text, "words": self.text, "at": self.at,
                "attachments": [a.as_json() for a in self.attachments],
                "choices": [c.as_json() for c in self.choices]}


def asked(name: str, given) -> list[Choice]:
    """The questions with choices in one of Claude's tool calls: AskUserQuestion's, or the question a turn's wrap-up
    asks with its reply buttons (an app action's button, a commit say, is the app's to do, not words to send)."""
    if not isinstance(given, dict):
        return []
    found: list[Choice] = []
    if name == ASK_TOOL:
        for question in given.get("questions") if isinstance(given.get("questions"), list) else []:
            if not isinstance(question, dict) or not isinstance(question.get("question"), str):
                continue
            options = question.get("options") if isinstance(question.get("options"), list) else []
            labels = tuple(o["label"].strip() for o in options
                           if isinstance(o, dict) and isinstance(o.get("label"), str) and o["label"].strip())
            if labels:
                found.append(Choice(question["question"].strip(), labels[:MAX_CHOICES],
                                    question.get("multiSelect") is True))
    elif name == WRAP_UP_TOOL and isinstance(given.get("ask"), str) and given["ask"].strip():
        actions = given.get("actions") if isinstance(given.get("actions"), list) else []
        labels = tuple(a["label"].strip() for a in actions if isinstance(a, dict) and not a.get("action")
                       and isinstance(a.get("label"), str) and a["label"].strip())
        if labels:
            found.append(Choice(given["ask"].strip(), labels[:MAX_CHOICES]))
    return found


def open_question(messages: list[Message]) -> Message | None:
    """The newest of Claude's questions with choices that the person has not answered yet: none once a message of
    theirs came after it (an answer, picked in the app or sent from the console)."""
    for message in reversed(messages):
        if message.who == "you":
            return None
        if message.choices:
            return message
    return None


def answer_text(choices: tuple[Choice, ...], picks: list[list[str]]) -> str:
    """The answer sent for the picks made, one list per question: the choices themselves for one question, else each
    question with its choices, a line each."""
    said = [", ".join(picked) for picked in picks]
    if len(choices) == 1:
        return said[0]
    return "\n".join(f"{choice.question} — {answer}" for choice, answer in zip(choices, said) if answer)


def answered(result) -> str:
    """The person's answer to Claude's questions, as they picked it in the app (AskUserQuestion's result): the
    choice, or for several questions each question with its choice; "" for any other tool's result."""
    answers = result.get("answers") if isinstance(result, dict) else None
    if not isinstance(answers, dict):
        return ""
    picked = [(str(q), a.strip()) for q, a in answers.items() if isinstance(a, str) and a.strip()]
    if len(picked) == 1:
        return picked[0][1]
    return "\n".join(f"{question} — {answer}" for question, answer in picked)


def parse(raw: bytes) -> Message | None:
    """One line of a transcript: a message of the person's or Claude's words, or None for anything else."""
    if not SAID.search(raw):
        return None  # most lines, and the longest, are neither: not parsed at all
    try:
        event = json.loads(raw)
    except ValueError:
        return None
    kind = event.get("type") if isinstance(event, dict) else None
    if kind not in ("user", "assistant") or event.get("isSidechain") or event.get("isMeta") \
            or event.get("isCompactSummary"):
        return None
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    uuid = str(event.get("uuid") or "")
    attachments: list[Attachment] = []
    choices: list[Choice] = []
    if isinstance(content, str):
        parts = [content]
    elif isinstance(content, list):
        blocks = [b for b in content if isinstance(b, dict)]
        if kind == "user" and any(b.get("type") == "tool_result" for b in blocks):
            # A tool's output, given back to Claude; the person's answer to its questions is theirs.
            answer = answered(event.get("toolUseResult"))
            if answer:
                return Message(id=uuid, who="you", text=answer[:MAX_TEXT], at=_moment(event.get("timestamp")))
            # The pictures Claude looked at (a screenshot, a picture file it read), shown on its side: the person sees
            # them in the Claude app, and asked to see them here too (2026-11-04).
            seen = [_pasted(picture, f"{uuid}-{number}") for number, picture in enumerate(_tool_pictures(blocks))]
            seen = [picture for picture in seen if picture is not None][:MAX_FILES]
            if not seen:
                return None
            return Message(id=uuid, who="claude", text="", at=_moment(event.get("timestamp")),
                           attachments=tuple(seen))
        parts = [b.get("text") for b in blocks if b.get("type") == "text" and isinstance(b.get("text"), str)]
        for block in blocks:
            if kind == "user" and block.get("type") == "image":
                pasted = _pasted(block, f"{uuid}-{len(attachments)}")
                if pasted is not None:
                    attachments.append(pasted)
            elif kind == "assistant" and block.get("type") == "tool_use" and block.get("name") == "SendUserFile":
                sent = block.get("input") if isinstance(block.get("input"), dict) else {}
                caption = sent.get("caption")
                if isinstance(caption, str):
                    parts.append(caption)
                files = sent.get("files") if isinstance(sent.get("files"), list) else []
                attachments += [_sent(path) for path in files[:MAX_FILES] if isinstance(path, str) and path]
            elif kind == "assistant" and block.get("type") == "tool_use":
                choices += asked(str(block.get("name") or ""), block.get("input"))
    else:
        return None
    text = "\n\n".join(p.strip() for p in parts if p and p.strip())
    if kind == "user" and text:
        words = persons_words(text)
        if words is None and not attachments:
            return None
        text = words or ""  # only the app's notes, with a picture the person pasted: the picture is theirs
    if kind == "user":
        text, sent = split_attached(text)
        attachments += [_sent(path) for path in sent[:MAX_FILES]]
    if not text and not attachments and not choices:
        return None
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "…"
    return Message(id=uuid, who="you" if kind == "user" else "claude", text=text, at=_moment(event.get("timestamp")),
                   attachments=tuple(attachments), choices=tuple(choices))


def _tool_pictures(blocks: list[dict]) -> list[dict]:
    """The pictures in tools' output, in order."""
    found = []
    for block in blocks:
        inner = block.get("content") if block.get("type") == "tool_result" else None
        found += [part for part in inner if isinstance(part, dict) and part.get("type") == "image"] \
            if isinstance(inner, list) else []
    return found


def persons_words(text: str) -> str | None:
    """What the person wrote in a message of theirs, without the notes the app put in front of it; None when the
    message is only the app's (reminders, commands, a note it did not close)."""
    rest = text
    while (note := ADDED_NOTE.match(rest)) is not None:
        rest = rest[note.end():]
    rest = rest.strip()
    if not rest or ADDED.match(rest):
        return None
    return rest


def _sent(path: str) -> Attachment:
    """A file Claude sent: named by where it is, so the same file has the same id wherever it is shown."""
    return Attachment(id="f" + hashlib.sha256(path.encode("utf-8")).hexdigest()[:24], name=Path(path).name,
                      picture=Path(path).suffix.lower() in PICTURE_TYPES, path=path)


def _pasted(block: dict, picture_id: str) -> Attachment | None:
    source = block.get("source") if isinstance(block.get("source"), dict) else {}
    if source.get("type") != "base64" or not isinstance(source.get("data"), str):
        return None
    try:
        data = base64.b64decode(source["data"], validate=True)
    except (binascii.Error, ValueError):
        return None
    kind = source.get("media_type") if isinstance(source.get("media_type"), str) else "image"
    return Attachment(id="p" + hashlib.sha256(picture_id.encode("utf-8")).hexdigest()[:24],
                      name=f"Picture ({kind.split('/')[-1]})", picture=True, data=data,
                      media=kind if kind.startswith("image/") else None)


def _moment(value) -> float:
    if not isinstance(value, str):
        return 0.0
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


class QuestionWatch:
    """The open question (open_question) of the chat whose transcript is at `path`, looked for again at each look():
    that chat's last messages once, then only what was added; another path starts over."""

    def __init__(self):
        self.path: Path | None = None
        self.followed: Transcript | None = None
        self.recent: list[Message] = []
        self.new_pictures: list[Attachment] = []  # the pictures that came since the look before, oldest first

    def look(self, path: Path | None) -> Message | None:
        """The open question; and in new_pictures, the pictures added since the look before (none at the first look
        of a chat: what it held already is not new)."""
        self.new_pictures = []
        if path != self.path:
            self.path, self.followed, self.recent = path, None, []
            if path is not None:
                try:
                    self.followed = Transcript(path)
                    self.recent = self.followed.last()
                except OSError:
                    self.followed = None
        elif self.followed is not None:
            added = self.followed.more()
            if added:
                self.recent = (self.recent + added)[-LAST:]
                self.new_pictures = [a for message in added for a in message.attachments if a.picture]
        return open_question(self.recent)


class Transcript:
    """One chat's transcript, followed: last() once, then more() for what was added since."""

    def __init__(self, path: Path):
        self.path = path
        self.offset = 0  # where the lines not read yet begin: after the last whole line read

    def last(self, count: int = LAST) -> list[Message]:
        """The last `count` messages, oldest first. A line still being written is left for more()."""
        found: list[Message] = []
        with open(self.path, "rb") as file:
            size = file.seek(0, os.SEEK_END)
            end = self._whole_lines_end(file, size)
            self.offset = end
            position, carry = end, b""
            while position > 0 and len(found) < count and end - position < MAX_BACK:
                start = max(0, position - CHUNK)
                file.seek(start)
                data = file.read(position - start) + carry
                position = start
                lines = data.split(b"\n")
                carry = lines.pop(0) if position > 0 else b""  # the start of a line that begins further back
                for raw in reversed(lines):
                    message = parse(raw)
                    if message is not None:
                        found.append(message)
                        if len(found) == count:
                            break
        return found[::-1]

    def more(self) -> list[Message]:
        """What was added since the last look, in order: whole lines only."""
        try:
            with open(self.path, "rb") as file:
                size = file.seek(0, os.SEEK_END)
                if size < self.offset:  # shorter than before: not the same file any more
                    self.offset = self._whole_lines_end(file, size)
                    return []
                if size == self.offset:
                    return []
                file.seek(self.offset)
                data = file.read(size - self.offset)
        except OSError:
            return []
        whole = data.rfind(b"\n") + 1
        if whole == 0:
            return []  # one line, still being written
        self.offset += whole
        return [m for m in (parse(raw) for raw in data[:whole].split(b"\n")) if m is not None]

    @staticmethod
    def _whole_lines_end(file, size: int) -> int:
        """Where the last whole line ends: a line the writer has not finished yet is not read."""
        position = size
        while position > 0:
            start = max(0, position - CHUNK)
            file.seek(start)
            data = file.read(position - start)
            newline = data.rfind(b"\n")
            if newline >= 0:
                return start + newline + 1
            position = start
        return 0
