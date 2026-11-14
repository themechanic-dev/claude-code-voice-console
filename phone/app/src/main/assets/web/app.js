// The app's screens. The Kotlin shell sends events through window.fromAndroid(kind, data) and is asked for things
// through window.Android; this page only shows them.
"use strict";

const $ = id => document.getElementById(id);
const view = { status: "unpaired", detail: "", pairing: null, state: null, screen: null, busy: "", error: "", notice: null,
               stopped: false, background: true, saying: "", tailscale: "missing", tailscaleAuto: true,
               // The chat whose conversation is shown ({ key, title }), and its messages as the computer sent them.
               chat: null, messages: [], messagesFor: null,
               // The bottom: the three buttons ("dock"), the field ("write"), or listening ("listen", what was heard).
               input: "dock", heard: "",
               // The files picked for the next message, as the phone keeps them: each { id, name, size, picture, thumb,
               // received, done, problem }, and how many are still being copied in.
               outbox: { items: [], adding: 0 },
               // Claude Mechanic: what its section shows ({ state, computer, system, admin, internet, last, askEach,
               // helper }; null before the computer said), and the question open now ({ id, text }).
               mechanic: null, mechanicAsk: null,
               // The full screen: the phone's instruments as it last read them, and where it was opened from
               // ({ screen, chat }: back there when it closes).
               device: null, stageFrom: null };
// The requests the computer has not answered yet: the message being sent (its id), the chat being put on air
// ({ id, chat, taken }: taken once the chat took it, until the list shows it on air), and the chat that was not running
// being opened on the computer ({ id, app, title }: until the list shows it on air, OPEN_MS at most).
// The answer to one of Claude's questions being sent ({ id, question }).
const pending = { send: null, air: null, open: null, answer: null };
const OPEN_MS = 25000;
// The projects folded in the list ("name|hint"), remembered on this phone.
const folded = loadFolded();
// The conversation's pictures, as the computer sent them (id → a data: link, or null when gone), and the ones asked for.
const pictures = new Map();
const asked = new Set();
let viewerFile = null;  // the picture shown large: { id, name }
const pictureSeen = new IntersectionObserver(entries => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    const id = entry.target.dataset.id;
    pictureSeen.unobserve(entry.target);
    if (!asked.has(id) && window.Android.picture) {
      asked.add(id);
      window.Android.picture(id);  // asked for only once it comes into view
    }
  }
}, { rootMargin: "300px" });
let shownMessages = null;  // the messages last drawn: drawn again only when they change
let shownChoices = "";  // and the state of the open question's buttons they were drawn with
// Claude's open question: the picks made on it so far ({ id, picks: one list per question }), and the one just answered
// from here (its id), whose buttons rest until the answer shows in the conversation.
const choosing = { picks: null, answered: null };
// The voice's level while listening, for the glow: the last LEVEL_STEPS steps, one every LEVEL_MS, the loudest heard in
// each. (It is drawn in the voice's bar over Voice and Write; the cloud at the top that drew it went in 0.24.2.)
const LEVEL_STEPS = 40, LEVEL_MS = 50;
const levels = new Array(LEVEL_STEPS).fill(0);
let levelHeard = 0, levelTimer = null;
let sequence = 0;
let noticeTimer = null;
let dialogAnswer = null;

// The animated background: the digital rain or one of three looping videos (LOOPS), or none ("plain", the default).
// In the app the phone plays it itself, behind the page (Android.setBackdrop), so the page draws nothing for it but the
// veil and the glow over a looping video; in a browser (previews) a <video> element plays it. It rests when switched
// off, in battery saver, when Android's animations are off, and while the app is not on screen.
const LOOPS = ["core", "space", "space2", "network"];
const BACKGROUNDS = ["plain", "rain", ...LOOPS];
const backdrop = { wanted: loadBackground(), powerSave: false, hot: false };  // hot: paused by the full screen
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const darkScheme = window.matchMedia("(prefers-color-scheme: dark)");

window.fromAndroid = (kind, data) => {
  if (kind === "status") {
    const s = JSON.parse(data);
    view.status = s.status;
    view.detail = s.detail;
    view.pairing = s.consoleName ? s : null;
    view.stopped = !!s.stopped;  // Disconnect was pressed in the notification
    view.background = s.background !== false;
    view.remote = s.remote || null;
    view.tailscale = s.tailscale || "missing";
    view.tailscaleAuto = s.tailscaleAuto !== false;
    if (backdrop.powerSave !== !!s.powerSave) {
      backdrop.powerSave = !!s.powerSave;
      updateBackdrop();
    }
    if (s.status === "unpaired") {
      view.state = null;
      view.screen = null;
      if (s.detail) view.error = s.detail;  // why: removed on the computer
    } else if (s.status === "connecting" && !view.pairing) {
      view.busy = s.detail;  // pairing with a scanned code
      view.error = "";
    }
    if (s.status !== "connected") connectionLost();
  } else if (kind === "outbox") {
    view.outbox = JSON.parse(data);
    if (pending.send) showNotice(sendingWords(), "busy");
  } else if (kind === "outboxProblem") {
    showNotice(data, "problem", 8000);
  } else if (kind === "shared") {
    shared(data);
  } else if (kind === "download") {
    fetched(JSON.parse(data));
  } else if (kind === "messages") {
    gotMessages(JSON.parse(data));
  } else if (kind === "picture") {
    gotPicture(JSON.parse(data));
    return;  // only the picture changes: nothing else to draw
  } else if (kind === "level") {
    levelHeard = Math.max(levelHeard, Number(data) || 0);
    stageLevel.you = Math.max(stageLevel.you, Number(data) || 0);
    return;  // drawn by its own timer
  } else if (kind === "voiceLevel") {
    stageLevel.claude = Math.max(stageLevel.claude, Number(data) || 0);
    return;  // drawn by the full screen's timer
  } else if (kind === "stage") {  // from the computer: a sentence starting there, or how the voices sound there
    const news = JSON.parse(data);
    if (news.type === "said" && news.text && screen() === "stage") tapeAdd(news.text);
    if (news.type === "live") {
      stageLevel.claude = Math.max(stageLevel.claude, Number(news.claude) || 0);
      stageLevel.you = Math.max(stageLevel.you, Number(news.you) || 0);
    }
    return;  // drawn by the full screen's own timers
  } else if (kind === "device") {
    view.device = JSON.parse(data);
    heatChanged();
    if (screen() === "stage") renderStagePanels();
    return;  // only the panels change
  } else if (kind === "listen") {
    heard(JSON.parse(data));
  } else if (kind === "state") {
    view.state = JSON.parse(data);
    if (screen() === "stage") followAir();
    const chats = view.state.chats || [];
    if (pending.air && chats.some(chat => chat.id === pending.air.chat && chat.onAir)) pending.air = null;
    if (pending.open && projectsNow().some(p => p.chats.some(chat => chat.app === pending.open.app && chat.onAir))) {
      pending.open = null;
    }
  } else if (kind === "answer") {
    answered(JSON.parse(data));
  } else if (kind === "saying") {
    if (data && data !== view.saying && screen() === "stage") tapeAdd(data);
    view.saying = data;
  } else if (kind === "paired") {
    view.busy = "";
    view.error = "";
  } else if (kind === "pairError") {
    view.busy = "";
    view.error = data;
  } else if (kind === "confirmLink") {
    const link = JSON.parse(data);
    ask(`Pair this phone with ${link.consoleName} at ${link.address}? Only say yes to a link from your own computer.`,
        "Pair", yes => window.Android.answerLink(yes));
  } else if (kind === "mechanic") {
    view.mechanic = JSON.parse(data);
  } else if (kind === "mechanicAsk") {
    mechanicAsked(data ? JSON.parse(data) : null);
  } else if (kind === "unpaired") {
    view.screen = null;
    view.error = data;
  }
  render();
};

window.back = () => {
  if (!$("dialog").hidden) { answer(false); return true; }
  if (!$("attach-menu").hidden) { $("attach-menu").hidden = true; return true; }
  if (!$("viewer").hidden) { $("viewer").hidden = true; return true; }  // its Open and Save too
  if (view.screen === "stage") { closeStage(); return true; }
  if (view.screen === "settings") { view.screen = null; render(); return true; }
  if (view.screen === "chat") { closeConversation(); return true; }
  return false;
};

function screen() {
  if (!view.pairing) return "pair";
  return view.screen || "home";
}

