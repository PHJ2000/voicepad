"""One optional, private transcript per Ubuntu profile. No audio or history."""

from __future__ import annotations

import fcntl
import os
import stat
from pathlib import Path

from voicepad_storage import write_text

from .core import BETA, PREVIEW

MAX_BYTES = 4 * 1024 * 1024


def draft_path() -> Path:
    root = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not root.is_absolute():
        root = Path.home() / ".local/state"
    return (
        root
        / "voicepad"
        / ("beta" if BETA else "preview" if PREVIEW else "ubuntu")
        / "text.draft"
    )


class DraftFile:
    """Lock the profile directory across atomic file replacements and desktops."""

    def __init__(self):
        self.path = draft_path()
        folder = self.path.parent
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            self._private(os.fstat(self.fd))
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._stamp = self._current()
        except OSError:
            self.close()
            raise

    def close(self):
        os.close(self.fd)

    @staticmethod
    def _private(meta):
        if meta.st_uid != os.getuid() or meta.st_mode & 0o077:
            raise PermissionError("임시본 접근 권한을 확인하세요.")

    def _current(self):
        if not os.path.samestat(os.fstat(self.fd), self.path.parent.lstat()):
            raise OSError("보관 폴더가 변경되었습니다.")
        try:
            meta = self.path.lstat()
        except FileNotFoundError:
            return None
        self._private(meta)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
            raise OSError("임시본에 연결된 파일이 있습니다.")
        return meta.st_ino, meta.st_ctime_ns, meta.st_size

    def read(self) -> str:
        if self._stamp is None:
            return ""
        fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as source:
            if os.fstat(fd).st_ino != self._stamp[0] or self._current() != self._stamp:
                raise OSError("임시본이 변경되었습니다.")
            data = source.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES or b"\x00" in data:
            raise ValueError("임시본 크기나 내용을 확인하세요.")
        return data.decode("utf-8")

    def update(self, text: str) -> None:
        if self._current() != self._stamp:
            raise OSError("다른 프로그램이 임시본을 변경했습니다.")
        if text:
            if (
                len(text) > MAX_BYTES
                or len(text.encode()) > MAX_BYTES
                or "\x00" in text
            ):
                raise ValueError("임시본은 UTF-8로 4 MiB까지 보관합니다.")
            write_text(self.path, text, overwrite=self._stamp is not None)
        elif self._stamp is not None:
            self.path.unlink()
        else:
            return
        self._stamp = self._current()
        os.fsync(self.fd)
