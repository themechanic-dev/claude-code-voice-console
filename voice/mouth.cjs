'use strict';
// The mouth: reads Claude's messages aloud.
//
// The Claude Code mod writes each message Claude shows in the chat as a .txt file into a spool folder. This
// program picks them up in order, turns each into sentences (speech-text.cjs), synthesizes them with edge-tts
// (the Microsoft Read Aloud voices) and plays them with pw-play, preparing the next sentences
// while the current one plays. It goes silent at once, dropping everything queued, when Spokenly starts
// recording (the person is talking: Spokenly holds a microphone) or when a STOP file appears in the spool folder.
//
// When it ends (the air moved to another chat, or the app closed), the sentence playing is said to its end and the
// ones after it are dropped: the player keeps going on its own, named in finishing.json next to the spool folder, and
// the next mouth waits for it before it says anything, so two sentences never play at once. A stop silences it too.
//
// Volume: the console's mixer writes the volume of Claude's voice (0-100 %) to mixer.json next to the spool folder.
// Each sentence plays at that volume, and a change reaches the sentence playing at once. The voice plays as its own
// stream, "Claude voice", which the sound server does not remember a volume for: nothing else gets louder or quieter.
//
// The voice: mixer.json says its language too, one the console offers ("de-DE"…), and male or female, as the
// person chose in the console; a change takes effect from the next sentence prepared. A language with letters of its
// own (Greek, Russian) reads a sentence with none of them, only Latin ones, in the English voice: the person's choice
// of 2026-10-29 for Greek, kept as it was. Any other language reads every sentence in its own voice, but a sentence in
// letters of a language of its own (Greek, Russian) in that language's voice: the English voice spelled Greek out
// letter by letter (heard 2026-11-03, on a Windows set to English). Before the console says, as it was: Greek, male.
//
// Where the voice is heard: where the person last spoke or wrote from, as the mod writes it to heard-from.json next to
// the spool folder. From the computer, the voice plays on its speakers as above. From the phone, nothing plays here:
// each sentence's sound goes as one clip file into phone-voice/ next to the spool folder (a line of JSON, {"v", "text",
// "at"}, then the MP3), where the console takes it and sends it to the phone. A stop then leaves a .stop file there, so
// the phone falls silent too; the mouth ending leaves a .finish file, so the phone says the sentence it is on to its
// end and drops the rest. A clip no phone took for two minutes is of no use any more and is dropped.
//
// Subtitles: as each sentence starts playing on the computer, saying.json next to the spool folder says it, {"text",
// "at", "ms" (how long it plays), "n" (one more each time)}, for the console's full screen to show.
//
// Usage: node mouth.cjs <spool folder> [--from-mod]
//   --from-mod  started by the mod while its session is on air: exits when its parent goes away, and writes a
//               tick to stdout every second, so the mod's read loop comes round to let go of it (which ends it).

const fs = require('fs');
const path = require('path');
const { spawn, execFile } = require('child_process');
// MOUTH_TTS: a stand-in for edge-tts.js (the same speak and voiceFor), for tests.
const { speak, voiceFor } = require(process.env.MOUTH_TTS || './edge-tts.js');
const { toSpeech } = require('./speech-text.cjs');

const SPOOL = path.resolve(process.argv[2] || '');
const FROM_MOD = process.argv.includes('--from-mod');
const STATE = path.dirname(SPOOL);
const LOCK = path.join(STATE, 'mouth.pid');
const LOG = path.join(STATE, 'mouth.log');
const CLIP = path.join(STATE, `clip-${process.pid}.mp3`);
const MIXER = path.join(STATE, 'mixer.json');
const HEARD_FROM = path.join(STATE, 'heard-from.json');
const PHONE_VOICE = path.join(STATE, 'phone-voice');
const FINISHING = path.join(STATE, 'finishing.json');
const SAYING = path.join(STATE, 'saying.json');