function render() {
  const now = screen();
  for (const id of ["pair", "home", "chat", "settings", "stage"]) $(id).hidden = id !== now;
  document.querySelector("header").hidden = now === "stage";
  // Voice and Write inside a chat and on the full screen: the list keeps its room. Over the list, only what Claude is
  // saying (to stop it) and a notice.
  $("composer").hidden = now !== "chat" && now !== "stage" && !(now === "home" && (view.saying || view.notice));
  $("gear").hidden = now !== "home";
  $("stage-open").hidden = now !== "home" && now !== "chat";
  $("back").hidden = now !== "settings" && now !== "chat";
  $("title").textContent = now === "settings" ? "Settings" : now === "chat" ? view.chat.title : "Voice Console";
  document.body.classList.toggle("in-chat", now === "chat");
  const place = now === "chat" && shownChat() ? shownChat().place : null;  // a console from 0.36.0 says it
  $("chat-place").hidden = !place;
  if (place) {
    $("chat-place").className = `tag ${place}`;
    $("chat-place").textContent = place === "terminal" ? "Terminal" : "App";
  }
  if (now === "pair") renderPair();
  else if (now === "home") renderHome();
  else if (now === "chat") renderChat();
  else if (now === "stage") renderStage();
  else renderSettings();
  if (now === "home" || now === "chat" || now === "stage") renderComposer();
  showChatVoice(now === "chat");
  $("home").classList.toggle("under-composer", !$("composer").hidden);
  updateGlow();  // Claude may have begun or stopped talking here
}

function renderPair() {
  $("pair-busy").textContent = view.busy;
  $("pair-busy").hidden = !view.busy;
  $("pair-error").textContent = view.error;
  $("pair-error").hidden = !view.error;
  $("scan").disabled = !!view.busy;
}

const PILLS = { connected: ["Connected", "online"], connecting: ["Connecting", "waiting"], offline: ["Offline", "offline"] };

function chatsNow() {
  return view.state ? view.state.chats || [] : [];
}

/** Every chat on the computer by project, as the console lists them. A console before 0.10.0 tells only the running
 *  chats: one group without a name, then. */
function projectsNow() {
  if (!view.state) return [];
  if (Array.isArray(view.state.projects)) return view.state.projects;
  const chats = chatsNow();
  return chats.length ? [{ name: "", hint: "", chats: chats.map(chat => ({ ...chat, app: null, running: true })) }] : [];
}

// Where Claude's voice is heard: where the person last spoke or wrote from.
const VOICE_WHERE = {
  phone: "Claude's voice: here, on this phone.",
  computer: "Claude's voice: on the computer's speakers. Send a message from here to hear it on this phone.",
};

function renderHome() {
  const [word, kind] = view.stopped ? ["Disconnected", "offline"] : PILLS[view.status] || ["Offline", "offline"];
  $("pill").textContent = word;
  $("pill").className = `pill ${kind}`;
  $("detail").textContent = view.stopped ? "" : view.detail;
  $("connect").hidden = !view.stopped;
  $("background").hidden = view.background || view.stopped;
  const chats = chatsNow();
  const top = chats.find(chat => chat.onAir);
  $("air-pill").hidden = !top;
  $("air-name").textContent = top ? top.title : (view.state ? "No chat is on air" : "Waiting for the computer…");
  $("air-folder").textContent = top ? top.folder : "";
  showDoing($("air-doing"), projectsNow().flatMap(project => project.chats).find(chat => chat.onAir));
  const where = view.status === "connected" && view.state ? VOICE_WHERE[view.state.voice] : "";
  $("voice-where").textContent = where || "";
  $("voice-where").hidden = !where;
  const canPick = view.status === "connected" && !pending.air && !pending.open;
  const projects = projectsNow();
  const rows = [];
  for (const project of projects) {
    const key = `${project.name}|${project.hint}`;
    const shut = !!project.name && folded.has(key);
    if (project.name) rows.push(projectRow(project, key, shut));
    if (!shut) rows.push(...project.chats.map(chat => chatRow(chat, canPick, !project.name)));
  }
  const total = projects.reduce((count, project) => count + project.chats.length, 0);
  const list = $("chats");
  list.replaceChildren(...rows);
  list.hidden = total === 0;
  $("chats-hint").hidden = total < 2;
  $("no-chats").hidden = total > 0 || !view.state;
}

/** A project's line: ▾ open or ▸ folded, its name, where it is when another has the same name, how many chats. */
function projectRow(project, key, shut) {
  const row = document.createElement("li");
  row.className = "project tap";
  row.setAttribute("role", "button");
  row.setAttribute("aria-expanded", String(!shut));
  const arrow = document.createElement("span");
  arrow.className = "arrow";
  arrow.textContent = shut ? "▸" : "▾";
  const name = document.createElement("span");
  name.className = "name";
  name.textContent = project.name;
  row.append(arrow, name);
  if (project.hint) {
    const hint = document.createElement("span");
    hint.className = "hint";
    hint.textContent = project.hint;
    row.append(hint);
  }
  const running = project.chats.filter(chat => chat.running).length;
  const count = document.createElement("span");
  count.className = "count";
  count.textContent = running ? `${running} of ${project.chats.length} running` :
    `${project.chats.length} chat${project.chats.length === 1 ? "" : "s"}`;
  row.append(count);
  row.addEventListener("click", () => {
    if (folded.has(key)) folded.delete(key); else folded.add(key);
    saveFolded();
    render();
  });
  return row;
}

/** A chat: a green dot while it runs, a ring when it does not. A tap puts a running chat on air, and opens one that is
 *  not running on the computer (which puts it on air). `withFolder`: a console before 0.10.0, without projects. */
function chatRow(chat, canPick, withFolder) {
  const row = document.createElement("li");
  const moving = !!(pending.air && chat.id && pending.air.chat === chat.id);
  const opening = !!(pending.open && chat.app && pending.open.app === chat.app);
  const tappable = canPick && !!(chat.key || chat.app || chat.id);
  row.className = ["chat", chat.onAir ? "on-air" : "", moving || opening ? "moving" : "", tappable ? "tap" : ""]
    .filter(Boolean).join(" ");
  const dot = document.createElement("span");
  dot.className = chat.running ? "dot on" : "dot ring";
  const text = document.createElement("div");
  const nameRow = document.createElement("div");
  nameRow.className = "name-row";
  const name = document.createElement("div");
  name.className = "name";
  name.textContent = chat.title;
  nameRow.append(name);
  if (chat.place) {  // a console from 0.36.0 says where it runs
    const tag = document.createElement("span");
    tag.className = `tag ${chat.place}`;
    tag.textContent = chat.place === "terminal" ? "Terminal" : "App";
    nameRow.append(tag);
  }
  const sub = document.createElement("div");
  sub.className = "sub";
  const used = chat.lastUsed ? `last used ${when(chat.lastUsed)}` : "not used yet";
  const said = moving ? "putting it on air…" : opening ? "opening on the computer…" : chat.onAir ? "on air" :
    chat.running ? `running · ${used}` : used;
  sub.textContent = [withFolder && chat.folder, said].filter(Boolean).join(" · ");
  text.append(nameRow, sub);
  // What Claude does in it: always the chat on air, another running one while Claude thinks or works in it.
  if (chat.running && chat.doing && (chat.onAir || chat.doing.state !== "waiting")) {
    const doing = document.createElement("div");
    showDoing(doing, chat);
    text.append(doing);
  }
  row.append(dot, text);
  if (tappable) {
    row.setAttribute("role", "button");
    row.addEventListener("click", () => openConversation(chat));
  }
  return row;
}

/** What Claude does in this chat, while it runs, in `element`: "Thinking…", "Working: Reading window.py", "Waiting for
 *  you"; hidden when the computer does not say (a console before 0.36.0, or a chat not running). */
function showDoing(element, chat) {
  const doing = chat && chat.running ? chat.doing : null;
  element.hidden = !doing;
  element.className = doing ? `doing ${doing.state}` : "doing";
  element.textContent = doing ? doing.words : "";
}

function loadFolded() {
  try { return new Set(JSON.parse(localStorage.getItem("folded") || "[]")); } catch (e) { return new Set(); }
}

function saveFolded() {
  try { localStorage.setItem("folded", JSON.stringify([...folded])); } catch (e) { /* only a convenience */ }
}

