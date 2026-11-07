// Voice Console windows: the windows of this desktop, for Claude to look after when the person asks by voice.
//
// On GNOME's Wayland no program may move, raise or close another program's windows; only the desktop itself can.
// This extension lives in the desktop and offers that, on the session's message bus, to programs of the same person:
// the console's `desk` command (desk.py), which Claude runs. It shows nothing and does nothing by itself.
//
// While the console's full screen is up it may ask for a stage (Stage): every window then opens tidily in the stage's
// middle, on its screen (those opened through Open go there from any screen; the others when they open on it), and
// stays over the stage, even when the stage itself is clicked (they are kept "above" until it ends). An upright window
// (a phone's picture) keeps its own shape there, in a taller room (upright); the others take all of the middle. Those
// windows are
// a deck of cards (Cycle), as in an office's card file: the one in front flips down and goes to the back, or the one at
// the back flips up to the front. Or, with the turn "fan", they stand on the sides of a fan that turns to the next one,
// as Compiz turned its cube: a cube while it holds four windows or fewer, with five or six sides for five or six.
// The console asks for it with its keys (↓ ↑ by default); with "always", this extension takes those keys itself while
// the stage is up, whatever window is in front, and gives them back after.
//
// GNOME switches this extension off while the screen is locked, and on again after. The stage is put aside for that
// time (the keys given back, so the lock screen's password field has its arrows) and taken back as it was, windows and
// keys, as long as the full screen itself is still up.
//
// Bus name and object: store.themechanic.VoiceConsole.Windows, at /store/themechanic/VoiceConsole/Windows.
// Every answer is one JSON string, so a caller needs nothing but `gdbus`.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Graphene from 'gi://Graphene';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const BUS_NAME = 'store.themechanic.VoiceConsole.Windows';
const OBJECT_PATH = '/store/themechanic/VoiceConsole/Windows';
const INTERFACE = `
<node>
  <interface name="store.themechanic.VoiceConsole.Windows">
    <method name="Version"><arg type="s" direction="out" name="json"/></method>
    <method name="Monitors"><arg type="s" direction="out" name="json"/></method>
    <method name="Windows"><arg type="s" direction="out" name="json"/></method>
    <method name="Apps">
      <arg type="s" direction="in" name="query"/>
      <arg type="s" direction="out" name="json"/>
    </method>
    <method name="Open">
      <arg type="s" direction="in" name="app"/>
      <arg type="s" direction="out" name="json"/>
    </method>
    <method name="Act">
      <arg type="t" direction="in" name="window"/>
      <arg type="s" direction="in" name="action"/>
      <arg type="i" direction="in" name="value"/>
      <arg type="s" direction="out" name="json"/>
    </method>
    <method name="Stage">
      <arg type="s" direction="in" name="json"/>
      <arg type="s" direction="out" name="json"/>
    </method>
    <method name="Cycle">
      <arg type="i" direction="in" name="direction"/>
      <arg type="s" direction="out" name="json"/>
    </method>
  </interface>
</node>`;

// What a window can be asked to do (Act): its action, and what the value means.
const ACTIONS = ['focus', 'close', 'minimize', 'maximize', 'unmaximize', 'fullscreen', 'unfullscreen', 'monitor'];
const VERSION = 8;
const STAGE_TITLE = 'Voice Console';  // the full screen's window (scene.py)
const TURNS = ['cards', 'fan'];  // how the stage's windows change: dealt like cards, or turned like a fan's sides
const CYCLE_MS = 320;  // how long a card takes to flip down to the back, or up to the front
const FLIP_DEGREES = 72;  // how far a card turns as it flips, about its bottom edge
const FAN_MS = 560;  // how long the fan takes to turn to the next side
const FAN_SIDES = [4, 6];  // the fan's sides: a cube while it holds four windows or fewer, at most six
const FAN_BACK = 0.2;  // how far the fan steps back as it turns, of a side's width, so its edges stay in sight
const ADOPT_MS = 1500;  // an app asked to open that makes no new window: its own window joins the deck then
// The keys that deal the cards: the next card (the one in front goes to the back), the card before.
const KEYS = {updown: [['Down', 1], ['Up', -1]], leftright: [['Right', 1], ['Left', -1]],
    pageupdown: [['Page_Down', 1], ['Page_Up', -1]]};
