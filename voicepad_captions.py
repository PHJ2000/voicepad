"""Local audio → editable transcript. No live recorder, hotkeys or post-editor."""

from __future__ import annotations

import html
import itertools
import json
import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from voicepad_storage import write_text

VERSION = "voicepad.captions/1"
FORMATS = ("txt", "srt", "vtt", "json")
MAX_BYTES = 16 * 1024 * 1024
MAX_CUES = 50_000
SAMPLE_RATE = 16_000
MAX_MS = 100 * 3_600_000 - 1


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Cue:
    start_ms: int
    end_ms: int
    text: str

    def __post_init__(self):
        if (
            type(self.start_ms) is not int
            or type(self.end_ms) is not int
            or not 0 <= self.start_ms < self.end_ms <= MAX_MS
        ):
            raise ValueError(
                "구간 끝은 시작보다 늦어야 합니다. 최대 99시간까지 지원합니다."
            )
        if not isinstance(self.text, str) or len(self.text) > 10_000:
            raise ValueError("한 구간에 최대 10,000자까지 입력할 수 있습니다.")
        if re.search(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\ud800-\udfff]", self.text):
            raise ValueError("본문에 지원하지 않는 문자가 있습니다.")
        lines = [line.strip() for line in self.text.splitlines() if line.strip()]
        if not lines:
            raise ValueError("빈 구간입니다. 내용을 입력하거나 구간을 삭제하세요.")
        object.__setattr__(self, "text", "\n".join(lines))


def validate(cues: Iterable[Cue]) -> tuple[Cue, ...]:
    cues = tuple(cues)
    if not 0 < len(cues) <= MAX_CUES:
        raise ValueError("자막은 1개 이상 50,000개 이하의 구간으로 구성해야 합니다.")
    if any(a.end_ms > b.start_ms for a, b in itertools.pairwise(cues)):
        raise ValueError("인접한 구간이 겹칩니다. 시작과 끝 시각을 확인하세요.")
    return cues


def timestamp(ms: int, sep: str = ".") -> str:
    seconds, fraction = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}{sep}{fraction:03}"


def parse_time(raw: str) -> int:
    match = re.fullmatch(
        r"(\d{1,2}):([0-5]\d):([0-5]\d)[,.](\d{3})", raw.strip(), re.ASCII
    )
    if not match:
        raise ValueError("시각은 00:01:23.456 형식으로 입력하세요.")
    h, m, s, f = map(int, match.groups())
    return ((h * 60 + m) * 60 + s) * 1000 + f


def split(cue: Cue, index: int) -> tuple[Cue, Cue]:
    if not 0 < index < len(cue.text) or cue.end_ms - cue.start_ms < 2:
        raise ValueError("나눌 위치에 커서를 놓으세요.")
    offset = round((cue.end_ms - cue.start_ms) * index / len(cue.text))
    boundary = min(cue.end_ms - 1, max(cue.start_ms + 1, cue.start_ms + offset))
    return Cue(cue.start_ms, boundary, cue.text[:index]), Cue(
        boundary, cue.end_ms, cue.text[index:]
    )


def render(cues: Iterable[Cue], kind: str) -> str:
    cues = validate(cues)
    if kind == "txt":
        return "".join(f"{c.text}\n" for c in cues)
    if kind == "json":
        data = {"schema": VERSION, "cues": [asdict(c) for c in cues]}
        result = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        if len(result.encode()) > MAX_BYTES:
            raise ValueError(
                "프로젝트가 16 MiB를 초과합니다. 구간을 나누어 저장하세요."
            )
        return result
    if kind not in ("vtt", "srt"):
        raise ValueError("지원하지 않는 내보내기 형식입니다.")
    sep = "." if kind == "vtt" else ","
    blocks = ["WEBVTT"] if kind == "vtt" else []
    for n, c in enumerate(cues, 1):
        clock = f"{timestamp(c.start_ms, sep)} --> {timestamp(c.end_ms, sep)}"
        text = html.escape(c.text, quote=False)
        blocks.append(f"{n}\n{clock}\n{text}")
    return "\n\n".join(blocks) + "\n\n"


def read_project(path: Path) -> tuple[Cue, ...]:
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("16 MiB 이내의 Voicepad 프로젝트를 선택하세요.")
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(doc, dict) or doc.get("schema") != VERSION:
            raise ValueError("Voicepad 자막 프로젝트 버전을 확인하세요.")
        rows = doc["cues"]
        if not isinstance(rows, list) or len(rows) > MAX_CUES:
            raise ValueError("프로젝트의 자막 목록을 확인하세요.")
        return validate(Cue(**row) for row in rows)
    except (
        TypeError,
        KeyError,
        UnicodeError,
        json.JSONDecodeError,
        RecursionError,
    ) as e:
        raise ValueError(
            "프로젝트 파일이 손상되었거나 형식이 올바르지 않습니다."
        ) from e


