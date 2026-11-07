'use strict';
// One sentence in Claude's voice, for the console's "Hear Claude" (Settings, and the welcome): synthesized as the mouth
// does (edge-tts.js) and played once with pw-play, at the voice's volume, as a stream named "Claude voice" so the
// console's graph and the other sounds' ducking take it as Claude speaking. On Windows it plays through player.ps1,
// as the mouth's sentences do there. Ends when the sentence has played.
//
// Usage: node sample.cjs <language> <male|female> <volume 0-100> <text>
// Exit: 0 played, 1 no sound came back (no network…), 2 wrong arguments.

const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');
const { speak, voiceFor } = require('./edge-tts.js');

const PW_PLAY = process.env.MOUTH_PLAYER || '/usr/bin/pw-play';
const IS_WINDOWS = process.platform === 'win32';

async function main() {
  const [language, gender, volume, ...words] = process.argv.slice(2);
  const text = words.join(' ').trim();
  const percent = Number(volume);
  if (!voiceFor(language, gender) || !text || !Number.isFinite(percent)) {
    console.error('Usage: node sample.cjs <language> <male|female> <volume 0-100> <text>');
    process.exit(2);
  }
  let audio;
  try {
    audio = await speak({ text, language, voice: gender });
  } catch (e) {
    console.error(`no sound: ${e.message}`);
    process.exit(1);
  }
  const clip = path.join(os.tmpdir(), `claude-voice-sample-${process.pid}.mp3`);
  fs.writeFileSync(clip, audio);
  const gain = Math.pow(Math.max(0, Math.min(100, percent)) / 100, 3);  // as the mouth hears the slider
  const props = '{ application.name = "Claude voice" node.name = "claude-voice-sample" state.restore-props = false }';
  const player = IS_WINDOWS ? playOnWindows(clip, gain)
    : spawn(PW_PLAY, ['--volume', gain.toFixed(6), '-P', props, clip], { stdio: 'ignore' });
  const done = () => { try { fs.rmSync(clip, { force: true }); } catch (_) {} };
  process.on('SIGTERM', () => { player.kill('SIGTERM'); done(); process.exit(0); });
  player.on('error', e => { console.error(`pw-play: ${e.message}`); done(); process.exit(1); });
  player.on('close', () => { done(); process.exit(0); });
}

// The sentence handed to player.ps1 as its only one: its input ends with it, so it plays it and ends. No mixer file:
// the volume asked stays. A home folder's letters past ASCII go as \u escapes (PowerShell reads its system code page).
function playOnWindows(clip, gain) {
  const player = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File',
    path.join(__dirname, 'player.ps1'), '-Mixer', path.join(os.tmpdir(), 'no-mixer.json')],
  { stdio: ['pipe', 'ignore', 'ignore'], windowsHide: true });
  const line = JSON.stringify({ file: clip, gain })
    .replace(/[\u007f-\uffff]/g, c => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`);
  player.stdin.on('error', () => {});
  player.stdin.end(`${line}\n`);
  return player;
}

main();
