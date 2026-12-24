// Optional GNOME Shell 50 companion. Only its child can request a paste.
// The shell never watches typed keys, reads a selection or opens the mic.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const CLIP = St.ClipboardType.CLIPBOARD;
const SELECTION = Meta.SelectionType.SELECTION_CLIPBOARD;
const BLOCK = Clutter.ModifierType.CONTROL_MASK | Clutter.ModifierType.SHIFT_MASK |
    Clutter.ModifierType.MOD1_MASK | Clutter.ModifierType.MOD4_MASK |
    Clutter.ModifierType.SUPER_MASK | Clutter.ModifierType.META_MASK |
    Clutter.ModifierType.BUTTON1_MASK | Clutter.ModifierType.BUTTON2_MASK |
    Clutter.ModifierType.BUTTON3_MASK;

function safe(text) {
    return typeof text === 'string' && text.length > 0 && text.length <= 32768 &&
        !/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(text);
}

function plain(mime) {
    return /^(text\/plain(\s*;\s*charset=utf-?8)?|text|utf8_string|string|compound_text)$/i.test(mime);
}

export default class Voicepad extends Extension {
    enable() {
        const [, json] = this.dir.get_child('launcher.json').load_contents(null);
        this._argv = JSON.parse(new TextDecoder().decode(json));
        this._epoch = 0;
        this._revision = 0;
        this._clip = St.Clipboard.get_default();
        this._selection = global.display.get_selection();
        this._keyboard = Clutter.get_default_backend().get_default_seat()
            .create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
        this._owner = this._selection.connect('owner-changed', (s, type) => {
            if (type === SELECTION)
                this._revision++;
        });
        this._button = new PanelMenu.Button(0, 'Voicepad');
        this._icon = new St.Icon({style_class: 'system-status-icon'});
        this._button.add_child(this._icon);
        const menu = this._button.menu;
        this._label = new PopupMenu.PopupMenuItem('', {reactive: false, can_focus: false});
        menu.addMenuItem(this._label);
        this._state('idle', '창 없이 받아쓰기');
        menu.addAction('받아쓰기 시작 · 마치기', () => this._send({op: 'toggle'}));
        menu.addAction('현재 녹음 취소', () => this._send({op: 'cancel'}));
        menu.addAction('마지막 문장 복사', () => this._send({op: 'copy'}));
        menu.addAction('보관한 문장 지우기', () => this._send({op: 'forget'}));
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        menu.addAction('Voicepad 열기', () => Gio.Subprocess.new(this._argv, Gio.SubprocessFlags.NONE));
        menu.addAction('연결 다시 시작', () => this._start());
        Main.panel.addToStatusArea(this.uuid, this._button);
        this._purpose = Main.inputMethod?.connect('notify::content-purpose', () => this._focus());
        this._switch = global.display.connect('notify::focus-window', () => this._focus());
        this._start();
    }

    _state(state, message) {
        this._icon.icon_name = state === 'recording' ? 'media-record-symbolic' :
            state === 'finishing' ? 'content-loading-symbolic' : 'audio-input-microphone-symbolic';
        this._icon.style = state === 'recording' ? 'color: #ff716c;' : null;
        this._label.label.text = message;
        this._button.accessible_name = 'Voicepad · ' + message;
    }

    _start() {
        this._stop();
        try {
            const flags = Gio.SubprocessFlags;
            const child = Gio.Subprocess.new([...this._argv, '--quick', 'bridge'],
                flags.STDIN_PIPE | flags.STDOUT_PIPE | flags.STDERR_SILENCE);
            this._child = child;
            this._input = child.get_stdin_pipe();
            this._queue = [];
            this._writing = false;
            this._output = new Gio.DataInputStream({base_stream: child.get_stdout_pipe()});
            this._state('idle', '대기 중');
            this._focus();
            this._read(child);
        } catch {
            this._state('idle', 'Voicepad 실행 경로를 확인하세요.');
        }
    }

    _focus() {
        this._epoch++;
        this._window = global.display.get_focus_window();
        const protectedField = Main.inputMethod?.content_purpose === Clutter.InputContentPurpose.PASSWORD;
        this._send({op: 'focus', epoch: this._epoch,
            pid: protectedField ? -1 : (this._window?.get_pid() || 0)});
    }

    _read(child) {
        this._output.read_line_async(GLib.PRIORITY_DEFAULT, null, (stream, result) => {
            if (child !== this._child)
                return;
            try {
                const [line] = stream.read_line_finish_utf8(result);
                if (!line)
                    throw Error('closed');
                const msg = JSON.parse(line);
                if (msg.op === 'status')
                    this._state(msg.state, msg.message);
                if (msg.op === 'copy' && safe(msg.text) && !Main.sessionMode.isLocked) {
                    this._restore();
                    this._clip.set_text(CLIP, msg.text);
                }
                if (msg.op === 'discard' && this._check?.job === msg.job)
                    this._clearCheck();
                if (msg.op === 'prepare')
                    this._prepare(msg);
                if (msg.op === 'write')
                    this._write(msg);
                this._read(child);
            } catch {
                this._stop();
                this._state('idle', '연결이 끊겼어요. 다시 시작하세요.');
            }
        });
    }