function renderComposer() {
  const connected = view.status === "connected";
  const top = chatsNow().find(chat => chat.onAir);
  const field = $("message");
  const files = view.outbox.items, adding = view.outbox.adding;
  if (view.input === "dock" && (field.value.trim() || files.length || adding)) view.input = "write";  // a draft is never hidden
  const inChat = screen() === "chat" || screen() === "stage";  // the full screen talks to the chat on air too
  $("dock").hidden = !inChat || view.input !== "dock";
  $("editor").hidden = !inChat || view.input !== "write";
  $("attachments").hidden = $("editor").hidden;
  if (!$("attachments").hidden) renderAttachments();
  $("listening").hidden = !inChat || view.input !== "listen";
  $("heard").textContent = view.heard;
  // The level cloud in a chat; the full screen shows the voice in its own bar below, so not twice (his report).
  showLevel(screen() === "chat" && view.input === "listen");
  $("voice").disabled = $("voice-more").disabled = !window.Android.listen;
  $("attach").disabled = !window.Android.pick;
  if (!$("editor").hidden) fit();  // its height follows the text, which only a field on screen can measure
  // While a chat opens on the computer, a message would still go to the one on air before it: none goes until then.
  field.placeholder = !connected ? "Not connected to the computer" :
    pending.open ? `Opening ${pending.open.title} on the computer…` :
    !top ? "Tap a chat in the list to put it on air" : `Message to ${top.title}`;
  field.readOnly = !!pending.send;
  $("send").disabled = !connected || !top || !!pending.send || !!pending.open ||
    (field.value.trim() === "" && !files.length && !adding) || files.some(file => file.problem);
  $("saying").hidden = !view.saying;
  $("saying-text").textContent = view.saying;
  const notice = $("notice");
  notice.hidden = !view.notice;
  if (view.notice) {
    notice.textContent = view.notice.text;
    notice.className = `notice ${view.notice.kind}`;
  }
}

function renderSettings() {
  const p = view.pairing;
  $("set-name").textContent = p.consoleName;
  $("set-address").textContent = `${p.addresses.join(", ")} · port ${p.port}`;
  $("set-device").textContent = `This phone is called “${p.deviceName}” there.`;
  for (const button of $("bg-choices").children) button.classList.toggle("chosen", button.dataset.kind === backdrop.wanted);
  const rw = view.remote || { allowed: false, on: false };
  $("rw-on").classList.toggle("chosen", rw.on);
  $("rw-off").classList.toggle("chosen", !rw.on);
  $("rw-on").disabled = $("rw-off").disabled = !rw.allowed;
  $("rw-state").textContent = !rw.allowed ?
    "Needs a one-time permission from the computer: connect this phone to it with debugging (adb) and run once " +
    "adb shell pm grant store.themechanic.voiceconsole android.permission.WRITE_SECURE_SETTINGS " +
    "(or ask Claude on the computer to do it)." :
    !rw.on ? "Off: debugging is off on this phone, and nothing listens for it." :
    rw.portOpen === false ? `On, but port ${rw.port} is closed (the phone restarted): back home, the computer opens it ` +
                             "again." :
    `On: Claude can install and run apps on this phone, from the computer, through Tailscale (port ${rw.port}). Every ` +
    "new computer still needs your yes on this screen.";
  $("ts-on").classList.toggle("chosen", view.tailscaleAuto);
  $("ts-off").classList.toggle("chosen", !view.tailscaleAuto);
  $("ts-state").textContent = TAILSCALE_STATES[view.tailscale](view.tailscaleAuto);
  $("ts-open").textContent = view.tailscale === "missing" ? "Get Tailscale" : "Open Tailscale";
  renderMechanic();
}

// Claude Mechanic

/** The Mechanic chat: the latest chat in the computer's "Claude Mechanic" folder, or null when there is none. */
function mechanicChat() {
  const project = projectsNow().find(p => p.name === "Claude Mechanic");
  return project && project.chats.length ? project.chats[0] : null;
}

function renderMechanic() {
  const m = view.mechanic;
  const connected = view.status === "connected";
  let words;
  if (!connected || !m || m.state === "offline") words = "Needs the connection to the computer at home.";
  else if (m.state === "waiting") words = "Waiting for a computer on the USB cable.";
  else {
    words = `Connected: ${m.computer}${m.system ? ` · ${m.system}` : ""} · its own internet: ${m.internet ? "yes" : "no"}` +
            (m.admin ? "" : " · without administrator rights");
    if (m.state === "working" && m.last) words += `\nClaude is doing: ${m.last}`;
  }
  if (connected && m && m.helper === false) words += "\nThe helper could not be kept in Download.";
  $("mech-state").textContent = words;
  const chat = connected ? mechanicChat() : null;
  $("mech-chat").disabled = !chat || !!pending.air || !!pending.open;
  $("mech-no-chat").hidden = !connected || !!chat;
  $("mech-end").hidden = !m || !["connected", "working"].includes(m.state);
  const askEach = !!(m && m.askEach);
  $("mech-ask-on").classList.toggle("chosen", askEach);
  $("mech-ask-off").classList.toggle("chosen", !askEach);
}

/** The Mechanic chat on air, and its conversation shown. */
function openMechanicChat() {
  const chat = mechanicChat();
  if (!chat) return;
  openConversation(chat);
  if (chat.onAir) return;
  if (chat.running && chat.id) putOnAir(chat.id); else if (chat.app) openChat(chat.app, chat.title);
}

/** A question of Claude Mechanic's (or none any more): asked in the dialog, answered once. */
function mechanicAsked(question) {
  const shown = view.mechanicAsk;
  view.mechanicAsk = question;
  if (question && (!shown || shown.id !== question.id)) {
    ask(`Claude Mechanic wants to:\n${question.text}`, "Allow",
        yes => { if (view.mechanicAsk && view.mechanicAsk.id === question.id) window.Android.mechanicAnswer(question.id, yes); },
        "Don't allow");
  } else if (!question && shown && dialogAnswer && !$("dialog").hidden && $("dialog").dataset.mechanic === shown.id) {
    $("dialog").hidden = true;  // answered elsewhere, or it waited too long
    dialogAnswer = null;
  }
  if (question) $("dialog").dataset.mechanic = question.id;
}

// What the Away from home card says, by Tailscale's state on this phone; On/Off is whether this app turns it on itself.
const TAILSCALE_STATES = {
  missing: () => "Tailscale is not on this phone. Get it, and sign in to the same account as the computer: then this " +
                 "app reaches the computer from anywhere.",
  off: auto => auto ? "Tailscale is off. This app turns it on by itself when the computer is out of reach, and off " +
                      "again back home." : "Tailscale is off. This app leaves it as it is.",
  on: auto => auto ? "Tailscale is on. This app turns it off again when the computer is in reach without it." :
                     "Tailscale is on. This app leaves it as it is.",
};

// Pictures and files of the conversation, fetched whole from the computer to open or keep

/** Open (the phone's own app for it) or Save (Downloads/Voice Console). */
function fetchFile(id, then) {
  if (!window.Android.fetch) return;
  $("viewer").hidden = true;  // the notice below says how it goes
  window.Android.fetch(id, then);
}

function fetched(d) {
  const name = d.name || "it";
  if (d.state === "fetching") {
    showNotice(d.size ? `Getting ${name} from the computer… ${Math.floor(100 * d.received / d.size)}%` :
      "Getting it from the computer…", "busy");
  } else if (d.state === "saved") {
    showNotice(`Saved in Downloads/Voice Console: ${name}`, "ok", 6000);
  } else if (d.state === "open") {
    if (view.notice && view.notice.kind === "busy" && !pending.send) view.notice = null;
  } else if (d.state === "failed") {
    showNotice(`Could not get ${name}: ${d.reason}`, "problem", 8000);
  }
}

// The files for the next message

/** The cards above the field: a picture's small copy or a file's mark, its name, how much reached the computer.
 *  The button that adds more comes first, so it is always in sight. */
function renderAttachments() {
  const cards = view.outbox.items.map(file => {
    const card = document.createElement("div");
    card.className = ["card-file", file.problem ? "problem" : "", file.done ? "done" : ""].filter(Boolean).join(" ");
    if (file.thumb) {
      const picture = document.createElement("img");
      picture.className = "thumb";
      picture.src = file.thumb;
      picture.alt = "";
      card.append(picture);
    } else {
      const mark = document.createElement("div");
      mark.className = "thumb mark";
      mark.textContent = extension(file.name);
      card.append(mark);
    }
    const words = document.createElement("div");
    words.className = "words";
    const name = document.createElement("div");
    name.className = "name";
    name.textContent = file.name;
    const how = document.createElement("div");
    how.className = "how";
    how.textContent = file.problem ? file.problem : file.done ? `${size(file.size)} · on the computer` :
      file.received > 0 ? `${size(file.size)} · ${Math.floor(100 * file.received / file.size)}%` : size(file.size);
    words.append(name, how);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "icon remove";
    remove.setAttribute("aria-label", `Leave out ${file.name}`);
    remove.innerHTML = '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>';
    remove.disabled = !!pending.send;
    remove.addEventListener("click", () => window.Android.removeAttachment(file.id));
    const bar = document.createElement("div");
    bar.className = "bar";
    bar.style.width = `${file.done ? 100 : Math.floor(100 * file.received / Math.max(1, file.size))}%`;
    card.append(words, remove, bar);
    return card;
  });
  for (let i = 0; i < view.outbox.adding; i++) {
    const card = document.createElement("div");
    card.className = "card-file adding";
    card.textContent = "Adding…";
    cards.push(card);
  }
  const add = document.createElement("button");
  add.type = "button";
  add.className = "add-file";
  add.disabled = !!pending.send;
  add.innerHTML = '<svg viewBox="0 0 24 24"><path d="M21.4 11.1l-9.2 9.2a6 6 0 0 1-8.5-8.5l9.2-9.2a4 4 0 0 1 5.7 5.7l-9.2 9.2a2 2 0 0 1-2.8-2.8l8.5-8.5"/></svg>';
  add.append(view.outbox.items.length || view.outbox.adding ? "Add" : "Attach");
  add.addEventListener("click", openAttachMenu);
  $("attachments").replaceChildren(add, ...cards);
}

