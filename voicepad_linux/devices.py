"""Keep the device behind each menu row stable while PipeWire changes."""

from __future__ import annotations

from dataclasses import dataclass

from .core import Source, choose_source


@dataclass(frozen=True)
class InputMenu:
    entries: tuple[Source | None, ...]
    index: int

    @classmethod
    def build(cls, rows: list[Source], preferred: str) -> InputMenu:
        selected = choose_source(rows, preferred)
        if selected is None:
            # An unplugged preferred microphone must not silently select another one.
            return cls((None, *rows), 0)
        return cls(tuple(rows), rows.index(selected))

    @property
    def labels(self) -> list[str]:
        placeholder = "마이크 선택" if len(self.entries) > 1 else "입력 장치 없음"
        return [row.label if row else placeholder for row in self.entries]

    def at(self, index: int) -> Source | None:
        if 0 <= index < len(self.entries):
            return self.entries[index]
        return None


def input_warning(selected: Source | None, available: bool, issue: str = "") -> str:
    if not available:
        return "설치된 모델이 없어요. 설치 프로그램에서 오프라인 모델을 준비하세요."
    if selected and selected.muted:
        return "선택한 마이크가 음소거 상태예요. 다른 마이크를 고르거나 소리 설정에서 해제하세요."
    if not selected and not issue:
        return "마이크를 연결하고 목록에서 선택한 뒤 녹음하세요."
    return issue
