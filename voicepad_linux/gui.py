"""GTK 4 / libadwaita front end. GTK runs only in the main thread."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from voicepad_captions import Cue, export, read_project
from voicepad_storage import write_text

from . import shortcut
from .capture import InputProblem, sources
from .core import (
    APP_ID,
    DEVICES,
    KEY_LABEL,
    LANGUAGES,
    LIMIT,
    PROFILES,
    ROOT,
    Preferences,
    choose_source,
    installed_models,
)
from .session import Session
from .visuals import CSS, Waveform, box, button, label, margin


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
        l = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=30)
        item.set_child(l)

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
        self.device_list = []
        self.refreshing = False
        self.loading = True
        self.closed = self.changed = self.asking = False
        self.generation = 0
        self.last_text = ""
        self.caption_file = self.cues = None
        self._build()
        self.connect("close-request", self.close_request)
        self.loading = False
        self.refresh()
        self.session.warm()
        self.connect("notify::is-active", self._focus_changed)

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
            Adw.WindowTitle(title="Voicepad", subtitle="로컬 받아쓰기")
        )
        self.file_btn = button(
            "document-open-symbolic",
            "파일 열기",
            self.load_file,
            cls="flat",
            hint="오디오·영상·자막 불러오기  Ctrl+O",
        )
        header.pack_start(self.file_btn)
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
        self.input = accessible(dropdown([]), "입력 마이크")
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

        self.preview = label("", "vp-draft", wrap=True)
        self.preview.set_ellipsize(Pango.EllipsizeMode.START)
        self.preview.set_lines(2)
        self.preview.set_visible(False)
        self.preview.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        content.append(self.preview)
        self.text = Gtk.TextView(
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            left_margin=16,
            right_margin=16,
            top_margin=16,
            bottom_margin=16,
            pixels_below_lines=4,
            accepts_tab=False,
        )
        self.text.add_css_class("vp-editor")
        self.text.update_property([Gtk.AccessibleProperty.LABEL], ["받아쓰기 본문"])
        self.buf = self.text.get_buffer()
        self.buf.set_enable_undo(True)
        self.buf.set_max_undo_levels(80)
        self.buf.connect("changed", self.edited)
        self.buf.connect(
            "notify::has-selection",
            lambda *_: self.copy_btn.set_tooltip_text(
                "선택한 부분 복사"
                if self.buf.get_has_selection()
                else "본문 전체 복사  Ctrl+Shift+C"
            ),
        )
        scroll = Gtk.ScrolledWindow(
            child=self.text,
            min_content_height=142,
            vexpand=True,
            hscrollbar_policy=Gtk.PolicyType.NEVER,
        )
        self.hint = margin(
            label(
                "녹음을 마치면 여기에 글이 나타나요.\n직접 입력하거나 파일을 열어도 됩니다.",
                "vp-muted",
                wrap=True,
            ),
            16,
            16,
        )
        self.hint.set_valign(Gtk.Align.START)
        self.hint.set_can_target(False)
        editor = Gtk.Overlay(child=scroll)
        editor.add_overlay(self.hint)
        editor.add_css_class("vp-list")
        self.count = label("0자", "vp-muted", expand=True)
        clear = button(
            "edit-clear-all-symbolic",
            "",
            self.clear_text,
            cls="flat",
            hint="본문 비우기 · Ctrl+Z로 복구 가능",
        )
        undo = button(
            "edit-undo-symbolic",
            "",
            lambda: self.buf.undo() if self.buf.get_can_undo() else None,
            cls="flat",
            hint="실행 취소  Ctrl+Z",
        )
        self.buf.bind_property(
            "can-undo", undo, "sensitive", GObject.BindingFlags.SYNC_CREATE
        )
        self.clear_btn = clear
        content.append(
            box(
                label("받아쓴 글", "vp-title"),
                self.count,
                self.engine,
                undo,
                clear,
                gap=6,
            )
        )
        content.append(editor)
        self.info = label(
            "이 PC에서 처리하며 녹음과 본문은 자동 저장하지 않아요.",
            "vp-muted",
            expand=True,
            wrap=True,
        )
        self.info.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        content.append(self.info)
        self.save_btn = button(
            "document-save-symbolic",
            "저장",
            self.save_text,
            cls="vp-action",
            hint="본문을 텍스트로 저장  Ctrl+S",
        )
        self.cue_btn = button(
            "media-view-subtitles-symbolic",
            "자막",
            self.save_cues,
            cls="vp-action",
            hint="마지막 파일의 인식 결과 내보내기",
        )
        self.last_btn = button(
            "edit-copy-symbolic",
            "마지막 문장",
            self.copy_last,
            cls="flat",
            hint="직전 녹음만 복사  Ctrl+Shift+L",
        )
        self.copy_btn = button(
            "edit-copy-symbolic",
            "복사",
            self.copy_text,
            cls="suggested-action",
            hint="선택한 부분 또는 전체 복사  Ctrl+Shift+C",
        )
        self.copy_btn.add_css_class("vp-action")
        self.cue_btn.set_visible(False)
        self.last_btn.set_visible(False)
        self.footer = box(
            self.last_btn,
            Gtk.Box(hexpand=True),
            self.cue_btn,
            self.save_btn,
            self.copy_btn,
            gap=6,
        )
        content.append(self.footer)
        self.edited()
        self.update_keys()

    def edited(self, *_):
        n = self.buf.get_char_count()
        self.hint.set_visible(not n)
        self.count.set_text(f"{n:,}자")
        for b in (self.save_btn, self.copy_btn, self.clear_btn):
            b.set_sensitive(bool(n))
        if not self.loading:
            self.generation += 1
            self.changed = bool(n)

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
        except OSError:
            self.notice("설정을 저장하지 못했어요. 이번 실행에만 적용합니다.")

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
        self.device_list = rows
        selected = choose_source(rows, self.prefs.source)
        labels = [s.label for s in rows]
        self.source_placeholder = not bool(selected)
        if self.source_placeholder:
            labels.insert(0, "마이크 선택" if rows else "입력 장치 없음")
        self.input.set_model(Gtk.StringList.new(labels))
        self.input.set_selected(rows.index(selected) if selected else 0)
        self.refreshing = False
        self.rescan.set_sensitive(self.session.state == "idle")
        if self.session.state == "idle":
            self.check_source(issue)

    def check_source(self, issue=""):
        selected = choose_source(self.device_list, self.prefs.source)
        if not installed_models():
            issue = (
                "설치된 모델이 없어요. 설치 프로그램에서 오프라인 모델을 준비하세요."
            )
        elif not selected and not issue:
            issue = "마이크를 연결하고 목록에서 선택한 뒤 녹음하세요."
        elif selected and selected.muted:
            issue = "선택한 마이크가 음소거 상태예요. 다른 마이크를 고르거나 소리 설정에서 해제하세요."
        self.warn(issue)

    def on_source(self, *args):
        if self.refreshing or self.loading:
            return
        index = self.input.get_selected() - int(self.source_placeholder)
        if 0 <= index < len(self.device_list):
            self.prefs.source = self.device_list[index].name
            self.persist()
            self.check_source()

    def on_language(self, *args):
        self.prefs.language = list(LANGUAGES)[self.language.get_selected()]
        self.persist()

    def toggle(self, remote=False):
        if self.asking or self.get_visible_dialog():
            self.present()
            return
        if self.session.state in ("file", "finishing"):
            self.notice("현재 작업이 끝나면 녹음할 수 있어요.")
            return
        selected = choose_source(self.device_list, self.prefs.source)
        self.session.toggle(remote, selected.name if selected else "")

    def cancel(self):
        if self.session.state != "idle":
            self.session.cancel()
            self.info.set_text("작업을 취소했습니다. 이전 본문을 유지했어요.")

    def _state(self, state):
        idle = state == "idle"
        for w in (self.input, self.file_btn, self.options, self.language, self.rescan):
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
            self.info.set_text(f"{len(text):,}자 추가 · 본문을 확인한 뒤 직접 복사하세요.")
            if not self.is_active():
                self.present()
        elif event == "text":
            text, duration, latency, reason, auto = args
            self.accept_recording(text)
            self.info.set_text(
                f"녹음 {duration:.1f}초   ·   종료 후 {latency:.2f}초   ·   {len(text):,}자 추가"
            )
            if reason == "limit":
                self.warn("10분에 도달해 녹음을 마쳤어요. 본문을 확인하세요.")
            elif reason == "disconnected":
                self.warn("장치가 끊기기 전까지 녹음한 내용이에요. 본문을 확인하세요.")
            if auto:
                self.copy(text, automatic=True)
            elif not self.is_active():
                self.present()

    def accept_recording(self, text):
        self.append_text(text)
        self.last_text = text
        self.last_btn.set_visible(True)

    def accept_file(self, cues, path, latency):
        self.cues, self.caption_file = cues, path
        self.append_text("\n".join(c.text for c in cues))
        self.cue_btn.set_visible(True)
        self.info.set_text(
            f"파일의 {len(cues):,}개 구간을 추가했어요.  ·  {latency:.1f}초  ·  자막에서 원래 구간을 저장할 수 있어요."
        )

    def append_text(self, text):
        end = self.buf.get_end_iter()
        prefix = "\n" if not end.starts_line() else ""
        self.buf.begin_user_action()
        self.buf.insert(end, prefix + text)
        self.buf.place_cursor(self.buf.get_end_iter())
        self.buf.end_user_action()
        self.text.scroll_to_mark(self.buf.get_insert(), 0.05, False, 0, 1)

    def clear_text(self):
        self.buf.begin_user_action()
        self.buf.delete(*self.buf.get_bounds())
        self.buf.end_user_action()
        self.cues = self.caption_file = None
        self.cue_btn.set_visible(False)
        self.last_text = ""
        self.last_btn.set_visible(False)
        self.info.set_text("본문을 비웠어요. Ctrl+Z로 되돌릴 수 있어요.")

    def get_text(self, selected=False):
        bounds = self.buf.get_selection_bounds() if selected else None
        return self.buf.get_text(*(bounds or self.buf.get_bounds()), True)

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

    def load_file(self):
        if self.session.state != "idle" or self.asking:
            return
        picker = Gtk.FileDialog(title="오디오·영상 또는 Voicepad 자막 열기", modal=True)
        self.asking = True
        picker.open(self, None, self._loaded)

    def _loaded(self, picker, reply):
        self.asking = False
        try:
            file = picker.open_finish(reply)
        except GLib.Error:
            return
        if not file or not file.get_path():
            self.warn("이 컴퓨터에 저장된 파일을 선택하세요.")
            return
        self.read(Path(file.get_path()))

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
        if self.get_text().strip():
            self._choose_save("txt")

    def save_cues(self):
        if not self.cues:
            return
        dialog = Adw.AlertDialog(
            heading="파일의 원래 자막 저장",
            body="마지막으로 연 파일의 시간과 인식 결과를 저장해요. 본문에서 수정한 글은 ‘저장’으로 따로 보관하세요.",
        )
        for key, title in (
            ("cancel", "취소"),
            ("srt", "SRT"),
            ("vtt", "WebVTT"),
            ("json", "편집용 JSON"),
        ):
            dialog.add_response(key, title)
        dialog.set_close_response("cancel")
        dialog.connect(
            "response",
            lambda _, reply: self._choose_save(reply) if reply != "cancel" else None,
        )
        dialog.present(self)

    def _choose_save(self, kind):
        if self.asking:
            return
        self.asking = True
        dialog = Gtk.FileDialog(
            title="다른 이름으로 저장", initial_name=f"Voicepad.{kind}", modal=True
        )

        def saved(picker, reply):
            self.asking = False
            try:
                file = picker.save_finish(reply)
            except GLib.Error:
                return
            if not file or not file.get_path():
                self.warn("로컬 폴더를 선택하세요.")
                return
            path = Path(file.get_path())
            if path.suffix.lower() != "." + kind:
                self.warn(f"파일 이름을 .{kind}로 끝내 주세요.")
                return
            try:
                if kind == "txt":
                    if (
                        self.caption_file
                        and path.resolve() == self.caption_file.resolve()
                    ):
                        raise ValueError("원본 파일과 다른 경로를 선택하세요.")
                    write_text(path, self.get_text(), overwrite=True)
                    self.changed = False
                else:
                    export(
                        self.cues, kind, path, source=self.caption_file, overwrite=True
                    )
                self.notice("저장했어요.")
            except (OSError, ValueError):
                self.warn(
                    "이 위치에 저장할 수 없어요. 원본과 다른 이름과 폴더를 선택하세요."
                )

        dialog.save(self, None, saved)

    def settings(self):
        if self.session.state != "idle" or self.get_visible_dialog():
            return
        p = self.prefs
        dialog = Adw.PreferencesDialog(title="Voicepad 설정")
        page = Adw.PreferencesPage(title="받아쓰기")
        dialog.add(page)
        group = Adw.PreferencesGroup(
            title="인식",
            description="녹음은 PC 메모리에서 처리합니다. 대기 3분 뒤 모델을 메모리에서 내립니다.",
        )
        page.add(group)

        def combo(data, key, title):
            current = list(data).index(getattr(p, key))
            row = Adw.ComboRow(
                title=title,
                model=Gtk.StringList.new(list(data.values())),
                selected=current,
            )

            def select(*_):
                setattr(p, key, list(data)[row.get_selected()])
                self.persist()

            row.connect("notify::selected", select)
            group.add(row)

        available = {k: PROFILES[k] for k in installed_models()}
        if available:
            combo(available, "profile", "모델")
        combo(DEVICES, "device", "연산 장치")

        def switch(group, key, title, subtitle):
            row = Adw.SwitchRow(title=title, subtitle=subtitle, active=getattr(p, key))

            def change(*_):
                setattr(p, key, row.get_active())
                self.persist()

            row.connect("notify::active", change)
            group.add(row)

        switch(
            group,
            "live",
            "녹음 중 미리 보기",
            "중간 결과는 바뀔 수 있어요. 녹음을 마치면 본문에 한 번만 추가합니다.",
        )
        words = Adw.EntryRow(title="자주 쓰는 단어 · 쉼표로 구분")
        words.set_text(p.words)
        words.set_max_length(180)
        group.add(words)
        group = Adw.PreferencesGroup(
            title="다른 앱에서 사용",
            description="키를 한 번 누르면 시작하고 다시 누르면 종료합니다. 다른 앱에 자동으로 전송하지 않습니다.",
        )
        page.add(group)
        key = Adw.SwitchRow(
            title="전역 단축키",
            subtitle=KEY_LABEL + "   ·   이 앱 안에서는 F8",
            active=shortcut.active(),
        )
        group.add(key)

        def change_key(*_):
            if key.get_active() == shortcut.active():
                return
            try:
                shortcut.set_enabled(key.get_active())
            except (RuntimeError, GLib.Error, TypeError, ValueError) as exc:
                key.set_active(shortcut.active())
                dialog.add_toast(
                    Adw.Toast(title=GLib.markup_escape_text(str(exc)[:160]))
                )
            self.update_keys()

        key.connect("notify::active", change_key)
        switch(
            group,
            "auto_copy",
            "녹음 종료 후 자동 복사",
            "이번에 받아쓴 글로 클립보드를 바꿉니다. 클립보드 관리자가 기록을 저장할 수 있어요.",
        )
        group = Adw.PreferencesGroup(title="파일 자막")
        page.add(group)
        studio = Adw.ActionRow(
            title="자막 편집기 열기",
            subtitle="자막 JSON을 열어 구간별 시간과 글을 수정하세요.",
            activatable=True,
        )
        studio.add_suffix(Gtk.Image.new_from_icon_name("document-edit-symbolic"))
        studio.connect(
            "activated",
            lambda *_: subprocess.Popen([str(ROOT / "voicepad"), "--studio"], cwd=ROOT),
        )
        group.add(studio)

        def done(*_):
            p.words = " ".join(words.get_text().split())[:180]
            self.persist()
            self.session.warm()

        dialog.connect("closed", done)
        dialog.present(self)

    def close_request(self, *_):
        if self.closed:
            return False
        if self.get_visible_dialog():
            self.get_visible_dialog().close()
            return True
        if not self.changed and self.session.state == "idle":
            self.shutdown()
            return False
        confirm = Adw.AlertDialog(
            heading="Voicepad를 닫을까요?",
            body="진행 중인 녹음과 저장하지 않은 본문은 사라집니다.",
        )
        confirm.add_response("cancel", "계속 사용")
        confirm.add_response("quit", "닫기")
        confirm.set_response_appearance("quit", Adw.ResponseAppearance.DESTRUCTIVE)
        confirm.set_close_response("cancel")
        confirm.set_default_response("cancel")

        def reply(_, response):
            if response == "quit":
                self.shutdown()
                self.destroy()

        confirm.connect("response", reply)
        confirm.present(self)
        return True

    def shutdown(self):
        if not self.closed:
            self.closed = True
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
        provider.load_from_data(CSS)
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
