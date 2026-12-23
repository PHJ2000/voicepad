"""Exercise real queue ordering without a model, microphone or graphical display."""

import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from voicepad_linux.client import Client
from voicepad_linux.core import Clip, Preferences
from voicepad_linux.protocol import Request, read_request


def clip(draft=False, marker=b"01"):
    return Request(1, Preferences(), "pcm", Clip(0, marker, draft))


class RecognitionQueue(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "turbo").mkdir()
        (root / "turbo/model.bin").touch()
        self.proc = Mock()
        self.proc.poll.return_value = 0
        self.proc.stdin = io.BytesIO()
        self.proc.stdout = io.BytesIO()
        for name, value in (
            ("model_dir", root),
            ("python_path", root / "turbo/model.bin"),
        ):
            p = patch("voicepad_linux.client." + name, return_value=value)
            p.start()
            self.addCleanup(p.stop)

        self.waiting = threading.Event()
        self.resume = threading.Event()
        self.done = threading.Event()
        self.replies = []

        def emit(task, event, data):
            if event == "barrier":
                self.done.set()
            elif event == "complete":
                self.replies.append((task.draft, data["text"]))

        self.client = Client(emit)
        self.addCleanup(self.client.close)
        self.addCleanup(self.resume.set)
        self.client.proc = self.proc

    def process(self, first, queue, *, after_send=False):
        def block():
            self.waiting.set()
            self.resume.wait(4)

        def prepare(task, _fallback):
            if not after_send:
                block()

        def result(_pipe, _op):
            if after_send:
                block()
            return {"event": "complete", "text": "인식"}

        with (
            patch.object(self.client, "_setup", side_effect=prepare),
            patch("voicepad_linux.client.receive_result", side_effect=result),
        ):
            self.client.submit(first)
            self.assertTrue(self.waiting.wait(4))
            for job in queue:
                self.client.submit(job)
            self.resume.set()
            self.assertTrue(self.done.wait(4))
        self.proc.stdin.seek(0)
        packets = iter(lambda: read_request(self.proc.stdin), None)
        return [(packet["draft"], pcm) for packet, pcm in packets]

    def test_queued_final_supersedes_preview_during_model_load(self):
        jobs = [clip(), Request(1, Preferences(), "barrier")]
        self.assertEqual(self.process(clip(True), jobs), [(False, b"01")])
        self.assertEqual(self.replies, [(False, "인식")])

    def test_earlier_finals_must_finish_in_order(self):
        jobs = [clip(False, b"02"), Request(1, Preferences(), "barrier")]
        self.assertEqual(self.process(clip(), jobs), [(False, b"01"), (False, b"02")])
        self.assertEqual(len(self.replies), 2)

    def test_inflight_preview_is_drained_and_suppressed(self):
        jobs = [clip(), Request(1, Preferences(), "barrier")]
        self.assertEqual(
            self.process(clip(True), jobs, after_send=True),
            [(True, b"01"), (False, b"01")],
        )
        self.assertEqual(self.replies, [(False, "인식")])