function openAttachMenu() {
  if (!window.Android.pick) return;
  $("attach-menu").hidden = false;
}

function pick(kind) {
  $("attach-menu").hidden = true;
  window.Android.pick(kind);
}

/** Shared from another app: its files are on their way in (the cards show them), its words go into the field. The
 *  chat on air opens, to send them to; with none on air, the list says to pick one. */
function shared(words) {
  if (words) {
    const field = $("message");
    field.value = field.value.trim() ? `${field.value.trimEnd()} ${words}` : words;
    saveDraft();
  }
  view.input = "write";
  if (screen() === "chat") return;
  const top = projectsNow().flatMap(project => project.chats).find(chat => chat.onAir);
  if (top && view.screen !== "settings") openConversation(top);
  else showNotice("Pick a chat to send it to.", "busy", 6000);
}

/** While a message with files goes: how much of them reached the computer. */
function sendingWords() {
  const files = view.outbox.items;
  const total = files.reduce((sum, file) => sum + file.size, 0);
  const got = files.reduce((sum, file) => sum + (file.done ? file.size : file.received), 0);
  if (!files.length || got >= total) return "Sending…";
  return `Sending ${files.length === 1 ? "the file" : `${files.length} files`}… ${Math.floor(100 * got / total)}%`;
}

function size(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`;
}

function extension(name) {
  const dot = name.lastIndexOf(".");
  return dot > 0 && name.length - dot <= 5 ? name.slice(dot + 1).toUpperCase() : "FILE";
}

// One chat's conversation

/** Shows a chat's conversation, and puts the chat on air: a running one at once, one that is not running by opening it
 *  on the computer. What is said from here then goes to it. */
function openConversation(chat) {
  view.chat = { key: chat.key || chat.app || chat.id, title: chat.title };
  view.messages = [];
  view.messagesFor = null;
  view.screen = "chat";
  window.Android.watch && window.Android.watch(view.chat.key);
  if (!chat.onAir) {
    if (chat.running && chat.id) putOnAir(chat.id);
    else if (chat.app) openChat(chat.app, chat.title);
  }
  render();
  window.scrollTo(0, document.body.scrollHeight);
}

function closeConversation() {
  window.Android.unwatch && window.Android.unwatch();
  $("viewer").hidden = true;
  view.chat = null;
  view.messages = [];
  view.messagesFor = null;
  view.screen = null;
  render();
}

/** The chat shown, as the list has it now: running, on air; null when it is gone from the computer. */
function shownChat() {
  for (const project of projectsNow()) {
    for (const chat of project.chats) if ((chat.key || chat.app || chat.id) === view.chat.key) return chat;
  }
  return null;
}

function gotMessages(m) {
  if (!view.chat || m.chat !== view.chat.key) return;
  const near = window.innerHeight + window.scrollY >= document.body.scrollHeight - 80;
  if (m.replace) view.messages = m.items;
  else {
    const known = new Set(view.messages.map(item => item.id));
    const added = m.items.filter(item => !known.has(item.id));
    view.messages = view.messages.concat(added).slice(-200);
    // The full screen shows the newest picture that came (not the ones the chat held already).
    const fresh = added.flatMap(item => item.attachments || []).filter(file => file.picture && !file.missing);
    if (fresh.length && screen() === "stage" && view.messagesFor === m.chat) showStagePicture(fresh[fresh.length - 1]);
  }
  view.messagesFor = m.chat;
  render();
  if (m.replace || near) window.scrollTo(0, document.body.scrollHeight);  // a person reading further up is left there
}

function renderChat() {
  const chat = shownChat();
  const moving = pending.air && chat && pending.air.chat === chat.id;
  const opening = pending.open && chat && pending.open.app === chat.app;
  const [word, kind] = !chat ? ["Gone", "offline"] : chat.onAir ? ["On air", "online"] :
    moving ? ["Putting it on air…", "waiting"] : opening ? ["Opening on the computer…", "waiting"] :
    chat.running ? ["Running · not on air", "offline"] : ["Not running", "offline"];
  $("chat-pill").textContent = word;
  $("chat-pill").className = `pill ${kind}`;
  showDoing($("chat-doing"), chat);
  const canAct = view.status === "connected" && chat && !chat.onAir && !pending.air && !pending.open;
  const air = $("chat-air");
  air.hidden = !canAct || !(chat.running ? chat.id : chat.app);
  air.textContent = chat && chat.running ? "Put it on air" : "Open on the computer";
  const list = $("messages");
  const open = openQuestion(view.messages);
  const canAnswer = view.status === "connected" && !!chat && chat.onAir && !pending.answer &&
    !(open && choosing.answered === open.id);
  const choices = `${open ? open.id : ""}|${canAnswer}|${JSON.stringify(choosing.picks)}`;
  if (shownMessages !== view.messages || shownChoices !== choices) {
    shownMessages = view.messages;
    shownChoices = choices;
    list.replaceChildren(...view.messages.map(item => messageRow(item, item === open ? canAnswer : null)));
  }
  const empty = $("no-messages");
  empty.hidden = view.messages.length > 0;
  empty.textContent = view.status !== "connected" ? "Not connected to the computer." :
    view.messagesFor !== view.chat.key ? "Loading the conversation…" : "No messages to show yet.";
}

/** One message: its words, its pictures (a tap shows one large) and files, Claude's questions with their choices as
 *  buttons, and when. `live`: whether the open question's buttons take a tap now (null: not the open question). */
function messageRow(item, live = null) {
    const row = document.createElement("li");
    row.className = `msg ${item.who === "you" ? "you" : "claude"}`;
    const choices = item.choices || [];
    if (choices.length) {
      if (item.words) row.append(markdown(item.words));
      row.append(choiceBox(item, live));
    } else if (item.text) row.append(markdown(item.text));
    for (const file of item.attachments || []) row.append(attachment(file));
    if (item.at) {
      const at = document.createElement("div");
      at.className = "at";
      at.textContent = when(item.at);
      row.append(at);
    }
    return row;
}

// Claude's questions with choices

/** The newest of Claude's questions with choices that has not been answered: none once a message of the person's came
 *  after it (an answer, from the app on the computer, from the console, or from here). */
function openQuestion(items) {
  for (let i = items.length - 1; i >= 0; i--) {
    if (items[i].who === "you") return null;
    if ((items[i].choices || []).length) return items[i];
  }
  return null;
}

/** The answer sent for the picks made, one list per question: the choices themselves for one question, else each
 *  question with its choices, a line each (as the console sends it). */
function answerText(choices, picks) {
  const said = picks.map(picked => picked.join(", "));
  if (choices.length === 1) return said[0];
  return choices.map((choice, n) => said[n] ? `${choice.question} — ${said[n]}` : "").filter(Boolean).join("\n");
}

/** A message's questions, each over its choices. One question with one answer goes at the tap; otherwise the picks wait
 *  for Send. Only the open question takes taps, and only while its chat is on air. */
function choiceBox(item, live) {
  const box = document.createElement("div");
  box.className = "question-box";
  const atOnce = item.choices.length === 1 && !item.choices[0].many;
  const picks = choosing.picks && choosing.picks.id === item.id ? choosing.picks.picks : item.choices.map(() => []);
  item.choices.forEach((choice, number) => {
    const question = document.createElement("div");
    question.className = "choice-question";
    question.append(markdown(choice.question));
    const row = document.createElement("div");
    row.className = "choice-row";
    for (const option of choice.options) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "choice";
      button.textContent = option;
      button.disabled = live !== true;
      if (picks[number].includes(option)) button.classList.add("picked");
      button.addEventListener("click", () => pickChoice(item, number, option));
      row.append(button);
    }
    box.append(question, row);
  });
  if (!atOnce) {
    const send = document.createElement("button");
    send.type = "button";
    send.className = "choice send";
    send.textContent = "Send";
    send.disabled = live !== true || !picks.every(picked => picked.length);
    send.addEventListener("click", () => answerQuestion(item, answerText(item.choices, picks)));
    box.append(send);
  }
  if (live === false && !pending.answer && choosing.answered !== item.id) {
    const note = document.createElement("div");
    note.className = "at";
    note.textContent = "Put this chat on air to answer here.";
    box.append(note);
  }
  return box;
}

function pickChoice(item, number, option) {
  const choice = item.choices[number];
  if (item.choices.length === 1 && !choice.many) {
    choosing.picks = { id: item.id, picks: [[option]] };
    answerQuestion(item, option);
    return;
  }
  if (!choosing.picks || choosing.picks.id !== item.id) {
    choosing.picks = { id: item.id, picks: item.choices.map(() => []) };
  }
  const picked = choosing.picks.picks[number];
  if (picked.includes(option)) picked.splice(picked.indexOf(option), 1);
  else if (choice.many) picked.push(option);
  else choosing.picks.picks[number] = [option];
  render();
}

/** The person's answer, sent to the chat on air as a message from this phone (Claude's voice then comes here). */
function answerQuestion(item, text) {
  if (!text || pending.answer || view.status !== "connected") return;
  pending.answer = { id: newId(), question: item.id };
  view.saying = "";
  showNotice("Sending your answer…", "busy");
  window.Android.request(JSON.stringify({ type: "send", id: pending.answer.id, text }));
  render();
}

function attachment(file) {
  if (file.missing || (file.picture && pictures.get(file.id) === null)) {
    const gone = document.createElement("div");
    gone.className = "file gone";
    gone.textContent = `${file.name}: not on the computer any more`;
    return gone;
  }
  if (!file.picture) {
    const card = document.createElement("div");
    card.className = "file";
    const name = document.createElement("span");
    name.className = "file-name";
    name.textContent = `📄 ${file.name}`;
    card.append(name);
    if (window.Android.fetch) {
      for (const [word, then] of [["Open", "open"], ["Save", "save"]]) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "small";
        button.textContent = word;
        button.addEventListener("click", () => fetchFile(file.id, then));
        card.append(button);
      }
    }
    return card;
  }
  const picture = document.createElement("img");
  picture.className = "pic";
  picture.alt = file.name;
  picture.dataset.id = file.id;
  const known = pictures.get(file.id);
  if (known) picture.src = known; else pictureSeen.observe(picture);
  picture.addEventListener("click", () => {
    if (!picture.src) return;
    $("viewer-picture").src = picture.src;
    viewerFile = { id: file.id, name: file.name };
    $("viewer").hidden = false;
  });
  return picture;
}

// A picture in the full screen's middle: shown for STAGE_PICTURE_MS once it is here, then gone by itself.
const STAGE_PICTURE_MS = 8000;
let stagePicture = null;  // { id, timer } while one is on its way or shown

/** A picture that came in the chat on air, in the full screen's middle; not while Claude's question is there. */
function showStagePicture(file) {
  if (!$("stage-question").hidden) return;  // the middle holds the question
  hideStagePicture();
  stagePicture = { id: file.id, timer: null };
  const known = pictures.get(file.id);
  if (known) putStagePicture(known);
  else if (window.Android.picture && !asked.has(file.id)) {
    asked.add(file.id);
    window.Android.picture(file.id);  // shown when it comes (gotPicture)
  }
}

function putStagePicture(source) {
  if (!stagePicture || screen() !== "stage") return;
  $("stage-picture-img").src = source;
  $("stage-picture").hidden = false;
  requestAnimationFrame(() => $("stage-picture").classList.add("shown"));
  stagePicture.timer = setTimeout(() => hideStagePicture(true), STAGE_PICTURE_MS);
}

/** `fade`: its time is over, it fades out (0.4 s); else it goes at once (another came, or the full screen closed). */
function hideStagePicture(fade = false) {
  if (stagePicture && stagePicture.timer) clearTimeout(stagePicture.timer);
  stagePicture = null;
  const box = $("stage-picture");
  box.classList.remove("shown");
  const gone = () => {
    if (stagePicture) return;  // another came meanwhile
    box.hidden = true;
    $("stage-picture-img").removeAttribute("src");
  };
  if (fade) setTimeout(gone, 450); else gone();
}

function gotPicture(p) {
  pictures.set(p.id, p.missing ? null : `data:${p.media};base64,${p.data}`);
  if (stagePicture && stagePicture.id === p.id) {
    if (p.missing) hideStagePicture(); else putStagePicture(pictures.get(p.id));
  }
  for (const picture of document.querySelectorAll(`img.pic[data-id="${CSS.escape(p.id)}"]`)) {
    if (p.missing) picture.replaceWith(attachment({ id: p.id, name: picture.alt, picture: true, missing: true }));
    else picture.src = pictures.get(p.id);
  }
}

/** A message's text with the little markdown Claude writes: paragraphs, lists, headings, **bold**, `code` and code
 *  blocks. Built as elements from the text, never as HTML. */
function markdown(text) {
  const out = document.createDocumentFragment();
  const parts = text.split(/^```[^\n]*\n?/m);
  parts.forEach((part, index) => {
    if (index % 2 === 1) {
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = part.replace(/\n$/, "");
      pre.append(code);
      out.append(pre);
      return;
    }
    let list = null;
    for (const block of part.split(/\n{2,}/)) {
      for (const line of block.split("\n")) {
        const bullet = line.match(/^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$/);
        if (bullet) {
          const kind = bullet[1] ? "OL" : "UL";
          if (!list || list.tagName !== kind) {
            list = document.createElement(kind.toLowerCase());
            out.append(list);
          }
          const item = document.createElement("li");
          item.append(inline(bullet[2]));
          list.append(item);
          continue;
        }
        if (!line.trim()) continue;
        list = null;
        const heading = line.match(/^#{1,6}\s+(.*)$/);
        const paragraph = document.createElement(heading ? "div" : "p");
        if (heading) paragraph.className = "heading";
        paragraph.append(inline(heading ? heading[1] : line));
        out.append(paragraph);
      }
      list = null;
    }
  });
  return out;
}

