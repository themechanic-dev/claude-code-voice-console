import type { EngineInterface, Register } from 'claude-code'

// Probe bridge: Spokenly writes one JSON file per dictation into
// ~/.local/share/Spokenly/History/<day>/. Dictations made in the "Claude" mode
// (output: Save to History Only) are typed nowhere; this module picks those up
// and submits them as the person's own words to the session on air. Every other
// mode's entry is dropped as soon as its mode tag is seen: its text is never
// kept, logged or sent.
//
// On air: one session at a time, the running session the person last opened,
// typed or spoke in. The desktop app shows one chat at a time and attaches to
// the chat it shows (a phone attaches the same way), so opening a chat counts
// as writing to it. Each session keeps a small file in
// ~/.local/state/voice-bridge/sessions/, rewritten every few seconds while it
// runs, with the moment the person last opened or wrote to it. A turn the person
// did not start (a notification, another session, a schedule, a message the
// desktop app writes by itself) never moves the air, and neither does a session
// starting. Only the session on air answers a voice message, reads its texts
// aloud and runs the mouth.
//
// A voice message interrupts Claude: when one arrives while the main loop's
// turn is running, that turn is stopped first (as the Stop button does), so
// the message is read at once instead of waiting until Claude is done. What
// was queued before the words (a background task's news, held back by an open
// question with choices; another chat's message; a schedule) does not go
// ahead of them: while they wait, it is held back, and sent right after them,
// so Claude reads the person's words first and nothing is lost.
//
// Claude's voice: every text Claude shows in the chat (main loop only) of the
// session on air is written as a .txt file into ~/.local/state/voice-bridge/speak/,
// where the "mouth" (voice/mouth.cjs in the project, run by the session on air)
// reads it aloud. A voice message first drops a STOP file there, so Claude falls
// silent the moment the person speaks.
//
// The console (a separate program) reads the session files too: each also
// carries the chat's title as the desktop app shows it, the session's folder,
// and whether the session holds the air.
//
// The phone: the console leaves each request of a paired phone as one JSON file
// in ~/.local/state/voice-bridge/inbox/, one at a time. {"kind": "message",
// "text"} goes to the session on air the way a voice message does; {"kind":
// "air", "chat": <session id>} puts that session on air, as opening it in the
// app does. The console leaves the same air request when the person clicks a
// chat in its own window, with "from": "computer" added, and a message of the
// files picked in its conversation window the same way. Every running
// session reads the folder; the one a request is for
// takes it by deleting its file, and only a session whose delete succeeded acts
// on it, so a request is acted on once. A file still there is a request no chat
// took: the console takes it back after a few seconds and tells the phone.
//
// Where Claude's voice is heard: where the person last spoke or wrote from. A
// message or an air change from the phone (or a prompt from the Claude app on
// a phone) sends it to the phone; a dictation, a prompt typed on the computer,
// opening a chat there or clicking one in the console brings it back to the
// computer's speakers. Written as
// {"from": "phone" | "computer", "at"} to ~/.local/state/voice-bridge/heard-from.json,
// which the mouth reads.
//
// Files: the console names the files the person sends at the end of a
// message, one "[Attached: <path>]" line each, for Claude to open. Files picked
// in the console's conversation window wait for the next voice message: the
// console lists them in ~/.local/state/voice-bridge/attach-next.json, and the
// session that sends the dictation takes the list (deleting it, as a request
// is taken) and names them at its end.

const PLUGIN_NAME = 'spokenly-bridge'
// Spokenly's settings (its Linux app's folder, under HOME), where its modes are kept, and the mode this bridge
// listens to: the one named "Claude", saved to history only so it is typed nowhere. Found by its name, since each
// person's mode has an id of its own. Only the modes are read from the file; nothing else in it is kept or logged.
const SPOKENLY_SETTINGS = '.local/share/app.spokenly.linux/settings.json'
const CLAUDE_MODE_NAME = 'claude'
const POLL_MS = 1000
// A running session rewrites its file this often; a file not rewritten for ALIVE_MS belongs to a session that is gone.
const HEARTBEAT_MS = 5000
const ALIVE_MS = 15_000
// A mouth that ended while its session is on air is started again after this.
const MOUTH_RETRY_MS = 10_000
// How often the chat's title is read again from the desktop app's record of it (a chat can be renamed).
const TITLE_REFRESH_MS = 30_000
// Where a prompt the person wrote comes from: Enter in a terminal, the desktop app (an SDK host), the phone,
// or the follow-up of a click in the app.
const PERSON_ORIGINS: ReadonlySet<string> = new Set(['composer', 'sdk', 'bridge', 'auto-continuation'])
// Of those, where the person is: at the computer, or on a phone (Remote Control). The follow-up of a click says
// nothing new about it.
const HEARD_FROM_ORIGIN: Readonly<Record<string, HeardFrom>> = { composer: 'computer', sdk: 'computer', bridge: 'phone' }
// Messages the desktop app writes into a session by itself; they arrive the way typed ones do. It also puts notes of its
// own in front of what the person typed (a <system-reminder> naming the linked sessions, say): a message is the app's
// only when nothing of the person's is left after them. Measured 2026-11-03: typed messages that carried a
// linked-sessions note did not move the air.
const APP_MESSAGE_RE = /^\s*<(side-sessions-event|ci-monitor-event|system-reminder|task-notification)[\s>]/
const APP_NOTE_RE = /^\s*<(side-sessions-event|ci-monitor-event|system-reminder|task-notification)[\s>][\s\S]*?<\/\1>/

