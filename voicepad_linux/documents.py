"""Keep the text or original cues selected when the save dialog opened."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from voicepad_captions import Cue, export
from voicepad_storage import write_text


@dataclass(frozen=True)
class SaveRequest:
    kind: str
    source: Path | None
    text: str = ""
    cues: tuple[Cue, ...] = ()

    def write(self, target: Path) -> None:
        if target.suffix.lower() != "." + self.kind:
            raise ValueError(f"파일 이름을 .{self.kind}로 끝내 주세요.")
        if self.kind != "txt":
            export(self.cues, self.kind, target, source=self.source, overwrite=True)
            return
        if self.source and (
            self.source.resolve() == target.resolve()
            or (
                self.source.exists()
                and target.exists()
                and self.source.samefile(target)
            )
        ):
            raise ValueError("원본 파일과 다른 경로를 선택하세요.")
        write_text(target, self.text, overwrite=True)
