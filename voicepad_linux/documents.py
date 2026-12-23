"""Keep the text or original cues selected when the save dialog opened."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from voicepad_captions import Cue, export
from voicepad_storage import same_source, write_text


@dataclass(frozen=True)
class SaveRequest:
    kind: str
    source: Path | None
    text: str = ""
    cues: tuple[Cue, ...] = ()

    def write(self, target: Path) -> None:
        if self.kind != "txt":
            export(self.cues, self.kind, target, source=self.source, overwrite=True)
            return
        if target.suffix.lower() != ".txt":
            raise ValueError("파일 이름을 .txt로 끝내 주세요.")
        if same_source(self.source, target):
            raise ValueError("원본 파일과 다른 경로를 선택하세요.")
        write_text(target, self.text, overwrite=True)