export function isAppMessage(text: string): boolean {
  let rest = text
  for (let note = APP_NOTE_RE.exec(rest); note !== null; note = APP_NOTE_RE.exec(rest)) rest = rest.slice(note[0].length)
  return rest.trim() === '' || APP_MESSAGE_RE.test(rest)  // only notes, or one the app did not close
}
// How many prompts' origins the session's file keeps, to check the rule above against what arrives (never the text).
const PROMPT_NOTES = 20
// How many client comings and goings the session's file keeps.
const CLIENT_NOTES = 40
// The newest two day folders, so a dictation around midnight is still found
// without depending on the time zone this module runs in.
const DAY_FOLDERS = 2
// A file read while Spokenly is still writing it is retried, then given up.
const PARSE_RETRIES = 10
// The mouth (voice/mouth.cjs of this project), found from the bridge's own folder: beside it first (a copy of the
// bridge that carries its voice folder), then where this repository keeps it, two folders up (probe/spokenly-bridge
// and voice/ side by side). Run with the node the shell finds, or the system's.
const MOUTH_PLACES = ['voice/mouth.cjs', '../../voice/mouth.cjs']
const NODE_FALLBACK = '/usr/bin/node'
// A phone's request is taken by deleting its file: the delete that succeeds is the one session that acts on it.
const RM = '/usr/bin/rm'
// Windows has none of the commands above (no sh, rm, find or grep): node, which the mouth needs anyway, removes files
// there, its exit code saying whether this run removed the file (a file already gone fails, as rm does).
const NODE_WINDOWS = 'node.exe'
const UNLINK_JS = "require('fs').unlinkSync(process.argv[1])"
const UNLINK_ALL_JS = "for (const p of process.argv.slice(1)) { try { require('fs').unlinkSync(p) } catch (_) {} }"
// A session's file is of no use after a day (find's -mmin +1440 on Linux).
const SESSION_FILE_MAX_AGE_MS = 24 * 60 * 60 * 1000
// The desktop app's records lie a few folders down (claude-code-sessions/<account>/<organization>/local_*.json).
const APP_RECORD_DEPTH = 4

/** Whether a path names a file from the root: "/…" on Linux, "C:\…" or "C:/…" on Windows. */
export function isAbsolutePath(path: string): boolean {
  return path.startsWith('/') || /^[A-Za-z]:[\\/]/.test(path)
}
// The console's `desk` command (the desktop's apps and windows), where the console puts it: under HOME on Linux, under
// LOCALAPPDATA on Windows, as vcdesk.cmd (Windows' own `desk` is its display settings). Git Bash, Claude's shell on
// Windows, finds it only with its ".cmd" (measured 2026-11-03); PowerShell and cmd find it either way.
const DESK_LINUX = '.local/bin/desk'
const DESK_WINDOWS = 'Microsoft/WindowsApps/vcdesk.cmd'
const DESK_SECTION_ID = `${PLUGIN_NAME}:desk`

/** What every chat is told about the `desk` command (`command`, found at `path`) while it is in place. */
export function deskInstructions(command: string, path: string): string {
  return [
    '# The desktop\'s apps and windows (Voice Console)',
    `This computer has Voice Console's \`${command}\` command (${path}), which looks after the desktop's apps and ` +
      'windows. When the person asks to open an app, bring a window to the front, move one to another screen, or ' +
      'minimize, maximize or close one, do it with this command in a shell instead of telling them how:',
    ` - \`${command} screens\`: the screens, numbered from 0`,
    ` - \`${command} windows\`: the windows, with their numbers, apps, titles, screens and states`,
    ` - \`${command} apps [words]\`: the apps that can be opened (those whose name has the words)`,
    ` - \`${command} open <app>\`: opens an app by its name or id`,
    ` - \`${command} focus|minimize|maximize|unmaximize|fullscreen|unfullscreen|close <window>\`: a window by its ` +
      `number from \`${command} windows\``,
    ` - \`${command} screen <window> <screen>\`: moves a window to another screen`,
    `Look the window up with \`${command} windows\` each time: the numbers change. Close a window only when the ` +
      'person asked for that window to close. When the command answers that a part of it is missing, tell the ' +
      'person what it says.',
  ].join('\n')
}

// Claude's questions with choices, read aloud as well: those it asks with AskUserQuestion, at once (the turn waits for
// the answer), and the question a turn ends with in the desktop app (its wrap-up), once the turn is over, so it is the
// last thing heard. The console shows their choices as buttons.
const ASK_TOOL = 'AskUserQuestion'
const WRAP_UP_TOOL = 'mcp__ccd_turn__wrap_up'
// A choice's mark of the one Claude recommends: not read aloud (in English, among words of another language).
const RECOMMENDED_RE = /\s*\((?:Recommended|Προτείνεται)\)\s*$/i

/** What is read aloud of a tool call of Claude's that asks a question with choices: each question, then each choice as
 *  a sentence of its own (no joining words: the voice reads the person's language); "" for any other tool call. */
export function spokenChoices(name: string, input: unknown): string {
  const sentence = (text: string) => (/[.!?;;…:]$/.test(text) ? text : `${text}.`)
  const said = (question: unknown, labels: unknown[]) => {
    const choices = labels
      .flatMap(label => (typeof label === 'string' && label.trim() !== '' ? [label.replace(RECOMMENDED_RE, '').trim()] : []))
    return typeof question === 'string' && question.trim() !== '' && choices.length > 0
      ? [question.trim(), ...choices.map(sentence)].join('\n')
      : ''
  }
  const given = (input ?? {}) as { questions?: unknown; ask?: unknown; actions?: unknown }
  if (name === ASK_TOOL && Array.isArray(given.questions)) {
    return given.questions
      .map(q => {
        const { question, options } = (q ?? {}) as { question?: unknown; options?: unknown }
        const labels = Array.isArray(options) ? options.map(o => ((o ?? {}) as { label?: unknown }).label) : []
        return said(question, labels)
      })
      .filter(text => text !== '')
      .join('\n')
  }
  if (name === WRAP_UP_TOOL && Array.isArray(given.actions)) {
    // Reply buttons only: an app action (a commit, say) is the app's to do, not words to answer with.
    const replies = given.actions.filter(a => ((a ?? {}) as { action?: unknown }).action === undefined)
    return said(given.ask, replies.map(a => ((a ?? {}) as { label?: unknown }).label))
  }
  return ''
}

// A wrap-up's question that Claude's own last words already asked is not read again (he heard it twice, 2026-11-03): its
// words of at least ASKED_WORD letters, this share of them found in the words read after it.
const ASKED_WORD = 3
const ASKED_SHARE = 0.8