const OPENED_MS = 15000;  // a window of an app opened through Open, this soon after, goes to the stage
const HOLD_MS = 2500;  // for this long after it is placed, a size a window takes by itself is put back
const HOLD_TIMES = 3;  // at most this often: an app that insists keeps its size
const CHROME_LOOK_MS = 700;  // after coming on: how often the panels and docks are looked at
const CHROME_LOOKS = 3;  // and how many times

function now() {
    return global.get_current_time() || GLib.get_monotonic_time() / 1000;
}

// The windows a person would call windows: no menus, tooltips or the desktop itself.
function personWindows() {
    return global.get_window_actors()
        .map(actor => actor.meta_window)
        .filter(win => win && !win.is_skip_taskbar() &&
            [Meta.WindowType.NORMAL, Meta.WindowType.DIALOG, Meta.WindowType.MODAL_DIALOG]
                .includes(win.get_window_type()));
}

function describe(win) {
    const app = Shell.WindowTracker.get_default().get_window_app(win);
    const frame = win.get_frame_rect();
    return {
        id: win.get_id(),
        title: win.get_title() ?? '',
        app: app ? app.get_name() : (win.get_wm_class() ?? ''),
        appId: app ? app.get_id() : '',
        pid: win.get_pid(),
        monitor: win.get_monitor(),
        workspace: win.get_workspace()?.index() ?? -1,
        focused: win.has_focus(),
        minimized: win.minimized,
        maximized: win.is_maximized?.() ?? (win.get_maximized?.() === Meta.MaximizeFlags.BOTH),
        fullscreen: win.is_fullscreen(),
        x: frame.x, y: frame.y, width: frame.width, height: frame.height,
    };
}

function findApp(name) {
    const system = Shell.AppSystem.get_default();
    const wanted = name.trim();
    const exact = system.lookup_app(wanted) ?? system.lookup_app(`${wanted}.desktop`);
    if (exact)
        return exact;
    const lower = wanted.toLowerCase();
    const apps = system.get_installed()
        .filter(info => info.should_show())
        .map(info => system.lookup_app(info.get_id()))
        .filter(app => app);
    return apps.find(app => app.get_name().toLowerCase() === lower) ??
        apps.find(app => app.get_id().toLowerCase().startsWith(lower)) ??
        apps.find(app => app.get_name().toLowerCase().includes(lower)) ?? null;
}

// Whether a turned actor faces the screen: Clutter draws both sides of an actor, so a side of the fan turned away
// would show from behind, mirrored, over the one in front. Seen from behind, its corners come in the other order.
function facing(actor) {
    const [a, b, c] = actor.get_abs_allocation_vertices();  // top left, top right, bottom left, on the screen
    return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x) > 0;
}

// The app a window's program was started as, whatever the window says it is. The desktop starts each app in a scope
// named after it (app-gnome-phone\x2dscreen-1234.scope), and whatever a launcher runs stays in it: the phone's screen
// is phone-screen.desktop running scrcpy, whose window says scrcpy.desktop (2026-11-05). None where it cannot be told.
function startedAs(win) {
    try {
        const [, bytes] = GLib.file_get_contents(`/proc/${win.get_pid()}/cgroup`);
        const scope = new TextDecoder().decode(bytes).match(/app-gnome-(.+)-\d+\.scope/);
        if (!scope)
            return null;
        const id = scope[1].replace(/\\x([0-9a-f]{2})/g, (_, hex) => String.fromCharCode(parseInt(hex, 16)));
        return `${id}.desktop`;
    } catch (e) {
        return null;
    }
}

// Where a window stands on the stage: all of its middle (area), or, upright (taller than wide), at the shape of what it
// shows (without its title bar), as large as fits in the room for such windows, in its centre. Reckoned from the window
// as the app made it: moved first to a smaller screen, it would be cut to that screen's height, and its shape lost
// (a phone's picture made on a 4K screen, 2026-11-05).
function spotFor(win, area, upright) {
    const frame = win.get_frame_rect();
    if (frame.height <= frame.width)
        return area;
    let shown = frame;
    try {
        shown = win.frame_rect_to_client_rect(frame);
    } catch (e) {
        // the whole window's shape, then
    }
    const barsWide = frame.width - shown.width;
    const barsTall = frame.height - shown.height;
    const scale = Math.min((upright.width - barsWide) / shown.width, (upright.height - barsTall) / shown.height);
    const width = Math.round(shown.width * scale) + barsWide;
    const height = Math.round(shown.height * scale) + barsTall;
    return {x: upright.x + Math.round((upright.width - width) / 2),
        y: upright.y + Math.round((upright.height - height) / 2), width, height};
}