// Windows has no PipeWire: there the sentences play through player.ps1 (Windows' own media player), one PowerShell
// for the mouth, which follows the mixer's volume by itself (see "On Windows" below).
const IS_WINDOWS = process.platform === 'win32';
// MOUTH_WIN_PLAYER: a silent stand-in for player.ps1, for tests.
const PLAYER_PS1 = process.env.MOUTH_WIN_PLAYER || path.join(__dirname, 'player.ps1');
// MOUTH_PLAYER: a silent stand-in for pw-play, for tests.
const PW_PLAY = process.env.MOUTH_PLAYER || '/usr/bin/pw-play';
const PW_DUMP = '/usr/bin/pw-dump';
const PW_CLI = '/usr/bin/pw-cli';
// The voice's stream. Without state.restore-props = false the sound server would keep the volume set here for every
// stream of the same kind (pw-play's own role, "Music"); measured 2026-10-30, nothing is kept with it.
const NODE_NAME = `claude-voice-${process.pid}`;
const STREAM_PROPS = `{ application.name = "Claude voice" node.name = "${NODE_NAME}" state.restore-props = false }`;
const DEFAULT_LANGUAGE = 'el-GR';
const DEFAULT_GENDER = 'male';
const ENGLISH = 'en-US';
const OWN_LETTERS = { 'el-GR': /[Ͱ-Ͽἀ-῿]/, 'ru-RU': /[Ѐ-ӿ]/ };
const LATIN_RE = /[A-Za-z]/;

// A language with letters of its own: those letters, its voice; Latin letters and none of its own: English; neither
// (a time, a number): as the sentence before. Any other language: its voice, unless the sentence is in letters of a
// language of their own (Greek, Russian): then that language's voice.
function languageOf(sentence, previous) {
  const own = OWN_LETTERS[voiceLanguage];
  if (!own) {
    for (const [language, letters] of Object.entries(OWN_LETTERS)) if (letters.test(sentence)) return language;
    return voiceLanguage;
  }
  if (own.test(sentence)) return voiceLanguage;
  if (LATIN_RE.test(sentence)) return ENGLISH;
  return previous || voiceLanguage;
}
const SPOOL_POLL_MS = 150;
const LISTEN_POLL_MS = 150;       // how often to look for Spokenly recording while something is to be said
const PW_DUMP_EVERY = 3;          // ...and how many of those looks ask PipeWire too (about every 450 ms)
const SETTLE_MS = 120;            // a spool file younger than this may still be being written
const STALE_MS = 60_000;          // a message older than this is no longer worth saying
const AHEAD = 2;                  // sentences synthesized ahead of the one playing
// edge-tts answers "No audio" now and then, in bursts: tried again after each of these waits (about 15 s in all)
// before a sentence is given up. Three tries within a second lost 59 sentences on 29–30/11/2026, 95 in five weeks.
const RETRY_WAITS_MS = [500, 1000, 2000, 4000, 8000];
const LOCK_WAIT_MS = 8000;        // the old mouth may take a moment to go: a reload, or the air moving to another session
const TICK_MS = 1000;             // --from-mod: the tick on stdout
const MIXER_POLL_MS = 200;        // how often to look for a new volume
const LIVE_RETRY_MS = 400;        // a sentence that started just as the volume changed gets it this much later
const PHONE_KEEP_MS = 120_000;    // a clip no phone took this long is dropped (the console drops it too)
const MP3_BYTES_PER_MS = 6;       // edge-tts's MP3 is 48 kbit/s: how long a clip plays, from its size
const FINISH_MAX_MS = 30_000;     // a sentence left playing by the mouth before is waited for at most this long
const FINISH_POLL_MS = 100;
const PLAYER_POLL_MS = 50;        // how often to look whether the sentence playing has ended

function log(line) {
  try { fs.appendFileSync(LOG, `${new Date().toISOString()} [${process.pid}] ${line}\n`); } catch (_) {}
}
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

// A wait that a stop ends at once: a sentence's next try waits up to 8 s, and what is said after a stop must not.
const stopWakes = new Set();
function waitUnlessStopped(ms) {
  return new Promise(resolve => {
    const wake = () => { clearTimeout(timer); stopWakes.delete(wake); resolve(); };
    const timer = setTimeout(wake, ms);
    stopWakes.add(wake);
  });
}

function isAlive(pid) {
  try { process.kill(pid, 0); return true; } catch (e) { return e.code === 'EPERM'; }
}

async function takeLock() {
  const deadline = Date.now() + LOCK_WAIT_MS;
  for (;;) {
    try {
      fs.writeFileSync(LOCK, String(process.pid), { flag: 'wx' });
      return true;
    } catch (_) {
      const owner = parseInt(fs.readFileSync(LOCK, 'utf8'), 10);
      if (!owner || !isAlive(owner)) { fs.rmSync(LOCK, { force: true }); continue; }
      if (Date.now() > deadline) return false;
      await sleep(200);
    }
  }
}