/** The words of a text, lowercased, without accents or punctuation, for comparing a question with what was said. */
function wordsOf(text: string): string[] {
  return text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().split(/[^\p{L}\p{N}]+/u)
    .filter(word => word.length >= ASKED_WORD)
}

/** Whether Claude's words already asked this question: most of its words are in them (in any order, any wording around). */
export function alreadyAsked(question: string, said: string): boolean {
  const wanted = wordsOf(question)
  if (wanted.length === 0) return false
  const heard = new Set(wordsOf(said))
  return wanted.filter(word => heard.has(word)).length >= wanted.length * ASKED_SHARE
}

// The console takes back a request no chat took within seconds; an older file is one a closed console left behind.
const INBOX_MAX_AGE_MS = 30_000
// A voice message while no chat is on air: no bridge sends it, and Voice Console (0.36.0 and later) puts a chat on air
// for it and sends it then. Said so, not "not sent" (his report, 2026-11-04: the words arrived all the same).
export const NO_CHAT_ON_AIR =
  'No chat is on air: Voice Console puts one on air for this voice message and sends it. ' +
  'Without the console, open the chat you want and talk again.'
// Files one message names at most, as the console allows.
const MAX_FILES = 10
// Words Claude did not take are offered again, so many times in all, this long apart: one was lost (2026-11-07) when a
// turn of the app's own (a background task's news) began between the bridge stopping the running turn and sending.
const SUBMIT_TRIES = 5
const SUBMIT_AGAIN_MS = 1500

// The person's words go ahead of everything queued before them. Measured 2026-11-22: a question with choices stayed open
// for hours, a background build's news waited behind it, the person's dictation ended the question, and the news went
// first; the chat worked on it and asked again, and the words waited 1′52″, a second dictation with them. Stopping the
// turn that went ahead does not help: the engine then leaves the words queued until some later turn ends (measured,
// three ways). So while the person's words wait, a prompt that is not the person's is held back (dropped as it enters,
// and sent again right after the words, as this bridge's message), and the words are sent once the engine is quiet:
// a stopped turn's queue is drained within milliseconds, and words sent before that waited for good.
const HOLD_BACK_MS = 120_000  // nothing is held back longer than this, words or not
const SETTLE_MS = 400  // the engine is quiet: no prompt or turn for this long after a turn was stopped
const SETTLE_MOST_MS = 3000  // and the words go at the latest this long after it was stopped
export const HELD_BACK =
  'Held back so that Claude reads your words first; it comes right after them.'
// Where a prompt that is held back can come from: what the engine and other sessions queue, never the person, nor a
// plugin (another plugin's words keep their own name).
const HELD_ORIGINS: ReadonlySet<string> = new Set([
  'task-notification', 'scheduled-trigger', 'peer', 'peer-send-message', 'projects-relay', 'channel', 'coordinator',
  'observer', 'observer-activity', 'unclassified', 'slack-ping',
])
// How much of a text is compared: enough to tell one message from another.
const MATCH_CHARS = 200

const squeezed = (text: string) => text.replace(/\s+/g, ' ').trim()

/** Whether a turn's text carries these words (as sent, or with other queued words around them). */
export function carries(turnText: string, words: string): boolean {
  const wanted = squeezed(words).slice(0, MATCH_CHARS)
  return wanted !== '' && squeezed(turnText).includes(wanted)
}

/** Whether a prompt entering while the person's words wait is held back: one the engine or another session queued
 *  (a background task's news, a message, a schedule), or one the desktop app writes by itself; never the person's. */
export function holdsBack(originKind: string, isPersons: boolean, wordsWait: boolean): boolean {
  if (!wordsWait || isPersons) return false
  return HELD_ORIGINS.has(originKind) || PERSON_ORIGINS.has(originKind)  // the app's own notes come as typed
}

/** When words not taken on try `tries` are offered again (and which try that is), or undefined: no more tries. */
export function nextTry(tries: number, now: number): { tries: number; at: number } | undefined {
  return tries < SUBMIT_TRIES ? { tries: tries + 1, at: now + SUBMIT_AGAIN_MS } : undefined
}

type HistoryEntry = {
  content?: {
    dictation?: {
      success?: {
        mode_id?: string
        transcription_text?: string | null
        ai_result_text?: string | null
      }
    }
  }
}

// A phone's request as the console writes it; `from` is "computer" on a request of the console's own.
type InboxRequest = { kind?: unknown; text?: unknown; chat?: unknown; from?: unknown }
// Where the person last spoke or wrote from, and so where Claude's voice is heard.
type HeardFrom = 'phone' | 'computer'

type PromptNote = { at: number; origin: string; isMeta: boolean; tag?: string; isPersons: boolean }
// The clients that attached to and detached from the session, and the phone or the console putting it on air, kept in
// its file to check the air against.
type ClientNote = { at: number; event: 'attach' | 'detach' | 'phone' | 'console'; detail: string }
type SessionFile = {
  lastUserAt?: number
  title?: string
  cwd?: string
  onAir?: boolean
  prompts?: PromptNote[]
  clients?: ClientNote[]
}
// The desktop app's record of a chat: the fields read from it.
type AppSessionRecord = { cliSessionId?: string; title?: string }
// Spokenly's settings: the fields read from them, its modes.
type SpokenlyMode = { id?: unknown; name?: unknown; shortcutsTauri?: unknown; shortcutWindows?: unknown }
type SpokenlySettings = { 'modes.v2'?: { envelope?: { items?: unknown } } }
// The "Claude" mode: its id, and its shortcut's keys as Spokenly writes them ("alt_left+super_left").
type ClaudeMode = { id: string; keys?: string }

/** The mode named "Claude" in the text of Spokenly's settings; undefined when there is none. Throws on a file that
 *  is not JSON (one being rewritten). */
export function claudeMode(text: string): ClaudeMode | undefined {
  const items = (JSON.parse(text) as SpokenlySettings)['modes.v2']?.envelope?.items
  if (!Array.isArray(items)) return undefined
  for (const item of items) {
    const mode = (item as { value?: SpokenlyMode } | null)?.value
    if (typeof mode?.id !== 'string' || typeof mode.name !== 'string') continue
    if (mode.name.trim().toLowerCase() !== CLAUDE_MODE_NAME) continue
    const shortcut = (Array.isArray(mode.shortcutsTauri) ? mode.shortcutsTauri[0] : undefined) ?? mode.shortcutWindows
    const keys = (shortcut as { keys?: unknown } | undefined)?.keys
    return { id: mode.id, keys: typeof keys === 'string' && keys !== '' ? keys : undefined }
  }
  return undefined
}

