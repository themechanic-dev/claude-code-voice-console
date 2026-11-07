'use strict';
// Turns one chat message (Markdown) into the sentences worth hearing. Code blocks, paths and commands, links,
// table rules and emoji are dropped; table rows are read as lists; headings and list markers become plain lines.

const FENCE_RE = /```[\s\S]*?(?:```|$)/g;
const EMOJI_RE = /\p{Extended_Pictographic}️?/gu;
// Inline code that is a path, a command, a file name or an identifier is not worth reading aloud.
const CODE_NOT_SPOKEN_RE = /[\/\\_=$~{}<>|]|^-{1,2}\w|^[\w-]+(?:\.[\w-]+)+$|^\S+\(.*\)$/i;
const FILE_EXTENSION_RE = /([\p{L}\p{N}_-])\.(?:md|js|cjs|mjs|ts|tsx|json|py|sh|txt|html)\b/giu;
const SHORT_FRAGMENT = 25;   // shorter pieces ride with the next one: fewer requests, steadier speech
const LONG_SENTENCE = 320;   // longer ones are cut at commas so the first sound comes sooner

function cleanLine(line) {
  if (/^\|?\s*:?-{3,}/.test(line)) return '';                       // table rule: |---|---|
  if (line.startsWith('|')) line = line.split('|').map(cell => cell.trim()).filter(Boolean).join(', ');
  return line
    .replace(/^#{1,6}\s+/, '')                                       // headings
    .replace(/^>\s?/, '')                                            // quotes
    .replace(/^(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?/, '')           // list markers, task boxes
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')                       // links and images: their text
    .replace(/https?:\/\/\S+/g, '')                                  // bare addresses
    .replace(/`([^`]*)`/g, (_, code) => (CODE_NOT_SPOKEN_RE.test(code.trim()) || code.length > 30 ? '' : code))
    .replace(/\*\*|__/g, '')                                         // bold
    .replace(/(^|\s)\*(\S[^*]*?)\*(?=\s|$|[.,;:!?])/g, '$1$2')       // italic
    .replace(EMOJI_RE, '')
    .replace(FILE_EXTENSION_RE, '$1')                                // "HOW-IT-WORKS.md": the name, not "dot md"
    .replace(/\s\/(?=\s|[.,;:!?]|$)/g, '')                           // a slash left between dropped items
    .replace(/\s*[→←⇒·]\s*/g, ', ')
    .replace(/\(\s*\)/g, '')
    .replace(/\s+([.,;:!?])/g, '$1')
    .replace(/\s{2,}/g, ' ')
    .replace(/^[\s,.;:]+/, '')
    .trim();
}

function splitLong(sentence) {
  if (sentence.length <= LONG_SENTENCE) return [sentence];
  const parts = [];
  let current = '';
  for (const piece of sentence.split(/(?<=,)\s+/)) {
    if (current && (current + ' ' + piece).length > LONG_SENTENCE) {
      parts.push(current);
      current = piece;
    } else {
      current = current ? `${current} ${piece}` : piece;
    }
  }
  if (current) parts.push(current);
  return parts;
}

/** Markdown of one message -> the sentences to speak, in order. */
function toSpeech(markdown) {
  const sentences = [];
  for (const raw of String(markdown || '').replace(FENCE_RE, '\n').split('\n')) {
    let line = cleanLine(raw.trim());
    if (!/[\p{L}\p{N}]/u.test(line)) continue;
    if (/https?:\/\//.test(raw) && /^[^.!?]{1,30}:$/.test(line)) continue;   // "Sources:" once its links are gone
    if (!/[.!;?…:]$/.test(line)) line += '.';                       // a pause at every line end
    let pending = '';
    for (const piece of line.split(/(?<=[.!;?…])\s+/)) {
      pending = pending ? `${pending} ${piece}` : piece;
      if (pending.length >= SHORT_FRAGMENT) {
        sentences.push(...splitLong(pending));
        pending = '';
      }
    }
    if (pending) sentences.push(pending);
  }
  return sentences;
}

module.exports = { toSpeech };