function releaseLock() {
  try { if (fs.readFileSync(LOCK, 'utf8').trim() === String(process.pid)) fs.rmSync(LOCK); } catch (_) {}
}

// ---- Speaking -----------------------------------------------------------------------------------------------

let generation = 0;          // bumped by every stop: work begun before it is thrown away
const pending = [];          // { gen, text, lang, audio: Promise<Buffer|null> | null }
let isPlaying = false;
let player = null;

// The sentence's sound, or null: given up after the last wait, or stopped meanwhile (the person spoke).
async function synth(item) {
  for (let attempt = 1; ; attempt++) {
    try {
      return await speak({ text: item.text, language: item.lang, voice: voiceGender });
    } catch (e) {
      log(`synth attempt ${attempt} failed: ${e.message}`);
      if (attempt > RETRY_WAITS_MS.length) {
        log(`a sentence was not said (${e.message}): ${item.text.slice(0, 80)}`);
        return null;
      }
      if (item.gen !== generation) return null;
      await waitUnlessStopped(RETRY_WAITS_MS[attempt - 1]);
      if (item.gen !== generation) return null;
    }
  }
}

function prepareAhead() {
  for (const item of pending.slice(0, AHEAD)) if (!item.audio) item.audio = synth(item);
}

// ---- Volume ---------------------------------------------------------------------------------------------------

let voicePercent = 100;      // what the mixer says; 100 while there is no mixer file
let voiceLanguage = DEFAULT_LANGUAGE;
let voiceGender = DEFAULT_GENDER;
let mixerSeen = -1;          // the mixer file's mtime last read
let playingGain = null;      // the volume the sentence playing has now

// The slider's percent as the ear hears it (the cube, as volume sliders do), as the stream's volume (0-1).
const gain = () => Math.pow(voicePercent / 100, 3);

function readMixer() {
  let stat;
  try { stat = fs.statSync(MIXER); } catch (_) { return; }
  if (stat.mtimeMs === mixerSeen) return;
  mixerSeen = stat.mtimeMs;
  let mixer;
  try { mixer = JSON.parse(fs.readFileSync(MIXER, 'utf8')); } catch (_) { mixerSeen = -1; return; }
  if (!mixer || typeof mixer !== 'object') return;
  readVoice(mixer);
  let percent = mixer.claudeVoice;
  if (typeof percent !== 'number' || !Number.isFinite(percent)) return;
  percent = Math.max(0, Math.min(100, Math.round(percent)));
  if (percent === voicePercent) return;
  voicePercent = percent;
  log(`voice volume: ${percent} %`);
  applyLive();
}

// The voice the mixer file says: a language edge-tts.js has voices for, and male or female.
function readVoice(mixer) {
  const language = typeof mixer.voiceLanguage === 'string' && voiceFor(mixer.voiceLanguage, 'male')
    ? mixer.voiceLanguage : DEFAULT_LANGUAGE;
  const gender = mixer.voiceGender === 'female' ? 'female' : DEFAULT_GENDER;
  if (language === voiceLanguage && gender === voiceGender) return;
  voiceLanguage = language;
  voiceGender = gender;
  log(`voice: ${language}, ${gender}`);
}

// The sentence playing takes the new volume at once (on Windows the player reads the mixer itself).
function applyLive() {
  if (IS_WINDOWS || !player || playingGain === gain()) return;
  const target = gain();
  execFile(PW_CLI, ['set-param', NODE_NAME, 'Props', `{ volume: ${target.toFixed(6)} }`], error => {
    if (!error) playingGain = target;
  });
}

// Whether a program still runs: not gone, and not a zombie waiting to be reaped.
function isRunning(pid) {
  try {
    const stat = fs.readFileSync(`/proc/${pid}/stat`, 'utf8');
    return stat.slice(stat.lastIndexOf(')') + 2, stat.lastIndexOf(')') + 3) !== 'Z';
  } catch (_) {
    return false;
  }
}

