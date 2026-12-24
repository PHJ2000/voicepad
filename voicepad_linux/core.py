"""Small data types shared by the GNOME app, PipeWire capture and the ASR worker."""

from __future__ import annotations

import json
import math
import os
import sys
from array import array
from dataclasses import asdict, dataclass, field
from pathlib import Path

from voicepad_storage import write_text

from .dictionary import Rules, read_rules

ROOT = Path(__file__).resolve().parent.parent
RATE = 16_000
FRAME_MS = 20
FRAME_BYTES = RATE * FRAME_MS // 1000 * 2
LIMIT = 600
BOOST_LIMIT = 0.004
BOOST_FLOOR = 8 / 32768  # Signed 16-bit peak, well above digital silence.
LANGUAGES = {"ko": "한국어", "auto": "자동 감지", "en": "English", "ja": "日本語"}
PROFILES = {
    "turbo": "균형 · Turbo",
    "small": "가볍게 · Small",
    "large-v3": "정밀 · Large",
}
DEVICES = {"auto": "자동 선택", "cpu": "CPU 전용"}
BETA = os.environ.get("VOICEPAD_BETA") == "1"
PREVIEW = BETA or os.environ.get("VOICEPAD_PREVIEW") == "1"
APP_ID = "io.github.PHJ2000.Voicepad" + (
    ".Beta" if BETA else ".Preview" if PREVIEW else ""
)
OUTPUTS = {
    "auto": "커서에 바로 입력",
    "copy": "클립보드에만 복사",
    "hold": "마지막 결과만 보관",
}
SHORTCUT = "<Control><Alt>v"
KEY_LABEL = "Ctrl + Alt + V"


def config_file() -> Path:
    base = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    return (
        base
        / "voicepad"
        / ("beta.json" if BETA else "preview.json" if PREVIEW else "ubuntu.json")
    )


def installation() -> Path:
    base = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
    return base / "voicepad"


def model_dir() -> Path:
    custom = os.environ.get("VOICEPAD_MODELS")
    if custom:
        return Path(custom).absolute()
    return installation() / "models"


def installed_models() -> list[str]:
    return [
        key
        for key in PROFILES
        if all(
            (model_dir() / key / file).is_file()
            for file in ("config.json", "tokenizer.json", "model.bin")
        )
    ]


@dataclass
class Preferences:
    language: str = "ko"
    profile: str = "turbo"
    device: str = "auto"
    source: str = ""
    auto_copy: bool = False
    live: bool = True
    keep_draft: bool = False
    words: str = ""
    corrections_enabled: bool = True
    corrections: Rules = field(default=(), repr=False)
    boost: bool = False
    output: str = "auto"
    spoken: bool = False
    replace_selection: bool = False
    terminal: bool = False
    separate: bool = True
    single_line: bool = False

    @classmethod
    def load(cls) -> Preferences:
        prefs = cls()
        try:
            raw = json.loads(config_file().read_text(encoding="utf-8"))
        except (ValueError, OSError, RecursionError):
            return prefs
        if not isinstance(raw, dict):
            return prefs
        for key, choices in (
            ("output", OUTPUTS),
            ("language", LANGUAGES),
            ("profile", PROFILES),
            ("device", DEVICES),
        ):
            value = raw.get(key)
            if isinstance(value, str) and value in choices:
                setattr(prefs, key, value)
        for key in (
            "live",
            "auto_copy",
            "corrections_enabled",
            "keep_draft",
            "boost",
            "spoken",
            "terminal",
            "separate",
            "single_line",
            "replace_selection",
        ):
            if isinstance(raw.get(key), bool):
                setattr(prefs, key, raw[key])
        for key, limit in (("source", 512), ("words", 180)):
            value = raw.get(key)
            if isinstance(value, str) and value.isprintable() and len(value) <= limit:
                setattr(prefs, key, value.strip())
        prefs.corrections = read_rules(raw.get("corrections"))
        return prefs

    def save(self) -> None:
        path = config_file()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_text(
            path,
            json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n",
            overwrite=True,
        )


@dataclass(frozen=True)
class Source:
    name: str
    title: str
    serial: int
    muted: bool
    default: bool

    @property
    def label(self) -> str:
        return (
            self.title
            + (" · 기본" if self.default else "")
            + (" · 음소거" if self.muted else "")
        )


