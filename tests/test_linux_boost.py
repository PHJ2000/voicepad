"""Quiet microphone regression checks. No hardware or model needed."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from voicepad_linux.core import FRAME_BYTES, RATE, Clip, Phrases, Preferences, levels
from voicepad_linux.protocol import Request, WorkerProblem, read_request
from voicepad_linux.session import Session
from voicepad_linux.worker import dictate


def tone(peak, seconds=1):
    t = np.arange(RATE * seconds) / RATE
    return np.rint(peak * np.sin(2 * np.pi * 250 * t)).astype("<i2").tobytes()


class BoostTests(unittest.TestCase):
    def test_legacy_settings_and_non_boolean_flags_keep_boost_off(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "prefs.json"
            with patch("voicepad_linux.core.config_file", return_value=path):
                for raw in ({}, {"boost": "true"}, {"boost": 1}):
                    path.write_text(json.dumps(raw))
                    self.assertFalse(Preferences.load().boost)
                Preferences(boost=True).save()
                self.assertTrue(Preferences.load().boost)

    def test_microphone_only_flag_survives_both_kinds_of_clip(self):
        for draft in (True, False):
            prefs = Preferences(boost=True)
            pipe = io.BytesIO()
            audio = tone(20)
            Request(1, prefs, "pcm", Clip(0, audio, draft)).send(pipe)
            Request(1, prefs, "file", path="test.wav").send(pipe)
            pipe.seek(0)
            header, received = read_request(pipe)
            self.assertIs(header["boost"], True)
            self.assertIs(header["draft"], draft)
            self.assertEqual(received, audio)
            self.assertIs(read_request(pipe)[0]["boost"], False)

    def test_old_workers_and_invalid_headers(self):
        pipe = io.BytesIO()
        Request(2, Preferences(), "pcm").send(pipe)
        header = json.loads(pipe.getvalue())
        del header["boost"]

        def receive():
            return read_request(io.BytesIO(json.dumps(header).encode() + b"\n"))

        self.assertEqual(receive(), (header, b""))
        for header["boost"] in ("false", 0, {}, None):
            with self.assertRaises(WorkerProblem):
                receive()

    def test_settings_for_capture_and_recognition_are_frozen_together(self):
        with (
            patch("voicepad_linux.session.installed_models", return_value=["turbo"]),
            patch("voicepad_linux.session.Client") as client,
            patch("voicepad_linux.session.Recorder") as recorder,
        ):
            prefs = Preferences(boost=True)
            session = Session(prefs, lambda cb, *args: cb(*args), Mock())
            session.toggle()
            prefs.boost = False
            self.assertIs(recorder.call_args.kwargs["boost"], True)
            cb = recorder.call_args.args[2]
            cb("started")
            cb("audio", Clip(0, tone(18)))
            self.assertTrue(client.return_value.submit.call_args.args[0].prefs.boost)
            session.close()

    def test_quiet_voice_can_preview_and_split_after_a_real_pause(self):
        cutter = Phrases(boost=True)
        data = tone(17, 6) + bytes(40 * FRAME_BYTES)
        previews, committed = [], []
        for pos in range(0, len(data), FRAME_BYTES):
            frame = data[pos : pos + FRAME_BYTES]
            clip = cutter.add(frame, levels(frame)[0])
            if clip:
                (previews if clip.draft else committed).append(clip)
        self.assertEqual(len(previews), 2)
        self.assertEqual(len(committed), 1)
        self.assertGreaterEqual(committed[0].end, 6 * RATE)
        tail = cutter.flush()
        self.assertEqual(committed[0].end, tail.start)
        self.assertEqual(committed[0].audio + tail.audio, data)

    def test_silence_dither_and_constant_offset_do_not_reach_recognizer(self):
        for pcm in (bytes(2 * RATE), tone(5), b"\x22\0" * RATE):
            self.assertEqual(dictate(None, pcm, "ko", boost=True), "")

    def recognize(self, pcm, **kwargs):
        engine = Mock()
        engine.transcribe.return_value = ([SimpleNamespace(text=" 목소리 ")], None)
        self.assertEqual(dictate(engine, pcm, "ko", **kwargs), "목소리")
        call = engine.transcribe.call_args
        self.assertTrue(call.kwargs["vad_filter"])
        return call.args[0]

    def test_low_levels_are_lifted_with_a_single_bounded_gain(self):
        pcm = tone(18) + tone(9)
        self.assertEqual(dictate(None, pcm, "ko"), "")
        data = self.recognize(pcm, boost=True)
        self.assertEqual(data.dtype, np.float32)
        self.assertAlmostEqual(float(data.max()), 18 * 128 / 32768, places=6)
        self.assertAlmostEqual(
            float(data.max()), float(data[RATE:].max()) * 2, places=6
        )
        data = self.recognize(tone(105), boost=True, draft=True)
        self.assertAlmostEqual(float(data.max()), 0.2, places=6)

    def test_regular_inputs_and_disabled_option_are_bit_exact(self):
        for peak, enabled in ((200, True), (12000, True), (32767, True), (115, False)):
            pcm = tone(peak)
            actual = self.recognize(pcm, boost=enabled)
            expected = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            np.testing.assert_array_equal(actual, expected)

    def test_low_input_hint_is_actionable_and_not_shown_for_silence(self):
        with patch("voicepad_linux.session.Client"):
            session = Session(Preferences(), Mock(), Mock())
            session.active = session.prefs
            session.captured = RATE
            session.peak = 0.0
            self.assertIn("음소거", session._empty_message())
            session.peak = 0.001
            self.assertIn("작은 목소리 보정", session._empty_message())
            session.active.boost = True
            self.assertNotIn("켜고", session._empty_message())
