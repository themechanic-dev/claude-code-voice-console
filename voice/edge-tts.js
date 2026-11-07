'use strict';
// Microsoft edge-tts (the Read Aloud voices) — in-process, the same engine, voices and token as Android
// (torque-android: EdgeGec.kt + MainActivity.edgeTtsSynth).
//
// Replaces the bundled Python tts_server (PyInstaller + edge-tts). Since ~13/10/2026 Microsoft rejects the
// old v1 "Sec-MS-GEC" token with 403, so every sentence on desktop fell through to speechSynthesis — silent
// on most Linux systems. Doing it here means a future token change is an app update, not two rebuilt binaries.
//
// Token v2 = "<CS64 checksum, 16 hex>-<SHA-256, 64 hex>", ported from generate_sec_ms_gec_v2 in
// rany2/edge-tts 7.3.1 (src/edge_tts/drm.py). The SHA-256 runs over a fixed 57-byte secret prefix followed by
// the ticks string; the secret's effect is baked into a mid-block state and schedule constants.
// 32-bit arithmetic: Math.imul for products, "| 0" after sums (mod 2^32, like the Python "& 0xFFFFFFFF").
// tools/dev/edge-gec-test.js checks this file against vectors produced by the Python original.

const crypto = require('crypto');
const WebSocket = require('ws');

const TRUSTED_CLIENT_TOKEN = '6A5AA1D4EAFF4E9FB37E23D68491D6F4';
// "<token version>-<Chromium version>", from rany2/edge-tts constants.py. On a 403, compare with the latest
// edge-tts FIRST: in 10/2026 the fix was a new token algorithm, not a newer Chromium number.
const SEC_MS_GEC_VERSION = '2-143.0.3650.75';
const WSS_URL = 'wss://speech.platform.bing.com/consumer/speech/synthesize/readaloud/edge/v1';
const USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) ' +
  'Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0';
const WIN_EPOCH_SEC = 11644473600;

// ---- Token v2 ---------------------------------------------------------------------------------------------

const i32 = a => Int32Array.from(a);   // ToInt32: 0xFD9FBEA2 -> the same bits as a signed 32-bit int

// FIPS 180-4 initial hash value.
const INITIAL = i32([0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A, 0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19]);
// Working registers after rounds 0..13 over the secret prefix.
const STATE_AT_14 = i32([0xFD9FBEA2, 0x91243CE7, 0xBE499094, 0xCD2E1E0A, 0x6C006F49, 0x04BD35AB, 0xFEB0A7E4, 0x03EFFBD2]);
// Contributions of the secret words to schedule words 16..29.
const SCHEDULE = i32([0xEB24BF9E, 0x1558691F, 0xA0C09EE2, 0x0CFA32BA, 0xA622EE8C, 0xD1DD9491, 0xC0DD25A0,
  0xF9E70AB6, 0xF0C31573, 0x7058CE4E, 0x7188E606, 0x00E5AB33, 0xD258B060, 0x72766564]);
const K = i32([
  0x428A2F98, 0x71374491, 0xB5C0FBCF, 0xE9B5DBA5, 0x3956C25B, 0x59F111F1, 0x923F82A4, 0xAB1C5ED5,
  0xD807AA98, 0x12835B01, 0x243185BE, 0x550C7DC3, 0x72BE5D74, 0x80DEB1FE, 0x9BDC06A7, 0xC19BF174,
  0xE49B69C1, 0xEFBE4786, 0x0FC19DC6, 0x240CA1CC, 0x2DE92C6F, 0x4A7484AA, 0x5CB0A9DC, 0x76F988DA,
  0x983E5152, 0xA831C66D, 0xB00327C8, 0xBF597FC7, 0xC6E00BF3, 0xD5A79147, 0x06CA6351, 0x14292967,
  0x27B70A85, 0x2E1B2138, 0x4D2C6DFC, 0x53380D13, 0x650A7354, 0x766A0ABB, 0x81C2C92E, 0x92722C85,
  0xA2BFE8A1, 0xA81A664B, 0xC24B8B70, 0xC76C51A3, 0xD192E819, 0xD6990624, 0xF40E3585, 0x106AA070,
  0x19A4C116, 0x1E376C08, 0x2748774C, 0x34B0BCB5, 0x391C0CB3, 0x4ED8AA4A, 0x5B9CCA4F, 0x682E6FF3,
  0x748F82EE, 0x78A5636F, 0x84C87814, 0x8CC70208, 0x90BEFFFA, 0xA4506CEB, 0xBEF9A3F7, 0xC67178F2]);