function inline(text) {
  const out = document.createDocumentFragment();
  const pattern = /\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\([^)]*\)/g;
  let last = 0;
  for (const found of text.matchAll(pattern)) {
    out.append(text.slice(last, found.index));
    if (found[1] !== undefined) {
      const bold = document.createElement("strong");
      bold.textContent = found[1];
      out.append(bold);
    } else if (found[2] !== undefined) {
      const code = document.createElement("code");
      code.textContent = found[2];
      out.append(code);
    } else {
      out.append(found[3]);  // a link's words; links do not open from here
    }
    last = found.index + found[0].length;
  }
  out.append(text.slice(last));
  return out;
}

// Voice: the phone's own speech recognition fills the field; the person reads it, corrects it, and sends it.

function listen() {
  if (!window.Android.listen || view.input === "listen") return;
  view.heard = "";
  window.Android.listen(true);
}

function heard(h) {
  if (h.state === "listening") {
    view.input = "listen";
    view.heard = h.text || "";
    view.saying = "";
  } else if (h.state === "done" || h.state === "error") {
    const field = $("message");
    const words = (h.text || "").trim();
    if (words) field.value = field.value.trim() ? `${field.value.trimEnd()} ${words}` : words;
    saveDraft();
    fit();
    view.heard = "";
    view.input = field.value.trim() ? "write" : "dock";
    if (h.state === "error" && h.error) showNotice(h.error, "problem", 6000);
  }
}

/** The level, stepping only while listening. */
function showLevel(on) {
  if (on && !levelTimer) {
    levels.fill(0);
    levelTimer = setInterval(stepLevel, LEVEL_MS);
  } else if (!on && levelTimer) {
    clearInterval(levelTimer);
    levelTimer = null;
  }
  updateGlow();
}

function stepLevel() {
  levels.shift();
  levels.push(levelHeard);
  levelHeard = 0;
  const glow = $("glow");
  if (!glow.hidden) {  // the glow follows the loudest of the last few steps, so it rises at once and fades softly
    glow.style.opacity = String(Math.min(1, Math.max(...levels.slice(-6))));
  }
}

// The animated background

/** The background chosen; before 0.14 the app kept "on" (the rain) or "off". */
function loadBackground() {
  let kept = null;
  try { kept = localStorage.getItem("background"); } catch (e) { /* only a convenience */ }
  if (kept === "on") return "rain";
  return BACKGROUNDS.includes(kept) ? kept : "plain";
}

function setBackground(kind) {
  backdrop.wanted = BACKGROUNDS.includes(kind) ? kind : "plain";
  try { localStorage.setItem("background", backdrop.wanted); } catch (e) { /* only a convenience */ }
  updateBackdrop();
  render();
}