// The player starts through a shell that leaves it running and ends at once, so it is no child of the mouth: the mod
// ends the mouth together with its children (measured 2026-11-01), and the sentence playing is to be said to its end
// when the mouth goes. Its end is noticed by looking for it.
function play(file) {
  if (IS_WINDOWS) return playOnWindows(file);
  return new Promise(resolve => {
    playingGain = gain();
    const argv = [PW_PLAY, '--volume', playingGain.toFixed(6), '-P', STREAM_PROPS, file];
    const starter = spawn('/bin/sh', ['-c', '"$@" </dev/null >/dev/null 2>&1 & echo $!', 'sh', ...argv],
      { stdio: ['ignore', 'pipe', 'ignore'] });
    let said = '';
    starter.stdout.on('data', chunk => { said += chunk; });
    starter.on('error', e => { log(`pw-play: ${e.message}`); resolve(); });
    starter.on('close', () => {
      const pid = parseInt(said, 10);
      if (!pid) { log('pw-play did not start'); return resolve(); }
      const own = { pid, kill: signal => { try { process.kill(pid, signal); } catch (_) {} } };
      player = own;
      const watch = setInterval(() => {
        if (isRunning(pid)) return;
        clearInterval(watch);
        if (player === own) player = null;
        resolve();
      }, PLAYER_POLL_MS);
      // The stream exists a moment after the program starts: a change made in between is applied then.
      setTimeout(applyLive, LIVE_RETRY_MS);
    });
  });
}

// ---- On Windows ---------------------------------------------------------------------------------------------
//
// One PowerShell runs player.ps1 for the mouth, started before the first sentence (it takes about a second to start),
// and plays each sentence it is handed, saying "done" when it has. When the mouth goes, its input ends, and it says
// the sentence playing to its end and ends. To outlive the mouth it is started through cmd: node puts the programs
// it starts in a job of its own that ends them when node ends, but lets their own children out of it (libuv's job,
// measured 2026-11-03: started by node itself, the player went with the mouth and the sentence was cut). Not
// "detached" either: PowerShell started without a console ends at once (measured the same day). A stop ends the
// player at once, by the pid it says when ready, and another starts for what comes next. Each sentence has a file of
// its own, which the player removes once played: Windows does not let a file still open be written again or removed.
//
// Windows ends a program without a word (no SIGTERM to catch), so the note of the sentence playing (finishing.json)
// is written as each sentence starts, with this mouth's pid in it, and removed as it ends: a mouth ended mid-sentence
// leaves it, and the next mouth waits for that sentence.

let winPlayer = null;        // { child, pid, ready, done }: cmd, the player's own pid once it says it, and so on
let winClips = 0;

function startWinPlayer() {
  // The paths go in the environment, not through cmd's command line, where a & or a ^ in them would mean something.
  const child = spawn('cmd.exe',
    ['/d', '/v:on', '/c', 'powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "!VOICE_PLAYER!"'],
    { stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true, windowsVerbatimArguments: true,
      env: { ...process.env, VOICE_PLAYER: PLAYER_PS1, VOICE_MIXER: MIXER } });
  const own = { child, pid: null, ready: null, done: null };
  let markReady;
  own.ready = new Promise(resolve => { markReady = resolve; });
  const finish = () => {
    const done = own.done;
    own.done = null;
    if (done) done();
  };
  let heard = '';
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', chunk => {
    heard += chunk;
    for (let cut = heard.indexOf('\n'); cut >= 0; cut = heard.indexOf('\n')) {
      const line = heard.slice(0, cut).trim();
      heard = heard.slice(cut + 1);
      if (line === 'done') finish();
      else if (line.startsWith('ready')) {
        own.pid = parseInt(line.slice('ready'.length), 10) || null;
        markReady();
      } else if (line !== '') log(`player.ps1: ${line}`);
    }
  });
  const ended = () => {
    if (winPlayer === own) winPlayer = null;
    markReady();
    finish();
  };
  child.on('error', e => { log(`player.ps1: ${e.message}`); ended(); });
  child.on('exit', code => {
    if (own.done) log(`player.ps1 ended with a sentence playing (exit ${code})`);
    ended();
  });
  child.stdin.on('error', () => {});
  winPlayer = own;
  return own;
}

