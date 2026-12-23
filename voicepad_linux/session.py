"""Order capture, preview and recognition events on the GUI thread."""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

from .capture import Recorder
from .client import Client
from .core import BOOST_FLOOR, BOOST_LIMIT, RATE, Preferences, installed_models
from .protocol import Request


class Session:
    def __init__(self, prefs: Preferences, dispatch, notify):
        self.prefs = prefs
        self.dispatch = dispatch
        self.notify = notify
        self.state = "idle"
        self.token = 0
        self.recorder = None
        self.client = Client(lambda *a: dispatch(self._result, *a))
        self.pieces = []
        self.remote = False
        self.captured = 0
        self.ended = 0.0
        self.reason = ""
        self.closed = False

    def _state(self, new):
        self.state = new
        self.notify("state", new)

    def warm(self):
        if (
            not self.closed
            and self.state == "idle"
            and self.prefs.profile in installed_models()
        ):
            self.token += 1
            self.client.submit(Request(self.token, self.prefs, "warm"))

    def _begin(self, remote):
        if self.state != "idle" or self.closed:
            return False
        if self.prefs.profile not in installed_models():
            self.notify(
                "error",
                "설치된 모델이 없어요. 우분투 설치 프로그램에서 모델을 준비하세요.",
            )
            return False
        self.remote = remote
        self.token += 1
        self.pieces.clear()
        self.captured = 0
        self.reason = ""
        self.active = replace(self.prefs)
        return True

    def toggle(self, remote=False, selected=""):
        if self.state in ("starting", "recording"):
            self.ended = time.monotonic()
            self._state("finishing")
            self.recorder.finish()
        elif self._begin(remote):
            token = self.token
            self._state("starting")
            self.client.submit(Request(token, self.active, "warm"))
            self.recorder = Recorder(
                selected or self.active.source,
                self.active.live,
                lambda *args: self.dispatch(self._capture, token, *args),
                boost=self.active.boost,
            )

    def file(self, path: Path):
        if self._begin(False):
            self._state("file")
            self.client.submit(Request(self.token, self.active, "file", path=str(path)))

    def cancel(self):
        self.client.cancel(self.token)
        self.token += 1
        if self.recorder:
            self.recorder.finish(cancel=True)
            self.recorder = None
        self.pieces.clear()
        if self.state != "idle":
            self._state("idle")
        self.remote = False

    def _interrupt(self, message):
        # Final chunks have no other owner. Snapshot before invalidating this take.
        text = " ".join(self.pieces).strip()
        self.cancel()
        if text:
            self.notify("recovered", text, message)
        else:
            self.notify("error", message)

    def close(self):
        self.closed = True
        self.cancel()
        self.client.close()

    def _capture(self, token, kind, *args):
        if self.closed or token != self.token or self.recorder is None:
            return
        if kind == "started" and self.state == "starting":
            self._state("recording")
        elif kind == "level" and self.state == "recording":
            self.notify(kind, *args)
        elif kind == "input_error":
            self._interrupt(args[0])
        elif kind == "audio":
            clip = args[0]
            if not clip.draft or self.state == "recording":
                self.client.submit(Request(token, self.active, "pcm", clip=clip))
        elif kind == "finished":
            self.reason, self.captured, self.peak = args
            if self.state != "finishing":
                self.ended = time.monotonic()
                self._state("finishing")
            self.recorder = None
            self.client.submit(Request(token, self.active, "barrier"))

    def _result(self, job, event, data):
        if self.closed:
            return
        if event == "idle":
            self.notify("engine", "idle", {})
            return
        if job.token != self.token:
            return
        if event in ("preparing", "ready"):
            self.notify("engine", event, data)
        elif event == "progress":
            self.notify("progress", data)
        elif event == "error":
            if job.draft:
                return
            if job.op == "warm":
                self.notify("engine", "failed", {})
            self._interrupt(data["text"])
        elif event == "complete" and job.op == "file":
            self._complete()
            self.notify("file", data["cues"], Path(job.path), data["latency"])
        elif event == "complete":
            if not job.draft and data["text"]:
                self.pieces.append(data["text"])
            if self.state == "recording":
                text = " ".join(self.pieces + ([data["text"]] if job.draft else []))
                self.notify("draft", text)
        elif event == "barrier" and self.state == "finishing" and self.recorder is None:
            self._finish_recording()

    def _complete(self):
        # Retire the job before notifying GTK. A repeated callback with the same
        # token must not affect this editor, even before the next take starts.
        self.token += 1
        self.remote = False
        self._state("idle")

    def _finish_recording(self):
        elapsed = time.monotonic() - self.ended
        text = " ".join(self.pieces).strip()
        self.pieces.clear()
        reason = self.reason
        duration = self.captured / RATE
        auto_copy = self.active.auto_copy and reason == "stop"
        error = "" if text else self._empty_message()
        self._complete()
        if error:
            self.notify("error", error)
        else:
            self.notify("text", text, duration, elapsed, reason, auto_copy)

    def _empty_message(self):
        if self.captured < RATE // 4:
            return "녹음이 너무 짧아요. F8로 시작하고 다 말한 뒤 다시 눌러 주세요."
        if self.reason == "disconnected":
            return "마이크 연결이 끊겼어요. 장치를 확인하세요."
        if BOOST_FLOOR <= self.peak < BOOST_LIMIT and not self.active.boost:
            return (
                "입력음이 작아요. 설정에서 ‘작은 목소리 보정’을 켜고 다시 말해 보세요."
            )
        if self.peak < 0.002:
            return "입력음이 작아요. 마이크와 음소거 상태를 확인하세요."
        return "말소리를 찾지 못했어요. 입력 장치와 언어를 확인하세요."
