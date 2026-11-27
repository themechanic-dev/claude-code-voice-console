# Voice Console for Claude Code

**Talk to Claude out loud and hear it answer, at your computer or on your phone, wherever you go.**

Voice Console is a free, open-source desktop app for Linux and Windows, with an Android app beside it. It works with
Claude Code, in the Claude desktop app or in a terminal. You talk, and your words go to the chat you choose. Claude answers out loud, its words move across
the screen, and a bar shows the voice you hear: blue is you, green is Claude. It looks the same on Linux and Windows,
in light and dark.

<p align="center">
  <img src="docs/images/diagram.webp" alt="A diagram with Claude in the middle, the voice bridge and the console around it, and cards for everything Voice Console adds">
  <br>
  <em>Claude in the middle, and all that Voice Console adds around it.</em>
</p>

| At your desk | Anywhere | At a friend's |
|:---:|:---:|:---:|
| ![A man talks to his computer, with the Voice Console full screen on the monitor](docs/images/at-your-desk.webp) | ![A man in the street, wearing an earbud and holding his phone](docs/images/anywhere.webp) | ![Two men at a table, a phone connected to a laptop with a USB cable](docs/images/at-a-friends.webp) |
| Talk with your hands free. | Go on from your phone. | Claude fixes a friend's computer, through your phone. |

## What it does

### Talk

- **A key of your own** — hold it while you talk, or press it once and talk. Your words are written out in the language
  you choose, from twelve.
- **A wake word** — say "Hey Jarvis", wait for the beep, and talk. You can listen on one microphone and talk on another.
- **Spokenly** — if you already use it, it works beside these.
- **On the phone** — the phone's own speech recognition. Your words wait for you to read and correct them, and nothing
  goes until you press Send.

### Hear

- Claude's answers are read aloud, in the language you pick, with a male or a female voice.
- The voice comes from where you last spoke: the computer's speakers, or the phone.
- A mixer with Claude's voice on its own slider. Other sounds step down while Claude speaks, fall silent while you
  dictate, and come back by themselves.
- Live graphs of your voice and Claude's. Levels only: no sound is kept.

### Every chat

- One chat is **on air**: the one you talk to, and the one that answers out loud. Open a chat, write to it or talk to
  it, and the air moves there.
- All your chats, by project, running or not, in the Claude app or in a terminal.
- What Claude is doing, live: **Thinking…**, **Working** and the tool it uses, **Waiting for you**.
- The Claude app's routines: when each one runs next, and whether it runs now, waits, is off or is in trouble. A click
  opens its last run.
- After a restart, the console can start by itself and open the last chat again.

### Conversation window

- The words alone, without the output of Claude's tools.
- Claude's pictures and files, one click away.
- Claude's questions as buttons, read out loud: click one, or answer by voice.
- Drop, paste or attach files for Claude. They go with your next voice message.

<p align="center">
  <img src="docs/images/conversation.webp" width="640" alt="The conversation window: a question from Claude with three buttons, over a slowly moving background">
  <br>
  <em>A question from Claude, with its choices as buttons. Here on Windows.</em>
</p>

### Full-screen stage

- A stage for talking, with nothing to press: a high-definition video, a voice bar (four to choose from) and subtitles
  that move across the top as Claude speaks.
- Or a picture in 3D: nine 2K backgrounds with depth, and a camera that drifts through them so slowly you hardly notice.
  On a graphics card too slow for it, 3D turns itself off and says so.
- Panels you can switch on, drag anywhere and resize: the computer (processor, NVIDIA cards, memory, disk, network),
  time and weather, what Claude is doing, the music playing, the Claude app's routines, and a market price.
- Pictures from the chat show in the middle for a few seconds.
- It opens on the monitor you choose.

<p align="center">
  <img src="docs/images/full-screen.webp" alt="The full screen: subtitles along the top, panels in the corners, shelves of apps on both sides, and the voice bar at the bottom in green">
  <br>
  <em>The full screen while Claude speaks.</em>
</p>

### Apps and windows

- Just ask: "open Firefox", "bring the terminal to the front", "move it to the left screen", "maximize it", "close it".
  Every chat knows how, so you need not mention it.
- Shelves of your own apps on both sides of the stage.
- Windows opened over the stage go tidily in its middle, dealt like a deck of cards, or on the sides of a cube that turns
  to the next one (the cube on Linux with GNOME).

