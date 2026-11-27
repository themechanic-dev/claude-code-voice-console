"""Help, from the ☰ menu, as in the Proxmox Controller: one topic per part of the console, in English (Qt rich text),
the topics listed on the left and the chosen one explained on the right. Every explanation lives here, so the main
window shows only what is happening now."""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QListWidget, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)

from voice_console import APP_NAME
from voice_console.mechanic import mechanic_home
from voice_console.widgets import card, heading


def sections(folder: Path) -> list[tuple[str, str]]:
    """The topics, in order: (title, text). `folder`: the voice bridge's folder the console reads, named where a
    reader looking for a problem needs it."""
    where = html.escape(str(folder))
    mechanic_folder = html.escape(str(mechanic_home()))
    return [
        ("What the console does",
         "Voice Console shows which Claude chat is <b>on air</b> — the one you talk to and that answers aloud — and "
         "every chat running in the Claude app. It reads what the <b>voice bridge</b> (a mod inside the Claude app) "
         "writes, and changes nothing of Claude's own.<br><br>"
         "With the phone app paired, you can talk to the chat on air from anywhere, hear Claude's answers on the "
         "phone, and choose which chat is on air from the phone's list.<br><br>"
         "<b>☰ → Settings</b> lists its categories on the left (the look, the full screen, its instruments, Claude's "
         "voice, dictation, the wake word, after a restart, the window); a click shows that one on the right.<br><br>"
         "<b>Welcome tour</b> (in <b>☰</b>) — the six short steps shown the first time the console opens: whether the "
         "Claude app and the voice bridge are ready, the chat on air, your microphone (a bar shows it hears you), the "
         "key and the wake word, Claude's voice, the background and a go at full screen, and the phone. Everything "
         "chosen there can be changed in Settings."),
        ("Chat on air",
         "The chat you last opened, wrote to or talked to in the Claude app goes on air: what you dictate goes there, "
         "and its answers are read aloud. Only one chat is on air at a time: when the air moves to another chat, the one "
         "before says the sentence it is on to its end and stops there.<br><br>"
         "<b>Chats</b> lists every chat the Claude app keeps, by project (the chat's folder), as the app's sidebar "
         "groups them: the project with the latest chat first. A <b>green dot</b> marks a chat that is running, a "
         "ring one that is not; the chat on air is in bold. Beside each name, <b>App</b> or <b>Terminal</b> says where "
         "it runs: in the Claude app, or in a terminal (claude on the command line). New chats show up by themselves, "
         "and archived or deleted ones go. Click a project to fold it, and again to open it; the console "
         "remembers.<br><br>"
         "<b>Routines</b> lists the Claude app's routines (its scheduled tasks), when it has any: a <b>green dot</b> "
         "while one runs, with how long it has run; a <b>blue</b> one while it waits, with when it starts next (each "
         "routine starts a few minutes after its time, the same few each time, and the countdown counts them in); a "
         "<b>red</b> one when it <b>needs a look</b> (its last run stopped on an error, a run did not come when it "
         "should, or the Claude app is closed: its routines run only while it is open), with what is wrong under it; "
         "a ring when it is turned off in the app. Click one to open its last run in the Claude app. Click the "
         "<b>Routines</b> title to fold them to one line (the one that matters most, and when), and again to show "
         "them all; the console remembers. Until you choose, a short window shows them folded.<br><br>"
         "<b>What Claude is doing</b> shows under the chat on air, here, in its line of the list, in the conversation "
         "window and on the phone: <b>Thinking…</b> as soon as your words have arrived, <b>Working:</b> and the tool "
         "it uses, and <b>Waiting for you</b> once it has answered. Another running chat says so too while Claude "
         "thinks or works in it. Nothing changes after you talked? Your words did not arrive.<br><br>"
         "Talking through Spokenly, its <b>Claude</b> mode is for Claude alone, wherever the chat is: with no chat "
         "on air, the console puts one on air for your words (the last one used that runs, else the last one on air, "
         "opened in the Claude app) and sends them once it is. The dictation key does the same. Your words go ahead "
         "of everything: Claude stops what it is doing, a question with choices it is waiting on included, and "
         "anything queued before them (a background task's news, another chat's message) waits until Claude has "
         "read them. Words of Spokenly's "
         "other modes are typed where the cursor is, into a chat, an email or anything else; when no chat got them "
         "within a few seconds, the chat on air's card and the conversation window offer them, quietly, for three "
         "minutes: <b>Send to Claude</b> sends them, <b>✕</b> leaves them.<br><br>"
         "Click a chat and its conversation shows in a window of its own, and the chat goes on air: a running one "
         "quietly, through the voice bridge, with the Claude app left as it is; one that is not running opens in "
         "the Claude app, which puts it on air (a few seconds). Then talk to it by voice, as always: a click here "
         "counts as being at this computer, so Claude's voice comes from its speakers. When the air moves to another "
         "chat, the conversation window moves with it.<br><br>"
         "The <b>conversation window</b> shows what you said on the right and Claude's answers on the left, without "
         "its tools' words, with the pictures and files Claude sent you, the pictures it looked at (the screenshots it "
         "took, the picture files it read) and the ones you sent: click a picture to see "
         "it large, a file to open it; right-click either to save a copy where you choose (<b>Save as…</b>) or to see "
         "it in its folder (<b>Show in folder</b>). The words lie on the background with no frame, each with a soft "
         "halo around its letters that keeps it readable. Under them, the full screen's <b>bar</b> shows the voice "
         "heard now, yours in blue or Claude's in green (the bar and its size are chosen in <b>☰ → Settings → Full "
         "screen</b>), and beside the chat's name, <b>App</b> or <b>Terminal</b> says where it runs. When Claude asks a question with choices, they show as "
         "buttons, as in the Claude app, and Claude's voice reads the question and the choices: click one to answer "
         "(a chat not on air goes on air first), or answer by voice. Several answers, or several questions: pick, "
         "then <b>Send</b>. It follows the chat as it goes on. Move it and size it as you "
         "like: it opens there again. Its words and pictures grow with its width, up to twice their size; Ctrl with "
         "the mouse wheel, or Ctrl with + and −, makes them larger or smaller still (Ctrl+0: back), and that is "
         "remembered. The console's background lies behind it too, the same one; a video plays there in the full "
         "screen's high definition, decoded by the full screen's video card.<br><br><b>Files for "
         "Claude</b>: drop them on the conversation window, paste them with Ctrl+V (files copied in the file manager, "
         "or a picture such as a screenshot), or pick them with <b>📎 Attach</b>. They wait at the bottom of the window "
         "and go with your next voice message to that chat, while it is on air; <b>Send now</b> sends them at once, "
         "<b>✕</b> leaves one out. Claude opens them where they are: it sees pictures and reads documents, but cannot "
         "watch videos or listen to sounds. A pasted picture, and every file sent from the phone, is kept in your home "
         "folder, under Voice Console/Received, a folder a day.<br><br>"
         "Close the console while the conversation window is open, and the console only hides: the phone, the sounds "
         "and the air go on; <b>Console</b> brings it back, and closing the conversation window too ends both.<br><br>"
         "A paired phone shows the same list: a tap on a running chat puts it on air, a tap on one that is not "
         "running opens it on the computer. A new chat cannot be started from the phone: the Claude app starts one "
         "only from a message typed on the computer. Start it there, and pick it from the phone afterwards."),
        ("Dictation",
         "Talk to the chat on air with a key of your own, without a dictation app: switch <b>Dictate with a key</b> "
         "on in Settings, and the desktop asks, in a window of its own, which key to use (it keeps it; "
         "<b>Change…</b> picks another).<br><br>"
         "• <b>Hold the key while you talk</b> — it records while the key is down, and sends when you let go.<br>"
         "• Off — press the key once and talk; press it again to send, or just stop talking for three seconds.<br>"
         "Either way, pressing the key again while it records sends at once.<br><br>"
         "While it records, Claude's voice falls silent, the other sounds are lowered (Mixer), and the <b>You</b> "
         "graph says <b>Dictating</b>. What you said is written out by Google's free speech recognition, in the "
         "<b>Language</b> chosen, and goes to the chat on air as your own words, with the files waiting in the "
         "conversation window. A line under the graphs says what was sent. Speech is cut at your pauses into "
         "pieces of under a minute, so a long message is no problem. With no chat on air, one goes on air for it "
         "first (Chat on air). If no chat takes it, the words are left on the clipboard.<br><br>"
         "<b>Microphone</b> chooses what it records: the system's default one, or any microphone of this computer "
         "(the wake word's dictation records there too).<br><br>"
         "Google may close this recognition one day without warning: the line then says it could not be reached. "
         "Spokenly, if you have it, works as before, beside this.<br><br>"
         "On Linux the desktop asks which key, in a window of its own (desktops that give programs keys of their own: "
         "GNOME 48 and later, KDE Plasma 6). On Windows the console asks: press the keys you want, Ctrl, Alt or the "
         "Windows key with one more, which Windows then keeps for the console."),
        ("Wake word",
         "Talk to the chat on air without a key: switch <b>Listen for “Hey Jarvis”</b> on in Settings, then say "
         "<b>Hey Jarvis</b>, wait for the short beep, and talk. When you stop talking for three seconds, what you "
         "said goes to the chat on air, as with the dictation key. Say nothing within eight seconds of the beep, "
         "and nothing is sent.<br><br>"
         "• <b>Microphone</b> — where the console listens for the phrase: one that hears the whole room (a "
         "camera's, say), while you talk to Claude on the dictation's microphone, the one in front of you. "
         "<b>Same as dictation</b> uses one microphone for both. A microphone that is unplugged is replaced by the "
         "default one until it is back.<br>"
         "• <b>Sensitivity</b> — High hears you from further away, Low wakes less often by mistake.<br><br>"
         "It does not listen for the phrase while you dictate (here or with Spokenly), while Claude's voice speaks, "
         "and for a moment after either. The phrase is recognised on this computer: no sound is kept or sent "
         "anywhere until you talk after the beep, and then only what you say goes to the speech recognition, as with "
         "the dictation key. Listening costs a little of one processor core.<br><br>"
         "The phrase is in English: a strong accent may need <b>High</b>."),
        ("Voices",
         "Two graphs, moving from right to left:<br>"
         "• <b>You</b> — your microphone, only while you dictate (or Spokenly records).<br>"
         "• <b>Claude</b> — Claude's voice while it speaks.<br>"
         "Levels only: no sound is kept.<br><br>"
         "When Spokenly records straight from a chosen microphone, it keeps the microphone to itself: your graph "
         "then says <b>Recording</b> and marks when you speak, not how loud. To see how loud, choose the system's "
         "default microphone in Spokenly.<br><br>"
         "While Claude's voice goes to the phone, Claude's graph says <b>On the phone</b>: nothing plays on this "
         "computer then.<br><br>"
         "The levels are measured through PipeWire on Linux, and through Windows' own sound on Windows. Without "
         "either the graphs stay still."),
        ("Mixer",
         "• <b>Claude's voice</b> — the volume of Claude's voice only; every other sound stays as it is.<br>"
         "• <b>Other sounds</b> — while Claude speaks on this computer, other programs (a video, music) go down to "
         "this level of their own volume slider. 100 % leaves them as they are.<br>"
         "• <b>Mute other sounds while you dictate</b> — while you dictate (or Spokenly records), other programs fall "
         "silent.<br>"
         "• <b>Microphone</b> — how loud the dictation's microphone records: the system's own volume for it, the "
         "same as the desktop's sound settings show, kept by the system wherever you leave it. A change there shows "
         "here within two seconds.<br>"
         "• <b>Wake word mic</b> — the same for the microphone the console listens on for the wake word, shown only "
         "while that is another microphone.<br><br>"
         "Each sound goes back as it was a moment after Claude stops speaking or you stop dictating. If the console "
         "ever stops in the middle, it remembers what it lowered and puts it back when it starts again."),
        ("Claude's voice",
         "In <b>☰ → Settings → Claude's voice</b>: the <b>language</b> Claude's answers are read in, and a "
         "<b>male</b> or <b>female</b> voice; <b>▶ Hear Claude</b> says one sentence in it, at the mixer's volume. "
         "Until you choose, it is the language you dictate in. In Greek and Russian, a sentence written only in "
         "Latin letters is read in the English voice; in the other languages every sentence is read in the language "
         "chosen. A change is heard from the next sentence."),
        ("Phone",
         "The <b>Phone</b> card lets the phone app connect to this computer.<br>"
         "• <b>Off</b> — no phone can connect: the console does not listen at all.<br>"
         "• <b>On</b> — paired phones connect, over the home Wi-Fi or from away (see <i>Away from home</i>). It stays "
         "on when the console restarts.<br><br>"
         "<b>Pair a phone</b> shows a QR code. Open the Voice Console app on the phone, on the same Wi-Fi, and scan "
         "it. The code works for two minutes, and only once. Each phone gets its own key; <b>Remove</b> forgets a "
         "phone, which then cannot connect until it is paired again.<br><br>"
         "While a phone is connected, Claude's voice goes to where you last spoke, wrote or picked a chat from: the "
         "phone, or this computer's speakers.<br><br>"
         "On the phone, a tap on a chat shows its conversation — what you said and what Claude answered, without its "
         "tools — as it goes on, and puts that chat on air. At the bottom, <b>Voice</b> listens with the phone's own "
         "speech recognition until you tap again, and <b>Write</b> opens the keyboard. Either way the words wait in "
         "the field, for you to read and correct: nothing is sent until you press <b>Send</b>. Above them, the "
         "<b>bar</b> chosen in <b>☰ → Settings → Full screen</b>, at its size, shows the voice heard, yours in blue "
         "or Claude's in green, as under the conversation window here (the phone app 0.24 or later)."),
        ("Away from home",
         "The phone reaches this computer from anywhere through <b>Tailscale</b> (tailscale.com), a private network "
         "between your own devices.<br>"
         "1. Install Tailscale on this computer and on the phone, signed in to the same account.<br>"
         "2. The Phone card then says <i>Away from home: through Tailscale</i>, with this computer's Tailscale "
         "address. A paired phone learns it by itself, without pairing again.<br><br>"
         "The phone app turns Tailscale on by itself when the computer cannot be reached on the network it is on, "
         "and off again when it is back home — only if it was the one that turned it on (a switch in the phone app's "
         "settings)."),
        ("Claude working on the phone",
         "The phone app's switch <b>Let Claude work on this phone</b> lets Claude, on this computer, install, remove "
         "and run apps on the phone, from anywhere through Tailscale. On, it turns on Android's debugging; Off, it "
         "turns it off and nothing on the phone listens.<br><br>"
         "It needs Android's platform tools (<tt>adb</tt>) on this computer, and once a permission given to the "
         "app from this computer. Every computer that connects still needs your yes on the phone's screen the first "
         "time.<br><br>"
         "Android closes the port Claude uses (5555) when the phone restarts. After a restart, open the phone app "
         "once at home, on the Wi-Fi: the console opens the port again by itself."),
        ("Claude Mechanic",
         "Claude looks at and fixes a friend's Windows or Linux computer, through your phone on a USB cable, while you "
         "sit next to it and talk to Claude. Nothing is installed there. The friend's computer needs no internet of its own; "
         "your phone needs its link to this console, at home on the Wi-Fi and elsewhere through Tailscale (see "
         "<i>Away from home</i>), and this console must be running.<br><br>"
         "<b>Once, before the first visit:</b> open a chat in the Claude app in the folder <tt>" + mechanic_folder +
         "</tt>. This chat is the Mechanic: it knows the <tt>mechanic</tt> command, which reaches the friend's "
         "computer. The phone app gets the small program for the visit by itself whenever it connects to this console, "
         "and keeps it in its <b>Download › Voice Console › Claude Mechanic</b> folder.<br><br>"
         "<b>A visit:</b><br>"
         "1. Connect the phone to the friend's computer with a USB cable, and choose <b>File transfer</b> on the "
         "phone.<br>"
         "2. On the computer, open that folder of the phone and double-click <b>Start Claude Mechanic</b>. Windows asks "
         "twice: <b>Run</b>, then <b>Yes</b>. Without the Yes it still works, but cannot do what needs an "
         "administrator.<br>"
         "On <b>Linux</b>: copy <b>start-claude-mechanic.py</b> from that folder to the computer, open a terminal there "
         "and run <tt>python3 start-claude-mechanic.py</tt>. It asks for the administrator's password once. Without it, "
         "commands still run as the person, but on most desktops Claude cannot click or type. The terminal is its "
         "window.<br>"
         "3. In the phone app, in <b>Settings → Claude Mechanic</b>, press <b>Turn on USB tethering</b> and switch it "
         "on. The small window on the computer says it is connected, the Mechanic chat goes on air and is told which "
         "computer it is.<br>"
         "4. Tell Claude what is wrong. It reads the computer's details, takes screenshots, runs commands, clicks, "
         "types and copies files. It says what it is about to change and waits for your yes.<br>"
         "5. To end: <b>End session</b> on the phone, the same in words to Claude, or the friend closes the window on "
         "the computer. The program puts back what it changed and deletes itself, and the phone gets a new one, for "
         "next time. Turn USB tethering off.<br><br>"
         "<b>While it runs:</b> nothing happens on the friend's computer unless that window is open. A cable that comes "
         "out is no end: put it back and turn USB tethering on again (the phone turns it off), and it connects by "
         "itself, within a minute. Each command shows in the window and is written down in the "
         "visit's notes, with its screenshots, in the folder's <tt>visits</tt>. The phone's <b>Ask me before each "
         "command</b> makes every command wait for your yes there; a question with no answer in two minutes is a no. "
         "Each visit has a key of its own, so a copy left from an earlier visit is refused."),
        ("After a restart",
         "In <b>☰ → Settings → After a restart</b>:<br>"
         "• <b>Reopen the last chat after a restart</b> — when no chat runs a little after the console or the "
         "Claude app starts (about 20 seconds), the chat that was on air is opened again in the Claude app. Never twice "
         "within two minutes. Opening it is not enough for the phone: the chat runs only after a message is typed in "
         "it on the computer, so before you leave home, type one message there.<br>"
         "• <b>Start the console when you log in</b> — after the computer restarts, the console starts by itself, "
         "so the phone can connect again and the last chat opens again."),
        ("The window",
         "The cards arrange themselves by the window's width: one column when it is narrow, two or three side by "
         "side as you widen it. A short window scrolls.<br><br>"
         "<b>Full screen</b> (<b>⛶</b> at the top, <b>☰ → Full screen</b>, or F11) — a stage for talking, with "
         "nothing to press: set the chat, the microphones and the look here first. It shows a high-definition video "
         "and, at the bottom, a bar with one waveform: the voice heard now, yours in blue or Claude's in green. The "
         "bar fades in when someone talks and out a little after you both fall silent; a glow rises from the middle "
         "too, and the wake word lights it once. With <b>Subtitles</b> on, what Claude says moves along the top, from "
         "right to left, as it is said. When Claude asks a question with choices, it shows at the top, just above "
         "where apps open, with its choices as buttons, in the room the panels leave (smaller when the room is small); "
         "click one to answer, or answer by voice. The subtitles step aside meanwhile. A picture that comes in the "
         "chat on air (Claude's or yours) shows in the middle for eight seconds, then goes by itself; not while a "
         "window is open there. <b>OFF AIR</b> shows in a "
         "corner while no chat is on air. The pointer hides when it rests. Esc or F11 bring the console back. The first "
         "time, a card says what the stage is for; a click or any key closes it, and it does not show again.<br><br>"
         "<b>Instruments</b> — see-through panels on the stage, in the corners or as one line along the top: the "
         "<b>computer</b> (the processor and each NVIDIA card with its load and temperature, memory, disk, the "
         "network's speed over the last minute), the <b>time and weather</b> (for the city you set, from "
         "Open-Meteo), <b>what Claude is doing</b> in the chat on air (the tool it is using now and the last ones, "
         "or whether it thinks or waits for you), the <b>music playing</b> (what the system says plays: a player, a video in the browser), the <b>market</b> (a "
         "symbol's price and its day, from Binance's public prices), and the Claude app's <b>routines</b>, small: "
         "the one running, or the one that needs a look, or the next to start, with a dot for each routine "
         "(the same colours as in the console's Routines; in the one line along the top, the next routine). It "
         "stands on the right where no other panel does, and only while the app has routines. Each is switched on or off in <b>☰ → Settings → "
         "Instruments</b>; they are only read while the full screen is up.<br><br>"
         "<b>Your own layout</b> — rest the pointer on a panel and a pencil <b>✎</b> shows in its corner: click it, "
         "then drag the panel where you like, or its blue corner to make it smaller or larger. Esc or a click outside "
         "ends it; the place is kept (<b>Reset places</b> in Settings puts everything back).<br><br>"
         "<b>Shelves of apps</b> — at the left and the right of the stage: a click opens an app, <b>+</b> adds one "
         "(every app of the computer, with a search), a right click takes one off. They start with the computer's own "
         "apps for files, the web, email, pictures, videos and music. Claude opens the same apps when you ask.<br><br>"
         "<b>Windows in the middle</b> — while the full screen is up, a window that opens on its screen goes tidily into "
         "its middle, between the shelves (an app opened from a shelf or by Claude goes there from any screen), and "
         "stays over the stage even when you click it. An upright window, such as a phone's picture, keeps its own "
         "shape and takes more of the height, down over the voice's bar. When you leave the full screen, the windows "
         "that opened on it close (an app with unsaved work asks first); those open before it stay. With several there, they are a deck of cards, as in an office's "
         "card file: <b>↓</b> flips the one in front down to the back, <b>↑</b> flips the one at the back up to the "
         "front. In Settings, <b>Deal windows with</b> chooses the keys (↓ ↑, → ←, or Page Down / Page Up) and "
         "<b>Those keys work</b> when: while the full screen itself is in front (your apps keep those keys), or always "
         "while it is up. <b>Switch windows as</b> <i>Fan</i> stands them on the sides of a fan instead, that turns to "
         "the next one with the same keys: a cube up to four apps, five or six sides for five or six (Linux, with the "
         "GNOME extension 4 or later; elsewhere they are dealt as cards). On Linux this needs the GNOME extension, "
         "version 3 or later (Apps and windows); Windows needs nothing more.<br><br>"
         "In <b>☰ → Settings → Full screen</b>: the <b>monitor</b> it opens on, each told by its make, its size and "
         "where it stands among the others (while the chosen one is not connected, the console's own); the "
         "<b>background</b>, a slow looping video or a still picture (a quantum computer's core, a "
         "crystal deck, a space station, a data center, the deep ocean, a mountain lake, a Greek temple, an asteroid "
         "field, a night city); <b>3D</b>, which puts the backgrounds marked 3D in depth: a slow camera drifts, near "
         "things move more than far ones and pass in front of them, and it leans in a little while someone talks "
         "(off, the stage is as it always was; a graphics card too slow for it turns it off there and says so); an "
         "<b>intro</b>, a few seconds of a cosmic "
         "explosion that fades into the stage (a click or a key skips it); the <b>bar</b> (four to choose from) and its "
         "<b>size</b>; the <b>subtitles</b> and their <b>size</b>; and, on a computer with NVIDIA cards, the "
         "<b>video card</b> that decodes the video: a card with no screen on it does it without taking anything from "
         "the one that draws your screens (the drawing itself always passes through that one); the conversation "
         "window's video uses it too. A change shows the next time you go full screen (in the conversation window: "
         "the next time its background changes, or the console starts).<br><br>"
         "<b>Reopen the window where it was</b> (in <b>☰ → Settings → Window</b>) — the window opens again with its size, "
         "on its screen and at its place. On Linux, GNOME does not let apps place their own windows, so for this "
         "the console runs through XWayland; the switch takes effect the next time the console starts.<br><br>"
         "<b>Background</b> (in <b>☰ → Settings → Look</b>) — what lies behind the cards: <b>Off</b> (the theme's plain "
         "colour), <b>Digital rain</b>, or one of four slow looping videos: <b>AI core</b>, <b>Deep space</b>, <b>Deep space II</b> and "
         "<b>Neural network</b>. A video fills the window and keeps its shape: as you widen the window it grows, and "
         "what does not fit is cut at the edges, its middle always in view. It is toned down with the theme's own "
         "colour, so the text reads well in the light theme as in the dark. While a voice is heard, a glow rises from "
         "the middle in that voice's colour (yours blue, Claude's green, as in the graphs), and the wake word lights "
         "it up once. Every background rests while the window is minimized."),
        ("Apps and windows",
         "Claude can open the apps of this computer and look after their windows when you ask: “open Firefox”, "
         "“bring the terminal to the front”, “move it to the left screen”, “maximize it”, “close it”. It does that "
         "with the <tt>desk</tt> command (<tt>desk help</tt> lists what it can do; on Windows it is called "
         "<tt>vcdesk</tt>, since Windows has a <tt>desk</tt> of its own). Every chat is told of the command by the "
         "voice bridge while it is in place, so you need not mention it. Apps open over the full screen, on its "
         "screen.<br><br>"
         "On Windows, <b>☰ → Settings → Apps and windows → Install</b> puts the command in place, and that is all. "
         "Windows has no full screen for another program's window: Claude maximizes it instead.<br><br>"
         "On GNOME (Linux) only the desktop itself may move or close another program's windows, so this needs a small "
         "GNOME extension, <b>Voice Console windows</b>: <b>☰ → Settings → Apps and windows → Install</b> puts it in "
         "place, with the <tt>desk</tt> command. GNOME starts a new extension only at a login: log out and in once. "
         "The extension shows nothing and does nothing by itself; it answers only programs of your own session. When "
         "the console brings a newer version (Settings says so), <b>Install</b> again and log in once more."),
        ("If something does not work",
         "<b>No chat is on air</b> — open a chat in the Claude app, or write or talk to one. The console reads the "
         f"voice bridge's folder, <tt>{where}</tt>; if nothing ever shows up, the bridge is not running in the Claude "
         "app.<br><br>"
         "<b>The phone does not connect</b> — the Phone card must be <b>On</b>. At home, the phone must be on the "
         "same Wi-Fi; away, Tailscale must be on, on both.<br><br>"
         "<b>Claude's voice is not heard</b> — check the <b>Claude's voice</b> slider. If you last wrote or spoke "
         "from the phone, the voice goes to the phone, not to this computer's speakers.<br><br>"
         "<b>Other sounds stay low</b> — they go back a moment after Claude stops speaking. Restarting the console "
         "puts back anything it lowered."),
    ]