// GNOME decides whether a panel or a dock lies under a full screen as it is added, standing at 0,0 yet, and not again
// until a full screen comes or goes. So with one on the screen at 0,0, Ubuntu's fixed dock stays hidden after the screen
// is unlocked, on whatever screen it is (2026-11-05): those that stand on a screen with no full screen are shown.
function showChromeHiddenByMistake() {
    const layout = Main.layoutManager;
    for (const {actor, trackFullscreen} of layout._trackedActors ?? []) {
        if (!trackFullscreen || actor.visible)
            continue;
        // Where it stands by its own numbers: a hidden actor has no place on the screen to ask for. The dock's lies
        // in its translation, out of its box.
        const x = actor.x + actor.translation_x;
        const y = actor.y + actor.translation_y;
        const monitor = layout.monitors[layout._findIndexForRect?.(x, y, actor.width, actor.height)];
        if (monitor && !monitor.inFullscreen)
            actor.show();
    }
}

// The desktop draws every screen as seen from one eye, over the middle of all the screens together: on a screen beside
// it, the fan would lean over and a side of it turn away for good (2026-11-05). A shear by depth brings the eye over
// this screen's middle: x + kx * z, y + ky * z, where k is how far the eye moves per pixel of its height over the plane.
function eyeOver(monitor) {
    const screen = global.display.get_monitor_geometry(monitor);
    const {width, height} = global.stage;
    const {fovy} = global.stage.get_perspective();
    const eyeHeight = height / 2 / Math.tan(fovy * Math.PI / 360);
    const kx = (width / 2 - (screen.x + screen.width / 2)) / eyeHeight;
    const ky = (height / 2 - (screen.y + screen.height / 2)) / eyeHeight;
    const matrix = new Graphene.Matrix();
    matrix.init_from_float([1, 0, 0, 0, 0, 1, 0, 0, kx, ky, 1, 0, 0, 0, 0, 1]);
    return matrix;
}

function unmaximize(win) {
    const maximized = win.is_maximized?.() ?? (win.get_maximized?.() !== 0);
    if (!maximized)
        return;
    if (win.unmaximize.length > 0)
        win.unmaximize(Meta.MaximizeFlags.BOTH);
    else
        win.unmaximize();
}

class Service {
    constructor() {
        this._stage = null;  // {monitor, area: {x, y, width, height}} while the console's full screen asks for one
        this._created = 0;
        this._keys = [];  // the arrows taken: [action, name, direction]
        this._keysHandler = 0;
        this._opened = [];  // apps opened through Open lately: [app id, when]
        this._deck = [];  // the stage's windows: [window, its unmanaged handler]
        this._turnAs = 'cards';  // one of TURNS
        this._turn = null;  // the fan while it turns: {fan, windows, finish}
    }

    Version() {
        return JSON.stringify({version: VERSION, shell: Number(Shell.get_version?.() ?? 0) || null});
    }

    Monitors() {
        const display = global.display;
        const primary = display.get_primary_monitor();
        const monitors = [];
        for (let i = 0; i < display.get_n_monitors(); i++) {
            const area = display.get_monitor_geometry(i);
            monitors.push({index: i, x: area.x, y: area.y, width: area.width, height: area.height,
                primary: i === primary});
        }
        return JSON.stringify(monitors);
    }

    Windows() {
        return JSON.stringify(personWindows().map(describe));
    }

    Apps(query) {
        const system = Shell.AppSystem.get_default();
        const lower = query.trim().toLowerCase();
        const apps = system.get_installed()
            .filter(info => info.should_show())
            .map(info => ({id: info.get_id(), name: info.get_name()}))
            .filter(app => !lower || app.name.toLowerCase().includes(lower) || app.id.toLowerCase().includes(lower))
            .sort((a, b) => a.name.localeCompare(b.name));
        return JSON.stringify(apps);
    }

    Open(name) {
        const app = findApp(name);
        if (!app)
            return JSON.stringify({ok: false, error: `no app called "${name}"`});
        if (this._stage) {
            const id = app.get_id();
            this._opened.push([id, GLib.get_monotonic_time() / 1000]);
            GLib.timeout_add(GLib.PRIORITY_DEFAULT, ADOPT_MS, () => {
                this._adopt(app, id);
                return GLib.SOURCE_REMOVE;
            });
        }
        app.open_new_window(-1);
        return JSON.stringify({ok: true, app: app.get_name(), appId: app.get_id()});
    }