// Round 14 of the first block also carries the secret's last byte (K[14] + 0x2E000000).
const ADJUSTMENT = 0xC9DC06A7 | 0;
const K_FIRST_BLOCK = Int32Array.from(K); K_FIRST_BLOCK[14] = ADJUSTMENT;
const SIGMA0_ADJUSTMENT = 0x059C0B80;
const SIGMA1_ADJUSTMENT = 0x000B92C0;

const CS64_MUL = i32([0xE82E91B1, 0x44DE24C6, 0x3BEB65BC, 0xC89C5933, 0x8D1EC211, 0x314EF5D5, 0xE92491B1,
  0xF0A5B9D5, 0x06064CF3, 0xDA79FA60, 0xBED20560, 0x89F9C9F8, 0x35FA38C6, 0xCB49E3C6]);
const CS64_OFF = i32([0xB32700D0, 0x88DFF51D, 0x29514038, 0xB328CBDF, 0xD405B4D5, 0x26E55F3C, 0x607801C6,
  0x82B2C1FB, 0xFA51A3DA, 0x207CC464, 0x3C3C74F3, 0xD2D14B61, 0xBB04A2C1, 0xC5626167]);
const CS64_FACTOR = 0x82893933 | 0;
const CS64_ADJUSTMENT0 = 0xF2F90B1A | 0;
const CS64_ADJUSTMENT1 = 0x0B1A0000;
const M_EVEN = 0xEF0569FB | 0, M_ODD = 0xC31713DB | 0;
const Q1 = 0x76F50F34, Q1_MIX = 0xC3EFEA97 | 0, Q2 = 0x1881CE3C, Q2_MIX = 0x35BD1EC9;
const S1 = 0xCF98B111 | 0, S2 = 0x87085B9F | 0, S3 = 0x12CEB96D, S4 = 0x257E1D83;
const T1 = 0xA27416F5 | 0, T2 = 0xD38396FF | 0, T3 = 0x7C932B89, T4 = 0xBFA49F69 | 0;

const rotr = (x, n) => (x >>> n) | (x << (32 - n));
const rol16 = x => (x << 16) | (x >>> 16);
const sigma0 = x => rotr(x, 7) ^ rotr(x, 18) ^ (x >>> 3);
const sigma1 = x => rotr(x, 17) ^ rotr(x, 19) ^ (x >>> 10);

function expand(w, from) {
  for (let i = from; i < 64; i++) w[i] = (sigma1(w[i - 2]) + w[i - 7] + sigma0(w[i - 15]) + w[i - 16]) | 0;
}

// Standard SHA-256 compression rounds [first, 64) — the first block resumes at round 14.
function rounds(state, w, first, k) {
  let [a, b, c, d, e, f, g, h] = state;
  for (let i = first; i < 64; i++) {
    const t1 = (h + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + (g ^ (e & (f ^ g))) + k[i] + w[i]) | 0;
    const t2 = ((rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & b) | (c & (a | b)))) | 0;
    h = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
  }
  return [a, b, c, d, e, f, g, h];
}

// State after the first block = secret (57 bytes) + data[0..6]. Words 0..13 belong to the secret and are
// never read here; word 14 holds the secret's last byte, whose effect the adjustments put back.
function firstBlockState(d) {
  const w = new Int32Array(64);
  w[14] = (d[0] << 16) | (d[1] << 8) | d[2];
  w[15] = d.readInt32BE(3);
  for (let i = 16; i <= 29; i++) {
    let v = SCHEDULE[i - 16];
    v += i === 16 ? (sigma1(w[i - 2]) ^ SIGMA1_ADJUSTMENT) : sigma1(w[i - 2]);
    if (i >= 21) v += w[i - 7];
    if (i === 29) v += sigma0(w[14]) ^ SIGMA0_ADJUSTMENT;
    w[i] = v | 0;
  }
  w[30] = (sigma1(w[28]) + w[23] + sigma0(w[15]) + w[14] + ADJUSTMENT - K[14]) | 0;
  expand(w, 31);
  const work = rounds(STATE_AT_14, w, 14, K_FIRST_BLOCK);
  return INITIAL.map((x, i) => (x + work[i]) | 0);
}

