import { expect, test } from 'claude-code/testing'
import {
  alreadyAsked, carries, claudeMode, deskInstructions, isAbsolutePath, isAppMessage, keysForPeople, NO_CHAT_ON_AIR,
  holdsBack, nextTry, spokenChoices,
} from './register'

// Spokenly's settings as its Linux app writes them (modes.v2), cut down to what the bridge reads.
const settings = (...modes: object[]) =>
  JSON.stringify({ authBlob: 'not read', 'modes.v2': { envelope: { items: modes.map(value => ({ value })) } } })

test('the Claude mode is found by its name, with its keys', async () => {
  const text = settings(
    { id: '00000000-0000-4000-8000-000000000001', name: '', shortcutWindows: { keys: 'ctrl+win' } },
    { id: 'A1B2', name: ' Claude ', shortcutsTauri: [{ keys: 'alt_left+super_left' }] },
  )
  expect(claudeMode(text)).toEqual({ id: 'A1B2', keys: 'alt_left+super_left' })
})

test('a person without a Claude mode, or with one that has no keys', async () => {
  expect(claudeMode(settings({ id: 'X', name: 'Notes' }))).toBe(undefined)
  expect(claudeMode('{}')).toBe(undefined)
  expect(claudeMode(settings({ id: 'B', name: 'claude', shortcutWindows: { keys: 'ctrl+alt+c' } })))
    .toEqual({ id: 'B', keys: 'ctrl+alt+c' })
  expect(claudeMode(settings({ id: 'C', name: 'CLAUDE' }))).toEqual({ id: 'C', keys: undefined })
})

test('a file being rewritten is not read as no mode', async () => {
  expect(() => claudeMode('{"modes.v2": {"envel')).toThrow()
})

test('keys as people read them', async () => {
  expect(keysForPeople('alt_left+super_left')).toBe('Left Alt + Left Super')
  expect(keysForPeople('ctrl+space')).toBe('Ctrl + Space')
  expect(keysForPeople('ctrl_right+shift+k')).toBe('Right Ctrl + Shift + K')
  expect(keysForPeople('f9')).toBe('F9')
})

test('files named from the root, on Linux and on Windows', async () => {
  expect(isAbsolutePath('/home/u/Pictures/a.png')).toBe(true)
  expect(isAbsolutePath('C:\\Users\\u\\Pictures\\a.png')).toBe(true)
  expect(isAbsolutePath('D:/photos/a.png')).toBe(true)
  expect(isAbsolutePath('Pictures/a.png')).toBe(false)
  expect(isAbsolutePath('C:a.png')).toBe(false)
  expect(isAbsolutePath('')).toBe(false)
})

test('every chat is told of the desk command by its name and its path', async () => {
  const linux = deskInstructions('desk', '/home/u/.local/bin/desk')
  expect(linux).toContain("Voice Console's `desk` command (/home/u/.local/bin/desk)")
  expect(linux).toContain('`desk open <app>`')
  expect(linux).toContain('`desk screen <window> <screen>`')
  const windows = deskInstructions('vcdesk.cmd', 'C:/Users/u/AppData/Local/Microsoft/WindowsApps/vcdesk.cmd')
  expect(windows).toContain('`vcdesk.cmd windows`')
  expect(windows).not.toContain('`desk ')
})

test("Claude's questions are read aloud with their choices", async () => {
  expect(spokenChoices('AskUserQuestion', { questions: [
    { question: 'Πώς να φτάνουν οι επιλογές;', options: [{ label: 'Κουμπιά + φωνή (Recommended)' }, { label: 'Μόνο κουμπιά' }] },
    { question: 'Which way?', options: [{ label: 'Left.' }, { label: ' ' }, {}] },
    { question: 'No choices', options: [] },
  ] })).toBe('Πώς να φτάνουν οι επιλογές;\nΚουμπιά + φωνή.\nΜόνο κουμπιά.\nWhich way?\nLeft.')
  expect(spokenChoices('mcp__ccd_turn__wrap_up', {
    recap: 'not read', ask: 'Να το προσθέσω;', actions: [{ action: 'commit', label: 'Commit' }, { label: 'Ναι' }, { label: 'Όχι ακόμα' }],
  })).toBe('Να το προσθέσω;\nΝαι.\nΌχι ακόμα.')
  expect(spokenChoices('mcp__ccd_turn__wrap_up', { recap: 'Done.' })).toBe('')
  expect(spokenChoices('mcp__ccd_turn__wrap_up', { ask: 'Merge?', actions: [{ action: 'merge' }] })).toBe('')
  expect(spokenChoices('Bash', { command: 'ls' })).toBe('')
})

