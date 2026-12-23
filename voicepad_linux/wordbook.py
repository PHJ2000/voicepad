"""Private spelling preferences and a read-only view of the uncorrected take."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, Pango

from .dictionary import MAX_CHARS, MAX_RULES, revised
from .visuals import box, label


class Wordbook(Adw.PreferencesDialog):
    def __init__(self, prefs, persist, selection=""):
        super().__init__(title="교정 사전")
        self.prefs = prefs
        self.persist = persist
        self.editing = None
        page = Adw.PreferencesPage()
        self.add(page)
        form = Adw.PreferencesGroup(
            description="녹음이 끝나면 등록한 말을 고쳐요. 대소문자와 띄어쓰기가 같아야 하며 ‘은’, ‘를’, ‘에서’ 같은 조사는 유지해요."
        )
        page.add(form)
        self.enabled = Adw.SwitchRow(
            title="교정 사용", active=prefs.corrections_enabled
        )
        self.enabled.connect("notify::active", self._enable)
        form.add(self.enabled)
        self.heard = Adw.EntryRow(title="인식된 말  ·  보이스 패드")
        self.written = Adw.EntryRow(title="바꿀 표기  ·  Voicepad")
        for item in (self.heard, self.written):
            item.set_max_length(MAX_CHARS)
            form.add(item)
        if selection.isprintable() and len(selection) <= MAX_CHARS:
            self.heard.set_text(selection.strip())
        self.written.connect("entry-activated", self._save)
        self.cancel = Gtk.Button(label="수정 취소")
        self.cancel.connect("clicked", self._reset)
        self.cancel.set_visible(False)
        self.apply = Gtk.Button(label="등록")
        self.apply.add_css_class("suggested-action")
        self.apply.connect("clicked", self._save)
        self.feedback = label("", "vp-muted", expand=True, wrap=True)
        self.feedback.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        actions = Adw.PreferencesGroup()
        actions.add(box(self.feedback, self.cancel, self.apply, gap=6))
        page.add(actions)
        self.group = Adw.PreferencesGroup(
            description="항목을 누르면 수정할 수 있어요. 이 PC의 설정 파일에 저장되므로 비밀 정보는 등록하지 마세요."
        )
        page.add(self.group)
        self.rows = []
        self._render()

    def _enable(self, *_):
        self.prefs.corrections_enabled = self.enabled.get_active()
        self.persist()

    def _edit(self, row):
        self.editing = row.get_title()
        self.heard.set_text(self.editing)
        self.written.set_text(row.get_subtitle())
        self.apply.set_label("수정")
        self.cancel.set_visible(True)
        self.feedback.set_text("")
        self.written.grab_focus()

    def _reset(self, *_):
        self.editing = None
        self.heard.set_text("")
        self.written.set_text("")
        self.apply.set_label("등록")
        self.cancel.set_visible(False)
        self.feedback.set_text("")

    def _save(self, *_):
        try:
            updated = revised(
                self.prefs.corrections,
                self.heard.get_text(),
                self.written.get_text(),
                editing=self.editing,
            )
        except ValueError as exc:
            self.feedback.set_text(str(exc))
            return
        self.prefs.corrections = updated
        self.persist()
        self._reset()
        self._render()
        self.feedback.set_text(
            "다음 녹음에 적용해요."
            if self.enabled.get_active()
            else "교정 사용을 켜면 적용돼요."
        )

    def _remove(self, _button, heard):
        dialog = Adw.AlertDialog(heading="교정 사전에서 지울까요?", body=heard)
        dialog.add_response("cancel", "취소")
        dialog.add_response("remove", "삭제")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)

        def reply(_, response):
            if response != "remove":
                return
            self.prefs.corrections = tuple(
                pair for pair in self.prefs.corrections if pair[0] != heard
            )
            if self.editing == heard:
                self._reset()
            self.persist()
            self._render()

        dialog.connect("response", reply)
        dialog.present(self)

    def _render(self):
        for row in self.rows:
            self.group.remove(row)
        self.rows.clear()
        rules = self.prefs.corrections
        self.group.set_title(f"등록한 표현   {len(rules)} / {MAX_RULES}")
        for heard, written in rules:
            row = Adw.ActionRow(activatable=True, use_markup=False)
            row.set_title(heard)
            row.set_subtitle(written)
            row.connect("activated", self._edit)
            remove = Gtk.Button(
                icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER
            )
            remove.add_css_class("flat")
            remove.set_tooltip_text(f"{heard} 삭제")
            remove.connect("clicked", self._remove, heard)
            row.add_suffix(remove)
            self.rows.append(row)
            self.group.add(row)


def show_original(parent, text, copy):
    dialog = Adw.AlertDialog(
        heading="교정 전 인식 원문",
        body="직전 녹음의 원문이에요. 본문은 그대로 둡니다.",
    )
    original = label(text, wrap=True)
    original.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    original.set_selectable(True)
    original.set_max_width_chars(40)
    scroll = Gtk.ScrolledWindow(
        hscrollbar_policy=Gtk.PolicyType.NEVER,
        child=original,
        propagate_natural_height=True,
        max_content_height=260,
    )
    dialog.set_extra_child(scroll)
    dialog.add_response("close", "닫기")
    dialog.add_response("copy", "원문 복사")
    dialog.set_close_response("close")
    dialog.connect(
        "response", lambda _, response: copy(text) if response == "copy" else None
    )
    dialog.present(parent)