// JSON with every letter past ASCII as a \u escape: PowerShell reads its input in the system's own code page, and a
// home folder may have letters of any language in its name.
const asciiJson = value => JSON.stringify(value)
  .replace(/[\u007f-￿]/g, c => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`);

function nextWinClip() {
  winClips++;
  return path.join(STATE, `clip-${process.pid}-${winClips}.mp3`);
}

async function playOnWindows(file) {
  const own = winPlayer || startWinPlayer();
  await own.ready;
  const pid = own.pid;
  if (!pid) { log('player.ps1 did not start'); return; }
  playingGain = gain();
  player = {
    pid,
    kill: () => {
      try { process.kill(pid); } catch (_) {}  // the player itself: cmd, its parent, ends with it
    },
  };
  try {
    fs.writeFileSync(FINISHING, JSON.stringify({ pid, clip: file, at: Date.now(), mouth: process.pid }));
  } catch (e) {
    log(`could not note the sentence playing: ${e.message}`);
  }
  await new Promise(resolve => {
    own.done = resolve;
    own.child.stdin.write(`${asciiJson({ file, gain: playingGain })}\n`);
  });
  if (player && player.pid === pid) player = null;
  dropOwnFinishing();
  try { fs.rmSync(file, { force: true }); } catch (_) {}  // a stop ended the player before it removed the file
}

// This mouth's own note of the sentence playing, removed as the sentence ends.
function dropOwnFinishing() {
  try {
    if (JSON.parse(fs.readFileSync(FINISHING, 'utf8')).mouth === process.pid) fs.rmSync(FINISHING, { force: true });
  } catch (_) {}
}

async function playNext() {
  if (isPlaying || pending.length === 0) return;
  isPlaying = true;
  const item = pending[0];
  prepareAhead();
  const audio = await item.audio;
  if (item.gen !== generation) {          // stopped while it was being prepared
    isPlaying = false;
    return playNext();
  }
  pending.shift();
  prepareAhead();
  if (audio && heardFrom === 'phone') {
    toPhone(item.text, audio, item.lang);
  } else if (audio) {
    await afterFinishing();
    if (Date.now() < computerFrom) await sleep(computerFrom - Date.now());  // the phone's sentence ends first
    if (item.gen !== generation) {        // stopped while it waited
      isPlaying = false;
      return playNext();
    }
    const clip = IS_WINDOWS ? nextWinClip() : CLIP;
    fs.writeFileSync(clip, audio);
    leaveSaying(item.text, audio.length);
    await play(clip);
  }
  isPlaying = false;
  playNext();
}

// The sentence starting now, for the console's subtitles. Written whole (a new file renamed into place): the console
// never reads half of it. Only a convenience: a failure is noted and the voice goes on.
let sayingCount = 0;
function leaveSaying(text, bytes) {
  sayingCount++;
  const temporary = `${SAYING}.${process.pid}.tmp`;
  try {
    fs.writeFileSync(temporary, JSON.stringify({ text, at: Date.now(), ms: Math.round(bytes / MP3_BYTES_PER_MS),
                                                 n: sayingCount }));
    fs.renameSync(temporary, SAYING);
  } catch (e) {
    log(`saying.json: ${e.message}`);
  }
}

function say(text) {
  const sentences = toSpeech(text);
  let lang;
  let other = 0;
  for (const sentence of sentences) {
    lang = languageOf(sentence, lang);
    if (lang !== voiceLanguage) other++;
    pending.push({ gen: generation, text: sentence, lang, audio: null });
  }
  log(`message: ${sentences.length} sentences in ${voiceLanguage} (${other} in another voice), ${text.length} chars, ` +
      `for the ${heardFrom}`);
  playNext();
}

function stop(reason) {
  const phoneMayPlay = phoneLastClip > 0 && Date.now() - phoneLastClip < PHONE_KEEP_MS;
  const finishing = finishingPid();
  if (!isPlaying && pending.length === 0 && !phoneMayPlay && finishing === null) return;
  generation++;
  pending.length = 0;
  for (const wake of [...stopWakes]) wake();  // a sentence waiting to be tried again: given up now, not after its wait
  if (player) {
    player.kill('SIGTERM');
    if (IS_WINDOWS) {  // the player went with the sentence: another, ready for what comes next
      winPlayer = null;
      startWinPlayer();
    }
  }
  if (finishing !== null) {
    try { process.kill(finishing, 'SIGTERM'); } catch (_) {}
    fs.rmSync(FINISHING, { force: true });
  }
  if (phoneMayPlay) stopPhone();
  log(`stopped: ${reason}`);
}

// ---- The sentence a mouth left playing ------------------------------------------------------------------------

// Its player, as the mouth ending leaves it, with the clip it plays, so a pid another program took since is not
// mistaken for it.
function leaveFinishing(pid) {
  try {
    fs.writeFileSync(FINISHING, JSON.stringify({ pid, clip: CLIP, at: Date.now() }));
  } catch (e) {
    log(`could not note the sentence left playing: ${e.message}`);
  }
}

// That player's pid while it still plays; null once it is done (and its note is removed).
function finishingPid() {
  let note;
  try { note = JSON.parse(fs.readFileSync(FINISHING, 'utf8')); } catch (_) { return null; }
  let playing = false;
  if (IS_WINDOWS) {
    if (note.mouth === process.pid) return null;  // this mouth's own sentence: not one left by a mouth before
    playing = Date.now() - note.at < FINISH_MAX_MS && isAlive(note.pid);
  } else {
    try {
      playing = Date.now() - note.at < FINISH_MAX_MS &&
        fs.readFileSync(`/proc/${note.pid}/cmdline`, 'utf8').split('\0').includes(note.clip);
    } catch (_) {}
  }
  if (playing) return note.pid;
  fs.rmSync(FINISHING, { force: true });
  return null;
}

// Before a sentence plays here, the one the mouth before left playing ends.
async function afterFinishing() {
  if (finishingPid() === null) return;
  log('waiting for the sentence the mouth before left playing');
  while (finishingPid() !== null) await sleep(FINISH_POLL_MS);
}

// ---- The phone ------------------------------------------------------------------------------------------------

let heardFrom = 'computer';  // where the person last spoke or wrote from: 'computer' while nothing says otherwise
let heardSeen = -1;          // the file's mtime last read
let clipCount = 0;
let phoneLastClip = 0;       // when the last clip since the last stop went to the phone (0: none)
let phoneBusyUntil = 0;      // about when the phone has played every clip sent so far
// The clips sent to the phone since the last stop, with about when each starts and ends there: every clip goes as soon
// as it is ready, so when the voice moves back to the computer in the middle of an answer, the phone holds the rest.
let phoneSent = [];
let computerFrom = 0;        // the computer waits for this moment: the end of the sentence the phone is on

function readHeardFrom() {
  let stat;
  try { stat = fs.statSync(HEARD_FROM); } catch (_) { heardFrom = 'computer'; heardSeen = -1; return; }
  if (stat.mtimeMs === heardSeen) return;
  heardSeen = stat.mtimeMs;
  let from;
  try { from = JSON.parse(fs.readFileSync(HEARD_FROM, 'utf8')).from; } catch (_) { heardSeen = -1; return; }
  if (from !== 'phone' && from !== 'computer') return;
  if (from !== heardFrom) log(`Claude's voice goes to the ${from}`);
  const backFromPhone = heardFrom === 'phone' && from === 'computer';
  heardFrom = from;
  if (backFromPhone) takeBackFromPhone();
}