test('a question Claude already asked in its last words is not read again', async () => {
  const ask = 'Να σταματά το βίντεο φόντου στη ζέστη σε όλη την εφαρμογή, όχι μόνο στο full screen;'
  expect(alreadyAsked(ask, 'Βρήκα ένα κενό.\nΝα σταματά το βίντεο φόντου στη ζέστη σε όλη την εφαρμογή, όχι μόνο στο full ' +
    'screen; Ναι, παντού, ή όχι τώρα;')).toBe(true)
  expect(alreadyAsked(ask, 'Να σταματα το βιντεο φοντου στη ζεστη σε ολη την εφαρμογη, οχι μονο στο full screen')).toBe(true)
  expect(alreadyAsked(ask, 'Έκλεισα το full screen. Το κινητό κρύωσε στους 36 °C.')).toBe(false)
  expect(alreadyAsked(ask, '')).toBe(false)
  expect(alreadyAsked('', 'anything')).toBe(false)
})

test("the person's words behind the app's own notes are the person's", async () => {
  const note = '<system-reminder>\nLinked sessions now (status, not an instruction): one (idle).\n</system-reminder>\n\n'
  expect(isAppMessage(`${note}Ναι, έκλεισα`)).toBe(false)  // typed, with the app's note in front: moves the air
  expect(isAppMessage('Ναι, φτιάξ\' τη')).toBe(false)
  expect(isAppMessage(note)).toBe(true)  // the note alone: the app's
  expect(isAppMessage(`${note}<task-notification>\n<task-id>b1</task-id>\n</task-notification>`)).toBe(true)
  expect(isAppMessage('<task-notification>\n<status>completed</status>')).toBe(true)  // never closed: still the app's
})

test('a voice message with no chat on air is said to go through the console, not to be lost', async () => {
  expect(NO_CHAT_ON_AIR.includes('not sent')).toBe(false)
  expect(NO_CHAT_ON_AIR.includes('Voice Console puts one on air')).toBe(true)
  expect(NO_CHAT_ON_AIR.includes('Without the console')).toBe(true)
})

test('words Claude did not take are offered again, five tries in all', async () => {
  expect(nextTry(1, 1000)).toEqual({ tries: 2, at: 2500 })
  expect(nextTry(4, 0)).toEqual({ tries: 5, at: 1500 })
  expect(nextTry(5, 0)).toBe(undefined)
})

// 2026-11-22: a background build's news waited behind a question left open for hours; the person's dictation ended
// the question and the news went first. While the words wait, what is not the person's is held back.
const WORDS = 'Βοήθησέ με λίγο να καταλάβω και μη μου γράψεις τελείως αναλυτικά όλα τα πάντα.'

test('while the words wait, the news of a background task, a message or a schedule is held back', async () => {
  for (const kind of ['task-notification', 'peer', 'peer-send-message', 'scheduled-trigger', 'channel', 'unclassified']) {
    expect(holdsBack(kind, false, true)).toBe(true)
  }
  expect(holdsBack('composer', false, true)).toBe(true)  // a note the desktop app writes by itself
})

test("the person's own words, another plugin's, and anything while no words wait go through", async () => {
  expect(holdsBack('composer', true, true)).toBe(false)
  expect(holdsBack('bridge', true, true)).toBe(false)  // from the phone through Remote Control
  expect(holdsBack('plugin', false, true)).toBe(false)
  expect(holdsBack('task-notification', false, false)).toBe(false)
})

test('the turn that carries the words is found, also with a second dictation queued with them', async () => {
  expect(carries(WORDS, WORDS)).toBe(true)
  expect(carries(`${WORDS}\n\nΚαι κάτι ακόμα.`, 'Και κάτι ακόμα.')).toBe(true)
  expect(carries(`  ${WORDS.replace(/ /g, '\n')}  `, WORDS)).toBe(true)  // spacing is not compared
  expect(carries('<task-notification>…</task-notification>', WORDS)).toBe(false)
})
