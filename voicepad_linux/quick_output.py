"""Small, expiring dictation buffer. No clipboard, filesystem or desktop IO."""

from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass

from codex_dictation_commands import (
    COPY_COMMANDS,
    PASTE_COMMANDS,
    PASTE_UNDO_COMMANDS,
    parse_language_switch_text,
    parse_slot_command_text,
)
from codex_dictation_utils import command_key

from .core import OUTPUTS
from .dictionary import correct

LIFETIME = 180
MAX_INPUT = 16384
PREFIX = re.compile(r"^(?:보이스\s*패드|voice\s*pad)[,.:!，]?\s+", re.IGNORECASE)


def describe(info, pending):
    """Report the running bridge, not just an extension registration."""
    keys = info["keys"]
    state = {
        "idle": "대기 중",
        "starting": "마이크 준비 중",
        "recording": "듣는 중",
        "finishing": "인식 중",
    }.get(info["state"], "상태 확인 중")
    lines = [
        f"받아쓰기 · {state} · {OUTPUTS[info['output']]}",
        "전역 단축키 · " + keys.get("toggle", "꺼짐"),
    ]
    if info["terminal"]:
        if info["output"] == "auto":
            lines.append("터미널 한 줄 붙여넣기 준비됨 · Enter는 직접 누르세요.")
        else:
            lines.append(
                "터미널 연결됨 · 자동 입력은 설정에서 ‘커서에 바로 입력’을 선택하세요."
            )
    elif info["panel"]:
        lines.append("GNOME 패널 연결됨 · 터미널 입력 꺼짐")
    elif pending:
        lines.append(
            "터미널 연결 대기 중 · 상단에 마이크가 안 보이면 작업을 저장하고 다시 로그인하세요."
        )
    else:
        lines.append("GNOME 패널 꺼짐 · 터미널 입력 꺼짐")
    if keys and not (info["terminal"] and info["output"] == "auto"):
        lines.append(
            f"터미널에서 직접 넣으려면 {keys['copy']}로 복사한 뒤 Ctrl + Shift + V를 누르세요."
        )
    if info["held"]:
        lines.append("마지막 문장이 메모리에 있어요.")
    return "\n".join(lines)


def safe_line(text):
    # Terminal pastes must not contain return, tab, ANSI escape or directional
    # overrides. Keep ordinary spaces and punctuation including Korean IME text.
    return (
        isinstance(text, str)
        and 0 < len(text) <= MAX_INPUT
        and text.isprintable()
        and not any(unicodedata.category(c) in {"Zl", "Zp", "Cf"} for c in text)
    )


@dataclass(frozen=True)
class Result:
    action: str
    value: str = ""


class KeyGuard:
    """GNOME may launch a shortcut repeatedly while its key is held.

    Only global keyboard launches pass here. Explicit menu and CLI requests
    remain separate gestures. Extend the guard for every repeat, including
    those while a paste is awaiting the modifier keys' release.
    """

    def __init__(self, delay_ms, interval_ms, clock=time.monotonic):
        self.initial = max(0.45, delay_ms / 1000 + 0.24)
        self.interval = max(0.32, interval_ms / 1000 + 0.20)
        self.clock = clock
        self.blocked = {}

    def accept(self, name):
        now = self.clock()
        until = self.blocked.get(name, 0)
        if now < until:
            self.blocked[name] = max(until, now + self.interval)
            return False
        self.blocked[name] = now + self.initial
        return True


class Buffer:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.clear()

    def clear(self):
        self.items = {}
        self.previous = None

    def expire(self):
        now = self.clock()
        for key, (until, _) in list(self.items.items()):
            if until <= now:
                del self.items[key]
        if 0 not in self.items:
            self.previous = None

    def remember(self, text, slot=0):
        if safe_line(text):
            self.expire()
            self.items[slot] = self.clock() + LIFETIME, text
            return True
        return False

    def read(self, slot=0):
        self.expire()
        return self.items.get(slot, (0, ""))[1]

    def take(self, text, prefs):
        text = text.strip()
        if prefs.spoken and PREFIX.match(text):
            cmd = PREFIX.sub("", text, count=1)
            lang = parse_language_switch_text(cmd)
            if lang:
                return Result("language", lang)
            key = command_key(cmd)
            if key in PASTE_UNDO_COMMANDS:
                return Result("discard")
            if key in COPY_COMMANDS:
                return Result("copy", self.read())
            if key in PASTE_COMMANDS:
                return Result("auto", self.read())
            slot = parse_slot_command_text(cmd)
            if slot and slot[0] == "copy":
                return Result(
                    "stored" if self.remember(self.read(), slot[1]) else "empty",
                    str(slot[1]),
                )
            if slot and slot[0] == "paste":
                return Result("auto", self.read(slot[1]))
            return Result("unknown")
        if prefs.corrections_enabled:
            text, _ = correct(text, prefs.corrections)
        if not self.remember(text):
            return Result("unsafe")
        return Result(prefs.output, text)
