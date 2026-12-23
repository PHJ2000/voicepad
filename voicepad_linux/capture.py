"""Use the current PipeWire session only. Capture starts on an explicit gesture."""

from __future__ import annotations

import json
import os
import selectors
import subprocess
import threading
import time
from collections.abc import Callable

from .core import (
    FRAME_BYTES,
    LIMIT,
    RATE,
    Phrases,
    Source,
    choose_source,
    levels,
    parse_sources,
)


class InputProblem(Exception):
    pass


def sources() -> list[Source]:
    try:
        raw = subprocess.check_output(
            ["pw-dump", "--no-colors"], stderr=subprocess.DEVNULL, timeout=3
        )
        return parse_sources(json.loads(raw))
    except (
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        subprocess.SubprocessError,
    ) as error:
        raise InputProblem(
            "PipeWire에 연결할 수 없어요. 소리 설정의 입력 장치를 확인하세요."
        ) from error


def command(source: Source) -> list[str]:
    props = {
        "node.name": "voicepad.record",
        "media.name": "Voicepad",
        "node.dont-reconnect": True,
        "node.dont-fallback": True,
        "stream.capture.sink": False,
    }
    return [
        "pw-record",
        "--raw",
        "--format=s16",
        "--channels=1",
        f"--rate={RATE}",
        "--latency=40ms",
        "--target",
        str(source.serial),
        "--properties",
        json.dumps(props),
        "-",
    ]


class Recorder:
    def __init__(self, source: str, live: bool, emit: Callable, *, boost: bool = False):
        self.source, self.emit = source, emit
        self.phrases = Phrases(live, boost=boost)
        self.stop = threading.Event()
        self.discard = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name="pipewire")
        self.thread.start()

    def finish(self, *, cancel: bool = False):
        if cancel:
            self.discard.set()
        self.stop.set()

    def _run(self):
        proc = None
        try:
            source = choose_source(sources(), self.source)
            if not source:
                raise InputProblem("선택한 마이크가 없어요. 장치 목록을 새로 고치세요.")
            if source.muted:
                raise InputProblem(
                    f"{source.title} 음소거를 해제하거나 다른 마이크를 선택하세요."
                )
            if self.stop.is_set():
                if not self.discard.is_set():
                    self.emit("finished", "stop", 0, 0.0)
                return
            proc = subprocess.Popen(
                command(source),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            reason, samples, peak = self._read(proc)
            if not self.discard.is_set():
                self.emit("finished", reason, samples, peak)
        except InputProblem as error:
            self.emit("input_error", str(error))
        except (OSError, subprocess.SubprocessError):
            self.emit(
                "input_error",
                "녹음을 시작할 수 없어요. PipeWire와 pw-record를 확인하세요.",
            )
        finally:
            if proc is not None:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=0.65)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                proc.stdout.close()

    def _read(self, proc):
        pending = bytearray()
        samples = 0
        peak = 0.0
        reason = "stop"
        last = time.monotonic()
        with selectors.DefaultSelector() as events:
            events.register(proc.stdout, selectors.EVENT_READ)
            while not self.stop.is_set():
                if not events.select(0.035):
                    if time.monotonic() - last > 3:
                        if samples:
                            reason = "disconnected"
                            break
                        raise InputProblem(
                            "마이크에서 응답이 없어요. 연결과 입력 권한을 확인하세요."
                        )
                    continue
                block = os.read(proc.stdout.fileno(), 8192)
                if not block:
                    if not samples:
                        raise InputProblem(
                            "입력 장치가 연결되지 않았어요. 다른 마이크를 선택하세요."
                        )
                    reason = "disconnected"
                    break
                if not samples:
                    self.emit("started")
                last = time.monotonic()
                block = block[: (RATE * LIMIT - samples) * 2]
                pending.extend(block)
                samples += len(block) // 2
                while len(pending) >= FRAME_BYTES:
                    frame = bytes(pending[:FRAME_BYTES])
                    del pending[:FRAME_BYTES]
                    rms, top = levels(frame)
                    peak = max(peak, top)
                    clip = self.phrases.add(frame, rms)
                    if clip:
                        self.emit("audio", clip)
                    if (samples - len(pending) // 2) % (RATE // 25) == 0:
                        self.emit("level", samples / RATE, rms, top)
                if samples >= RATE * LIMIT:
                    reason = "limit"
                    break
        if not self.discard.is_set():
            if len(pending) % 2:
                del pending[-1]
            clip = self.phrases.flush(bytes(pending))
            if clip:
                self.emit("audio", clip)
        return reason, samples, peak