const KEY_WORDS: Readonly<Record<string, string>> = {
  ctrl: 'Ctrl', control: 'Ctrl', alt: 'Alt', shift: 'Shift', super: 'Super', win: 'Super', meta: 'Super',
  cmd: 'Super', space: 'Space', enter: 'Enter', tab: 'Tab', esc: 'Esc', escape: 'Esc',
}

/** Spokenly's way of writing keys, as people read them: "alt_left+super_left" is "Left Alt + Left Super". */
export function keysForPeople(keys: string): string {
  return keys
    .split('+')
    .map(key => {
      const [name = '', side] = key.trim().split('_')
      const word = KEY_WORDS[name.toLowerCase()] ?? (name.length === 1 ? name.toUpperCase()
        : name.charAt(0).toUpperCase() + name.slice(1))
      return side === 'left' ? `Left ${word}` : side === 'right' ? `Right ${word}` : word
    })
    .join(' + ')
}

/** Leaves one text for the mouth to read aloud, named so the texts are read in the order they were left. */
function queueSpeech($: EngineInterface, folder: string, number: number, text: string): void {
  $.fs
    .write(`${folder}/${Date.now()}-${String(number).padStart(5, '0')}.txt`, text)
    .catch(error => $.ui.log(`Could not queue speech: ${String(error)}`, { to: 'debug' }))
}