function sha256(data) {
  if (data.length < 7) throw new Error('token data must be at least 7 bytes');
  const length = 57 + data.length;
  const tail = data.length - 7;
  const zeros = (((55 - length) % 64) + 64) % 64;
  const padded = Buffer.alloc(tail + 1 + zeros + 8);
  data.copy(padded, 0, 7);
  padded[tail] = 0x80;
  padded.writeBigUInt64BE(BigInt(length) * 8n, padded.length - 8);
  let state = firstBlockState(data);
  for (let off = 0; off < padded.length; off += 64) {
    const w = new Int32Array(64);
    for (let j = 0; j < 16; j++) w[j] = padded.readInt32BE(off + 4 * j);
    expand(w, 16);
    const work = rounds(state, w, 0, K);
    state = state.map((x, i) => (x + work[i]) | 0);
  }
  const out = Buffer.alloc(32);
  for (let i = 0; i < 8; i++) out.writeInt32BE(state[i], 4 * i);
  return out;
}

// Returns the two 32-bit words of the checksum, in token order.
function cs64(data, digest) {
  const keyA = digest.readInt32LE(0) | 1;
  const keyB = digest.readInt32LE(4) | 1;
  const factorA = Math.imul(keyA, CS64_FACTOR);
  const factorB = Math.imul(keyB, CS64_FACTOR);

  // "\0" + data, little-endian words, zero-padded to an even count.
  let nWords = Math.ceil((1 + data.length) / 4);
  if (nWords % 2) nWords++;
  const bytes = Buffer.alloc(nWords * 4);
  data.copy(bytes, 1);

  const n = 14 + nWords;
  const terms = new Int32Array(n), offsets = new Int32Array(n);
  for (let i = 0; i < 14; i++) {
    terms[i] = Math.imul(CS64_MUL[i], i % 2 === 0 ? factorA : factorB);
    offsets[i] = CS64_OFF[i];
  }
  for (let i = 0; i < nWords; i++) {
    const word = bytes.readInt32LE(4 * i);
    let term = Math.imul(word, i % 2 === 0 ? keyA : keyB);
    let offset = Math.imul(rol16(word), i % 2 === 0 ? M_EVEN : M_ODD);
    if (i === 0) { term = (term + Math.imul(CS64_ADJUSTMENT0, factorA)) | 0; offset = (offset + CS64_ADJUSTMENT1) | 0; }
    terms[14 + i] = term;
    offsets[14 + i] = offset;
  }

  let swapAcc = 0, swapLast = 0, state = 0, acc = 0;
  for (let i = 0; i < n; i += 2) {
    const x = terms[i], y = terms[i + 1];
    let q = Math.imul(rol16((offsets[i] + x) | 0), Q1);
    swapAcc = (swapAcc + Math.imul(rol16(q), Q1_MIX) + q) | 0;
    q = Math.imul(rol16((offsets[i + 1] + y) | 0), Q2);
    swapLast = (Math.imul(rol16(q), Q2_MIX) + q) | 0;
    swapAcc = (swapAcc + swapLast) | 0;

    state = (Math.imul(state, keyA) + x) | 0;
    state = Math.imul(rol16(state), S1);
    state = Math.imul(rol16(state), S2);
    state = Math.imul(rol16(state), S3);
    state = Math.imul(rol16(state), S4);
    acc = (acc + state) | 0;
    let t = (Math.imul(state, keyB) + y) | 0;
    t = Math.imul(rol16(t), T1);
    t = Math.imul(rol16(t), T2);
    state = Math.imul(rol16(Math.imul(rol16(t), T3)), T4);
    acc = (acc + state) | 0;
  }
  return [swapLast ^ state, swapAcc ^ acc];
}

// The full token for unixSec (seconds since 1970, already corrected for clock skew).
function secMsGec(unixSec, trusted = TRUSTED_CLIENT_TOKEN) {
  let t = Math.floor(unixSec) + WIN_EPOCH_SEC;
  t -= t % 300;                                                   // valid for 5 minutes
  // BigInt: ticks are ~1.3e17, beyond 2^53 — Number.toString() would round the digits.
  const data = Buffer.from((BigInt(t) * 10000000n).toString() + trusted, 'ascii');
  const digest = sha256(data);
  const cs = Buffer.alloc(8);
  const [c0, c1] = cs64(data, digest);
  cs.writeInt32LE(c0, 0); cs.writeInt32LE(c1, 4);
  return cs.toString('hex').toUpperCase() + '-' + digest.toString('hex').toUpperCase();
}