// The voice moved from the phone to the computer in the middle of an answer: the phone says the sentence it is on to
// its end and drops the rest, and the computer says the rest after it. Before, both went on: the phone with what it
// held, the computer with what was not sent yet (heard 2026-11-07). When each clip plays on the phone is reckoned from
// its length, so the hand-over may be a moment early or late.
function takeBackFromPhone() {
  const now = Date.now();
  const current = phoneSent.find(clip => clip.startsAt <= now && clip.endsAt > now);
  const later = phoneSent.filter(clip => clip.startsAt > now);
  phoneSent = [];
  if (!current && later.length === 0) return;
  finishPhone();
  computerFrom = current ? current.endsAt : now;
  pending.unshift(...later.map(clip => ({ gen: generation, text: clip.text, lang: clip.lang,
                                          audio: Promise.resolve(clip.audio) })));
  log(`the phone hands ${later.length} sentences back to the computer`);
  playNext();
}

// One file per clip or stop, named by the moment so the console takes them in order; written whole under another
// name, then renamed, so the console never reads half a clip.
function leaveForPhone(kind, data) {
  fs.mkdirSync(PHONE_VOICE, { recursive: true });
  clipCount++;
  const name = `${Date.now()}-${process.pid}-${String(clipCount).padStart(6, '0')}`;
  const temporary = path.join(PHONE_VOICE, `${name}.tmp`);
  fs.writeFileSync(temporary, data);
  fs.renameSync(temporary, path.join(PHONE_VOICE, `${name}.${kind}`));
}