/** Shows the video chosen (the rain in the theme's colours), playing or resting as the phone's state asks; or none. */
function updateBackdrop() {
  const video = $("backdrop");
  const kind = backdrop.wanted, animated = kind !== "plain";
  const still = backdrop.powerSave || reducedMotion.matches || backdrop.hot;
  document.documentElement.classList.toggle("animated", animated);
  document.documentElement.classList.toggle("rain", kind === "rain");
  $("veil").hidden = !LOOPS.includes(kind);
  $("glow").classList.toggle("still", still);
  updateGlow();
  if (window.Android && window.Android.setBackdrop) {
    document.documentElement.classList.add("native");
    video.hidden = true;
    window.Android.setBackdrop(JSON.stringify({ show: animated, kind, dark: darkScheme.matches, still }));
    return;
  }
  video.hidden = !animated;
  if (!animated) {
    video.pause();
    video.removeAttribute("src");
    video.load();  // lets go of the video entirely
    return;
  }
  const file = kind === "rain" ? (darkScheme.matches ? "rain-dark.mp4" : "rain-light.mp4") : `bg-${kind}.mp4`;
  if (!video.src.endsWith(file)) video.src = file;
  if (still || document.hidden) video.pause();  // a still frame
  else video.play().catch(() => { /* not allowed now: tried again at the next change */ });
}

/** The glow over a looping video: blue and following your voice while the phone listens, green and breathing while
 * Claude talks here; none otherwise. */
function updateGlow() {
  const glow = $("glow");
  const listening = !!levelTimer, saying = !listening && !!view.saying;
  glow.hidden = !LOOPS.includes(backdrop.wanted) || (!listening && !saying);
  glow.classList.toggle("you", listening);
  glow.classList.toggle("claude", saying);
  if (!listening) glow.style.opacity = "";
}

// The full screen: the phone's own stage

const HEAT_PAUSE = 2;  // Android's "moderate": the video pauses at this heat and plays again when it falls below
const HEAT_WORDS = ["Cool", "Warm", "Warmer", "Hot", "Very hot", "Too hot", "Shutting down"];
const STAGE_MS = 50;  // the voice's bar steps twenty times a second
const STAGE_STEPS = 48;  // steps of its waveform: 2.4 seconds
const STAGE_QUIET = 0.15;  // a level this low is no voice
const VOICE_HOLD_MS = 1600;  // the bar stays this long after the voices fell silent, as on the computer
const TAPE_PACE = 5.8;  // the subtitles move this many letters' heights a second, as the computer's
const TAPE_HOLD_MS = 1600;  // the subtitles' bar stays this long after the last words left it
const stageLevel = { claude: 0, you: 0 };  // the loudest heard since the last step
// The one waveform: the voice heard now, whoever's it is (his choice, 03/11/2026: "whoever talks, that one shows").
const stageWave = { levels: new Array(STAGE_STEPS).fill(0), speaker: "claude", heardAt: -Infinity };
let stageTimer = null, tapeFrame = null, tapeTime = 0, tapeEmptySince = 0;
let shownQuestion = "";

/** The chat on air, as the list has it ({ key, title } as a conversation is shown by), or null. */
function chatOnAir() {
  for (const project of projectsNow()) {
    for (const chat of project.chats) if (chat.onAir) return { key: chat.key || chat.app || chat.id, title: chat.title };
  }
  return null;
}

/** ⛶ The full screen opens over the screen it was opened from, showing the chat on air: its question and its words. */
function openStage() {
  if (screen() === "stage") return;
  view.stageFrom = { screen: view.screen, chat: view.chat };
  view.screen = "stage";
  followAir();
  window.Android.stage && window.Android.stage(true);
  if (!stageTimer) stageTimer = setInterval(stepStage, STAGE_MS);
  render();
}

function closeStage() {
  hideStagePicture();
  const from = view.stageFrom || { screen: null, chat: null };
  view.stageFrom = null;
  clearInterval(stageTimer);
  stageTimer = null;
  window.Android.stage && window.Android.stage(false);
  backdrop.hot = false;
  updateBackdrop();
  view.screen = from.screen;
  if (from.chat) {
    if (!view.chat || view.chat.key !== from.chat.key) {
      view.chat = from.chat;
      view.messages = [];
      view.messagesFor = null;
      window.Android.watch && window.Android.watch(from.chat.key);
    }
  } else {
    window.Android.unwatch && window.Android.unwatch();
    view.chat = null;
    view.messages = [];
  }
  render();
}

/** The full screen follows the air: the chat on air's conversation is the one watched (its question shows). */
function followAir() {
  const top = chatOnAir();
  if (!top) return;
  if (!view.chat || view.chat.key !== top.key) {
    view.chat = top;
    view.messages = [];
    view.messagesFor = null;
    window.Android.watch && window.Android.watch(top.key);
  }
}

function renderStage() {
  renderStagePanels();
  const open = view.messagesFor === (view.chat && view.chat.key) ? openQuestion(view.messages) : null;
  const top = chatOnAir();
  const canAnswer = view.status === "connected" && !!top && !pending.answer && !(open && choosing.answered === open.id);
  const key = `${open ? open.id : ""}|${canAnswer}|${JSON.stringify(choosing.picks)}`;
  if (key !== shownQuestion) {
    shownQuestion = key;
    $("stage-question").replaceChildren(...(open ? [choiceBox(open, canAnswer)] : []));
  }
  $("stage-question").hidden = !open;
}

/** The phone's instruments, each a glass panel: what Android lets an app read. */
function renderStagePanels() {
  const d = view.device;
  const panels = [];
  const panel = (name, big, small, bar, kind) => {
    const box = document.createElement("section");
    box.className = `stage-panel${kind ? ` ${kind}` : ""}`;
    const head = document.createElement("div");
    head.className = "stage-panel-name";
    head.textContent = name;
    const value = document.createElement("div");
    value.className = "stage-panel-big";
    value.textContent = big;
    box.append(head, value);
    if (bar !== null && bar !== undefined) {
      const track = document.createElement("div");
      track.className = "stage-meter";
      const fill = document.createElement("div");
      fill.style.width = `${Math.max(0, Math.min(100, bar))}%`;
      track.append(fill);
      box.append(track);
    }
    if (small) {
      const words = document.createElement("div");
      words.className = "stage-panel-small";
      words.textContent = small;
      box.append(words);
    }
    panels.push(box);
  };
  const top = chatOnAir();
  panel("Computer", view.status === "connected" ? "Connected" : "Offline",
        top ? `On air: ${top.title}` : view.status === "connected" ? "No chat on air" : "", null,
        view.status === "connected" ? "good" : "bad");
  if (d && d.battery) {
    const b = d.battery;
    panel("Battery", b.percent === null ? "—" : `${b.percent}%`,
          [b.charging ? "Charging" : "", b.celsius === null ? "" : `${b.celsius.toFixed(1)} °C`].filter(Boolean).join(" · "),
          b.percent);
    panel(b.charging ? "Charging power" : "Power used", b.watts === null ? "—" : `${b.watts.toFixed(1)} W`, "");
  }
  if (d && d.heat) {
    const level = Math.max(0, Math.min(HEAT_WORDS.length - 1, d.heat.status));
    const room = d.heat.headroom === null ? null : Math.round(d.heat.headroom * 100);
    panel("Heat", HEAT_WORDS[level], backdrop.hot ? "Video paused until it cools" :
          room === null ? "" : `${room}% of the way to slowing down`, room, level >= HEAT_PAUSE ? "bad" : "");
  }
  if (d && d.cores && d.cores.length) {
    const names = d.cores.length === 3 ? ["Small", "Big", "Top"] : d.cores.length === 2 ? ["Small", "Big"] :
      d.cores.map((_, i) => `Group ${i + 1}`);
    const average = Math.round(d.cores.reduce((a, b) => a + b, 0) / d.cores.length);
    panel("Processor speed", `${average}%`, d.cores.map((v, i) => `${names[i]} ${Math.round(v)}%`).join(" · "), average);
  }
  if (d && d.memory) {
    const used = d.memory.total - d.memory.free;
    panel("Memory", `${(used / 2 ** 30).toFixed(1)} / ${(d.memory.total / 2 ** 30).toFixed(1)} GB`, "",
          used * 100 / d.memory.total);
  }
  if (d && d.network) panel("Network", `↓ ${rate(d.network.down)}`, `↑ ${rate(d.network.up)}`);
  if (d && d.uptime) {
    const hours = Math.floor(d.uptime / 3600), minutes = Math.floor(d.uptime / 60) % 60;
    panel("Up", hours ? `${hours} h ${minutes} min` : `${minutes} min`, "");
  }
  $("stage-panels").replaceChildren(...panels);
}

