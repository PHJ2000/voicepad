"""Use only synthetic PCM, mocked streams and a throwaway settings directory."""

from __future__ import annotations

import itertools
import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from voicepad_linux.capture import command
from voicepad_linux.client import Request, close_process
from voicepad_linux.core import (
    FRAME_BYTES,
    RATE,
    Clip,
    Phrases,
    Preferences,
    choose_source,
    config_file,
    levels,
    parse_sources,
)
from voicepad_linux.session import Session
from voicepad_linux.worker import dictate


def node(name, serial, *, kind="Audio/Source", mute=False):
    return {
        "type": "PipeWire:Interface:Node",
        "info": {
            "props": {
                "node.name": name,
                "node.description": name,
                "object.serial": serial,
                "media.class": kind,
            },
            "params": {"Props": [{"softMute": mute}]},
        },
    }


class SourceTests(unittest.TestCase):
    def test_broken_worker_pipe_still_closes_output_for_cpu_retry(self):
        proc = Mock()
        proc.poll.return_value = 1
        proc.stdin.close.side_effect = BrokenPipeError
        close_process(proc)
        proc.stdout.close.assert_called_once()

    def setUp(self):
        self.rows = parse_sources(
            [
                node("speakers", 20, kind="Audio/Sink"),
                node("USB", 21),
                node("cam", 22, mute=True),
                {
                    "type": "PipeWire:Interface:Metadata",
                    "metadata": [
                        {"key": "default.audio.source", "value": {"name": "cam"}}
                    ],
                },
            ]
        )

    def test_input_and_mute(self):
        self.assertEqual([s.name for s in self.rows], ["cam", "USB"])
        self.assertTrue(choose_source(self.rows, "").muted)
        self.assertFalse(choose_source(self.rows, "USB").muted)

    def test_no_fallback_for_removed_device(self):
        self.assertIsNone(choose_source(self.rows, "absent"))
        self.assertIsNone(choose_source(self.rows[1:], ""))

    def test_pipewire_selects_serial_and_forbids_rerouting(self):
        args = command(self.rows[1])
        self.assertEqual(args[args.index("--target") + 1], "21")
        props = json.loads(args[args.index("--properties") + 1])
        self.assertTrue(props["node.dont-reconnect"])
        self.assertTrue(props["node.dont-fallback"])
        self.assertIn("--raw", args)
        self.assertEqual(args[-1], "-")