    Act(id, action, value) {
        const win = personWindows().find(w => w.get_id() === id);
        if (!win)
            return JSON.stringify({ok: false, error: `no window ${id}`});
        if (!ACTIONS.includes(action))
            return JSON.stringify({ok: false, error: `no action "${action}"; there are: ${ACTIONS.join(', ')}`});
        switch (action) {
        case 'focus':
            if (win.minimized)
                win.unminimize();
            win.activate(now());
            break;
        case 'close':
            win.delete(now());
            break;
        case 'minimize':
            win.minimize();
            break;
        case 'maximize':
            if (win.minimized)
                win.unminimize();
            if (win.maximize.length > 0)  // before GNOME 49 it asks which way: both
                win.maximize(Meta.MaximizeFlags.BOTH);
            else
                win.maximize();
            break;
        case 'unmaximize':
            if (win.unmaximize.length > 0)
                win.unmaximize(Meta.MaximizeFlags.BOTH);
            else
                win.unmaximize();
            break;
        case 'fullscreen':
            win.make_fullscreen();
            break;
        case 'unfullscreen':
            win.unmake_fullscreen();
            break;
        case 'monitor':
            if (value < 0 || value >= global.display.get_n_monitors())
                return JSON.stringify({ok: false, error: `no screen ${value}`});
            win.move_to_monitor(value);
            break;
        }
        return JSON.stringify({ok: true, window: describe(win)});
    }

    // The stage

    Stage(json) {
        let wanted;
        try {
            wanted = JSON.parse(json);
        } catch (e) {
            return JSON.stringify({ok: false, error: 'not JSON'});
        }
        this.endStage();
        if (!wanted?.on)
            return JSON.stringify({ok: true, on: false});
        this._asked = json;
        const monitor = Number(wanted.monitor);
        const area = wanted.area ?? {};
        const whole = box => ({x: Math.round(box.x), y: Math.round(box.y),
            width: Math.round(box.width), height: Math.round(box.height)});
        if (!(monitor >= 0 && monitor < global.display.get_n_monitors()))
            return JSON.stringify({ok: false, error: `no screen ${wanted.monitor}`});
        if (![area.x, area.y, area.width, area.height].every(Number.isFinite) || area.width < 100 || area.height < 100)
            return JSON.stringify({ok: false, error: 'the stage needs an area: x, y, width, height'});
        const upright = wanted.upright ?? area;  // an older console says only the middle
        this._stage = {monitor, area: whole(area), upright: whole(upright)};
        this._created = global.display.connect('window-created', (display, win) => this._arrived(win));
        if (wanted.arrows === 'always')
            this._takeArrows(KEYS[wanted.keys] ?? KEYS.updown);
        this._turnAs = TURNS.includes(wanted.turn) ? wanted.turn : 'cards';
        return JSON.stringify({ok: true, on: true, arrows: this._keys.length === 2, turn: this._turnAs});
    }

    endStage() {
        this._endTurn();
        if (this._created) {
            global.display.disconnect(this._created);
            this._created = 0;
        }
        this._giveArrows();
        for (const [win, handler] of this._deck)
            win.disconnect(handler);
        // As any other window again, the one at the back first: each goes on top of the others as it leaves the
        // stage's layer, so the one in front stays in front (in the order they came, the last one opened would).
        for (const win of global.display.sort_windows_by_stacking(this._deck.map(([win]) => win)))
            win.unmake_above();
        this._deck = [];
        this._stage = null;
        this._opened = [];
    }

    // The extension goes off (the screen locks): what it takes to bring the stage back, and the stage ended meanwhile.
    putAside() {
        if (!this._stage)
            return null;
        const aside = {asked: this._asked, monitor: this._stage.monitor, deck: this._deck.map(([win]) => win)};
        this.endStage();
        return aside;
    }

