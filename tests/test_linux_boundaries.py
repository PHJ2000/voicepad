"""Test the native app without a desktop, recognizer, microphone or saved settings."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from voicepad_captions import Cue, read_project
from voicepad_linux.core import Clip, Preferences, Source
from voicepad_linux.devices import InputMenu, input_warning
from voicepad_linux.documents import SaveRequest
from voicepad_linux.protocol import (
    HEADER_LIMIT,
    PCM_LIMIT,
    Request,
    WorkerProblem,
    read_request,
    receive_ready,
    receive_result,
)


class InputMenuTests(unittest.TestCase):
    def setUp(self):
        self.default = Source("web", "마이크", 1, False, True)
        self.usb = Source("usb", "마이크", 2, True, False)

    def test_menu_identity_is_independent_of_duplicates_and_order(self):
        menu = InputMenu.build([self.usb, self.default], "")
        self.assertEqual(menu.index, 1)
        self.assertEqual(menu.at(menu.index), self.default)
        menu = InputMenu.build([self.default, self.usb], "usb")
        self.assertEqual(menu.at(menu.index), self.usb)
        self.assertIn("음소거", menu.labels[menu.index])
        self.assertIn("음소거", input_warning(self.usb, True))
        self.assertEqual(input_warning(self.default, True), "")

    def test_missing_device_never_selects_a_different_default(self):
        menu = InputMenu.build([self.default], "usb")
        self.assertEqual(menu.labels, ["마이크 선택", self.default.label])
        for i in [menu.index, -1, 2**32 - 1]:
            self.assertIsNone(menu.at(i))
        self.assertEqual(menu.at(1), self.default)
        self.assertEqual(InputMenu.build([], "usb").labels, ["입력 장치 없음"])
        self.assertIn("모델", input_warning(None, False, "장치 없음"))
        self.assertEqual(input_warning(None, True, "장치 없음"), "장치 없음")


class ExportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.source = self.folder / "원본.json"
        self.cues = (Cue(0, 4350, "첫 번째\n문장"), Cue(4350, 6500, "두 번째"))
        SaveRequest("json", None, cues=self.cues).write(self.source)

    def test_caption_formats_roundtrip_and_text_stays_separate(self):
        self.assertEqual(read_project(self.source), self.cues)
        for kind, stamp in (("srt", "00:00:04,350"), ("vtt", "00:00:04.350")):
            file = self.folder / f"내 자막.{kind}"
            SaveRequest(kind, self.source, cues=self.cues).write(file)
            self.assertIn(stamp, file.read_text())
            self.assertIn("두 번째", file.read_text())
        file = self.folder / "새 본문.TXT"
        SaveRequest("txt", self.source, text="직접 수정한 글\n").write(file)
        self.assertEqual(file.read_bytes(), "직접 수정한 글\n".encode())

    def test_same_path_and_bad_suffix_preserve_original(self):
        original = self.source.read_bytes()
        for kind, error in (("json", "원본"), ("txt", "파일 이름")):
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, error):
                SaveRequest(kind, self.source, text="교체", cues=self.cues).write(
                    self.source
                )
            self.assertEqual(self.source.read_bytes(), original)

    @unittest.skipUnless(os.name == "posix", "POSIX links")
    def test_text_and_captions_reject_both_link_types(self):
        original = self.source.read_bytes()
        for kind in ("txt", "srt", "vtt", "json"):
            for method in ("hardlink_to", "symlink_to"):
                with self.subTest(kind=kind, method=method):
                    alias = self.folder / f"별명_{method}.{kind}"
                    getattr(alias, method)(self.source)
                    request = SaveRequest(
                        kind, self.source, text="교체", cues=self.cues
                    )
                    with self.assertRaisesRegex(ValueError, "원본"):
                        request.write(alias)
                    self.assertTrue(alias.samefile(self.source))
                    self.assertEqual(self.source.read_bytes(), original)

    def test_unrelated_file_with_identical_bytes_can_be_replaced(self):
        original = self.source.read_bytes()
        destination = self.folder / "사본.txt"
        destination.write_bytes(original)
        SaveRequest("txt", self.source, text="수정본").write(destination)
        self.assertEqual(destination.read_text(encoding="utf-8"), "수정본")
        self.assertEqual(self.source.read_bytes(), original)


def message(**fields):
    return io.BytesIO(json.dumps(fields).encode() + b"\n")


class PipeTests(unittest.TestCase):
    def test_combined_requests_keep_binary_data_and_korean_paths(self):
        output = io.BytesIO()
        prefs = Preferences(words="한글, \n가야금")
        binary = b"\n\xff\x00\x01" * 4096
        Request(1, prefs, "pcm", Clip(0, binary, True)).send(output)
        path = "폴더/시간 표기.wav"
        Request(1, prefs, "file", path=path).send(output)
        output.seek(0)
        data, audio = read_request(output)
        self.assertEqual(audio, binary)
        self.assertTrue(data["draft"])
        self.assertEqual(data["words"], prefs.words)
        data, audio = read_request(output)
        self.assertEqual((data["path"], audio), (path, b""))
        self.assertIsNone(read_request(output))

    def test_incomplete_or_unbounded_audio_is_never_forwarded(self):
        for size in (2, -1, True, 1, PCM_LIMIT + 2, "8"):
            with self.assertRaises(WorkerProblem):
                read_request(
                    message(
                        op="pcm",
                        size=size,
                        words="",
                        language="ko",
                        path="",
                        draft=False,
                    )
                )
        for data in (b"{", b"{}\n", b"null\n", b" " * HEADER_LIMIT + b"{}\n"):
            with self.assertRaises(WorkerProblem):
                read_request(io.BytesIO(data))
        out = io.BytesIO()
        with self.assertRaises(WorkerProblem):
            Request(7, Preferences(), "pcm", Clip(0, b"\x00")).send(out)
        self.assertEqual(out.getvalue(), b"")

    def test_mismatched_or_late_recognizer_responses_are_rejected(self):
        ready = {
            "event": "ready",
            "profile": "turbo",
            "device": "cuda",
            "precision": "int8_float16",
        }
        self.assertEqual(receive_ready(message(**ready), "turbo"), ready)
        with self.assertRaises(WorkerProblem):
            receive_ready(message(**ready), "small")
        for reply in [
            ready,
            {"event": "complete"},
            {"event": "crash"},
            {"event": "progress", "text": "읽는 중"},
        ]:
            with self.assertRaises(WorkerProblem):
                receive_result(message(**reply), "pcm")
        with self.assertRaises(WorkerProblem):
            receive_result(message(event="complete", text="이전 녹음"), "file")
        self.assertEqual(
            receive_result(message(event="complete", text="본문"), "pcm")["text"],
            "본문",
        )