function rate(bytes) {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB/s` :
    bytes >= 1024 ? `${Math.round(bytes / 1024)} KB/s` : `${bytes} B/s`;
}

/** The video pauses when Android says the phone is warm (moderate or more), and plays again once it cools down. */
function heatChanged() {
  const status = view.device && view.device.heat ? view.device.heat.status : 0;
  const hot = screen() === "stage" && status >= HEAT_PAUSE;
  if (hot !== backdrop.hot) {
    backdrop.hot = hot;
    updateBackdrop();
  }
}

/** One step of the voice heard: the louder voice since the last step is the one shown (only one of you talks at a
 *  time), drawn from right to left. Whether someone talks now, or did a moment ago: the bar comes when someone talks
 *  and fades a little after both fall silent. */
function stepVoices() {
  const claude = stageLevel.claude, you = stageLevel.you;
  stageLevel.claude = stageLevel.you = 0;
  const loudest = Math.max(claude, you), now = performance.now();
  if (loudest > STAGE_QUIET) {
    stageWave.speaker = claude >= you ? "claude" : "you";
    stageWave.heardAt = now;
  }
  stageWave.levels.shift();
  stageWave.levels.push(Math.min(1, loudest));
  return now - stageWave.heardAt < VOICE_HOLD_MS;
}

/** One step of the full screen's voice bar, with the voice's name above it. */
function stepStage() {
  const speaking = stepVoices();
  const box = $("stage-voice"), claudeSpeaks = stageWave.speaker === "claude";
  box.classList.toggle("speaking", speaking);
  box.classList.toggle("claude", claudeSpeaks);
  box.classList.toggle("you", !claudeSpeaks);
  $("stage-voice-name").textContent = claudeSpeaks ? "Claude" : "You";
  drawWave($("stage-wave"), stageWave.levels, claudeSpeaks ? "#3fb950" : "#3584e4");
}

function drawWave(canvas, wave, color) {
  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return;
  if (canvas.width !== Math.round(width * ratio)) canvas.width = Math.round(width * ratio);
  if (canvas.height !== Math.round(height * ratio)) canvas.height = Math.round(height * ratio);
  const g = canvas.getContext("2d");
  g.setTransform(ratio, 0, 0, ratio, 0, 0);
  g.clearRect(0, 0, width, height);
  const step = width / wave.length, bar = Math.max(1.5, step * 0.5), middle = height / 2;
  g.fillStyle = color;
  g.shadowColor = color;
  g.shadowBlur = bar * 1.6;
  wave.forEach((level, index) => {
    const tall = Math.max(2, level * height * 0.92);
    const x = index * step + (step - bar) / 2;
    g.beginPath();
    g.roundRect(x, middle - tall / 2, bar, tall, bar / 2);
    g.fill();
  });
}

// The voice's bar under a conversation: the computer's four bars (design/phone/bars/make.py), the one and the size
// chosen in the console's Settings, which the state says ("bar": {"number", "size"}). The levels are the full
// screen's: Claude's voice played here, Voice listening here, and the computer's voices while it sends them.
const CHAT_VOICE_SHARES = { small: 0.55, medium: 0.75, large: 0.95 };  // of the screen's width…
const CHAT_VOICE_WIDEST = 720;  // …as if it were no wider than this (turned sideways, the bar keeps a phone's size)
const CHAT_VOICE_TALLEST = 0.16;  // of the screen's height, at most
let deskBars = {}, chatVoiceShape = "", chatVoiceTimer = null, chatVoiceOn = false;

fetch("bars/desk.json").then(r => r.json()).then(bars => {
  deskBars = bars;
  if (screen() === "chat") showChatVoice(true);
}).catch(() => { /* no bar: the conversation shows without it */ });
window.addEventListener("resize", () => { if (screen() === "chat") shapeChatVoice(); });

/** The bar chosen, at its size for this screen; false while the bars are not known yet. */
function shapeChatVoice() {
  const chosen = (view.state && view.state.bar) || {};
  const number = deskBars[chosen.number] ? chosen.number : "3";
  const bar = deskBars[number];
  if (!bar) return false;
  let width = Math.min(window.innerWidth - 24, CHAT_VOICE_WIDEST) * (CHAT_VOICE_SHARES[chosen.size] ||
                                                                    CHAT_VOICE_SHARES.medium);
  let height = width / bar.ratio;
  const tallest = window.innerHeight * CHAT_VOICE_TALLEST;
  if (height > tallest) {
    height = tallest;
    width = height * bar.ratio;
  }
  const shape = `${number}|${Math.round(width)}|${Math.round(height)}`;
  if (shape !== chatVoiceShape) {
    chatVoiceShape = shape;
    const box = document.querySelector(".chat-voice-bar");
    box.style.width = `${width}px`;
    box.style.height = `${height}px`;
    $("chat-voice-img").src = `bars/desk-${number}.png`;
    const [left, top, right, bottom] = bar.inner;
    Object.assign($("chat-wave").style, { left: `${left * 100}%`, top: `${top * 100}%`,
                                          width: `${(right - left) * 100}%`, height: `${(bottom - top) * 100}%` });
  }
  return true;
}

/** Under a conversation, stepping twenty times a second; the computer sends its voices meanwhile. Nowhere else. */
function showChatVoice(on) {
  const shaped = on && shapeChatVoice();
  $("chat-voice").hidden = !shaped;
  if (on !== chatVoiceOn) {
    chatVoiceOn = on;
    window.Android.voices && window.Android.voices(on);
  }
  if (shaped && !chatVoiceTimer) {
    chatVoiceTimer = setInterval(stepChatVoice, STAGE_MS);
  } else if (!shaped && chatVoiceTimer) {
    clearInterval(chatVoiceTimer);
    chatVoiceTimer = null;
    $("chat-voice").classList.remove("speaking");
  }
}

function stepChatVoice() {
  const speaking = stepVoices();
  $("chat-voice").classList.toggle("speaking", speaking);
  if (speaking || stageWave.levels.some(level => level > 0)) {
    drawWave($("chat-wave"), stageWave.levels, stageWave.speaker === "claude" ? "#3fb950" : "#3584e4");
  }
}

/** A sentence Claude starts saying on this phone: onto the subtitles' tape, coming in at the right. */
function tapeAdd(text) {
  const tape = $("stage-tape");
  const room = tape.parentElement.clientWidth || 300;
  const last = tape.lastElementChild;
  const letter = parseFloat(getComputedStyle(tape).fontSize) || 16;
  const after = last ? Number(last.dataset.x) + last.offsetWidth + letter * 1.6 : room;
  const words = document.createElement("span");
  words.textContent = text;
  words.dataset.x = String(Math.max(room, after));
  words.style.transform = `translateX(${words.dataset.x}px)`;
  tape.append(words);
  $("stage-subs").classList.add("speaking");
  if (!tapeFrame) {
    tapeTime = performance.now();
    tapeFrame = requestAnimationFrame(moveTape);
  }
}

function moveTape(now) {
  const tape = $("stage-tape");
  const seconds = Math.min(0.1, (now - tapeTime) / 1000);
  tapeTime = now;
  const letter = parseFloat(getComputedStyle(tape).fontSize) || 16;
  for (const words of [...tape.children]) {
    const x = Number(words.dataset.x) - TAPE_PACE * letter * seconds;
    words.dataset.x = String(x);
    words.style.transform = `translateX(${x}px)`;
    if (x + words.offsetWidth < 0) words.remove();
  }
  if (tape.children.length) {
    tapeEmptySince = 0;
  } else if (!tapeEmptySince) {
    tapeEmptySince = now;
  } else if (now - tapeEmptySince > TAPE_HOLD_MS) {
    $("stage-subs").classList.remove("speaking");  // the bar fades when the voice has fallen silent
    tapeFrame = null;
    tapeEmptySince = 0;
    return;
  }
  tapeFrame = requestAnimationFrame(moveTape);
}

/** The bars' rooms (where the words and the waveforms go), as the pictures were measured (design/phone/bars). */
fetch("bars/bars.json").then(r => r.json()).then(bars => {
  for (const [kind, { inner }] of Object.entries(bars)) {
    const [left, top, right, bottom] = inner;
    const style = document.documentElement.style;
    style.setProperty(`--${kind}-left`, `${left * 100}%`);
    style.setProperty(`--${kind}-top`, `${top * 100}%`);
    style.setProperty(`--${kind}-width`, `${(right - left) * 100}%`);
    style.setProperty(`--${kind}-height`, `${(bottom - top) * 100}%`);
  }
}).catch(() => { /* the CSS keeps its own measures */ });

// Requests to the computer, and their answers

function newId() {
  sequence += 1;
  return `${Date.now()}-${sequence}`;
}

function sendMessage() {
  const text = $("message").value.trim();
  if ($("send").disabled || (!text && !view.outbox.items.length && !view.outbox.adding)) return;
  pending.send = newId();
  view.saying = "";  // the phone falls silent: the person is talking now
  showNotice(sendingWords(), "busy");
  window.Android.request(JSON.stringify({ type: "send", id: pending.send, text }));
  render();
}

function putOnAir(chat) {
  if (pending.air || pending.open || view.status !== "connected") return;
  pending.air = { id: newId(), chat, taken: false };
  view.saying = "";
  window.Android.request(JSON.stringify({ type: "air", id: pending.air.id, chat }));
  render();
}

function openChat(app, title) {
  if (pending.air || pending.open || view.status !== "connected") return;
  pending.open = { id: newId(), app, title };
  view.saying = "";
  window.Android.request(JSON.stringify({ type: "open", id: pending.open.id, chat: app }));
  render();
}

function answered(a) {
  if (a.id === pending.send) {
    pending.send = null;
    if (a.type === "done") {
      $("message").value = "";
      saveDraft();
      fit();
      view.input = "dock";
      showNotice("Sent.", "ok", 3000);
    } else {
      showNotice(`Not sent: ${a.reason}`, "problem");
    }
  } else if (pending.answer && a.id === pending.answer.id) {
    const question = pending.answer.question;
    pending.answer = null;
    if (a.type === "done") {
      choosing.answered = question;
      showNotice("Sent.", "ok", 3000);
    } else {
      showNotice(`Not sent: ${a.reason}`, "problem");
    }
  } else if (pending.air && a.id === pending.air.id) {
    if (a.type === "done") {
      // The chat took it; the list shows it on air within a second or two. If it never does, the list is free again.
      pending.air.taken = true;
      const id = a.id;
      setTimeout(() => { if (pending.air && pending.air.id === id) { pending.air = null; render(); } }, 4000);
    } else {
      pending.air = null;
      showNotice(`Could not put it on air: ${a.reason}`, "problem");
    }
  } else if (pending.open && a.id === pending.open.id) {
    if (a.type === "done") {
      // The Claude app was asked to open it; the list shows it on air within a few seconds. If it never does, say so.
      const id = a.id;
      setTimeout(() => {
        if (pending.open && pending.open.id === id) {
          pending.open = null;
          showNotice("It did not come on air. Look at the Claude app on the computer.", "problem");
          render();
        }
      }, OPEN_MS);
    } else {
      pending.open = null;
      showNotice(`Could not open it: ${a.reason}`, "problem");
    }
  }
}

/** The connection dropped: what the computer has not answered may or may not have arrived. */
function connectionLost() {
  if (pending.send) {
    pending.send = null;
    showNotice("The connection dropped before the computer answered. Look at the chat before sending again.", "problem");
  }
  if (pending.answer) {
    pending.answer = null;
    showNotice("The connection dropped before the computer answered. Look at the chat before answering again.", "problem");
  }
  pending.air = null;
  pending.open = null;
}

function showNotice(text, kind, ms) {
  view.notice = { text, kind };
  clearTimeout(noticeTimer);
  if (ms) {
    const shown = view.notice;
    noticeTimer = setTimeout(() => { if (view.notice === shown) { view.notice = null; render(); } }, ms);
  }
}

// The message field: grows with its text, and keeps an unsent draft if the app is closed.

function fit() {
  const field = $("message");
  field.style.height = "auto";
  field.style.height = `${Math.min(field.scrollHeight + 2, 168)}px`;
}

function saveDraft() {
  try { localStorage.setItem("draft", $("message").value); } catch (e) { /* a draft is only a convenience */ }
}

function loadDraft() {
  try { $("message").value = localStorage.getItem("draft") || ""; } catch (e) { /* none */ }
}

/** A moment (seconds) as the console shows it: the time today, the day and time before today. */
function when(seconds) {
  const moment = new Date(seconds * 1000), today = new Date();
  const time = moment.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  if (moment.toDateString() === today.toDateString()) return time;
  return `${String(moment.getDate()).padStart(2, "0")}/${String(moment.getMonth() + 1).padStart(2, "0")} ${time}`;
}

function ask(text, yesWord, then, noWord = "Cancel") {
  $("dialog-text").textContent = text;
  $("dialog-yes").textContent = yesWord;
  $("dialog-no").textContent = noWord;
  delete $("dialog").dataset.mechanic;
  dialogAnswer = then;
  $("dialog").hidden = false;
}

function answer(yes) {
  $("dialog").hidden = true;
  const then = dialogAnswer;
  dialogAnswer = null;
  if (then) then(yes);
}

$("scan").addEventListener("click", () => { view.error = ""; render(); window.Android.scan(); });
$("gear").addEventListener("click", () => { view.screen = "settings"; render(); });
$("stage-open").addEventListener("click", openStage);
$("stage-close").addEventListener("click", closeStage);
$("back").addEventListener("click", () => window.back());
$("unpair").addEventListener("click", () => ask(
  `Unpair this phone from ${view.pairing.consoleName}? It will not connect until you pair it again.`, "Unpair",
  yes => { if (yes) window.Android.unpair(); }));
$("dialog-yes").addEventListener("click", () => answer(true));
$("dialog-no").addEventListener("click", () => answer(false));
$("composer").addEventListener("submit", event => { event.preventDefault(); sendMessage(); });
$("voice").addEventListener("click", listen);
$("voice-more").addEventListener("click", listen);
$("listen-stop").addEventListener("click", () => window.Android.listen && window.Android.listen(false));
$("write").addEventListener("click", () => { view.input = "write"; render(); $("message").focus(); });
$("discard").addEventListener("click", () => {
  const drop = () => {
    $("message").value = "";
    saveDraft();
    fit();
    if (view.outbox.items.length || view.outbox.adding) window.Android.clearAttachments();
    view.input = "dock";
    render();
  };
  const files = view.outbox.items.length + view.outbox.adding;
  if ($("message").value.trim() || files) {
    ask(files ? `Discard this message and its ${files === 1 ? "file" : `${files} files`}?` : "Discard this message?",
        "Discard", yes => { if (yes) drop(); });
  } else drop();
});
$("attach").addEventListener("click", openAttachMenu);
$("pick-photos").addEventListener("click", () => pick("photos"));
$("pick-camera").addEventListener("click", () => pick("camera"));
$("pick-files").addEventListener("click", () => pick("files"));
$("pick-cancel").addEventListener("click", () => { $("attach-menu").hidden = true; });
$("attach-menu").addEventListener("click", event => { if (event.target === $("attach-menu")) $("attach-menu").hidden = true; });
$("viewer").addEventListener("click", () => { $("viewer").hidden = true; });
$("viewer-open").addEventListener("click", event => {
  event.stopPropagation();
  if (viewerFile) fetchFile(viewerFile.id, "open");
});
$("viewer-save").addEventListener("click", event => {
  event.stopPropagation();
  if (viewerFile) fetchFile(viewerFile.id, "save");
});
$("chat-air").addEventListener("click", () => {
  const chat = shownChat();
  if (!chat) return;
  if (chat.running && chat.id) putOnAir(chat.id); else if (chat.app) openChat(chat.app, chat.title);
});
$("rw-on").addEventListener("click", () => window.Android.setRemoteWork(true));
$("rw-off").addEventListener("click", () => window.Android.setRemoteWork(false));
$("ts-on").addEventListener("click", () => window.Android.setTailscaleAuto(true));
$("ts-off").addEventListener("click", () => window.Android.setTailscaleAuto(false));
$("ts-open").addEventListener("click", () => window.Android.openTailscale());
$("mech-chat").addEventListener("click", openMechanicChat);
$("mech-tether").addEventListener("click", () => window.Android.openTethering());
$("mech-end").addEventListener("click", () => ask(
  "End the session? The helper on the friend's computer puts back what it changed and deletes itself.", "End session",
  yes => { if (yes) window.Android.mechanicEnd(); }));
$("mech-ask-on").addEventListener("click", () => window.Android.mechanicAskEach(true));
$("mech-ask-off").addEventListener("click", () => window.Android.mechanicAskEach(false));
for (const button of $("bg-choices").children) button.addEventListener("click", () => setBackground(button.dataset.kind));
darkScheme.addEventListener("change", updateBackdrop);
reducedMotion.addEventListener("change", updateBackdrop);
document.addEventListener("visibilitychange", updateBackdrop);
$("connect").addEventListener("click", () => window.Android.connect());
$("allow-background").addEventListener("click", () => window.Android.allowBackground());
$("stop-voice").addEventListener("click", () => { view.saying = ""; render(); window.Android.stopVoice(); });
$("message").addEventListener("input", () => { saveDraft(); fit(); renderComposer(); });
// The screen above the field leaves room for it, however tall the field and its notice grow.
new ResizeObserver(() => document.body.style.setProperty("--header", `${document.querySelector("header").offsetHeight}px`))
  .observe(document.querySelector("header"));
new ResizeObserver(() => document.body.style.setProperty("--composer", `${$("composer").offsetHeight}px`))
  .observe($("composer"));

loadDraft();
updateBackdrop();
render();
fit();
window.Android.ready();