### Your phone, anywhere

- An Android app, paired once with a QR code. Each phone has its own key.
- At home over the Wi-Fi, away through [Tailscale](https://tailscale.com). The app turns Tailscale on when it cannot
  reach your computer, and off again when you are back.
- Talk, listen, pick a chat, read the conversation, attach files. The voice goes on with the screen locked.
- A full screen of its own: the subtitles, the voice bar, and the phone's battery, heat, memory and network.

<p align="center">
  <img src="docs/images/phone.webp" width="300" alt="The phone's full screen: subtitles at the top, the phone's battery, heat, memory and network, and the voice bar above the Voice, Write and Attach buttons">
  <br>
  <em>The phone's full screen.</em>
</p>

### Claude works on your phone

One switch in the phone app, **Let Claude work on this phone**, lets Claude install, remove and run apps on it, from
anywhere through Tailscale. Off, nothing on the phone listens. Every new computer still needs your yes on the phone's
screen.

### Claude Mechanic

Claude looks at and fixes a friend's Windows or Linux computer, through your phone on a USB cable, while you sit next to
it and talk to Claude. Nothing is installed there, and that computer needs no internet of its own.

- Connect the phone, start the small program the phone carries, and turn on USB tethering. Claude is told which computer
  it is.
- Claude reads the computer's details, takes screenshots, runs commands, clicks, types and copies files.
- It says what it is about to change and waits for your yes. You can also have every command wait for your yes on the
  phone.
- Each command shows in a window on that computer, and nothing happens unless that window is open.
- When it ends, the program puts back what it changed and deletes itself.

## Install

Download from [Releases](https://github.com/themechanic-dev/claude-code-voice-console/releases):

- **Windows 11** — run `VoiceConsole-Setup-0.46.0.exe` (325 MB).
- **Ubuntu 26.04** — open `voice-console_0.46.0_amd64.deb` (281 MB), or from a terminal:

  ```bash
  sudo apt install ./voice-console_0.46.0_amd64.deb
  ```

- **Android 11 or later** — install `voice-console-0.25.3.apk` (19 MB) on your phone.

The first time it opens, a setup window shows the parts that make all of it work, each with what it gives and where it
stands. Everything is ticked: install all of it for all the features, or untick what you do not want. **☰ → Set up…**
brings it back later. A short welcome tour follows: your microphone, your key and wake word, Claude's voice, the full
screen and the phone.

## What you need

- **The Claude desktop app with Claude Code.** Voice Console works with Claude Code chats, in the app or in a terminal,
  and not with the app's Chat tab.
- **Linux:** the packaged version needs Python 3.14. Ubuntu 26.04 is the one tested. Claude's control of apps and windows
  needs GNOME. The dictation key needs a desktop that gives programs keys of their own (GNOME 48 or later, KDE Plasma 6).
- **Windows:** tested on Windows 11, 64-bit.
- **The phone:** Android 11 or later. There is no iPhone app.
- **The internet**, for Claude's voice and the speech recognition.
- **If you want them:** Tailscale (the phone away from home), Android's `adb` (Claude working on the phone), NVIDIA cards
  (the video decoded on a card of your choice).

A new chat can only be started on the computer, as the Claude app starts one only from a message typed there. After
that you can pick it from the phone. The voice bridge is a mod inside the Claude app, so an update of the app can break
it until Voice Console catches up.

## Where your words go

- **The wake word** is recognised on your computer. No sound is kept or sent until you talk after the beep.
- **What you dictate** goes to Google's free speech recognition, which Google may close one day. Spokenly uses its own.
- **Claude's answers** go to Microsoft's online voices to be read aloud.
- **The phone** talks to your computer directly, encrypted, and trusts your console's certificate alone. There is no
  server of ours in between.
- **In the Claude app**, the setup only names the voice bridge in Claude Code's settings, and keeps a copy of them as they
  were.

## From the source

| Folder | What it is |
|---|---|
| `console/` | The console: Python and PySide6 |
| `voice/` | Claude's voice: Node.js |
| `probe/spokenly-bridge/` | The voice bridge: a mod inside the Claude app |
| `phone/` | The Android app: Kotlin |
| `installer/` | The packages: `linux/build-deb.sh`, `windows/build.ps1` |

## License

[MIT](LICENSE) — free, with the code of the whole app open for anyone to read, use and build on.
