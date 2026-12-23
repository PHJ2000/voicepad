"""File and confirmation dialogs. The window owns the document and the session."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk


class LocalFiles:
    def __init__(self):
        self.pending = None

    def choose(self, parent, callback, warn, *, kind=None):
        if self.pending is not None:
            return
        if kind:
            picker = Gtk.FileDialog(
                title="다른 이름으로 저장", initial_name=f"Voicepad.{kind}", modal=True
            )
            start, finish = picker.save, picker.save_finish
        else:
            picker = Gtk.FileDialog(
                title="오디오·영상 또는 Voicepad 자막 열기", modal=True
            )
            start, finish = picker.open, picker.open_finish

        def selected(sender, reply):
            if sender is not self.pending:
                return
            self.pending = None
            try:
                file = finish(reply)
            except GLib.Error:
                return
            path = file.get_path() if file else None
            if path:
                callback(Path(path))
            elif kind:
                warn("로컬 폴더를 선택하세요.")
            else:
                warn("이 컴퓨터에 저장된 파일을 선택하세요.")

        self.pending = picker
        try:
            start(parent, None, selected)
        except GLib.Error:
            self.pending = None
            warn("파일 선택 창을 열 수 없어요. 잠시 뒤 다시 시도하세요.")

    def close(self):
        # Ignore a portal reply after the window has been destroyed.
        self.pending = None


def choose_caption_format(parent, selected):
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
        "response", lambda _, reply: selected(reply) if reply != "cancel" else None
    )
    dialog.present(parent)


def ask_restore(parent, size, reply, *, retry=False):
    confirm = Adw.AlertDialog(
        heading="임시본을 삭제하지 못했어요" if retry else "이전 본문을 이어 쓸까요?",
        body=(
            "새 글로 덮어쓰지 않도록 보관을 멈췄어요. 이전 글을 이어 쓰거나 폴더를 확인한 뒤 다시 시도하세요."
            if retry
            else f"이 PC에 미저장 본문 {size:,}자가 있어요. 이어 써도 클립보드나 다른 앱으로 보내지 않습니다."
        ),
    )
    confirm.add_response("later", "나중에 · 앱 닫기")
    confirm.add_response("delete", "삭제")
    confirm.add_response("restore", "이어 쓰기")
    confirm.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
    confirm.set_response_appearance("restore", Adw.ResponseAppearance.SUGGESTED)
    confirm.set_close_response("later")
    confirm.set_default_response("restore")
    confirm.connect("response", reply)
    confirm.present(parent)


def ask_close(parent, keep, reply):
    confirm = Adw.AlertDialog(
        heading="Voicepad를 닫을까요?",
        body="진행 중인 녹음은 사라집니다. 보관한 본문은 다음 실행에서 이어 쓸 수 있어요."
        if keep
        else "진행 중인 녹음과 저장하지 않은 본문은 사라집니다.",
    )
    confirm.add_response("cancel", "계속 사용")
    if keep:
        confirm.add_response("keep", "보관 후 닫기")
        confirm.set_response_appearance("keep", Adw.ResponseAppearance.SUGGESTED)
    confirm.add_response("quit", "버리고 닫기" if keep else "닫기")
    confirm.set_response_appearance("quit", Adw.ResponseAppearance.DESTRUCTIVE)
    confirm.set_close_response("cancel")
    confirm.set_default_response("cancel")
    confirm.connect("response", reply)
    confirm.present(parent)