// ---- Synthesis ---------------------------------------------------------------------------------------------

// Adjusted only if a 403 reveals the computer's clock is off (from the server Date header) — self-healing.
let clockSkewSec = 0;

// Claude's voice in each language the console offers, male and female. Measured 2026-11-02: each answers, but
// el-GR-AthinaNeural and ru-RU-DmitryNeural give no sound any more (three tries each), so a multilingual voice, which
// reads any language, stands in for them.
const VOICES = {
  'el-GR': { male: 'el-GR-NestorasNeural', female: 'en-US-AvaMultilingualNeural' },
  'en-US': { male: 'en-US-GuyNeural', female: 'en-US-AriaNeural' },
  'en-GB': { male: 'en-GB-RyanNeural', female: 'en-GB-SoniaNeural' },
  'de-DE': { male: 'de-DE-ConradNeural', female: 'de-DE-KatjaNeural' },
  'fr-FR': { male: 'fr-FR-HenriNeural', female: 'fr-FR-DeniseNeural' },
  'es-ES': { male: 'es-ES-AlvaroNeural', female: 'es-ES-ElviraNeural' },
  'it-IT': { male: 'it-IT-DiegoNeural', female: 'it-IT-ElsaNeural' },
  'pt-PT': { male: 'pt-PT-DuarteNeural', female: 'pt-PT-RaquelNeural' },
  'nl-NL': { male: 'nl-NL-MaartenNeural', female: 'nl-NL-ColetteNeural' },
  'pl-PL': { male: 'pl-PL-MarekNeural', female: 'pl-PL-ZofiaNeural' },
  'tr-TR': { male: 'tr-TR-AhmetNeural', female: 'tr-TR-EmelNeural' },
  'ru-RU': { male: 'en-US-AndrewMultilingualNeural', female: 'ru-RU-SvetlanaNeural' },
};

// The voice of a language ('de-DE'…) and 'male' or 'female' (male when not said); null for a language not offered.
function voiceFor(language, gender) {
  const table = VOICES[language];
  return table ? table[gender === 'female' ? 'female' : 'male'] : null;
}

const EL = VOICES['el-GR'];
const EN = VOICES['en-US'];
const GREEK_RE = /[Ͱ-Ͽἀ-῿]/;

// Same rule as Android: engine 'edge' (Greek UI) locks the Greek voice for the whole message (numbers and
// Latin words read in Greek); 'xtts' (English UI) picks by content; otherwise by content or an 'el' hint.
function pickVoice({ text, lang, voice, engine }) {
  const e = String(engine || '').toLowerCase();
  const hasGreek = GREEK_RE.test(text || '');
  const greek = e === 'edge' ? true : e === 'xtts' ? hasGreek : (hasGreek || String(lang || '').startsWith('el'));
  const table = greek ? EL : EN;
  return table[voice] || table.female;
}

const xmlEscape = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&apos;');

// e.g. "Fri Oct 16 2026 21:56:20 GMT+0000 (Coordinated Universal Time)" — the format Edge itself sends.
function edgeDate() {
  const d = new Date();
  const DAY = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const p = n => String(n).padStart(2, '0');
  return `${DAY[d.getUTCDay()]} ${MON[d.getUTCMonth()]} ${p(d.getUTCDate())} ${d.getUTCFullYear()} ` +
    `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}:${p(d.getUTCSeconds())} GMT+0000 (Coordinated Universal Time)`;
}