def parse_sources(dump: list) -> list[Source]:
    default = ""
    rows = []
    for obj in dump:
        if obj.get("type", "").endswith(":Metadata"):
            for item in obj.get("metadata", []):
                value = item.get("value")
                if item.get("key") == "default.audio.source" and isinstance(
                    value, dict
                ):
                    default = value.get("name", "")
        info = obj.get("info") or {}
        props = info.get("props", {})
        if props.get("media.class") not in ("Audio/Source", "Audio/Source/Virtual"):
            continue
        number = props.get("object.serial")
        name = props.get("node.name")
        if not name or not isinstance(number, int) or number < 1:
            continue
        controls = info.get("params", {}).get("Props", [])
        muted = any(c.get("mute") or c.get("softMute") for c in controls)
        title = props.get("node.description") or props.get("node.nick") or name
        rows.append((name, title, number, muted))
    return sorted(
        (Source(*row, row[0] == default) for row in rows),
        key=lambda s: (not s.default, s.title),
    )


def choose_source(sources: list[Source], preferred: str) -> Source | None:
    # Do not fall through to another physical device on unplug or mute.
    if preferred:
        return next((s for s in sources if s.name == preferred), None)
    return next((s for s in sources if s.default), None)


def levels(frame: bytes) -> tuple[float, float]:
    """RMS and peak level of a 20 ms block of signed 16 bit little-endian PCM."""
    data = array("h", frame)
    if sys.byteorder != "little":
        data.byteswap()
    if not data:
        return 0.0, 0.0
    return math.sqrt(sum(x * x for x in data) / len(data)) / 32768, max(
        abs(min(data)), abs(max(data))
    ) / 32768


@dataclass(frozen=True)
class Clip:
    start: int  # sample offset, never a clock estimate
    audio: bytes
    draft: bool = False

    @property
    def end(self) -> int:
        return self.start + len(self.audio) // 2


class Phrases:
    """Retain every sample exactly once in committed chunks. Drafts never commit."""

    def __init__(self, live: bool = True, *, boost: bool = False):
        self.live = live
        # The worker adjusts whole clips after capture. A fixed floor would
        # cut quiet speech mid-word every four seconds and suppress previews.
        self.silence_floor = BOOST_FLOOR / 8 if boost else 0.0015
        self.preview_floor = BOOST_FLOOR / 2 if boost else 0.002
        self.data = bytearray()
        self.scores: list[float] = []
        self.offset = 0
        self.quiet = 0
        self.noise = 0.001
        self.peak = 0.0
        self.last_preview = 0

    def _take(self, size: int) -> Clip:
        clip = Clip(self.offset, bytes(self.data[:size]))
        del self.data[:size]
        del self.scores[: size // FRAME_BYTES]
        self.offset = clip.end
        self.quiet = self.last_preview = 0
        return clip

    def add(self, frame: bytes, rms: float) -> Clip | None:
        if len(frame) != FRAME_BYTES:
            raise ValueError("잘못된 녹음 단위입니다.")
        self.data.extend(frame)
        self.scores.append(rms)
        count = len(self.scores)
        self.peak = max(self.peak * 0.994, rms)
        self.noise = min(0.008, self.noise * 0.985 + min(self.noise * 2, rms) * 0.015)
        gate = max(self.silence_floor, min(self.noise * 1.8, self.peak * 0.12))
        self.quiet = self.quiet + 1 if rms < gate else 0
        if count >= 200 and self.quiet >= 33:
            return self._take(len(self.data))
        if count >= 1250:
            # An unbroken speech run still needs a boundary below Whisper's 30s window.
            cut = min(
                range(count - 140, count - 8),
                key=lambda i: sum(self.scores[i - 3 : i + 3]),
            )
            return self._take(cut * FRAME_BYTES)
        if (
            self.live
            and count - self.last_preview >= 140
            and self.peak > self.preview_floor
        ):
            self.last_preview = count
            return Clip(self.offset, bytes(self.data), True)
        return None

    def flush(self, tail: bytes = b"") -> Clip | None:
        if len(tail) % 2:
            raise ValueError("녹음 데이터가 잘렸습니다.")
        self.data.extend(tail)
        return self._take(len(self.data)) if self.data else None