function toPhone(text, audio, lang) {
  const now = Date.now();
  try {
    dropOldClips(now);
    const header = Buffer.from(`${JSON.stringify({ v: 1, text, at: now })}\n`, 'utf8');
    leaveForPhone('clip', Buffer.concat([header, audio]));
  } catch (e) {
    log(`could not leave a clip for the phone: ${e.message}`);
    return;
  }
  phoneLastClip = now;
  const startsAt = Math.max(phoneBusyUntil, now);
  phoneBusyUntil = startsAt + audio.length / MP3_BYTES_PER_MS;
  phoneSent.push({ text, lang, audio, startsAt, endsAt: phoneBusyUntil });
}

function stopPhone() {
  phoneLastClip = 0;
  phoneBusyUntil = 0;
  phoneSent = [];
  computerFrom = 0;
  try { leaveForPhone('stop', ''); } catch (e) { log(`could not stop the phone: ${e.message}`); }
}

// The mouth is ending: the phone says the sentence it is on to its end, and drops the rest.
function finishPhone() {
  phoneLastClip = 0;
  phoneBusyUntil = 0;
  phoneSent = [];
  try { leaveForPhone('finish', ''); } catch (e) { log(`could not tell the phone to finish: ${e.message}`); }
}

// The console drops what no phone took; this does too, for a console that is not running.
function dropOldClips(now) {
  let names;
  try { names = fs.readdirSync(PHONE_VOICE); } catch (_) { return; }
  for (const name of names) {
    const file = path.join(PHONE_VOICE, name);
    try { if (now - fs.statSync(file).mtimeMs > PHONE_KEEP_MS) fs.rmSync(file, { force: true }); } catch (_) {}
  }
}

// ---- Listening for the person -------------------------------------------------------------------------------

// Spokenly set to a microphone by name opens it straight from ALSA (/dev/snd/pcmC<card>D<device>c), on its own and
// outside PipeWire: measured 2026-10-30, no PipeWire stream appears while it records. So the open sound files of the
// Spokenly process are the sign. Its process ids are looked up again every few seconds.
const PID_REFRESH_MS = 5000;
const CAPTURE_FILE_RE = /^\/dev\/snd\/pcmC\d+D\d+c$/;
let spokenlyPids = [];
let pidsReadAt = 0;

function spokenlyHoldsMic() {
  if (Date.now() - pidsReadAt >= PID_REFRESH_MS) {
    pidsReadAt = Date.now();
    spokenlyPids = [];
    let entries = [];
    try { entries = fs.readdirSync('/proc'); } catch (_) {}
    for (const pid of entries) {
      if (!/^\d+$/.test(pid)) continue;
      try { if (fs.readFileSync(`/proc/${pid}/comm`, 'utf8').trim() === 'spokenly') spokenlyPids.push(pid); } catch (_) {}
    }
  }
  for (const pid of spokenlyPids) {
    let fds;
    try { fds = fs.readdirSync(`/proc/${pid}/fd`); } catch (_) { continue; }
    for (const fd of fds) {
      try { if (CAPTURE_FILE_RE.test(fs.readlinkSync(`/proc/${pid}/fd/${fd}`))) return true; } catch (_) {}
    }
  }
  return false;
}

// Spokenly set to the system's microphone records through PipeWire instead: a recording stream of its own. So does
// the console's own dictation (its stream "Voice Console dictation").
function spokenlyIsRecording() {
  return new Promise(resolve => {
    execFile(PW_DUMP, { maxBuffer: 64 * 1024 * 1024 }, (error, stdout) => {
      if (error) return resolve(false);
      try {
        resolve(JSON.parse(stdout).some(o => {
          const props = (o.info && o.info.props) || {};
          const app = `${props['application.name'] || ''} ${props['application.process.binary'] || ''}`.toLowerCase();
          return (app.includes('spokenly') || app.includes('voice console dictation')) &&
            String(props['media.class'] || '').startsWith('Stream/Input');
        }));
      } catch (_) {
        resolve(false);
      }
    });
  });
}