    // On again: the stage as it was, if the full screen is still up on its screen (it may have ended meanwhile), with
    // the windows of its deck still open, in their order.
    takeBack({asked, monitor, deck}) {
        const windows = personWindows();
        const up = win => win.is_fullscreen() && win.get_monitor() === monitor && win.get_title() === STAGE_TITLE;
        if (!windows.some(up))
            return;
        if (!JSON.parse(this.Stage(asked)).ok)
            return;
        for (const win of global.display.sort_windows_by_stacking(windows.filter(open => deck.includes(open)))) {
            this._join(win);
            win.raise();
        }
    }

    // A window joins the deck: kept over the stage, and out of it when it closes.
    _join(win) {
        if (this._deck.some(([held]) => held === win))
            return;
        const handler = win.connect('unmanaged', () => {
            this._deck = this._deck.filter(([held]) => held !== win);
        });
        this._deck.push([win, handler]);
        win.make_above();
    }

    // An app opened for the stage that only showed the window it had (one window apps): that window joins the deck.
    _adopt(app, id) {
        const waiting = this._opened.findIndex(([opened]) => opened === id);
        if (!this._stage || waiting < 0)
            return;  // its new window came, and went to the stage already
        const win = app.get_windows().find(w => w.get_window_type() === Meta.WindowType.NORMAL && !w.is_fullscreen());
        if (!win)
            return;
        this._place(win);
        if (win.minimized)
            win.unminimize();
        win.activate(now());
    }