export const register: Register = on => {
  // The main loop's running turn, the one a voice message interrupts. A reload
  // starts with none, which is right: the engine reloads between turns.
  let runningTurnId: string | undefined
  // The person's words sent and not yet begun, and when; how many turns were stopped ahead of them. The texts the
  // person typed lately (in memory only, never written), so a turn of their own typing is never stopped.
  const waitingWords: { text: string; at: number }[] = []
  // Prompts held back while the words wait, in the order they came; and when the engine last did something.
  const heldBack: string[] = []
  let engineAt = 0
  // Set at session.start: send what was held back, once no words wait.
  let sendHeldBack: (() => void) | undefined

  // When the person last typed or spoke in this session (0: not yet), and where the last prompts came from.
  let lastUserAt = 0
  const promptNotes: PromptNote[] = []
  let isOnAir = false

  const clientNotes: ClientNote[] = []
  const noteClient = (event: ClientNote['event'], detail: string) => {
    clientNotes.push({ at: Date.now(), event, detail })
    if (clientNotes.length > CLIENT_NOTES) clientNotes.shift()
    void saveOwn?.()
  }
  // Set at session.start: Claude's voice goes where the person is now.
  let hearFrom: ((from: HeardFrom) => Promise<void>) | undefined

  // What this session's system prompt says of the `desk` command: set while the command is in place (looked for at
  // session.start, then now and then: the person may put it in place from the console meanwhile).
  let deskSection: string | undefined
  on('prompt.compose', async ($, e, next) => {
    const composed = await next(e)
    if (deskSection === undefined || e.traits.includes('bare')) return composed
    return { sections: [...composed.sections, { id: DESK_SECTION_ID, text: deskSection, scope: 'session' }] }
  })

  // The person opened this chat: it takes the air, as if they had written to it. Measured on 2026-10-30: the
  // desktop app attaches to the chat it shows within a second, and nothing automatic attaches.
  on('session.attach', ($, e, next) => {
    lastUserAt = Date.now()
    noteClient('attach', `${e.surface} ${e.clientId}`)
    takeAir?.()
    if (e.surface === 'desktop') void hearFrom?.('computer')
    return next(e)
  })
  on('session.detach', ($, e, next) => {
    noteClient('detach', `${e.surface} ${e.clientId} ${e.reason}`)
    return next(e)
  })

  // Where Claude's texts go to be spoken; set once the session has started.
  let speakFolder: string | undefined
  let spokenCount = 0
  // The question the running turn ends with (its wrap-up's), read aloud once the turn is over, and the question alone,
  // with Claude's words read after it: not read again when they asked it already.
  let askAtTheEnd: string | undefined
  let askQuestion = ''
  let saidAfterAsk = ''

  // Words that never began are not waited for after HOLD_BACK_MS: what was held back for them goes on then.
  const expireWords = () => {
    const now = Date.now()
    const before = waitingWords.length
    for (let i = waitingWords.length - 1; i >= 0; i--) if (now - waitingWords[i]!.at > HOLD_BACK_MS) waitingWords.splice(i, 1)
    if (before > 0 && waitingWords.length === 0) sendHeldBack?.()
  }

  // Set at session.start: write this session's file now, and put this session on air now.
  let saveOwn: (() => Promise<void>) | undefined
  let takeAir: (() => void) | undefined

  on('prompt.submit', ($, e, next) => {
    engineAt = Date.now()
    const isPersons =
      e.isMeta !== true &&
      (e.origin.kind === 'plugin'
        ? e.origin.name === PLUGIN_NAME
        : PERSON_ORIGINS.has(e.origin.kind) && !isAppMessage(e.text))
    promptNotes.push({
      at: Date.now(),
      origin: e.origin.kind,
      isMeta: e.isMeta === true,
      tag: /^\s*<([A-Za-z][\w-]*)/.exec(e.text)?.[1],
      isPersons,
    })
    if (promptNotes.length > PROMPT_NOTES) promptNotes.shift()
    expireWords()
    if (holdsBack(e.origin.kind, isPersons, waitingWords.length > 0)) {
      heldBack.push(e.text)
      $.ui.log(`Held back until the person's words are read: ${squeezed(e.text).slice(0, 60)}`, { to: 'debug' })
      void saveOwn?.()
      return { drop: HELD_BACK }
    }
    if (isPersons) {
      lastUserAt = Date.now()
      takeAir?.()
      const from = HEARD_FROM_ORIGIN[e.origin.kind]
      if (from !== undefined) void hearFrom?.(from)
    } else {
      void saveOwn?.()
    }
    return next(e)
  }).catch(($, e, next) => {
    // A failure here never keeps the person's words back: they go on as they were (as the engine would do without
    // this), and the log says why.
    $.ui.log(`prompt.submit failed (${next.error.message ?? next.error.kind}): passed on as it was`, { to: 'debug' })
    return next(e)
  })

  on('session.append', ($, e, next) => {
    const folder = speakFolder
    const isClaudeText =
      isOnAir &&
      folder !== undefined &&
      e.door === 'response' &&
      e.agentId === undefined &&
      e.message.role === 'assistant'
    if (isClaudeText && folder !== undefined) {
      const text = e.message.content
        .flatMap(block => {
          const { type, text: blockText } = block as { type: string; text?: unknown }
          return type === 'text' && typeof blockText === 'string' ? [blockText] : []
        })
        .join('\n')
        .trim()
      if (text !== '') {
        queueSpeech($, folder, ++spokenCount, text)
        if (askAtTheEnd !== undefined) saidAfterAsk += `\n${text}`
      }
      for (const block of e.message.content) {
        const { type, name, input } = block as { type: string; name?: unknown; input?: unknown }
        if (type !== 'tool_use' || typeof name !== 'string') continue
        const asked = spokenChoices(name, input)
        if (asked === '') continue
        if (name === WRAP_UP_TOOL) {
          askAtTheEnd = asked
          askQuestion = typeof (input as { ask?: unknown } | undefined)?.ask === 'string'
            ? (input as { ask: string }).ask : ''
          saidAfterAsk = ''
        } else queueSpeech($, folder, ++spokenCount, asked)
      }
    }
    return next(e)
  }).catch(($, e, next) => {
    // A failure here never keeps a message out of the chat: it is stored as it was, only not read aloud.
    $.ui.log(`session.append failed (${next.error.message ?? next.error.kind}): stored, not read aloud`, { to: 'debug' })
    return next(e)
  })

  on('turn.start', ($, e, next) => {
    if (e.agentId !== undefined) return next(e)
    runningTurnId = e.turnId
    engineAt = Date.now()
    // The person's words began: what was held back for them follows.
    const before = waitingWords.length
    for (let i = waitingWords.length - 1; i >= 0; i--) if (carries(e.text, waitingWords[i]!.text)) waitingWords.splice(i, 1)
    if (before > 0 && waitingWords.length === 0) sendHeldBack?.()
    return next(e)
  })

  on('turn.complete', ($, e, next) => {
    if (e.agentId === undefined) engineAt = Date.now()
    if (e.agentId === undefined && e.turnId === runningTurnId) runningTurnId = undefined
    if (e.agentId === undefined && askAtTheEnd !== undefined) {
      const repeated = askQuestion !== '' && alreadyAsked(askQuestion, saidAfterAsk)
      if (isOnAir && speakFolder !== undefined && !repeated) queueSpeech($, speakFolder, ++spokenCount, askAtTheEnd)
      askAtTheEnd = undefined
      saidAfterAsk = ''
    }
    return next(e)
  })

  on('session.start', async ($, e, next) => {
    const started = await next(e)

    // Windows: the home folder the console uses too (Python's, USERPROFILE); everything else as on Linux, under it.
    const isWindows = (await $.env.get('OS')) === 'Windows_NT'
    const home = isWindows ? await $.env.get('USERPROFILE') : await $.env.get('HOME')
    if (home === undefined) {
      $.ui.log('HOME is not set; the bridge is off.', { to: 'debug' })
      return started
    }
    // The desktop app's records of its chats on Windows: under %APPDATA%\Claude for the app installed from its own
    // installer, under its package's own folder for the app from the Microsoft Store (measured 2026-11-03: the Store's
    // app keeps nothing in %APPDATA%\Claude).
    const windowsAppSessions = async (): Promise<string> => {
      const appData = (await $.env.get('APPDATA')) ?? `${home}/AppData/Roaming`
      const own = `${appData}/Claude/claude-code-sessions`
      if (await $.fs.exists(own).catch(() => false)) return own
      const packages = `${(await $.env.get('LOCALAPPDATA')) ?? `${home}/AppData/Local`}/Packages`
      const listed = await $.fs.list(packages).catch(() => [])
      for (const entry of listed) {
        if (entry.kind !== 'dir' || !entry.name.startsWith('Claude_')) continue
        const store = `${packages}/${entry.name}/LocalCache/Roaming/Claude/claude-code-sessions`
        if (await $.fs.exists(store).catch(() => false)) return store
      }
      return own
    }
    // The record naming this session, found in the files themselves where there is no grep (Windows).
    const findAppRecord = async (folder: string, needle: string, depth: number): Promise<string | undefined> => {
      const listed = await $.fs.list(folder).catch(() => [])
      for (const entry of listed) {
        const path = `${folder}/${entry.name}`
        if (entry.kind === 'file' && entry.name.startsWith('local_') && entry.name.endsWith('.json')) {
          if ((await $.fs.read(path).catch(() => '')).includes(needle)) return path
        } else if (entry.kind === 'dir' && depth > 1) {
          const found = await findAppRecord(path, needle, depth - 1)
          if (found !== undefined) return found
        }
      }
      return undefined
    }
    const root =`${home}/.local/share/Spokenly/History`
    const speak = `${home}/.local/state/voice-bridge/speak`
    const sessions = `${home}/.local/state/voice-bridge/sessions`
    const inbox = `${home}/.local/state/voice-bridge/inbox`
    const heardFromFile = `${home}/.local/state/voice-bridge/heard-from.json`
    const attachNextFile = `${home}/.local/state/voice-bridge/attach-next.json`
    const spokenlySettings = `${home}/${SPOKENLY_SETTINGS}`
    const ownSession = await $.session.id()
    const ownFile = `${sessions}/${ownSession}.json`
    const appSessions = isWindows ? await windowsAppSessions() : `${home}/.config/Claude/claude-code-sessions`
    const cwd = await $.session.cwd()
    speakFolder = speak

    // Where the mouth and node are, found once.
    let mouthPath: string | undefined
    for (const place of MOUTH_PLACES) {
      const found = await $.fs.stat(`${$.plugin.root}/${place}`, { resolve: true }).catch(() => undefined)
      if (found?.kind === 'file' && found.realPath !== undefined) {
        mouthPath = found.realPath
        break
      }
    }
    if (mouthPath === undefined) {
      $.ui.log(`No mouth (voice/mouth.cjs) found from ${$.plugin.root}: Claude's voice stays silent.`, { to: 'debug' })
    }
    let node = isWindows ? NODE_WINDOWS : NODE_FALLBACK
    try {
      if (isWindows) {
        // The node on the PATH, else where Node's installer puts it; else node.exe, for the system to find.
        const found = (await $.process.run(['where.exe', 'node'])).stdout.split(/\r?\n/)[0]?.trim() ?? ''
        const programFiles = (await $.env.get('ProgramFiles')) ?? 'C:/Program Files'
        if (isAbsolutePath(found)) node = found
        else if (await $.fs.exists(`${programFiles}/nodejs/node.exe`).catch(() => false)) {
          node = `${programFiles}/nodejs/node.exe`
        }
      } else {
        const found = (await $.process.run(['/bin/sh', '-c', 'command -v node'])).stdout.trim()
        if (found.startsWith('/')) node = found
      }
    } catch (_) {
      // Nothing to ask: the system's node.
    }
    if (mouthPath !== undefined) $.ui.log(`The mouth: ${mouthPath}, run with ${node}`, { to: 'debug' })

    // The console's `desk` command: this chat is told of it while it is in place. Named by its whole path too (with
    // forward slashes on Windows, which every shell there reads), for a shell that does not have its folder.
    const deskPath = isWindows
      ? `${(await $.env.get('LOCALAPPDATA')) ?? `${home}/AppData/Local`}/${DESK_WINDOWS}`.replace(/\\/g, '/')
      : `${home}/${DESK_LINUX}`
    const deskCommand = isWindows ? 'vcdesk.cmd' : 'desk'
    const lookForDesk = async () => {
      const isThere = await $.fs.exists(deskPath).catch(() => false)
      deskSection = isThere ? deskInstructions(deskCommand, deskPath) : undefined
    }
    await lookForDesk()

    // A reload keeps the session, so it keeps the moment the person last wrote to it.
    try {
      lastUserAt = Math.max(lastUserAt, (JSON.parse(await $.fs.read(ownFile)) as SessionFile).lastUserAt ?? 0)
    } catch (_) {
      // A new session: the person has not written to it yet.
    }
    // Files of sessions gone for a day are of no use; a restarted app resumes its sessions under new ids.
    const clearOldSessions = async () => {
      if (!isWindows) {
        await $.process.run(['/usr/bin/find', sessions, '-maxdepth', '1', '-name', '*.json', '-mmin', '+1440', '-delete'])
        return
      }
      const now = Date.now()
      const old = (await $.fs.list(sessions).catch(() => []))
        .filter(entry => entry.kind === 'file' && entry.name.endsWith('.json') &&
          now - entry.mtimeMs > SESSION_FILE_MAX_AGE_MS)
        .map(entry => `${sessions}/${entry.name}`)
      if (old.length > 0) await $.process.run([node, '-e', UNLINK_ALL_JS, ...old])
    }
    clearOldSessions().catch(error => $.ui.log(`Could not clear old session files: ${String(error)}`, { to: 'debug' }))

    // The desktop app keeps a record of each chat, its title among them, in a file named after the app's own id;
    // the record names this session's id. Found once, then read again now and then. A session the desktop app
    // does not show (one in a terminal) has none, and the console shows its folder instead.
    let title: string | undefined
    let appRecord: string | undefined
    let titleReadAt = 0
    const readTitle = async () => {
      titleReadAt = Date.now()
      if (appRecord === undefined) {
        const needle = `"cliSessionId":"${ownSession}"`
        if (isWindows) {
          appRecord = await findAppRecord(appSessions, needle, APP_RECORD_DEPTH)
        } else {
          const found = await $.process.run(['/usr/bin/grep', '-rlF', '--include=local_*.json', needle, appSessions])
          appRecord = found.stdout.split('\n')[0] || undefined
        }
        if (appRecord === undefined) return
      }
      try {
        const record = JSON.parse(await $.fs.read(appRecord)) as AppSessionRecord
        if (record.cliSessionId === ownSession) title = record.title || undefined
        else appRecord = undefined
      } catch (_) {
        // Moved, or being rewritten: looked for again next time, the title read last time stands.
        appRecord = undefined
      }
    }

    let lastSaved = 0
    saveOwn = () => {
      lastSaved = Date.now()
      const content: SessionFile = { lastUserAt, title, cwd, onAir: isOnAir, prompts: promptNotes, clients: clientNotes }
      return $.fs
        .write(ownFile, JSON.stringify(content))
        .catch(error => $.ui.log(`Could not write the session's file: ${String(error)}`, { to: 'debug' }))
    }

    // The last moment read from each other session's file, kept for a read that meets a file being rewritten.
    const knownLastUserAt = new Map<string, number>()
    // The session on air: the running session the person wrote to last; undefined while they wrote to none.
    const sessionOnAir = async (): Promise<string | undefined> => {
      const now = Date.now()
      let best = { id: ownSession, at: lastUserAt }
      for (const entry of await $.fs.list(sessions)) {
        if (entry.kind !== 'file' || !entry.name.endsWith('.json')) continue
        const id = entry.name.slice(0, -'.json'.length)
        if (id === ownSession || now - entry.mtimeMs > ALIVE_MS) continue
        let at = knownLastUserAt.get(id) ?? 0
        try {
          at = (JSON.parse(await $.fs.read(`${sessions}/${entry.name}`)) as SessionFile).lastUserAt ?? 0
          knownLastUserAt.set(id, at)
        } catch (_) {
          // Being rewritten: the moment read last time stands.
        }
        if (at > best.at || (at === best.at && id < best.id)) best = { id, at }
      }
      return best.at > 0 ? best.id : undefined
    }

    // The mouth runs while this session is on air. It writes a tick to its stdout every second, so its loop
    // here comes round often enough to let go of it, which ends the child.
    let mouth: ReturnType<typeof $.process.spawn> | undefined
    let mouthEndedAt = 0
    const startMouth = () => {
      if (mouthPath === undefined) return
      const stream = $.process.spawn({ argv: [node, mouthPath, speak, '--from-mod'] })
      mouth = stream
      void (async () => {
        try {
          for await (const piece of stream) {
            if (mouth !== stream) break
            if (piece.stream === 'stderr') $.ui.log(`mouth: ${piece.text.trim()}`, { to: 'debug' })
          }
        } catch (error) {
          $.ui.log(`The mouth could not start: ${String(error)}`, { to: 'debug' })
        } finally {
          if (mouth === stream) mouth = undefined
          mouthEndedAt = Date.now()
        }
      })()
    }
    const setOnAir = (value: boolean) => {
      const isChange = value !== isOnAir
      isOnAir = value
      if (value && mouth === undefined && Date.now() - mouthEndedAt >= MOUTH_RETRY_MS) startMouth()
      if (!value) mouth = undefined
      // The console shows the change at once, not at the next heartbeat.
      if (isChange) void saveOwn?.()
    }
    takeAir = () => {
      setOnAir(true)
      void saveOwn?.()
    }
    // Any session the person speaks or writes to says where they are; the newest word counts, whichever chat it was.
    hearFrom = (from: HeardFrom) =>
      $.fs
        .write(heardFromFile, JSON.stringify({ from, at: Date.now() }))
        .catch(error => $.ui.log(`Could not say where Claude's voice goes: ${String(error)}`, { to: 'debug' }))

    // Only dictations finished after this moment are sent; a reload starts over
    // from its own moment, so nothing already sent is sent again.
    const since = await $.clock.now()
    const seen = new Set<string>()
    const failures = new Map<string, number>()
    let isBusy = false

    // The person's words, by voice or from the phone, to Claude in this session: Claude's voice stops and whatever was
    // queued is dropped, a running turn is stopped first, and the words arrive as the person's own. Claude's answer is
    // heard where they came `from`. `what` names them in the toasts.
    const deliver = async (text: string, what: string, from: HeardFrom) => {
      askAtTheEnd = undefined  // the person has spoken: the question of the turn stopped below is not read
      await hearFrom?.(from)
      await $.fs
        .write(`${speak}/STOP`, '')
        .catch(error => $.ui.log(`Could not silence the mouth: ${String(error)}`, { to: 'debug' }))

      const interrupted = await stopRunningTurn()

      // Taken: the console reads in this chat's file that it got the person's words. The prompt.submit hook above
      // never sees the bridge's own sending (measured 2026-11-04: the console, finding no chat had them, sent three
      // voice messages a second time).
      lastUserAt = Date.now()
      takeAir?.()
      if (interrupted) {
        // A stopped turn: the engine drains its queue within milliseconds (what is held back meanwhile goes after the
        // words); words sent before it is quiet again would wait in the queue for good.
        wait(text)
        const stoppedAt = Date.now()
        const whenQuiet = () => {
          const now = Date.now()
          if (now - engineAt >= SETTLE_MS || now - stoppedAt >= SETTLE_MOST_MS) submitWords(text, what, 1)
          else $.clock.after(SETTLE_MS, whenQuiet)
        }
        $.clock.after(SETTLE_MS, whenQuiet)
      } else submitWords(text, what, 1)
      $.ui.toast(interrupted ? `Claude interrupted: ${what.toLowerCase()} sent.` : `${what} sent to Claude.`)
    }

    // The words wait from now: whatever is queued before them is held back until they begin.
    const wait = (text: string) => {
      if (!waitingWords.some(words => words.text === text)) waitingWords.push({ text, at: Date.now() })
    }
    // What was held back goes on, in its order, as this bridge's message (it is no longer the engine's to send).
    sendHeldBack = () => {
      for (const text of heldBack.splice(0)) {
        $.prompt.submit({ text }).catch(error => $.ui.log(`Could not send what was held back: ${String(error)}`, { to: 'debug' }))
      }
    }

    // A running turn is stopped, as the Stop button does, so the person's words come in. Whether there was one.
    const stopRunningTurn = async () => {
      const interrupted = runningTurnId
      if (interrupted === undefined) return false
      runningTurnId = undefined
      await $.turn
        .abort({ turnId: interrupted })
        .catch(error => $.ui.log(`Interrupt failed: ${String(error)}`, { to: 'debug' }))
      return true
    }

    // Words not taken wait here for their next try, made by the poll below.
    let again: { text: string; what: string; tries: number; at: number } | undefined
    const submitWords = (text: string, what: string, tries: number) => {
      // Waiting from before the call, which resolves only as their turn starts: what comes first is held back.
      wait(text)
      $.prompt.submit({ text, asUser: true }).then(
        sent => {
          if (sent.drop === undefined) return
          const index = waitingWords.findIndex(words => words.text === text)
          if (index >= 0) waitingWords.splice(index, 1)
          if (waitingWords.length === 0) sendHeldBack?.()
          const retry = nextTry(tries, Date.now())
          if (retry === undefined) {
            $.ui.toast(`${what} was not accepted by Claude.`)
            return
          }
          $.ui.log(`${what} not taken (${String(sent.drop)}): try ${retry.tries} soon`, { to: 'debug' })
          again = { text, what, ...retry }
        },
        error => $.ui.log(`Sending failed: ${String(error)}`, { to: 'debug' }),
      )
    }
    const offerAgain = async () => {
      const waiting = again
      if (waiting === undefined || Date.now() < waiting.at) return
      again = undefined
      await stopRunningTurn()
      submitWords(waiting.text, waiting.what, waiting.tries)
    }

    // True for the one session whose delete of the request's file succeeded: that session acts on it.
    const take = async (path: string) =>
      (await $.process.run(isWindows ? [node, '-e', UNLINK_JS, path] : [RM, '--', path])).exitCode === 0

    // The phone's requests, oldest first. A missing folder is a console that has not sent any yet.
    const readInbox = async () => {
      let listed: Awaited<ReturnType<typeof $.fs.list>>
      try {
        listed = await $.fs.list(inbox)
      } catch (_) {
        return
      }
      const now = Date.now()
      const names = listed
        .filter(entry => entry.kind === 'file' && entry.name.endsWith('.json') && now - entry.mtimeMs <= INBOX_MAX_AGE_MS)
        .map(entry => entry.name)
        .sort()
      for (const name of names) {
        const path = `${inbox}/${name}`
        let request: InboxRequest
        try {
          request = JSON.parse(await $.fs.read(path)) as InboxRequest
        } catch (_) {
          // Taken by another session meanwhile, or taken back by the console.
          continue
        }
        if (request.kind === 'air' && request.chat === ownSession) {
          // The person picked this chat on the phone, or in the console on this computer. Its file says so before the
          // request is taken, so a message the console leaves after this one finds this chat on air in every session.
          lastUserAt = Date.now()
          setOnAir(true)
          await saveOwn?.()
          if (await take(path)) {
            const from: HeardFrom = request.from === 'computer' ? 'computer' : 'phone'
            noteClient(from === 'computer' ? 'console' : 'phone', 'air')
            await hearFrom?.(from)
            $.ui.toast(from === 'computer' ? 'The console put this chat on air.' : 'The phone put this chat on air.')
          }
        } else if (request.kind === 'message' && typeof request.text === 'string' && request.text.trim() !== '') {
          if ((await sessionOnAir()) !== ownSession) continue
          if (await take(path)) {
            if (request.from === 'computer') await deliver(request.text.trim(), 'Message from the console', 'computer')
            else await deliver(request.text.trim(), 'Message from the phone', 'phone')
          }
        }
      }
    }

    // The files the console's conversation window holds for the next voice message, taken once (the list is deleted
    // as a request is); none when there is no list, or another session took it.
    const takeAttachNext = async (): Promise<string[]> => {
      let paths: unknown
      try {
        paths = (JSON.parse(await $.fs.read(attachNextFile)) as { paths?: unknown }).paths
      } catch (_) {
        return []
      }
      if (!(await take(attachNextFile))) return []
      return Array.isArray(paths)
        ? paths.filter((p): p is string => typeof p === 'string' && isAbsolutePath(p)).slice(0, MAX_FILES)
        : []
    }

    // Spokenly's "Claude" mode, read again whenever its settings change: a mode made, renamed or given new keys.
    let mode: ClaudeMode | undefined
    let settingsStamp = -1
    const readMode = async () => {
      const found = await $.fs.stat(spokenlySettings).catch(() => undefined)
      const stamp = found?.mtimeMs ?? 0
      if (stamp === settingsStamp) return
      settingsStamp = stamp
      if (found === undefined) {
        mode = undefined
        return
      }
      try {
        mode = claudeMode(await $.fs.read(spokenlySettings))
      } catch (_) {
        settingsStamp = -1  // being rewritten: read again at the next look; the mode read last time stands
      }
    }

    const scan = async () => {
      await readMode()
      const days = (await $.fs.list(root))
        .filter(entry => entry.kind === 'dir')
        .map(entry => entry.name)
        .sort()
        .slice(-DAY_FOLDERS)

      for (const day of days) {
        const dir = `${root}/${day}`
        for (const file of await $.fs.list(dir)) {
          const path = `${dir}/${file.name}`
          if (file.kind !== 'file' || !file.name.endsWith('.json') || seen.has(path)) continue
          if (file.mtimeMs < since) {
            seen.add(path)
            continue
          }

          let entry: HistoryEntry
          try {
            entry = JSON.parse(await $.fs.read(path)) as HistoryEntry
          } catch {
            const tries = (failures.get(path) ?? 0) + 1
            failures.set(path, tries)
            if (tries >= PARSE_RETRIES) seen.add(path)
            continue
          }
          seen.add(path)
          failures.delete(path)

          const result = entry.content?.dictation?.success
          if (mode === undefined || result?.mode_id !== mode.id) continue

          const text = (result.ai_result_text ?? result.transcription_text ?? '').trim()
          if (text === '') continue

          // Every running session sees the dictation; only the one on air takes it.
          const onAir = await sessionOnAir()
          if (onAir === undefined) {
            $.ui.toast(NO_CHAT_ON_AIR)
            continue
          }
          if (onAir !== ownSession) continue

          const files = await takeAttachNext()
          const named = files.map(file => `[Attached: ${file}]`).join('\n')
          if (files.length === 0) await deliver(text, 'Voice message', 'computer')
          else await deliver(`${text}\n\n${named}`, 'Voice message with files', 'computer')
        }
      }
    }

    const tick = async () => {
      if (Date.now() - titleReadAt >= TITLE_REFRESH_MS) {
        await readTitle().catch(error => $.ui.log(`Could not read the chat's title: ${String(error)}`, { to: 'debug' }))
        await lookForDesk()
      }
      // The first tick writes the file, and the folder with it, before the folder is read.
      if (Date.now() - lastSaved >= HEARTBEAT_MS) await saveOwn?.()
      setOnAir((await sessionOnAir()) === ownSession)
      expireWords()
      await offerAgain()
      // Before the dictations: a computer without Spokenly has no History folder, and the phone still works.
      await readInbox().catch(error => $.ui.log(`Could not read the phone's requests: ${String(error)}`, { to: 'debug' }))
      await scan()
    }

    $.clock.every(POLL_MS, () => {
      if (isBusy) return
      isBusy = true
      tick()
        .catch(error => $.ui.log(`Scan failed: ${String(error)}`, { to: 'debug' }))
        .finally(() => {
          isBusy = false
        })
    })

    await readMode().catch(error => $.ui.log(`Could not read Spokenly's modes: ${String(error)}`, { to: 'debug' }))
    $.ui.toast(mode === undefined
      ? 'Voice bridge is on: the chat you last opened or typed in is on air. To talk to it, make a mode named ' +
        '"Claude" in Spokenly that saves to history only.'
      : `Voice bridge is on: the chat you last opened or typed in is on air; ${mode.keys === undefined
        ? "use Spokenly's Claude mode" : `hold ${keysForPeople(mode.keys)}`} to talk to it.`)
    return started
  })
}
