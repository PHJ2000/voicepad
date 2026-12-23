"""GTK 4 / libadwaita front end. GTK runs only in the main thread."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from voicepad_captions import Cue, read_project

from . import shortcut
from .capture import InputProblem, sources
from .core import (
    APP_ID,
    KEY_LABEL,
    LANGUAGES,
    LIMIT,
    PREVIEW,
    PROFILES,
    Preferences,
    installed_models,
)
from .devices import InputMenu, input_warning
from .dialogs import LocalFiles, ask_close, ask_restore, choose_caption_format
from .dictionary import correct
from .documents import SaveRequest
from .editor import TranscriptEditor
from .recovery import Recovery
from .session import Session
from .settings import show_settings
from .visuals import CSS, Waveform, box, button, label, margin
from .wordbook import Wordbook, show_original


def dispatch(fn, *args):
    def deliver():
        fn(*args)
        return GLib.SOURCE_REMOVE

    GLib.idle_add(deliver)


def clipboard(text):
    """Keep a requested copy available after exit on Wayland, if wl-copy exists."""
    tool = shutil.which("wl-copy")
    if os.environ.get("WAYLAND_DISPLAY") and tool:
        try:
            # wl-copy detaches. Never put a transcript in the process arguments.
            result = subprocess.run(
                [tool, "--type", "text/plain;charset=utf-8"],
                input=text.encode(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.5,
                check=False,
            )
            return result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    return None


def dropdown(values):
    control = Gtk.DropDown.new_from_strings(values)
    factory = Gtk.SignalListItemFactory()

    def setup(_, item):
        item.set_child(
            Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=30)
        )

    def bind(_, item):
        text = item.get_item().get_string()
        item.get_child().set_label(text)
        item.get_child().set_tooltip_text(text)

    factory.connect("setup", setup)
    factory.connect("bind", bind)
    control.set_factory(factory)
    return control


def accessible(control, name):
    control.update_property([Gtk.AccessibleProperty.LABEL], [name])
    control.set_tooltip_text(name)
    return control


class Desk(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(
            application=app, title="Voicepad", default_width=764, default_height=742
        )
        self.prefs = Preferences.load()
        choices = installed_models()
        if choices and self.prefs.profile not in choices:
            self.prefs.profile = choices[0]
        self.session = Session(self.prefs, dispatch, self.on_session)
        self.inputs = InputMenu.build([], self.prefs.source)
        self.refreshing = False
        self.loading = True
        self.files = LocalFiles()
        self.closed = False
        self.last_text = self.original = ""
        self.caption_file = self.cues = None
        self._build()
        self.recovery = Recovery(self.editor, dispatch, self.warn)
        self.connect("close-request", self.close_request)
        self.loading = False
        self.refresh()
        self.session.warm()
        self.connect("notify::is-active", self._focus_changed)
        if self.prefs.keep_draft:
            self.info.set_text(
                "미저장 본문을 이 PC에 평문으로 보관합니다. 녹음은 저장하지 않아요."
            )
            saved = self.recovery.start(startup=True)
            if saved:
                self._ask_restore(saved)

    def _ask_restore(self, saved):
        def reply(_, response):
            if response == "later":
                self.shutdown()
                self.destroy()
                return
            self.recovery.pending = False
            if response == "restore":
                self.append_text(saved)
                self.info.set_text("임시본을 복원했어요. Ctrl+S로 본문을 저장하세요.")
            else:
                self.recovery.flush(keep=False)

        self.present()
        ask_restore(self, len(saved), reply)

    def set_draft(self, enabled):
        if enabled and self.recovery.start() is None:
            return False
        self.prefs.keep_draft = enabled
        if not self.persist():
            self.prefs.keep_draft = not enabled
            if enabled:
                self.recovery.stop()
            self.warn("설정을 저장하지 못해 임시본 설정을 변경하지 않았어요.")
            return False
        if enabled:
            if self.changed:
                self.recovery.changed()
            self.info.set_text(
                "미저장 본문을 이 PC에 평문으로 보관합니다. 녹음은 저장하지 않아요."
            )
            return True
        self.info.set_text("이 PC에서 처리하며 녹음과 본문은 자동 저장하지 않아요.")
        return self.recovery.stop(discard=True)

    def _focus_changed(self, *_):
        if self.is_active() and not self.closed:
            self.get_application().withdraw_notification("voicepad-state")
            if self.session.state == "idle" and not self.warning.get_visible():
                self.refresh()

    def _build(self):
        self.overlay = Adw.ToastOverlay()
        self.set_content(self.overlay)
        toolbar = Adw.ToolbarView()
        self.overlay.set_child(toolbar)
        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.WindowTitle(
                title="Voicepad",
                subtitle="미리 실행 · 설정 별도 보관" if PREVIEW else "로컬 받아쓰기",
            )
        )
        self.file_btn = button(
            "document-open-symbolic",
            "파일 열기",
            self.load_file,
            cls="flat",
            hint="오디오·영상·자막 불러오기  Ctrl+O",
        )
        header.pack_start(self.file_btn)
        self.book_btn = button(
            "accessories-dictionary-symbolic",
            "교정 사전",
            self.wordbook,
            cls="flat",
            hint="선택한 표현 등록 또는 사전 관리  Ctrl+Shift+D",
        )
        header.pack_start(self.book_btn)
        self.options = button(
            "emblem-system-symbolic",
            "",
            self.settings,
            cls="flat",
            hint="인식 및 단축키 설정",
        )
        header.pack_end(self.options)
        toolbar.add_top_bar(header)
        content = box(column=True, gap=15)
        clamp = Adw.Clamp(
            maximum_size=860, tightening_threshold=740, child=margin(content, 22, 15)
        )
        outer = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=clamp)
        toolbar.set_content(outer)
        self.engine = label(
            "모델 준비 중" if installed_models() else "모델 없음", "vp-engine"
        )
        self.input = accessible(dropdown(["입력 장치 확인 중…"]), "입력 마이크")
        self.input.set_hexpand(True)
        self.input.connect("notify::selected", self.on_source)
        self.rescan = button(
            "view-refresh-symbolic",
            "",
            self.refresh,
            cls="flat",
            hint="입력 장치 새로 고침",
        )
        self.language = accessible(dropdown(list(LANGUAGES.values())), "인식 언어")
        self.language.set_selected(list(LANGUAGES).index(self.prefs.language))
        self.language.connect("notify::selected", self.on_language)
        content.append(box(self.input, self.rescan, self.language, gap=5))
        self.warning = label("", "vp-notice", wrap=True)
        self.warning.set_visible(False)
        content.append(self.warning)

        self.time = label("00:00", "time")
        self.status = label("녹음 대기", "status", expand=True)
        self.meter = Waveform()
        self.toggle_btn = button(
            "audio-input-microphone-symbolic",
            "녹음 시작",
            self.toggle,
            cls="vp-record",
            hint="녹음 시작 또는 종료  F8",
        )
        self.abort_btn = button(
            "process-stop-symbolic",
            "취소",
            self.cancel,
            cls="vp-cancel",
            hint="녹음 또는 인식 취소  Esc",
        )
        self.abort_btn.set_visible(False)
        self.key = label("", "status", expand=True)
        self.key.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero = box(
            box(self.status, self.time),
            self.meter,
            box(self.key, self.abort_btn, self.toggle_btn),
            column=True,
            gap=8,
        )
        self.hero.add_css_class("vp-hero")
        content.append(self.hero)

        self.original_btn = button(
            "edit-find-symbolic",
            "원문 보기",
            self.show_original,
            cls="flat",
            hint="교정 전 마지막 녹음 확인 및 복사",
        )
        self.original_btn.set_visible(False)
        self.preview = label("", "vp-draft", wrap=True)
        self.preview.set_ellipsize(Pango.EllipsizeMode.START)
        self.preview.set_lines(2)
        self.preview.set_visible(False)
        self.preview.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        content.append(self.preview)
        self.editor = TranscriptEditor(
            content,
            self.engine,
            clear_text=self.clear_text,
            save_text=self.save_text,
            save_cues=self.save_cues,
            copy_last=self.copy_last,
            copy_text=self.copy_text,
            original_btn=self.original_btn,
        )
        self.buf, self.text, self.info = (
            self.editor.buf,
            self.editor.text,
            self.editor.info,
        )
        self.update_keys()

    @property
    def changed(self):
        return self.editor.changed

    def warn(self, text=""):
        self.warning.set_text(text)
        self.warning.set_visible(bool(text))

    def notice(self, text):
        self.overlay.add_toast(
            Adw.Toast(title=GLib.markup_escape_text(text), timeout=3)
        )

    def update_keys(self):
        self.key.set_text(
            "F8   ·   " + KEY_LABEL if shortcut.active() else "F8  시작 / 종료"
        )

    def persist(self):
        try:
            self.prefs.save()
            return True
        except OSError:
            message = "설정을 저장하지 못했어요. 이번 실행에만 적용합니다."
            dialog = self.get_visible_dialog()
            if isinstance(dialog, Adw.PreferencesDialog):
                dialog.add_toast(Adw.Toast(title=message))
            else:
                self.notice(message)
            return False

    def refresh(self):
        if self.refreshing:
            return
        self.refreshing = True
        self.rescan.set_sensitive(False)

        def run():
            try:
                dispatch(self._devices, sources(), "")
            except InputProblem as e:
                dispatch(self._devices, [], str(e))

        threading.Thread(target=run, daemon=True).start()

    def _devices(self, rows, issue):
        if self.closed:
            return
        self.refreshing = True
        self.inputs = InputMenu.build(rows, self.prefs.source)
        self.input.set_model(Gtk.StringList.new(self.inputs.labels))
        self.input.set_selected(self.inputs.index)
        self.refreshing = False
        self.rescan.set_sensitive(self.session.state == "idle")
        if self.session.state == "idle":
            self.check_source(issue)

    def selected_source(self):
        return self.inputs.at(self.input.get_selected())

    def check_source(self, issue=""):
        self.warn(
            input_warning(self.selected_source(), bool(installed_models()), issue)
        )

    def on_source(self, *args):
        if self.refreshing or self.loading:
            return
        selected = self.selected_source()
        if selected:
            self.prefs.source = selected.name
            self.persist()
            if self.inputs.entries[0] is None:
                # GtkDropDown still owns the selection signal's source model.
                # Replace it on the next main-loop turn, unless a rescan won.
                dispatch(self._remove_placeholder, self.inputs)
        self.check_source()

    def _remove_placeholder(self, menu):
        if not self.refreshing and menu is self.inputs and not self.closed:
            self._devices([row for row in menu.entries if row], "")

    def on_language(self, *args):
        index = self.language.get_selected()
        if index < len(LANGUAGES):
            self.prefs.language = list(LANGUAGES)[index]
            self.persist()

    def toggle(self, remote=False):
        if self.recovery.pending or self.asking or self.get_visible_dialog():
            self.present()
            return
        if self.session.state in ("file", "finishing"):
            self.notice("현재 작업이 끝나면 녹음할 수 있어요.")
            return
        selected = self.selected_source()
        self.session.toggle(remote, selected.name if selected else "")

    def cancel(self):
        if self.session.state != "idle":
            self.session.cancel()
            self.info.set_text("작업을 취소했습니다. 이전 본문을 유지했어요.")

    def _state(self, state):
        idle = state == "idle"
        for w in (
            self.input,
            self.file_btn,
            self.book_btn,
            self.original_btn,
            self.options,
            self.language,
            self.rescan,
        ):
            w.set_sensitive(idle)
        self.toggle_btn.set_sensitive(state not in ("finishing", "file"))
        self.abort_btn.set_visible(not idle)
        self.status.set_text(
            {
                "idle": "녹음 대기",
                "starting": "마이크 연결 중",
                "recording": "듣고 있어요",
                "finishing": "받아쓰는 중",
                "file": "파일 인식 중",
            }[state]
        )
        red = state in ("starting", "recording")
        (self.hero.add_css_class if red else self.hero.remove_css_class)("recording")
        control = self.toggle_btn.get_child()
        control.get_first_child().set_from_icon_name(
            "media-playback-stop-symbolic" if red else "audio-input-microphone-symbolic"
        )
        action = "녹음 종료" if red else "녹음 시작"
        control.get_last_child().set_text(action)
        self.toggle_btn.update_property([Gtk.AccessibleProperty.LABEL], [action])
        self.key.set_visible(idle or red)
        self.toggle_btn.set_visible(idle or red)
        if state in ("starting", "file"):
            self.signal_seen = False
            self.meter.reset()
            self.time.set_text("00:00")
            self.warn()
            self.info.set_text("Esc로 취소할 수 있어요. 이전 글은 그대로 유지됩니다.")
        elif idle:
            self.preview.set_text("")
            self.preview.set_visible(False)
            self.meter.reset()
            self.time.set_text("00:00")
        elif state == "recording":
            self.info.set_text(
                f"F8을 다시 누르면 종료합니다. 한 번에 최대 {LIMIT // 60}분까지 녹음할 수 있어요."
            )

    def notify_remote(self, message):
        if self.is_active():
            return
        n = Gio.Notification.new("Voicepad")
        n.set_body(message)
        n.set_default_action("app.show")
        self.get_application().send_notification("voicepad-state", n)

    def on_session(self, event, *args):
        if self.closed:
            return
        if event == "state":
            self._state(args[0])
            if args[0] == "recording" and self.session.remote:
                self.notify_remote(f"녹음 중 · {KEY_LABEL}로 종료")
        elif event == "engine":
            name, data = args
            if name == "ready":
                title = "GPU" if data["device"] == "cuda" else "CPU"
                title += " · " + PROFILES[data["profile"]].split(" · ")[-1]
                if data["fallback"]:
                    title += " · 대체 실행"
                self.engine.set_tooltip_text(data["precision"])
            else:
                title = {
                    "idle": "모델 대기",
                    "failed": "모델 오류",
                    "preparing": "모델 준비 중",
                }[name]
            if self.engine.get_text() != title:
                self.engine.set_text(title)
        elif event == "level":
            seconds, rms, peak = args
            self.time.set_text(f"{int(seconds) // 60:02d}:{int(seconds) % 60:02d}")
            self.meter.add(rms, peak)
            if peak > 0.005 and not self.signal_seen:
                self.signal_seen = True
                self.info.set_text(
                    f"F8을 다시 누르면 종료합니다. 한 번에 최대 {LIMIT // 60}분까지 녹음할 수 있어요."
                )
            if peak > 0.99:
                self.info.set_text(
                    "입력음이 너무 커요. 마이크와 거리를 두거나 입력 음량을 낮춰 주세요."
                )
            elif seconds > 3 and not getattr(self, "signal_seen", False):
                self.info.set_text(
                    "입력음이 거의 없어요. 마이크와 음소거 상태를 확인하세요."
                )
        elif event == "draft":
            self.preview.set_text("미리 보기  ·  " + args[0][-170:])
            self.preview.set_visible(bool(args[0]))
        elif event == "progress":
            item = args[0]
            self.info.set_text(
                item["text"] + (f"  {item['percent']:.0f}%" if item["percent"] else "")
            )
        elif event == "error":
            self.warn(args[0])
            self.info.set_text("기존 본문은 유지됩니다.")
            if not self.is_active():
                self.present()
        elif event == "file":
            raw, path, latency = args
            self.accept_file(tuple(Cue(**c) for c in raw), path, latency)
        elif event == "recovered":
            text, problem = args
            self.accept_recording(text)
            self.warn(f"{problem} 인식이 끝난 부분만 복구했어요.")
            self.info.set_text(
                f"{len(text):,}자 추가 · 본문을 확인한 뒤 직접 복사하세요."
            )
            if not self.is_active():
                self.present()
        elif event == "text":
            text, duration, latency, reason, auto = args
            raw = text
            changes = 0
            if reason == "stop" and self.prefs.corrections_enabled:
                text, changes = correct(raw, self.prefs.corrections)
            self.accept_recording(text, original=raw if changes else "")
            details = f"   ·   {changes}곳 교정" if changes else ""
            self.info.set_text(
                f"녹음 {duration:.1f}초   ·   종료 후 {latency:.2f}초   ·   {len(text):,}자 추가{details}"
            )
            if reason == "limit":
                self.warn("10분에 도달해 녹음을 마쳤어요. 본문을 확인하세요.")
            elif reason == "disconnected":
                self.warn("장치가 끊기기 전까지 녹음한 내용이에요. 본문을 확인하세요.")
            if auto:
                self.copy(text, automatic=True)
            elif not self.is_active():
                self.present()

    def wordbook(self):
        if self.session.state != "idle" or self.get_visible_dialog() or self.asking:
            return
        selection = self.get_text(True) if self.buf.get_has_selection() else ""
        Wordbook(self.prefs, self.persist, selection).present(self)

    def show_original(self):
        if self.original and self.session.state == "idle" and not self.asking:
            show_original(self, self.original, self.copy)

    def accept_recording(self, text, *, original=""):
        self.append_text(text)
        self.original = original
        self.original_btn.set_visible(bool(original))
        self.last_text = text
        self.editor.last_btn.set_visible(True)

    def accept_file(self, cues, path, latency):
        self.cues, self.caption_file = cues, path
        self.append_text("\n".join(c.text for c in cues))
        self.editor.cue_btn.set_visible(True)
        self.info.set_text(
            f"파일의 {len(cues):,}개 구간을 추가했어요.  ·  {latency:.1f}초  ·  자막에서 원래 구간을 저장할 수 있어요."
        )

    def append_text(self, text):
        self.editor.append_text(text)

    def clear_text(self):
        self.editor.clear_text()
        self.recovery.flush(keep=False)
        self.original_btn.set_visible(False)
        self.cues = self.caption_file = None
        self.last_text = self.original = ""
        self.info.set_text("본문을 비웠어요. Ctrl+Z로 되돌릴 수 있어요.")

    def get_text(self, selected=False):
        return self.editor.get_text(selected)

    def copy_text(self):
        self.copy(self.get_text(True))

    def copy_last(self):
        self.copy(self.last_text)

    def copy(self, text, automatic=False):
        if not text or self.session.closed:
            return
        if getattr(self, "copying", False):
            self.notice("복사가 끝난 뒤 다시 시도하세요.")
            return
        self.copying = True

        def done(result):
            self.copying = False
            if self.closed:
                return
            if result is None and self.is_active():
                self.get_clipboard().set(text)
            elif not result:
                self.present()
                self.warn("클립보드에 쓸 수 없어요. 본문에서 직접 복사하세요.")
                return
            self.notice(f"{len(text):,}자를 복사했어요.")
            if automatic:
                self.notify_remote("이번 받아쓰기를 복사했어요. Ctrl+V로 붙여넣으세요.")

        def run():
            dispatch(done, clipboard(text))

        threading.Thread(target=run, daemon=True).start()

    @property
    def asking(self):
        return self.files.pending is not None

    def load_file(self):
        if not self.closed and self.session.state == "idle":
            self.files.choose(self, self.read, self.warn)

    def read(self, path):
        if self.closed or self.session.state != "idle":
            return
        if not path.is_file():
            self.warn("파일을 열 수 없어요.")
            return
        if path.suffix.lower() == ".json":
            try:
                self.accept_file(read_project(path), path, 0)
            except (OSError, ValueError, RecursionError):
                self.warn("Voicepad 자막 프로젝트를 확인하세요.")
        else:
            self.session.file(path)

    def save_text(self):
        self._choose_save("txt")

    def save_cues(self):
        if self.cues and not self.closed:
            choose_caption_format(self, self._choose_save)

    def _choose_save(self, kind):
        if self.closed or self.asking:
            return
        at = self.editor.generation
        if kind == "txt":
            text = self.get_text()
            if not text.strip():
                return
            request = SaveRequest(kind, self.caption_file, text=text)
        else:
            if not self.cues:
                return
            request = SaveRequest(kind, self.caption_file, cues=tuple(self.cues))

        def save(path):
            if self.closed:
                return
            try:
                request.write(path)
            except (OSError, ValueError):
                if path.suffix.lower() != "." + kind:
                    self.warn(f"파일 이름을 .{kind}로 끝내 주세요.")
                else:
                    self.warn(
                        "이 위치에 저장할 수 없어요. 원본과 다른 이름과 폴더를 선택하세요."
                    )
                return
            if kind == "txt" and not self.editor.mark_saved(at):
                self.notice("저장 창을 연 뒤 추가된 글은 한 번 더 저장하세요.")
            else:
                if kind == "txt":
                    self.recovery.flush(keep=False)
                self.notice("저장했어요.")

        self.files.choose(self, save, self.warn, kind=kind)

    def settings(self):
        if self.session.state != "idle" or self.get_visible_dialog():
            return
        show_settings(
            self,
            self.prefs,
            installed_models(),
            persist=self.persist,
            update_keys=self.update_keys,
            warm=self.session.warm,
            set_draft=self.set_draft,
        )

    def close_request(self, *_):
        if self.closed:
            return False
        if self.get_visible_dialog():
            self.get_visible_dialog().close()
            return True
        if not self.changed and self.session.state == "idle":
            self.shutdown()
            return False
        keep = self.changed and self.recovery.store is not None

        def reply(_, response):
            if response in ("quit", "keep"):
                if self.recovery.store and not self.recovery.flush(
                    keep=response == "keep" and self.changed
                ):
                    return
                self.shutdown()
                self.destroy()

        ask_close(self, keep, reply)
        return True

    def shutdown(self):
        if not self.closed:
            self.closed = True
            self.recovery.stop()
            self.files.close()
            self.session.close()
            self.get_application().withdraw_notification("voicepad-state")


class App(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE
        )
        self.desk = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS.decode("utf-8"))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        Gtk.Window.set_default_icon_name(APP_ID)
        for name, method, keys in [
            ("show", "present", []),
            ("toggle", "toggle", ["F8"]),
            ("cancel", "cancel", ["Escape"]),
            ("save", "save_text", ["<Control>s"]),
            ("open", "load_file", ["<Control>o"]),
            ("copy", "copy_text", ["<Control><Shift>c"]),
            ("last", "copy_last", ["<Control><Shift>l"]),
            ("wordbook", "wordbook", ["<Control><Shift>d"]),
            ("options", "settings", ["<Control>comma"]),
            ("quit", "close", ["<Control>q"]),
        ]:
            action = Gio.SimpleAction.new(name, None)

            def act(_, arg, method=method):
                if not self.desk or self.desk.closed:
                    return
                if method not in ("present", "close") and (
                    self.desk.get_visible_dialog() or self.desk.asking
                ):
                    return
                getattr(self.desk, method)()

            action.connect("activate", act)
            self.add_action(action)
            if keys:
                self.set_accels_for_action("app." + name, keys)

    def do_activate(self):
        if self.desk is None or self.desk.closed:
            self.desk = Desk(self)
        self.desk.present()

    def do_command_line(self, command):
        args = command.get_arguments()[1:]
        if args == ["--toggle"]:
            if not self.desk or self.desk.closed:
                self.desk = Desk(self)
            if not self.desk.prefs.auto_copy:
                self.desk.present()
            self.desk.toggle(remote=True)
        elif args == ["--cancel"]:
            if self.desk:
                self.desk.cancel()
            else:
                self.quit()
        elif not args:
            self.activate()
        else:
            return 2
        return 0

    def do_shutdown(self):
        if self.desk:
            self.desk.shutdown()
        Adw.Application.do_shutdown(self)
