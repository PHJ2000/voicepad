"""GTK text buffer, edit history, selection and save state for the transcript."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GObject, Gtk, Pango

from .visuals import box, button, label, margin


class TranscriptEditor:
    def __init__(
        self,
        content,
        engine,
        *,
        clear_text,
        save_text,
        save_cues,
        copy_last,
        copy_text,
        original_btn,
    ):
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
        self.draft = label("", "vp-muted")
        self.draft.set_visible(False)
        self.draft.set_tooltip_text(
            "저장하지 않은 본문 한 건을 이 PC에 평문으로 보관합니다."
        )
        self.count = label("0자", "vp-muted", expand=True)
        clear = button(
            "edit-clear-all-symbolic",
            "",
            clear_text,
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
                self.draft,
                engine,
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
        content.append(box(self.info, original_btn, gap=6))
        self.save_btn = button(
            "document-save-symbolic",
            "저장",
            save_text,
            cls="vp-action",
            hint="본문을 텍스트로 저장  Ctrl+S",
        )
        self.cue_btn = button(
            "media-view-subtitles-symbolic",
            "자막",
            save_cues,
            cls="vp-action",
            hint="마지막 파일의 인식 결과 내보내기",
        )
        self.last_btn = button(
            "edit-copy-symbolic",
            "마지막 문장",
            copy_last,
            cls="flat",
            hint="직전 녹음만 복사  Ctrl+Shift+L",
        )
        self.copy_btn = button(
            "edit-copy-symbolic",
            "복사",
            copy_text,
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
        self.buf.connect("changed", self.edited)
        self.generation = 0
        self.edited()

    def edited(self, *_):
        n = self.buf.get_char_count()
        self.hint.set_visible(not n)
        self.count.set_text(f"{n:,}자")
        for b in (self.save_btn, self.copy_btn, self.clear_btn):
            b.set_sensitive(bool(n))
        self.generation += 1
        self.changed = bool(n)

    def mark_saved(self, generation):
        if generation != self.generation:
            return False
        self.changed = False
        return True

    def append_text(self, text):
        end = self.buf.get_end_iter()
        prefix = "\n" if not end.starts_line() else ""
        self.buf.begin_user_action()
        try:
            self.buf.insert(end, prefix + text)
            self.buf.place_cursor(self.buf.get_end_iter())
        finally:
            self.buf.end_user_action()
        self.text.scroll_to_mark(self.buf.get_insert(), 0.05, False, 0, 1)

    def clear_text(self):
        self.buf.begin_user_action()
        try:
            self.buf.delete(*self.buf.get_bounds())
        finally:
            self.buf.end_user_action()
        self.cue_btn.set_visible(False)
        self.last_btn.set_visible(False)

    def get_text(self, selected=False):
        bounds = self.buf.get_selection_bounds() if selected else None
        return self.buf.get_text(*(bounds or self.buf.get_bounds()), True)
