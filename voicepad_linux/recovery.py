"""Coordinate the editor and the optional local draft without blocking typing."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from gi.repository import GLib

from .drafts import DraftFile

FAILED = "임시 보관 실패"
WARNING = "임시본을 갱신하지 못했어요. 본문을 직접 저장하고 보관 폴더를 확인하세요."


class Recovery:
    def __init__(self, editor, dispatch, warn):
        self.editor = editor
        self.dispatch = dispatch
        self.warn = warn
        self.store = self.timer = self.writing = None
        self.pending = False
        editor.buf.connect("changed", self.changed)

    def status(self, message):
        self.editor.draft.set_text(message)
        self.editor.draft.set_visible(bool(message))

    def start(self, *, startup=False):
        if self.store:
            return ""
        try:
            self.store = DraftFile()
            saved = self.store.read()
            if saved and not startup:
                raise FileExistsError
        except (OSError, ValueError):
            if self.store:
                self.store.close()
                self.store = None
            self.status(FAILED)
            self.warn(
                "기존 임시본을 덮어쓰지 않았어요. 보관 폴더와 다른 실행 창을 확인하세요."
            )
            return None
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="draft")
        self.status("임시 보관 켜짐")
        self.pending = bool(saved)
        return saved

    def changed(self, *_):
        if not self.store or self.pending:
            return
        # A periodic checkpoint also works while the user is typing continuously.
        if self.timer is None:
            self.status("보관 대기")
            self.timer = GLib.timeout_add(900, self._checkpoint)

    def _checkpoint(self):
        if self.writing and not self.writing.done():
            return GLib.SOURCE_CONTINUE
        self.timer = None
        text = self.editor.get_text() if self.editor.changed else ""
        self.writing = self.writer.submit(self.store.update, text)
        self.writing.add_done_callback(lambda task: self.dispatch(self._result, task))
        return GLib.SOURCE_REMOVE

    def _result(self, task):
        if task is not self.writing:
            return
        self.writing = None
        try:
            task.result()
        except (OSError, ValueError) as exc:
            self.status(FAILED)
            self.warn(str(exc) if isinstance(exc, ValueError) else WARNING)
        else:
            if self.timer is None:
                self.status("임시본 있음" if self.editor.changed else "임시 보관 켜짐")

    def flush(self, *, keep):
        """Drain any queued write before saving, clearing, or closing the editor."""
        if not self.store:
            return not keep
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.writing:
            task, self.writing = self.writing, None
            if not task.cancel():
                task.exception()
        try:
            self.store.update(self.editor.get_text() if keep else "")
        except (OSError, ValueError) as exc:
            self.status(FAILED)
            if keep:
                self.warn(str(exc) if isinstance(exc, ValueError) else WARNING)
            else:
                self.warn("임시본을 삭제하지 못했어요. 보관 폴더의 파일을 확인하세요.")
            return False
        self.status("임시본 있음" if keep else "임시 보관 켜짐")
        return True

    def stop(self, *, discard=False):
        success = True
        if self.store:
            if discard or (not self.pending and self.timer is not None):
                success = self.flush(keep=not discard and self.editor.changed)
            self.writer.shutdown()
            self.store.close()
            self.store = self.writing = None
        elif discard:
            self.warn(
                "기존 임시본을 삭제할 수 없어요. 보관 폴더의 파일을 직접 확인하세요."
            )
            success = False
        self.status("" if success else "임시본 확인 필요")
        return success