async function listenLoop() {
  for (let round = 0; ; round++) {
    // While the phone plays, or a sentence the mouth before left, the person starting to dictate here silences it too.
    // Spokenly and PipeWire are Linux's: on Windows the console's dictation silences the voice with a STOP file.
    if (!IS_WINDOWS && (isPlaying || pending.length || Date.now() < phoneBusyUntil || finishingPid() !== null)) {
      // The open files cost nothing to look at; pw-dump does, so it is asked every few rounds only.
      if (spokenlyHoldsMic()) stop('Spokenly is recording');
      else if (round % PW_DUMP_EVERY === 0 && await spokenlyIsRecording()) stop('Spokenly is recording');
    }
    await sleep(LISTEN_POLL_MS);
  }
}

// ---- The spool folder ---------------------------------------------------------------------------------------

function readSpool() {
  let names;
  try { names = fs.readdirSync(SPOOL).sort(); } catch (_) { return; }
  const now = Date.now();
  for (const name of names) {
    const file = path.join(SPOOL, name);
    if (name === 'STOP') {
      fs.rmSync(file, { force: true });
      stop('STOP file');
      continue;
    }
    if (!name.endsWith('.txt')) continue;
    let stat;
    try { stat = fs.statSync(file); } catch (_) { continue; }
    if (now - stat.mtimeMs < SETTLE_MS) continue;
    const text = fs.readFileSync(file, 'utf8');
    fs.rmSync(file, { force: true });
    if (now - stat.mtimeMs > STALE_MS) { log(`skipped a stale message (${Math.round((now - stat.mtimeMs) / 1000)} s old)`); continue; }
    say(text);
  }
}

// ---- Main ---------------------------------------------------------------------------------------------------

async function main() {
  if (!process.argv[2]) { console.error('Usage: node mouth.cjs <spool folder> [--from-mod]'); process.exit(2); }
  fs.mkdirSync(SPOOL, { recursive: true });

  // Set up before the lock, so a mouth still waiting for it can be let go of as well.
  const parent = process.ppid;
  const quit = signal => {
    log(`exiting (${signal})`);
    // The air moved to another chat, or the app closed: the sentence playing is said to its end, the ones after it are
    // not. Its player outlives this program (it is no child of it, see play()), and the next mouth waits for it. The
    // phone does the same.
    if (player && IS_WINDOWS) {
      // The note was written as the sentence started; the player hears its input end and ends after it.
      log(`the sentence playing is said to its end (player.ps1 ${player.pid})`);
    } else if (player) {
      leaveFinishing(player.pid);
      log(`the sentence playing is said to its end (pw-play ${player.pid})`);
    }
    if (winPlayer) winPlayer.child.stdin.end();
    if (phoneLastClip > 0 && Date.now() - phoneLastClip < PHONE_KEEP_MS) finishPhone();
    releaseLock();
    try { fs.rmSync(CLIP, { force: true }); } catch (_) {}
    process.exit(0);
  };
  process.on('SIGTERM', () => quit('SIGTERM'));
  process.on('SIGINT', () => quit('SIGINT'));
  if (FROM_MOD) {
    // Windows gives an orphan no new parent: there the parent is looked for itself.
    setInterval(() => { if (process.ppid !== parent || (IS_WINDOWS && !isAlive(parent))) quit('parent gone'); }, 2000);
    process.stdout.on('error', () => quit('stdout closed'));
    setInterval(() => process.stdout.write('.'), TICK_MS);
  }

  if (!(await takeLock())) { log(`another mouth is running; exiting (from mod: ${FROM_MOD})`); process.exit(0); }
  // Whatever waited while no mouth ran is old news.
  for (const name of fs.readdirSync(SPOOL)) fs.rmSync(path.join(SPOOL, name), { force: true });
  log(`started (from mod: ${FROM_MOD}, parent ${process.ppid})`);
  if (IS_WINDOWS) startWinPlayer();  // ready before the first sentence

  readMixer();
  readHeardFrom();
  setInterval(() => { readMixer(); readHeardFrom(); }, MIXER_POLL_MS);
  setInterval(readSpool, SPOOL_POLL_MS);
  listenLoop();
}

main().catch(e => { log(`fatal: ${e.stack || e.message}`); releaseLock(); process.exit(1); });
