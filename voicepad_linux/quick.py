# ruff: noqa: E402 -- choose the GTK version before importing the desktop modules.
"""Single-user background app. Accept actions, never text, on the session bus."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib  # noqa: E402

from . import quick_keys
from .client import python_path
from .core import APP_ID, BETA, PREVIEW, Preferences, installed_models
from .desktop import clipboard
from .quick_notify import Notice
from .quick_session import QuickSession

KEY_ACTIONS = tuple("key-" + item.action for item in quick_keys.bindings())
ACTIONS = (
    *KEY_ACTIONS,
    "toggle",
    "cancel",
    "copy",
    "insert",
    "forget",
    "status",
    "info",
    "stop",
    "ready",
    "bridge",
)


class Panel:
    """A private pipe to our parent extension, never a desktop-wide paste API."""

    def __init__(self, app):
        self.focus = (0, 0)
        self.app = app
        from gi.repository import GioUnix

        self.input = Gio.DataInputStream(base_stream=GioUnix.InputStream.new(0, False))
        self.read()

    def read(self):
        self.input.read_line_async(GLib.PRIORITY_DEFAULT, None, self.message)

    def message(self, stream, result):
        try:
            line, _ = stream.read_line_finish_utf8(result)
            if not line:
                self.app.quit()
                return
            msg = json.loads(line)
            if msg["op"] == "focus":
                self.focus = (int(msg["epoch"]), int(msg["pid"]))
            elif msg["op"] in ("ready", "result"):
                self.app.quick.reply(msg)
            elif msg["op"] in ("toggle", "cancel", "copy", "forget"):
                self.app.handle(msg["op"])
            self.read()
        except (ValueError, KeyError, TypeError, GLib.Error):
            self.app.quit()

    def send(self, op, **kwargs):
        try:
            print(json.dumps({"op": op, **kwargs}, ensure_ascii=False), flush=True)
        except OSError:
            self.app.quit()


class QuickApp(Gio.Application):
    def __init__(self, bridge=False):
        flags = Gio.ApplicationFlags
        mode = flags.HANDLES_COMMAND_LINE | flags.ALLOW_REPLACEMENT
        if bridge:
            mode |= flags.REPLACE
        super().__init__(application_id=APP_ID + ".Quick", flags=mode)
        self.bridge = bridge
        self.quick = None
        self.locked = False
        self.last = time.monotonic()

    def do_startup(self):
        Gio.Application.do_startup(self)
        self.hold()
        bus = self.get_dbus_connection()
        self.keys = quick_keys.key_guard()
        self.notice = Notice(bus)
        self.quick = QuickSession(
            self.notice.show, clipboard, Panel(self) if self.bridge else None
        )
        self.watch = bus.signal_subscribe(
            "org.gnome.ScreenSaver",
            "org.gnome.ScreenSaver",
            "ActiveChanged",
            "/org/gnome/ScreenSaver",
            None,
            Gio.DBusSignalFlags.NONE,
            self.lock_changed,
        )
        # Subscribe before sampling, so a lock between startup and the
        # first action is handled too. A non-GNOME host may lack this service.
        try:
            self.locked = bus.call_sync(
                "org.gnome.ScreenSaver",
                "/org/gnome/ScreenSaver",
                "org.gnome.ScreenSaver",
                "GetActive",
                None,
                GLib.VariantType.new("(b)"),
                Gio.DBusCallFlags.NO_AUTO_START,
                300,
                None,
            ).unpack()[0]
        except GLib.Error:
            pass
        self.timer = GLib.timeout_add_seconds(5, self.tick)

    def lock_changed(self, _bus, _name, _path, _iface, _signal, value):
        self.locked = value.unpack()[0]
        if self.locked:
            self.quick.cancel(forget=True, quiet=True)
            self.quick.note = "대기 중"

    def tick(self):
        q = self.quick
        q.memory.expire()
        if q.session.state != "idle" or q.pending or q.memory.items:
            self.last = time.monotonic()
        elif not self.bridge and time.monotonic() - self.last > 195:
            self.quit()
        return GLib.SOURCE_CONTINUE

    def handle(self, action):
        self.last = time.monotonic()
        if self.locked:
            return
        if action in KEY_ACTIONS:
            action = action.removeprefix("key-")
            if not self.keys.accept(action) or not quick_keys.current():
                return
        if action == "ready":
            self.quick.update_keys()
            self.quick.show("창 없이 받아쓰기 · " + self.quick.key)
        elif action in ("toggle", "copy", "insert", "cancel", "forget"):
            self.quick.action(action)

    def do_command_line(self, command):
        args = command.get_arguments()[1:]
        if len(args) != 1 or args[0] not in ACTIONS:
            return 2
        name = args[0]
        if name == "stop":
            self.quit()
        elif name in ("status", "info"):
            q = self.quick
            prefs = Preferences.load()
            info = {
                "panel": self.bridge,
                "terminal": bool(self.bridge and prefs.terminal),
                "output": prefs.output,
                "keys": {i.action: i.display for i in quick_keys.current()},
                "state": q.session.state,
                "held": bool(q.memory.read()),
                "message": q.note,
            }
            if name == "info":
                from .quick_output import describe
                from .quick_panel import enabled

                text = describe(info, not self.bridge and enabled())
            else:
                text = json.dumps(info, ensure_ascii=False)
            command.print_literal(text + "\n")
            if not command.get_is_remote():
                self.quit()
        elif name == "bridge":
            if not self.bridge or command.get_is_remote():
                return 1
        else:
            self.handle(name)
        return 0

    def do_shutdown(self):
        if self.quick:
            GLib.source_remove(self.timer)
            self.get_dbus_connection().signal_unsubscribe(self.watch)
            self.quick.close()
        Gio.Application.do_shutdown(self)


def turn_on(terminal=False):
    """Only the explicit terminal shortcut installs the optional companion."""
    from . import quick_panel

    existing = bool(quick_keys.current())
    was_on = quick_panel.enabled() if terminal else False
    existed = quick_panel.owned() if terminal else False
    items = quick_keys.enable()
    try:
        if terminal:
            message = quick_panel.configure(True)
            prefs = Preferences.load()
            prefs.terminal = True
            prefs.save()
    except (OSError, RuntimeError, TypeError, ValueError, GLib.Error):
        try:
            if not was_on:
                if existed:
                    quick_panel.pause()
                elif quick_panel.owned():
                    quick_panel.configure(False)
        finally:
            if not existing:
                quick_keys.disable()
        raise
    for item in items:
        print(item.display, "·", item.label, flush=True)
    if terminal:
        print(message)
        print("터미널 암호 입력 중에는 사용하지 마세요. 전송은 직접 해 주세요.")
    # Activation uses the panel process if it is already running. Never
    # attach the launcher to the background client's stdout or microphone.
    subprocess.Popen(
        [*quick_keys.launcher(), "--quick", "ready"],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return 0


def run(args):
    if len(args) != 1 or args[0] not in (
        *ACTIONS,
        "setup",
        "on",
        "terminal-on",
        "off",
        "panel",
        "remove-panel",
    ):
        print("voicepad --help 로 명령을 확인하세요.", file=sys.stderr)
        return 2
    name = args[0]
    if PREVIEW and not BETA:
        print("창 없는 베타는 --beta 로 실행하세요.", file=sys.stderr)
        return 2
    if name == "bridge" and (os.isatty(0) or os.isatty(1)):
        return 2
    GLib.set_application_name("Voicepad")
    try:
        if name == "setup":
            from .quick_setup import show

            return show()
        if name in ("on", "terminal-on", "toggle", "key-toggle", "bridge", "panel"):
            if not python_path().is_file() or not installed_models():
                raise RuntimeError(
                    "Voicepad 인식 환경과 모델이 필요해요. UBUNTU.md를 확인하세요."
                )
            from .focus import initialize

            if name in ("on", "terminal-on"):
                initialize()
                return turn_on(name == "terminal-on")
        if name == "off":
            from .quick_panel import pause

            # Stop capture even when a keyboard policy prevents removing keys.
            code = QuickApp().run(["voicepad-quick", "stop"])
            try:
                quick_keys.disable()
            finally:
                pause()
            if code == 0:
                print("창 없는 받아쓰기와 이 버전의 전역 단축키를 껐어요.")
            return code
        elif name in ("panel", "remove-panel"):
            from .quick_panel import configure

            print(configure(name == "panel"))
            return 0
        return QuickApp(name == "bridge").run(["voicepad-quick", name])
    except (
        ImportError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        GLib.Error,
    ) as error:
        print(f"Voicepad · {error}", file=sys.stderr)
        return 1
