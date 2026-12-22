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