    _arrived(win) {
        if (!this._stage || win.get_window_type() !== Meta.WindowType.NORMAL || win.get_transient_for())
            return;
        const actor = win.get_compositor_private();
        if (!actor)
            return;
        const handler = actor.connect('first-frame', () => {
            actor.disconnect(handler);
            // Not while the frame is being drawn: a window moved to another screen then ends the whole desktop
            // (mutter's assertion, invalidate_top_window_actor_for_views: !frame_in_progress; 2026-11-05).
            GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
                if (win.get_compositor_private())  // not closed meanwhile
                    this._place(win);
                return GLib.SOURCE_REMOVE;
            });
        });
    }

    _place(win) {
        const stage = this._stage;
        if (!stage || win.is_fullscreen())
            return;
        const app = Shell.WindowTracker.get_default().get_window_app(win);
        const moment = GLib.get_monotonic_time() / 1000;
        this._opened = this._opened.filter(([, when]) => moment - when < OPENED_MS);
        const names = [app?.get_id(), startedAs(win)];
        const asked = this._opened.findIndex(([id]) => names.includes(id));
        if (asked >= 0)
            this._opened.splice(asked, 1);  // opened for the stage: it goes there, from any screen
        else if (win.get_monitor() !== stage.monitor)
            return;  // opened on another screen, where the person works: left there
        unmaximize(win);
        const {x, y, width, height} = stage.area;
        if (win.allows_resize()) {  // both ways it goes straight there, from any screen
            const spot = spotFor(win, stage.area, stage.upright);
            win.move_resize_frame(true, spot.x, spot.y, spot.width, spot.height);
            this._holdSize(win, spot);
        } else {
            const frame = win.get_frame_rect();
            win.move_frame(true, x + Math.round((width - frame.width) / 2),
                y + Math.round((height - frame.height) / 2));
        }
        this._join(win);
    }

    // Some apps take back the size they remember a moment after they show, and stand smaller than the others in the
    // stage's middle (Firefox, its 1920×1080 at once, 2026-11-03): for a little while, such a size is put back.
    _holdSize(win, spot) {
        let times = 0;
        const handler = win.connect('size-changed', () => {
            const frame = win.get_frame_rect();
            if (!this._stage || times >= HOLD_TIMES || !this._deck.some(([held]) => held === win) ||
                win.is_fullscreen() || (win.is_maximized?.() ?? (win.get_maximized?.() !== 0)) ||
                (frame.width === spot.width && frame.height === spot.height))
                return;
            times++;
            win.move_resize_frame(true, spot.x, spot.y, spot.width, spot.height);
        });
        GLib.timeout_add(GLib.PRIORITY_DEFAULT, HOLD_MS, () => {
            win.disconnect(handler);
            return GLib.SOURCE_REMOVE;
        });
    }

    // The cards

    // The deck: the stage's windows still open and shown, the one at the back first.
    _stageWindows() {
        const windows = this._deck.map(([win]) => win).filter(win => !win.minimized && !win.is_fullscreen());
        return global.display.sort_windows_by_stacking(windows);
    }

    Cycle(direction) {
        this._endTurn();  // a turn still going ends at once, where it was going
        const windows = this._stageWindows();
        if (windows.length < 2)
            return JSON.stringify({ok: true, windows: windows.length});
        if (this._turnAs === 'fan')
            this._turnFan(windows, direction > 0 ? 1 : -1);
        else if (direction > 0)
            this._sendBack(windows);
        else
            this._bringForward(windows);
        return JSON.stringify({ok: true, windows: windows.length});
    }

    // The one in front goes to the back: the others are raised over it, in their order (they are all above the stage,
    // so it stays over the stage, behind them), and the next one gets the keys.
    _toTheBack(windows) {
        for (const win of windows.slice(0, -1))
            win.raise();
        windows[windows.length - 2].activate(now());
    }

    // The card in front flips down about its bottom edge and fades; then it goes to the back, and the next one rises a
    // little into place.
    _sendBack(windows) {
        const front = windows[windows.length - 1];
        const next = windows[windows.length - 2];
        const actor = front.get_compositor_private();
        const behind = next.get_compositor_private();
        const done = () => {
            this._toTheBack(windows);
            if (actor) {
                actor.rotation_angle_x = 0;
                actor.opacity = 255;
                actor.translation_y = 0;
            }
        };
        if (!actor) {
            done();
            return;
        }
        actor.remove_all_transitions();
        actor.set_pivot_point(0.5, 1.0);
        actor.ease({rotation_angle_x: -FLIP_DEGREES, opacity: 0, translation_y: actor.height * 0.12,
            duration: CYCLE_MS, mode: Clutter.AnimationMode.EASE_IN_QUAD, onStopped: done});
        if (behind) {
            behind.remove_all_transitions();
            behind.set_pivot_point(0.5, 0.5);
            behind.set_scale(0.96, 0.96);
            behind.ease({scale_x: 1, scale_y: 1, duration: CYCLE_MS, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        }
    }

    // The card at the back flips up to the front: raised, and turned up into place about its bottom edge.
    _bringForward(windows) {
        const back = windows[0];
        const actor = back.get_compositor_private();
        back.activate(now());
        if (!actor)
            return;
        actor.remove_all_transitions();
        actor.set_pivot_point(0.5, 1.0);
        actor.rotation_angle_x = -FLIP_DEGREES;
        actor.translation_y = actor.height * 0.12;
        actor.opacity = 0;
        actor.ease({rotation_angle_x: 0, translation_y: 0, opacity: 255, duration: CYCLE_MS,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD});
    }

    // The fan: the windows stand on the sides of a fan that turns about its middle, behind the stage's middle. Live
    // copies of the one in front and the next one (clones, which go on showing what the windows show) stand on two
    // sides, the next one's on the right (1) or on the left (-1); the fan steps back a little and turns, and the
    // windows themselves wait unseen meanwhile. Then the next one comes to the front, as the cards would leave the
    // deck, and the copies go. The ring goes the cards' way: 1 the next one under the front, -1 the one at the back.
    _turnFan(windows, direction) {
        const front = windows[windows.length - 1];
        const next = direction > 0 ? windows[windows.length - 2] : windows[0];
        const held = win => this._deck.some(([kept]) => kept === win);
        const finish = () => {
            if (!held(next))
                return;  // closed meanwhile
            if (direction > 0) {  // the cards' _toTheBack, but only the windows still open
                for (const win of windows.slice(0, -1).filter(held))
                    win.raise();
            }
            next.activate(now());
        };
        const frontActor = front.get_compositor_private();
        const nextActor = next.get_compositor_private();
        if (!frontActor || !nextActor) {
            finish();
            return;
        }
        const frame = front.get_frame_rect();
        const {x, y, width, height} = this._stage?.area ?? frame;
        const sides = Math.min(Math.max(windows.length, FAN_SIDES[0]), FAN_SIDES[1]);
        const step = 360 / sides;
        const depth = width / (2 * Math.tan(Math.PI / sides));  // from a side to the fan's middle
        const middleX = x + width / 2;
        const middleY = y + height / 2;
        const view = new Clutter.Actor({x: 0, y: 0, width: global.stage.width, height: global.stage.height});
        view.set_transform(eyeOver(this._stage?.monitor ?? front.get_monitor()));
        const fan = new Clutter.Actor({x: 0, y: 0, width: global.stage.width, height: global.stage.height});
        view.add_child(fan);
        global.window_group.add_child(view);
        global.window_group.set_child_above_sibling(view, null);
        for (const [win, actor, angle] of [[front, frontActor, 0], [next, nextActor, direction * step]]) {
            const copy = new Clutter.Clone({source: actor, x: actor.x, y: actor.y, opacity: angle ? 0 : 255});
            const shown = win.get_frame_rect();  // the window without its shadow: the sides meet at clean edges
            copy.set_clip(shown.x - actor.x, shown.y - actor.y, shown.width, shown.height);
            copy.set_pivot_point((middleX - actor.x) / actor.width, (middleY - actor.y) / actor.height);
            copy.pivot_point_z = -depth;
            copy.rotation_angle_y = angle;
            fan.add_child(copy);
        }
        fan.set_pivot_point(middleX / fan.width, middleY / fan.height);
        fan.pivot_point_z = -depth;
        fan.connect('notify::rotation-angle-y', () => {
            for (const copy of fan.get_children())
                copy.opacity = facing(copy) ? 255 : 0;
        });
        this._turn = {fan, view, windows, finish};
        for (const win of windows) {
            const actor = win.get_compositor_private();
            if (actor)
                actor.opacity = 0;  // the copies show them as they turn
        }
        fan.ease({translation_z: -width * FAN_BACK, duration: FAN_MS / 2, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            onComplete: () => fan.ease({translation_z: 0, duration: FAN_MS / 2,
                mode: Clutter.AnimationMode.EASE_IN_QUAD})});
        fan.ease({rotation_angle_y: -direction * step, duration: FAN_MS,
            mode: Clutter.AnimationMode.EASE_IN_OUT_QUAD, onStopped: () => this._endTurn()});
    }

    // The fan's turn ends, now or where it was going: the windows in their new order, seen again, and the copies gone.
    _endTurn() {
        const turn = this._turn;
        if (!turn)
            return;
        this._turn = null;
        turn.fan.remove_all_transitions();
        turn.finish();
        for (const win of turn.windows) {
            const actor = win.get_compositor_private();
            if (actor)
                actor.opacity = 255;
        }
        turn.view.destroy();
    }

    // The keys, taken from every window while the stage is up ("always")

    _takeArrows(keys) {
        for (const [accelerator, direction] of keys) {
            const action = global.display.grab_accelerator(accelerator, Meta.KeyBindingFlags.NONE);
            if (action === Meta.KeyBindingAction.NONE)
                continue;
            const name = Meta.external_binding_name_for_action(action);
            Main.wm.allowKeybinding(name, Shell.ActionMode.ALL);
            this._keys.push([action, name, direction]);
        }
        this._keysHandler = global.display.connect('accelerator-activated', (display, action) => {
            const key = this._keys.find(([taken]) => taken === action);
            if (key)
                this.Cycle(key[2]);
        });
    }

    _giveArrows() {
        if (this._keysHandler) {
            global.display.disconnect(this._keysHandler);
            this._keysHandler = 0;
        }
        for (const [action, name] of this._keys) {
            global.display.ungrab_accelerator(action);
            Main.wm.allowKeybinding(name, Shell.ActionMode.NONE);
        }
        this._keys = [];
    }
}

export default class VoiceConsoleWindows extends Extension {
    enable() {
        this._service = new Service();
        this._exported = Gio.DBusExportedObject.wrapJSObject(INTERFACE, this._service);
        this._exported.export(Gio.DBus.session, OBJECT_PATH);
        this._owner = Gio.bus_own_name(Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.NONE,
            null, null, null);
        if (this._aside) {
            this._service.takeBack(this._aside);
            this._aside = null;
        }
        let looks = CHROME_LOOKS;
        this._chromeLook = GLib.timeout_add(GLib.PRIORITY_DEFAULT, CHROME_LOOK_MS, () => {
            showChromeHiddenByMistake();
            if (--looks > 0)
                return GLib.SOURCE_CONTINUE;
            this._chromeLook = 0;
            return GLib.SOURCE_REMOVE;
        });
    }

    disable() {
        if (this._chromeLook) {
            GLib.source_remove(this._chromeLook);
            this._chromeLook = 0;
        }
        if (this._owner) {
            Gio.bus_unown_name(this._owner);
            this._owner = 0;
        }
        this._exported?.unexport();
        this._exported = null;
        this._aside = this._service?.putAside() ?? null;  // the arrows given back, the windows left as they are
        this._service = null;
    }
}