class ClipTests(unittest.TestCase):
    def test_meter(self):
        self.assertEqual(levels(b"\0" * FRAME_BYTES), (0, 0))
        self.assertEqual(levels(b"\0\x80"), (1, 1))

    def test_silence_and_continuous_speech_lose_no_audio(self):
        cutter = Phrases()
        slices = []
        raw = bytearray()
        drafts = 0
        for i in range(3250):
            frame = (i % 32000).to_bytes(2, "little") * (FRAME_BYTES // 2)
            raw.extend(frame)
            clip = cutter.add(frame, 0.0 if 260 <= i < 335 else 0.11)
            if clip and clip.draft:
                drafts += 1
            elif clip:
                slices.append(clip)
        self.assertGreater(drafts, 0)
        tail = b"\x06\x00" * 33
        slices.append(cutter.flush(tail))
        self.assertIsNone(cutter.flush())
        self.assertEqual(slices[0].start, 0)
        self.assertGreaterEqual(len(slices), 4)
        for first, second in itertools.pairwise(slices):
            self.assertEqual(first.end, second.start)
        self.assertEqual(b"".join(c.audio for c in slices), raw + tail)
        self.assertTrue(all(len(c.audio) <= 16000 * 2 * 25 for c in slices))

    def test_preview_off(self):
        p = Phrases(False)
        for _ in range(150):
            self.assertIsNone(p.add(bytes(FRAME_BYTES), 0.2))
        self.assertFalse(p.flush().draft)

    def test_discard_digital_silence(self):
        self.assertEqual(dictate(None, bytes(32000), "ko"), "")
        self.assertEqual(dictate(None, b"\x80\x10", "ko"), "")

    def test_no_partial_frame(self):
        with self.assertRaises(ValueError):
            Phrases().add(b"\1", 0.1)
        with self.assertRaises(ValueError):
            Phrases().flush(b"\0")


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.out = []
        for name in ["Client", "Recorder", "installed_models"]:
            stub = patch("voicepad_linux.session." + name)
            setattr(self, name, stub.start())
            self.addCleanup(stub.stop)
        self.installed_models.return_value = ["turbo"]
        self.p = Preferences(auto_copy=True)
        self.s = Session(self.p, lambda f, *a: f(*a), lambda *a: self.out.append(a))
        self.s.toggle(True, "USB")
        self.i = self.s.token
        self.cb = self.Recorder.call_args.args[2]
        self.cb("started")
        self.f = Request(self.i, self.p, "pcm", clip=Clip(0, b"\0\0"))

    def result(self, text, draft=False):
        req = Request(self.i, self.p, "pcm", clip=Clip(0, b"\0\0", draft))
        self.s._result(req, "complete", {"text": text})

    def finish(self, reason="stop"):
        self.cb("finished", reason, 32000, 0.15)
        self.s._result(Request(self.i, self.p, "barrier"), "barrier", {})

    def test_drafts_are_never_appended(self):
        self.result("안녕", True)
        self.result("안녕하세요")
        self.result("두", True)
        self.result("두 번째")
        self.finish()
        texts = [x for x in self.out if x[0] == "text"]
        self.assertEqual(len(texts), 1)
        self.assertEqual(texts[0][1], "안녕하세요 두 번째")
        self.assertTrue(texts[0][-1])

    def test_no_result_after_cancel_or_new_take(self):
        self.s.cancel()
        self.s.toggle()
        self.result("먼저 말한 문장")
        self.finish()
        self.assertEqual(self.s.state, "starting")
        self.assertFalse(any(o[0] == "text" for o in self.out))

    def test_disconnect_recovers_partial_without_replacing_clipboard(self):
        self.result("남아 있는 부분")
        self.finish("disconnected")
        self.assertEqual(self.out[-1][1], "남아 있는 부분")
        self.assertFalse(self.out[-1][-1])

    def test_silent_session_leaves_clipboard(self):
        self.result("", True)
        self.finish()
        self.assertEqual(self.out[-1][0], "error")
        self.assertNotIn("text", [o[0] for o in self.out])

    def test_capture_error_cancels_unfinished_work(self):
        self.cb("input_error", "장치 오류")
        self.result("늦은 문장")
        self.finish()
        self.assertEqual(self.out[-1], ("error", "장치 오류"))

    def test_tail_failure_recovers_only_committed_words_once(self):
        self.result("첫 구간")
        self.result("두 번째")
        self.result("임시 문장", draft=True)
        self.s.toggle()
        self.cb("finished", "stop", 32 * RATE, 0.44)
        self.s._result(self.f, "error", {"text": "인식 실패"})
        self.s._result(self.f, "error", {"text": "늦은 오류"})
        self.result("늦은 문장")
        self.s._result(Request(self.i, self.p, "barrier"), "barrier", {})

        self.assertEqual(self.s.state, "idle")
        self.assertFalse(self.s.remote)
        self.assertEqual(
            [x for x in self.out if x[0] in ("text", "recovered", "error")],
            [("recovered", "첫 구간 두 번째", "인식 실패")],
        )
        self.s.toggle()
        self.i = self.s.token
        self.cb = self.Recorder.call_args.args[2]
        self.cb("started")
        self.result("다음 녹음")
        self.finish()
        self.assertEqual(self.out[-1][1], "다음 녹음")
        self.assertTrue(self.out[-1][-1])

    def test_input_error_preserves_committed_but_not_preview(self):
        self.result("기록할 부분")
        self.result("미완성", draft=True)
        self.cb("input_error", "장치 오류")
        self.finish()
        self.Recorder.return_value.finish.assert_called_once_with(cancel=True)
        self.assertEqual(self.out[-1], ("recovered", "기록할 부분", "장치 오류"))
        self.assertNotIn("text", [o[0] for o in self.out])

    def test_preview_alone_cannot_be_recovered(self):
        self.result("임시 내용", draft=True)
        self.s._result(self.f, "error", {"text": "실패"})
        self.assertEqual(self.out[-1], ("error", "실패"))
        self.assertNotIn("recovered", [o[0] for o in self.out])

    def test_user_cancel_discards_even_committed_words(self):
        self.result("지울 문장")
        self.s.cancel()
        self.cb("input_error", "늦은 오류")
        self.s._result(self.f, "error", {"text": "실패"})
        self.finish()
        self.assertFalse(any(x[0] in ("recovered", "text", "error") for x in self.out))

    def test_completed_take_ignores_duplicate_end_and_late_audio(self):
        self.result("완료")
        self.finish()
        recorded = list(self.out)
        self.assertEqual(recorded[-1][0], "text")
        self.result("늦은 음성")
        self.finish("disconnected")
        self.cb("input_error", "늦은 오류")
        self.assertEqual(self.out, recorded)

    def test_late_file_callbacks_cannot_duplicate_or_replace_a_transcript(self):
        from pathlib import Path

        self.s.cancel()
        self.s.file(Path("발표.wav"))
        job = self.Client.return_value.submit.call_args.args[0]
        result = {"cues": [{"text": "완료"}], "latency": 0.5}
        self.s._result(job, "complete", result)
        self.s._result(job, "complete", result)
        self.s._result(job, "progress", {"text": "읽는 중", "percent": 99})
        self.assertEqual(sum(x[0] == "file" for x in self.out), 1)
        self.assertEqual(self.out[-1][0], "file")
        self.assertEqual(self.s.state, "idle")

    def test_stop_while_starting(self):
        self.s.cancel()
        self.s.toggle()
        self.s.toggle()
        self.assertEqual(self.s.state, "finishing")
        self.Recorder.return_value.finish.assert_called_with()

    def test_preference_snapshot_and_target(self):
        self.assertEqual(self.Recorder.call_args.args[0], "USB")
        self.p.language = "en"
        self.cb("audio", Clip(0, bytes(500)))
        self.assertEqual(
            self.Client.return_value.submit.call_args.args[0].prefs.language, "ko"
        )

    def test_failed_preview_does_not_discard_final(self):
        preview = Request(self.i, self.p, "pcm", clip=Clip(0, bytes(100), True))
        self.s._result(preview, "error", {"text": "draft error"})
        self.result("완료")
        self.finish()
        self.assertEqual(self.out[-1][1], "완료")


class SettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=folder.name)
        env.start()
        self.addCleanup(env.stop)

    def test_only_preferences_are_saved(self):
        p = Preferences(source="USB", words="우분투", auto_copy=True)
        p.save()
        self.assertEqual(Preferences.load(), p)
        self.assertEqual(set(json.loads(config_file().read_text())), set(vars(p)))
        self.assertEqual(list(config_file().parent.iterdir()), [config_file()])
        if os.name == "posix":
            self.assertEqual(config_file().stat().st_mode & 0o777, 0o600)

    def test_invalid_settings_cannot_enable_copy(self):
        Preferences().save()
        config_file().write_text(
            '{"profile":[],"device":12,"auto_copy":"true","words":"x\\ny"}'
        )
        self.assertEqual(Preferences.load(), Preferences())

    def test_never_follows_symlink(self):
        if os.name != "posix":
            self.skipTest("POSIX symlink")
        path = config_file()
        path.parent.mkdir()
        dest = path.parent / "untouched"
        dest.write_text("safe")
        path.symlink_to(dest)
        with self.assertRaises(FileExistsError):
            Preferences().save()
        self.assertEqual(dest.read_text(), "safe")