    _send(message) {
        if (!this._child)
            return;
        // A stalled accessibility provider must never block the compositor.
        // Coalesce adjacent focus changes, preserving order around actions.
        if (message.op === 'focus' && this._queue.at(-1)?.op === 'focus')
            this._queue.pop();
        if (this._queue.length >= 32) {
            this._stop();
            this._state('idle', '응답이 없어요. 연결을 다시 시작하세요.');
            return;
        }
        this._queue.push(message);
        this._flush();
    }

    _flush() {
        if (this._writing || !this._queue.length)
            return;
        this._writing = true;
        const bytes = new TextEncoder().encode(JSON.stringify(this._queue.shift()) + '\n');
        const fail = () => {
            this._stop();
            this._state('idle', '연결을 다시 시작하세요.');
        };
        try {
            this._input.write_all_async(bytes, GLib.PRIORITY_DEFAULT, null, (out, result) => {
                if (this._input !== out)
                    return;
                try {
                    out.write_all_finish(result);
                    this._writing = false;
                    this._flush();
                } catch {
                    fail();
                }
            });
        } catch {
            fail();
        }
    }

    _guard(check) {
        if (!this._child || this._epoch !== check.epoch || !this._window ||
            this._window !== global.display.get_focus_window() ||
            Main.inputMethod?.content_purpose === Clutter.InputContentPurpose.PASSWORD ||
            GLib.get_monotonic_time() - check.at > 1800000)
            return 'moved';
        if (Main.actionMode !== Shell.ActionMode.NORMAL || Main.overview.visible ||
            Main.sessionMode.isLocked || global.stage.key_focus ||
            (global.get_pointer()[2] & BLOCK))
            return 'busy';
        if (this._revision !== check.revision)
            return 'clipboard';
        return null;
    }

    _clearCheck() {
        if (this._modifierTimer)
            GLib.Source.remove(this._modifierTimer);
        this._modifierTimer = 0;
        this._check = null;
    }

    _answer(job, state) {
        this._clearCheck();
        this._send({op: 'result', job, state});
    }

    _prepare({job, mode, epoch}) {
        this._restore();
        this._clearCheck();
        this._check = {job, mode, epoch, revision: this._revision, at: GLib.get_monotonic_time()};
        this._whenReleased(this._check);
    }

    _whenReleased(check) {
        const {job} = check;
        const stop = this._guard(check);
        // The last-result shortcut can finish while Ctrl+Alt are still down.
        // Wait for release, then request a final field check from the app.
        if (stop === 'busy' && (global.get_pointer()[2] & BLOCK) &&
            GLib.get_monotonic_time() - check.at < 620000) {
            this._modifierTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 25, () => {
                this._modifierTimer = 0;
                if (this._check === check)
                    this._whenReleased(check);
                return GLib.SOURCE_REMOVE;
            });
            return;
        }
        if (stop)
            return this._answer(job, stop);
        const formats = this._selection.get_mimetypes(SELECTION);
        if (!formats.every(plain))
            return this._answer(job, 'clipboard');
        const next = text => {
            if (this._check !== check)
                return;
            const blocked = this._guard(check);
            if (blocked || typeof text !== 'string' || text.length > 262144)
                return this._answer(job, blocked || 'clipboard');
            check.text = text;
            this._send({op: 'ready', job});
        };
        if (!formats.length)
            next('');
        else
            this._clip.get_text(CLIP, (_, text) => next(text));
    }

    _write({job, text}) {
        const check = this._check;
        if (!check || check.job !== job)
            return;
        const stop = this._guard(check);
        if (stop || !safe(text) || !['paste', 'terminal'].includes(check.mode))
            return this._answer(job, stop || 'moved');
        this._clip.set_text(CLIP, text);
        this._old = {revision: this._revision, text: check.text};
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 950, () => {
            this._timer = 0;
            this._restore();
            return GLib.SOURCE_REMOVE;
        });
        const keys = [Clutter.KEY_Control_L];
        if (check.mode === 'terminal')
            keys.push(Clutter.KEY_Shift_L);
        keys.push(Clutter.KEY_v);
        const pressed = [];
        const time = GLib.get_monotonic_time();
        try {
            for (const k of keys) {
                this._keyboard.notify_keyval(time, k, Clutter.KeyState.PRESSED);
                pressed.push(k);
            }
        } finally {
            for (const k of pressed.reverse())
                this._keyboard.notify_keyval(time, k, Clutter.KeyState.RELEASED);
        }
        this._answer(job, check.mode);
    }

    _restore() {
        if (this._timer)
            GLib.Source.remove(this._timer);
        this._timer = 0;
        if (this._old?.revision === this._revision)
            this._clip.set_text(CLIP, this._old.text);
        this._old = null;
    }

    _stop() {
        this._restore();
        this._clearCheck();
        this._child = null;
        try {
            this._input?.close_async(GLib.PRIORITY_DEFAULT, null, null);
        } catch {
            // Closing stdin also stops recording on lock or extension unload.
        }
        this._queue = null;
        this._input = this._output = null;
    }

    disable() {
        this._stop();
        global.display.disconnect(this._switch);
        if (this._purpose)
            Main.inputMethod.disconnect(this._purpose);
        this._selection.disconnect(this._owner);
        this._button.destroy();
        this._button = this._label = this._icon = this._window = null;
        this._keyboard = this._selection = this._clip = null;
    }
}
