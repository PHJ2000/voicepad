"""Local recognizer pipe. One JSON line followed by the exact number of PCM bytes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import BinaryIO

from .core import RATE, Clip, Preferences

HEADER_LIMIT = 32_768
REPLY_LIMIT = 32 * 1024 * 1024
PCM_LIMIT = RATE * 30 * 2  # 30 seconds of signed 16-bit mono samples


class WorkerProblem(Exception):
    """An interrupted or invalid message, without user data in the error."""


@dataclass
class Request:
    token: int
    prefs: Preferences
    op: str
    clip: Clip | None = None
    path: str = ""

    @property
    def draft(self):
        return bool(self.clip and self.clip.draft)

    def send(self, pipe: BinaryIO) -> None:
        audio = self.clip.audio if self.clip else b""
        header = {
            "op": self.op,
            "language": self.prefs.language,
            "words": self.prefs.words,
            "size": len(audio),
            "draft": self.draft,
            "boost": self.op == "pcm" and self.prefs.boost,
            "path": self.path,
        }
        validate_header(header)
        line = json.dumps(header).encode("ascii") + b"\n"
        if len(line) > HEADER_LIMIT:
            raise WorkerProblem
        pipe.write(line)
        if audio:
            pipe.write(audio)
        pipe.flush()


def validate_header(header: dict) -> None:
    size = header.get("size")
    if (
        header.get("op") not in ("pcm", "file")
        or type(size) is not int
        or not 0 <= size <= PCM_LIMIT
        or size % 2
        or (header["op"] == "file" and size)
        or not isinstance(header.get("language"), str)
        or not isinstance(header.get("words"), str)
        or not isinstance(header.get("path"), str)
        or not isinstance(header.get("draft"), bool)
        or not isinstance(header.get("boost", False), bool)
    ):
        raise WorkerProblem


def _decode(line: bytes) -> dict:
    if not line.endswith(b"\n"):
        raise WorkerProblem
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):
        raise WorkerProblem from None
    if not isinstance(data, dict):
        raise WorkerProblem
    return data


def read_request(pipe: BinaryIO) -> tuple[dict, bytes] | None:
    line = pipe.readline(HEADER_LIMIT)
    if not line:
        return None
    job = _decode(line)
    validate_header(job)
    audio = pipe.read(job["size"]) if job["size"] else b""
    if len(audio) != job["size"]:
        raise WorkerProblem
    return job, audio


def receive_ready(pipe: BinaryIO, profile: str) -> dict:
    data = _decode(pipe.readline(REPLY_LIMIT))
    if (
        data.get("event") != "ready"
        or data.get("profile") != profile
        or data.get("device") not in ("cuda", "cpu")
        or not isinstance(data.get("precision"), str)
    ):
        raise WorkerProblem
    return data


def receive_result(pipe: BinaryIO, op: str) -> dict:
    data = _decode(pipe.readline(REPLY_LIMIT))
    event = data.get("event")
    if event == "complete" and op == "file":
        if not isinstance(data.get("cues"), list) or type(data.get("latency")) not in (
            float,
            int,
        ):
            raise WorkerProblem
        for cue in data["cues"]:
            if not isinstance(cue, dict) or cue.keys() != {
                "start_ms",
                "end_ms",
                "text",
            }:
                raise WorkerProblem
    elif event in ("progress", "error", "complete"):
        if not isinstance(data.get("text"), str):
            raise WorkerProblem
        if event == "progress" and type(data.get("percent")) not in (int, float):
            raise WorkerProblem
    else:
        raise WorkerProblem
    return data
