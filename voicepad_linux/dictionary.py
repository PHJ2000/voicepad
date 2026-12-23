"""Literal, opt-in spelling rules for the completed microphone transcript."""

from __future__ import annotations

import re
from unicodedata import normalize

Rules = tuple[tuple[str, str], ...]
MAX_RULES = 80
MAX_CHARS = 64

# Keep attached common particles, but do not match inside a longer word, address
# or path. The text of each user rule is always escaped. No recursive expansion.
_PARTICLES = (
    "으로부터",
    "으로는",
    "에서는",
    "에서도",
    "에게서",
    "으로",
    "에서",
    "에게",
    "까지",
    "부터",
    "처럼",
    "보다",
    "하고",
    "이라도",
    "이나",
    "이랑",
    "라고",
    "은",
    "는",
    "이",
    "가",
    "을",
    "를",
    "로",
    "에",
    "와",
    "과",
    "도",
    "만",
    "의",
    "랑",
)
_START = r"(?<![\w@./\\+#:-])"
_END = r"(?=(?:" + "|".join(_PARTICLES) + r")?(?![\w@/\\+#-]|\.\w|://))"


def entry(heard: str, written: str) -> tuple[str, str]:
    if not isinstance(heard, str) or not isinstance(written, str):
        raise TypeError("글자로 입력하세요.")
    heard, written = (normalize("NFC", item.strip()) for item in (heard, written))
    for item in (heard, written):
        if not item or not item.isprintable() or len(item) > MAX_CHARS:
            raise ValueError(f"각 칸에 한 줄로 1~{MAX_CHARS}자를 입력하세요.")
    if not any(c.isalnum() for c in heard):
        raise ValueError("인식된 말에는 글자나 숫자가 필요해요.")
    if heard == written:
        raise ValueError("바꿀 표기를 다르게 입력하세요.")
    return heard, written


def read_rules(value) -> Rules:
    if not isinstance(value, (list, tuple)) or len(value) > MAX_RULES:
        return ()
    names = {}
    for pair in value:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            return ()
        try:
            heard, written = entry(*pair)
        except (ValueError, TypeError):
            return ()
        if heard in names:
            return ()
        names[heard] = written
    return tuple(names.items())


def revised(rules: Rules, heard: str, written: str, *, editing=None) -> Rules:
    new = entry(heard, written)
    if any(key == new[0] and key != editing for key, _ in rules):
        raise ValueError("이미 등록한 말이에요. 아래 목록에서 해당 항목을 선택하세요.")
    if editing is not None:
        return tuple(new if key == editing else (key, word) for key, word in rules)
    if len(rules) >= MAX_RULES:
        raise ValueError(f"최대 {MAX_RULES}개까지 등록할 수 있어요.")
    return rules + (new,)


def correct(text: str, rules: Rules) -> tuple[str, int]:
    if not rules:
        return text, 0
    names = dict(rules)
    choices = "|".join(re.escape(key) for key in sorted(names, key=len, reverse=True))
    pattern = _START + "(?:" + choices + ")" + _END
    return re.subn(pattern, lambda match: names[match[0]], text)