// One WebSocket round trip -> MP3 bytes. Rejects with "HTTP <code>" on a refused upgrade.
function synthOnce(text, voiceName, ratePct, timeoutMs) {
  return new Promise((resolve, reject) => {
    const connId = crypto.randomUUID().replace(/-/g, '');
    const reqId = crypto.randomUUID().replace(/-/g, '');
    const url = `${WSS_URL}?TrustedClientToken=${TRUSTED_CLIENT_TOKEN}&ConnectionId=${connId}` +
      `&Sec-MS-GEC=${secMsGec(Date.now() / 1000 + clockSkewSec)}&Sec-MS-GEC-Version=${SEC_MS_GEC_VERSION}`;
    const ws = new WebSocket(url, {
      headers: {
        'Pragma': 'no-cache',
        'Cache-Control': 'no-cache',
        'Origin': 'chrome-extension://jdiccldimpdaibmpdkjnbmckianbfold',
        'User-Agent': USER_AGENT,
        'Accept-Language': 'en-US,en;q=0.9',
      },
      handshakeTimeout: 10000,
    });
    const chunks = [];
    let settled = false;
    const finish = (err) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try { ws.terminate(); } catch (_) {}
      if (err) reject(err);
      else resolve(Buffer.concat(chunks));
    };
    const timer = setTimeout(() => finish(new Error('timeout')), timeoutMs);

    ws.on('open', () => {
      const date = edgeDate();
      const rate = (ratePct >= 0 ? '+' : '') + ratePct + '%';
      const ssml = `<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='en-US'>` +
        `<voice name='${voiceName}'><prosody pitch='+0Hz' rate='${rate}' volume='+0%'>${xmlEscape(text)}</prosody></voice></speak>`;
      ws.send(`X-Timestamp:${date}\r\nContent-Type:application/json; charset=utf-8\r\nPath:speech.config\r\n\r\n` +
        '{"context":{"synthesis":{"audio":{"metadataoptions":{"sentenceBoundaryEnabled":"false","wordBoundaryEnabled":"false"},' +
        '"outputFormat":"audio-24khz-48kbitrate-mono-mp3"}}}}');
      // The trailing "Z" after the date is what Edge sends here too.
      ws.send(`X-RequestId:${reqId}\r\nContent-Type:application/ssml+xml\r\nX-Timestamp:${date}Z\r\nPath:ssml\r\n\r\n${ssml}`);
    });
    ws.on('message', (data, isBinary) => {
      if (!isBinary) {
        if (data.toString().includes('Path:turn.end')) finish(null);
        return;
      }
      if (data.length < 2) return;
      const headerLen = data.readUInt16BE(0);
      const start = 2 + headerLen;
      if (start > data.length) return;
      if (data.toString('ascii', 2, start).includes('Path:audio') && start < data.length) chunks.push(data.subarray(start));
    });
    ws.on('unexpected-response', (_req, res) => {
      const code = res.statusCode;
      if (code === 403 && res.headers.date) {
        // Likely clock skew — read the server Date and correct so the NEXT call self-heals.
        const server = Date.parse(res.headers.date);
        if (!Number.isNaN(server)) clockSkewSec = Math.round((server - Date.now()) / 1000);
      }
      res.resume();
      finish(new Error(`HTTP ${code}`));
    });
    ws.on('error', (e) => finish(e));
    ws.on('close', () => finish(null));          // closed before turn.end: whatever arrived (empty -> error below)
  });
}

// Control characters the service rejects (same set edge-tts replaces).
const cleanText = t => String(t || '').replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, ' ').replace(/\s+/g, ' ').trim();

/**
 * Synthesize text -> MP3 Buffer. payload: { text, language, voice: 'male'|'female', ratePct } — `language` one of
 * VOICES ('de-DE'…); without it, the older { lang, engine } pick between Greek and English (pickVoice).
 * One attempt (the page's fetchTts already retries); a 403 that moved the clock correction retries once.
 */
async function speak(payload, { timeoutMs = 20000 } = {}) {
  const text = cleanText(payload && payload.text);
  if (!text) throw new Error('no text');
  const voiceName = voiceFor(payload.language, payload.voice) || pickVoice({ ...payload, text });
  const ratePct = Math.max(-50, Math.min(30, parseInt(payload && payload.ratePct, 10) || 0));
  const skewBefore = clockSkewSec;
  let audio;
  try {
    audio = await synthOnce(text, voiceName, ratePct, timeoutMs);
  } catch (e) {
    if (!/HTTP 403/.test(e.message) || Math.abs(clockSkewSec - skewBefore) < 60) throw e;
    audio = await synthOnce(text, voiceName, ratePct, timeoutMs);
  }
  if (!audio.length) throw new Error('No audio was received');
  return audio;
}

module.exports = { speak, secMsGec, pickVoice, voiceFor, VOICES, _sha256: sha256, _cs64: cs64 };
