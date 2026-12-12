from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import unittest
import wave
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from codex_dictation import main
from voicepad_captions import (
    VERSION,
    Cancelled,
    Cue,
    _audio_chunks,
    export,
    parse_time,
    read_project,
    render,
    split,
    timestamp,
    transcribe,
    validate,
)


class CaptionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.cues = (
            Cue(0, 1540, "안녕하세요."),
            Cue(1540, 10001000, "다음 <순서> & 테스트 --> 확인"),
        )
        self.project = self.base / "회의.json"

    def test_roundtrip_timestamps(self):
        for t in (0, 2, 99, 1560, 59999, 60000, 3600000, 359999999):
            for s in (".", ","):
                self.assertEqual(parse_time(timestamp(t, s)), t)

    def test_strict_time_format(self):
        for t in (
            "00:60:12.201",
            "00:00:60,000",
            "-01:00:01.000",
            "01:00:00.1",
            "12:00:01,1110",
        ):
            with self.assertRaises(ValueError):
                parse_time(t)

    def test_srt_and_vtt_escape_text(self):
        s = render(self.cues, "srt")
        self.assertIn("1\n00:00:00,000 --> 00:00:01,540\n안녕하세요.\n\n2\n", s)
        self.assertIn("다음 &lt;순서&gt; &amp; 테스트 --&gt; 확인", s)
        v = render(self.cues, "vtt")
        self.assertTrue(v.startswith("WEBVTT\n\n1\n00:00:00.000"))
        self.assertEqual(v.count("-->"), 2)
        self.assertEqual(render([Cue(0, 1, "하나\n\n둘")], "txt"), "하나\n둘\n")

    def test_invalid_cues(self):
        for args in (
            (1, 1, "x"),
            (-1, 9, "x"),
            (1.0, 3, "x"),
            (True, 2, "x"),
            (0, 1, "  "),
            (0, 1, "\0"),
            (0, 1, 1),
        ):
            with self.assertRaises(ValueError):
                Cue(*args)
        with self.assertRaises(ValueError):
            validate([self.cues[0], Cue(1539, 2000, "overlap")])

    def test_split_preserves_duration_and_unicode(self):
        a, b = split(Cue(50, 450, "하나 둘"), 2)
        self.assertEqual((a.text, b.text), ("하나", "둘"))
        self.assertEqual(
            (a.start_ms, a.end_ms, b.start_ms, b.end_ms), (50, 250, 250, 450)
        )
        with self.assertRaises(ValueError):
            split(Cue(100, 101, "ab"), 1)

    def test_project_has_no_source_or_model(self):
        export(self.cues, "json", self.project, source=self.base / "비밀 녹음.wav")
        self.assertNotIn("비밀", self.project.read_text("utf-8"))
        self.assertEqual(read_project(self.project), self.cues)
        self.assertEqual(
            set(json.loads(self.project.read_text("utf-8"))), {"schema", "cues"}
        )

    def test_malformed_projects(self):
        for data in (
            "[]",
            "{",
            "null",
            '{"schema":"older","cues":[]}',
            json.dumps({"schema": VERSION, "cues": [None]}),
            json.dumps(
                {
                    "schema": VERSION,
                    "cues": [{"start_ms": 0, "end_ms": 1, "text": "a", "extra": 0}],
                }
            ),
        ):
            self.project.write_text(data, "utf-8")
            with self.assertRaises(ValueError):
                read_project(self.project)

    def test_prevent_overwrite_and_alias(self):
        export(self.cues, "json", self.project)
        for overwrite in (True, False):
            with self.assertRaises(ValueError):
                export(
                    self.cues[:1],
                    "json",
                    self.project,
                    source=self.project,
                    overwrite=overwrite,
                )
        with self.assertRaises(FileExistsError):
            export(self.cues[:1], "json", self.project)
        with self.assertRaises(ValueError):
            export(self.cues[:1], "srt", self.project, overwrite=True)
        self.assertEqual(read_project(self.project), self.cues)

    def test_write_failure_preserves_last_version(self):
        export(self.cues, "json", self.project)
        with (
            patch("voicepad_storage.os.replace", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            export(self.cues[:1], "json", self.project, overwrite=True)
        self.assertEqual(read_project(self.project), self.cues)
        self.assertEqual(list(self.base.iterdir()), [self.project])

    def test_cli_convert_without_model(self):
        export(self.cues, "json", self.project)
        output = self.base / "장면.srt"
        args = ["--transcribe-file", str(self.project)]
        with (
            patch("codex_dictation.transcribe", side_effect=AssertionError),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(main(args), 0)
            self.assertIn("안녕하세요", out.getvalue())
            self.assertEqual(main(args + ["-o", str(output)]), 0)
            self.assertEqual(main(args + ["-o", str(output)]), 1)
        self.assertEqual(output.read_text("utf-8"), render(self.cues, "srt"))

    def wav(self):
        path = self.base / "예제.wav"
        with wave.open(str(path), "wb") as out:
            out.setparams((1, 2, 8000, 0, "NONE", "NONE"))
            out.writeframes(b"\x00\x00" * 48000)
        return path

    def test_bounded_decoder_resamples_without_missing_samples(self):
        chunks = list(_audio_chunks(self.wav(), threading.Event(), chunk_seconds=2))
        self.assertGreaterEqual(len(chunks), 3)
        count = 0
        for start, samples, length in chunks:
            self.assertEqual(start, count)
            self.assertAlmostEqual(length, 6, places=1)
            self.assertLessEqual(samples.size, 32000)
            count += samples.size
        self.assertEqual(count, 96000)

    def test_pre_cancel(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(Cancelled):
            transcribe(self.wav(), stop=stop)

    @patch("faster_whisper.WhisperModel")
    def test_offline_normalization_no_commands(self, create):
        engine = create.return_value
        engine.transcribe.return_value = (
            [
                SimpleNamespace(start=0, end=1.5239, text="보내"),
                SimpleNamespace(start=1.5, end=20, text="지워"),
            ],
            None,
        )
        cues = transcribe(self.wav(), language="ko", offline=True)
        self.assertEqual(cues, (Cue(0, 1524, "보내"), Cue(1524, 6000, "지워")))
        self.assertTrue(create.call_args.kwargs["local_files_only"])
        self.assertNotIn("initial_prompt", engine.transcribe.call_args.kwargs)

    @patch("faster_whisper.WhisperModel")
    def test_silence(self, create):
        create.return_value.transcribe.return_value = ([], None)
        with self.assertRaisesRegex(ValueError, "음성을"):
            transcribe(self.wav(), offline=True)


@unittest.skipUnless(
    os.getenv("VOICEPAD_GUI_TEST") == "1", "run on a desktop with VOICEPAD_GUI_TEST=1"
)
class StudioTests(unittest.TestCase):
    def test_timeline_and_dirty_state(self):
        import tkinter as tk

        from voicepad_studio import Studio

        root = tk.Tk()
        self.addCleanup(root.destroy)
        app = Studio(root, force_offline=True)
        app.load((Cue(0, 5000, "회의 시작"), Cue(5100, 6500, "마칩니다")))
        root.update()
        app.editor.mark_set("insert", "1.2")
        app.divide()
        root.update()
        self.assertEqual(len(app.cues), 3)
        app.merge()
        self.assertEqual(len(app.cues), 2)
        app.undo()
        self.assertEqual(len(app.cues), 3)
        app.undo()
        self.assertEqual(len(app.cues), 2)
        with patch("voicepad_studio.messagebox.askyesno", return_value=False):
            self.assertFalse(app.confirm_discard())
        app.editor.insert("end", "입니다")
        app.tree.selection_set("1")
        root.update()
        self.assertEqual(app.cues[0].text, "회의 시작입니다")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "예제.json"
            with patch(
                "voicepad_studio.filedialog.asksaveasfilename", return_value=str(path)
            ):
                app.save("json")
            self.assertTrue(app.confirm_discard())
            self.assertEqual(app.cues, read_project(path))