class HelpDialog(QDialog):
    """Help in its own window, so it can stay open next to the console. The topics are a list on the left; a click (or
    the arrow keys) shows that topic alone on the right, instead of one long page of everything."""

    def __init__(self, folder: Path, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"Help — {APP_NAME}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.topics = QListWidget()
        self.topics.setObjectName("topics")
        self.pages = QStackedWidget()
        for title, text in sections(folder):
            self.topics.addItem(title)
            body = QWidget()
            body_layout = QVBoxLayout(body)
            body_layout.setContentsMargins(0, 0, 8, 0)
            frame, frame_layout = card()
            frame_layout.setContentsMargins(18, 14, 18, 16)
            frame_layout.addWidget(heading(title))
            words = QLabel(text)
            words.setWordWrap(True)
            words.setTextFormat(Qt.TextFormat.RichText)
            words.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            frame_layout.addWidget(words)
            body_layout.addWidget(frame)
            body_layout.addStretch(1)
            page = QScrollArea()  # a long topic scrolls on its own
            page.setWidgetResizable(True)
            page.setFrameShape(QFrame.Shape.NoFrame)
            page.setWidget(body)
            self.pages.addWidget(page)
        self.topics.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.topics.setFixedWidth(  # as wide as the longest title with its padding, and room for the scroll bar
            self.topics.sizeHintForColumn(0) + 2 * self.topics.frameWidth()
            + self.topics.verticalScrollBar().sizeHint().width() + 24)
        self.topics.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.topics.setCurrentRow(0)
        row.addWidget(self.topics)
        row.addWidget(self.pages, 1)
        layout.addLayout(row, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)
        self.resize(860, 600)

    def show_topic(self, title: str) -> None:
        for index in range(self.topics.count()):
            if self.topics.item(index).text() == title:
                self.topics.setCurrentRow(index)
