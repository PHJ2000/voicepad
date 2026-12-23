"""Run real pipe failures in short-lived test workers with no audio dependencies."""

import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from voicepad_linux import client
from voicepad_linux.core import Clip, Preferences
from voicepad_linux.protocol import Request


READY = """
import time, json, sys
print(json.dumps(dict(event='ready', profile='turbo', device=device, precision='test')), flush=True)
"""
COMPLETE = """
job = json.loads(sys.stdin.buffer.readline())
sys.stdin.buffer.read(job["size"])
print(json.dumps(dict(event='complete', text='완료')), flush=True)
"""
STALL = "import time; time.sleep(30)"


class WorkerStallTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "turbo").mkdir()
        (folder / "turbo/model.bin").touch()
        self.scripts = []
        self.workers = []
        self.events = []
        self.done = threading.Event()
        popen = subprocess.Popen

        def spawn(cmd, **kwargs):
            self.assertTrue(self.scripts)
            device = "cuda" if cmd[-1] == "auto" else "cpu"
            code = f"device={device!r}\n" + self.scripts.pop(0)
            proc = popen([sys.executable, "-I", "-u", "-c", code], **kwargs)
            self.workers.append(proc)
            return proc

        self.enterContext(patch.object(client, "model_dir", return_value=folder))
        self.enterContext(
            patch.object(client, "python_path", return_value=Path(sys.executable))
        )
        self.enterContext(patch.object(client.subprocess, "Popen", side_effect=spawn))
        self.enterContext(
            patch.multiple(
                client, LOAD_SECONDS=0.6, VOICE_SECONDS=0.35, FILE_SECONDS=0.35
            )
        )
        self.reader = client.Client(self.emit)
        self.addCleanup(self.reader.close)

    def emit(self, job, event, data):
        self.events.append((event, data))
        if event in ("complete", "error"):
            self.done.set()

    def request(self, job):
        self.done.clear()
        self.events.clear()
        self.reader.submit(job)
        self.assertTrue(self.done.wait(6))
        return self.events[-1]

    def test_stalled_load_is_reaped_and_next_recording_can_run(self):
        self.scripts.extend([STALL, READY + COMPLETE])
        prefs = Preferences(device="cpu")
        event, data = self.request(Request(1, prefs, "warm"))
        self.assertEqual(event, "error")
        self.assertIn("응답", data["text"])
        self.assertIsNotNone(self.workers[0].poll())
        self.assertEqual(
            self.request(Request(2, prefs, "pcm", Clip(0, b"01")))[0], "complete"
        )

    def test_blocked_input_pipe_retries_on_cpu_once(self):
        self.scripts.extend([READY + STALL, READY + COMPLETE])
        event, data = self.request(
            Request(1, Preferences(), "pcm", Clip(0, b"01" * 380000))
        )
        self.assertEqual(event, "complete")
        self.assertEqual(data["text"], "완료")
        self.assertEqual(len(self.workers), 2)
        self.assertIsNotNone(self.workers[0].poll())
        self.assertEqual(
            [d["fallback"] for e, d in self.events if e == "ready"], [False, True]
        )
        self.assertEqual(sum(e == "complete" for e, d in self.events), 1)

    def test_file_progress_moves_idle_deadline_forward(self):
        self.scripts.append(
            READY
            + """
sys.stdin.buffer.readline()
for i in range(6):
    time.sleep(.10)
    print(json.dumps(dict(event='progress',text='test',percent=i)),flush=True)
print(json.dumps(dict(event='complete',cues=[],latency=.6)),flush=True)
"""
        )
        job = Request(1, Preferences(device="cpu"), "file", path="fake.wav")
        self.assertEqual(self.request(job)[0], "complete")
        self.assertEqual(sum(e == "progress" for e, d in self.events), 6)
        self.assertFalse(any(t.name == "worker-timeout" for t in threading.enumerate()))

    def test_silent_cpu_does_not_repeat_failed_job(self):
        self.scripts.append("device='cpu'\n" + READY + STALL)
        job = Request(1, Preferences(), "pcm", Clip(0, b"01"))
        event, data = self.request(job)
        self.assertEqual(event, "error")
        self.assertIn("응답", data["text"])
        self.assertEqual(len(self.workers), 1)
        self.assertIsNotNone(self.workers[0].poll())