def export(
    cues: Iterable[Cue],
    kind: str,
    target: Path,
    *,
    source: Path | None = None,
    overwrite=False,
):
    if source and (
        source.resolve() == target.resolve()
        or (source.exists() and target.exists() and target.samefile(source))
    ):
        raise ValueError("원본을 덮어쓸 수 없습니다.")
    if target.suffix.lower() != f".{kind}":
        raise ValueError(f"파일 이름이 .{kind}로 끝나야 합니다.")
    write_text(target, render(cues, kind), overwrite=overwrite)


def _audio_chunks(path: Path, stop: threading.Event, *, chunk_seconds: int = 300):
    """Decode a local stream in bounded pieces. Cut near a pause in the last 4 s."""
    import av
    import numpy as np

    with (
        path.open("rb") as fp,
        av.open(fp, options={"protocol_whitelist": "file"}) as media,
    ):
        if not media.streams.audio:
            raise ValueError("오디오 트랙이 없습니다.")
        track = media.streams.audio[0]
        length = (track.duration or 0) * float(track.time_base or 0) or (
            media.duration or 0
        ) / av.time_base
        resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
        pending = []
        count = 0
        start = 0

        def frames():
            for frame in media.decode(track):
                if stop.is_set():
                    raise Cancelled
                frame.pts = None
                yield from resampler.resample(frame)
            yield from resampler.resample(None)

        for packet in frames():
            values = packet.to_ndarray().reshape(-1)
            pending.append(values)
            count += values.size
            if count < chunk_seconds * SAMPLE_RATE:
                continue
            samples = np.concatenate(pending)
            block = SAMPLE_RATE // 20
            span = min(chunk_seconds // 2, 4) * SAMPLE_RATE
            edge = chunk_seconds * SAMPLE_RATE
            cut = edge
            if span:
                levels = np.abs(samples[edge - span : edge].reshape(-1, block)).mean(
                    axis=1
                )
                cut = edge - span + int(levels.argmin()) * block + block // 2
            yield start, samples[:cut], length
            start += cut
            pending = [samples[cut:].copy()]
            count = pending[0].size
        if count:
            yield start, np.concatenate(pending), length


def transcribe(
    path: Path,
    *,
    model: str = "small",
    language: str = "auto",
    offline: bool = False,
    engine=None,
    stop: threading.Event | None = None,
    progress: Callable[[str, float], None] = lambda _status, _value: None,
) -> tuple[Cue, ...]:
    if not path.is_file() or not path.stat().st_size:
        raise ValueError("읽을 수 있는 오디오 또는 영상 파일을 선택하세요.")
    stop = stop or threading.Event()
    if stop.is_set():
        raise Cancelled
    from faster_whisper import WhisperModel

    from codex_dictation_settings import language_model_arg

    progress("오디오를 읽는 중", 0)
    cues = []
    last = 0
    for start, samples, length in _audio_chunks(path, stop):
        if stop.is_set():
            raise Cancelled
        if engine is None:
            progress(
                "모델 준비 중"
                + (" · 오프라인" if offline else " · 처음에는 다운로드가 필요합니다"),
                0,
            )
            engine = WhisperModel(
                model, device="cpu", compute_type="int8", local_files_only=offline
            )
        if stop.is_set():
            raise Cancelled
        offset = start / SAMPLE_RATE
        end = round(1000 * (start + samples.size) / SAMPLE_RATE)
        progress("음성을 받아쓰는 중", min(99, offset / length * 100) if length else 0)
        segments, _info = engine.transcribe(
            samples,
            language="ja" if language == "ja" else language_model_arg(language),
            vad_filter=True,
            beam_size=3,
            condition_on_previous_text=False,
        )
        for segment in segments:
            if stop.is_set():
                raise Cancelled
            begin = max(last, round((offset + segment.start) * 1000))
            finish = min(end, round((offset + segment.end) * 1000))
            if finish <= begin or not segment.text.strip():
                continue
            cues.append(Cue(begin, finish, segment.text))
            last = finish
            progress(
                f"{len(cues):,}개 구간 · {timestamp(last)}",
                min(99, last / (10 * length)) if length else 0,
            )
            if len(cues) > MAX_CUES:
                raise ValueError("50,000개 구간을 초과했습니다. 파일을 나눠 주세요.")
    if stop.is_set():
        raise Cancelled
    if not cues:
        raise ValueError("음성을 찾지 못했습니다. 파일과 선택한 언어를 확인하세요.")
    progress("전사 완료", 100)
    return validate(cues)
