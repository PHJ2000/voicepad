"""Serial recognizer queue with one disposable draft, no temporary WAV or local port."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path

from .core import ROOT, Clip, Preferences, model_dir


def python_path() -> Path:
    return Path(
        os.environ.get("VOICEPAD_PYTHON") or ROOT / ".venv/bin/python"
    ).absolute()


def worker_env() -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        OMP_NUM_THREADS="4",
        OPENBLAS_NUM_THREADS="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
        VOICEPAD_MODELS=str(model_dir()),
    )
    for key in ("PYTHONPATH", "PYTHONHOME"):
        env.pop(key, None)
    # Load only CUDA libraries installed into this private environment.
    vendor = python_path().parents[1] / "lib"
    libs = sorted(vendor.glob("python*/site-packages/nvidia/*/lib"))
    if libs:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(str(p) for p in libs)
    return env


class WorkerProblem(Exception):
    pass


def close_process(proc):
    if not proc:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    # Closing a buffered pipe can flush pending PCM into a dead GPU worker.
    for stream in (proc.stdin, proc.stdout):
        with suppress(OSError):
            stream.close()


def receive(proc):
    line = proc.stdout.readline(32 * 1024 * 1024)
    if not line or not line.endswith(b"\n"):
        raise WorkerProblem
    data = json.loads(line)
    if not isinstance(data, dict) or data.get("event") in (None, "crash"):
        raise WorkerProblem
    return data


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


class Client:
    def __init__(self, emit: Callable, *, idle_seconds=180):
        self.emit = emit
        self.idle_seconds = idle_seconds
        self.cv = threading.Condition()
        self.queue: deque[Request] = deque()
        self.closing = False
        self.proc = self.current = self.signature = self.status = None
        self.cancelled = -1
        self.thread = threading.Thread(
            target=self._run, name="recognition", daemon=True
        )
        self.thread.start()

    def submit(self, task: Request):
        with self.cv:
            if self.closing or task.token <= self.cancelled:
                return
            # Slow machines must never accumulate out-of-date preview work.
            self.queue = deque(t for t in self.queue if not t.draft and t.op != "warm")
            if task.draft and self.queue:
                return
            self.queue.append(replace(task, prefs=replace(task.prefs)))
            self.cv.notify_all()

    def cancel(self, token):
        with self.cv:
            self.cancelled = max(token, self.cancelled)
            self.queue = deque(t for t in self.queue if t.token > self.cancelled)
            if self.current and self.current.token <= token and self.proc:
                self.proc.kill()
            self.cv.notify_all()

    def close(self):
        with self.cv:
            self.closing = True
            self.queue.clear()
            if self.proc:
                self.proc.kill()
            self.cv.notify_all()
        self.thread.join(timeout=1.5)

    def _retire(self):
        with self.cv:
            old = self.proc
            self.proc = self.signature = self.status = None
        close_process(old)

    def _stale(self, task):
        return self.closing or task.token <= self.cancelled

    def _setup(self, task, cpu_only):
        prefs = task.prefs
        sig = (prefs.profile, prefs.device)
        if self.signature != sig or not self.proc or self.proc.poll() is not None:
            self._retire()
            if self._stale(task):
                return
            self.emit(task, "preparing", {})
            target = "cpu" if cpu_only else prefs.device
            with self.cv:
                if self._stale(task):
                    return
                proc = self.proc = subprocess.Popen(
                    [
                        str(python_path()),
                        "-s",
                        "-u",
                        "-m",
                        "voicepad_linux.worker",
                        prefs.profile,
                        target,
                    ],
                    cwd=ROOT,
                    env=worker_env(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
            data = receive(proc)
            if data.get("event") != "ready":
                raise WorkerProblem
            self.status = data
            self.signature = sig
            self.status["fallback"] = cpu_only and prefs.device == "auto"
        self.emit(task, "ready", self.status)

    def _process(self, task):
        if task.op == "barrier":
            self.emit(task, "barrier", {})
            return
        if not python_path().is_file():
            self.emit(
                task,
                "error",
                {"text": "인식 환경이 없어요. 우분투 설치 프로그램을 실행하세요."},
            )
            return
        if not (model_dir() / task.prefs.profile / "model.bin").is_file():
            self.emit(
                task,
                "error",
                {"text": "선택한 모델을 설치하거나 다른 모델을 선택하세요."},
            )
            return
        for retry_cpu in [False, True] if task.prefs.device == "auto" else [False]:
            if self._stale(task):
                return
            try:
                self._setup(task, retry_cpu)
                if task.op == "warm" or self._stale(task):
                    return
                audio = task.clip.audio if task.clip else b""
                header = {
                    "op": task.op,
                    "language": task.prefs.language,
                    "words": task.prefs.words,
                    "size": len(audio),
                    "draft": task.draft,
                    "path": task.path,
                }
                self.proc.stdin.write(json.dumps(header).encode("ascii") + b"\n")
                if audio:
                    self.proc.stdin.write(audio)
                self.proc.stdin.flush()
                while True:
                    data = receive(self.proc)
                    if self._stale(task):
                        return
                    event = data["event"]
                    if event not in ("complete", "error", "progress"):
                        raise WorkerProblem
                    self.emit(task, event, data)
                    if event != "progress":
                        return
            except (
                OSError,
                WorkerProblem,
                ValueError,
                KeyError,
                subprocess.SubprocessError,
            ):
                self._retire()
        if not self._stale(task):
            self.emit(
                task,
                "error",
                {"text": "인식기를 실행할 수 없어요. 모델 파일과 메모리를 확인하세요."},
            )

    def _run(self):
        try:
            while True:
                with self.cv:
                    if not self.queue and not self.closing:
                        self.cv.wait_for(
                            lambda: self.closing or self.queue,
                            timeout=self.idle_seconds if self.proc else None,
                        )
                    if self.closing:
                        return
                    task = self.current = self.queue.popleft() if self.queue else None
                if task is None:
                    self._retire()
                    self.emit(None, "idle", {})
                    continue
                self._process(task)
                if self._stale(task):
                    self._retire()
                with self.cv:
                    self.current = None
                del task
        finally:
            self._retire()
