"""Serial recognizer queue with one disposable draft, no temporary WAV or local port."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path

from .core import PREVIEW, ROOT, installation, model_dir
from .protocol import Request, WorkerProblem, receive_ready, receive_result


LOAD_SECONDS = 180
VOICE_SECONDS = 120
FILE_SECONDS = 300


@contextmanager
def watch_worker(proc, seconds):
    """Bound blocked writes as well as reads. Progress extends a file job."""
    stopped = threading.Event()
    deadline = time.monotonic() + seconds
    expired = False

    def progress():
        nonlocal deadline
        deadline = time.monotonic() + seconds

    def watch():
        nonlocal expired
        while not stopped.wait(max(0, deadline - time.monotonic())):
            if time.monotonic() >= deadline:
                expired = True
                with suppress(OSError):
                    proc.kill()
                return

    watcher = threading.Thread(target=watch, name="worker-timeout", daemon=True)
    watcher.start()
    try:
        yield progress
    finally:
        stopped.set()
        # A timer from a previous clip must never kill the next one.
        watcher.join()
        if expired:
            raise TimeoutError from None


def python_path() -> Path:
    base = installation() if PREVIEW else ROOT
    return Path(
        os.environ.get("VOICEPAD_PYTHON") or base / ".venv/bin/python"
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

    def _superseded(self, task):
        # The preview may have already left the queue when a newer clip arrives.
        # Never interrupt a final clip, and never hold the lock during model I/O.
        with self.cv:
            return self._stale(task) or (task.draft and bool(self.queue))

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
            with watch_worker(proc, LOAD_SECONDS):
                self.status = receive_ready(proc.stdout, prefs.profile)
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
        timed_out = False
        for retry_cpu in [False, True] if task.prefs.device == "auto" else [False]:
            if self._superseded(task):
                return
            try:
                self._setup(task, retry_cpu)
                if task.op == "warm" or self._superseded(task):
                    return
                seconds = FILE_SECONDS if task.op == "file" else VOICE_SECONDS
                with watch_worker(self.proc, seconds) as progress:
                    task.send(self.proc.stdin)
                    while True:
                        data = receive_result(self.proc.stdout, task.op)
                        if data["event"] != "progress":
                            break
                        if task.op != "file":
                            raise WorkerProblem
                        progress()
                        if not self._stale(task):
                            self.emit(task, "progress", data)
                # Drain superseded previews and emit a final result only once.
                if not self._superseded(task):
                    self.emit(task, data["event"], data)
                return
            except (
                OSError,
                WorkerProblem,
                ValueError,
                KeyError,
                subprocess.SubprocessError,
            ) as exc:
                timed_out |= isinstance(exc, TimeoutError)
                already_cpu = self.status and self.status["device"] == "cpu"
                self._retire()
                if already_cpu:
                    break
        if not self._stale(task):
            self.emit(
                task,
                "error",
                {
                    "text": "인식기가 응답하지 않아요. 다시 시도하거나 더 작은 모델을 선택하세요."
                    if timed_out
                    else "인식기를 실행할 수 없어요. 모델 파일과 메모리를 확인하세요."
                },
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
