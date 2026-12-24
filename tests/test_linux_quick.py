"""The windowless path must also work in the packaged Linux source directory."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from voicepad_linux import core, drafts
from voicepad_linux.core import Preferences
from voicepad_linux.quick_output import LIFETIME, MAX_INPUT, Buffer, Result, safe_line


class DictationBufferTests(unittest.TestCase):
    def setUp(self):
        self.now = 1.0
        self.buffer = Buffer(lambda: self.now)
        self.prefs = Preferences(spoken=True)

    def say(self, value):
        return self.buffer.take(value, self.prefs)

    def test_no_trigger_in_normal_speech_and_no_commands_by_default(self):
        self.assertEqual(self.say("영어로 복사"), Result("auto", "영어로 복사"))
        self.assertEqual(self.say("보이스 패드, 영어."), Result("language", "en"))
        self.assertEqual(self.say("Voicepad 복사"), Result("copy", "영어로 복사"))
        self.prefs.spoken = False
        self.assertEqual(self.say("보이스패드 복사"), Result("auto", "보이스패드 복사"))

    def test_commands_do_not_submit_delete_cut_or_launch(self):
        self.say("first")
        for cmd in ("보내", "잘라", "두 번 지워", "최대화", "11번 복사", "10번 잘라"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.say("보이스패드 " + cmd), Result("unknown"))
        self.assertEqual(self.say("보이스패드 취소"), Result("discard"))
        self.assertEqual(self.buffer.read(), "first")
        self.assertFalse(self.buffer.read(10))

    def test_ten_slots_and_last_result_are_independent(self):
        self.assertEqual(self.say("보이스패드 일번 복사").action, "empty")
        for n in range(1, 11):
            self.say(f"내용 {n}")
            self.assertEqual(
                self.say(f"보이스패드 {n}번 복사"), Result("stored", str(n))
            )
        for n in range(1, 11):
            self.assertEqual(
                self.say(f"보이스패드 {n}번 붙여 넣기"), Result("auto", f"내용 {n}")
            )
        self.assertEqual(self.say("보이스패드 붙여넣기"), Result("auto", "내용 10"))
        self.buffer.clear()
        self.assertFalse(self.buffer.items)

    def test_read_does_not_prolong_retention(self):
        self.say("one")
        self.now += 3
        self.say("보이스패드 1번 복사")
        self.now += LIFETIME - 4
        self.assertEqual(self.buffer.read(), "one")
        self.buffer.previous = ("a", "b", 3, 4)
        self.now += 1
        self.assertFalse(self.buffer.read())
        self.assertIsNone(self.buffer.previous)
        self.assertEqual(self.buffer.read(1), "one")
        self.now += 3
        self.assertFalse(self.buffer.read(1))

    def test_each_destination_uses_the_dictionary_once(self):
        self.prefs.corrections = (("보이스", "Voice"), ("Voice", "voice"))
        for destination in core.OUTPUTS:
            self.prefs.output = destination
            self.assertEqual(self.say("보이스 확인"), Result(destination, "Voice 확인"))
            self.assertEqual(self.buffer.read(), "Voice 확인")
        self.prefs.corrections_enabled = False
        self.assertEqual(self.say("보이스 확인").value, "보이스 확인")

    def test_no_control_characters_in_live_or_recalled_text(self):
        self.assertTrue(safe_line("지금 café / 한글 😊"))
        self.assertTrue(safe_line("a" * MAX_INPUT))
        self.say("안전")
        for ch in (
            "\0",
            "\n",
            "\t",
            "\x1b",
            "\r",
            "\x85",
            "\u2028",
            "\u2029",
            "\u202e",
            "\u200b",
            "\ud800",
        ):
            with self.subTest(ch=ch):
                self.assertEqual(self.say("a" + ch + "b").action, "unsafe")
                self.assertFalse(self.buffer.remember("x" + ch))
        for value in ("", None, 12, "a" * (MAX_INPUT + 1)):
            self.assertFalse(safe_line(value))
        self.assertEqual(self.buffer.read(), "안전")


class ProfileTests(unittest.TestCase):
    def test_beta_is_not_the_editor_or_preview(self):
        with (
            tempfile.TemporaryDirectory() as home,
            patch.dict(os.environ, XDG_CONFIG_HOME=home, XDG_STATE_HOME=home),
        ):
            paths = []
            for beta, preview in ((False, False), (False, True), (True, True)):
                with (
                    patch.multiple(core, BETA=beta, PREVIEW=preview),
                    patch.multiple(drafts, BETA=beta, PREVIEW=preview),
                ):
                    paths.extend((core.config_file(), drafts.draft_path()))
                    self.assertEqual(Preferences.load(), Preferences())
                    p = Preferences(spoken=True, output="copy", terminal=True)
                    p.save()
                    self.assertEqual(Preferences.load(), p)
                    self.assertEqual(core.config_file().stat().st_mode & 0o077, 0)
            self.assertEqual(len(set(paths)), 6)
            self.assertEqual(len(list(Path(home).rglob("*.json"))), 3)

    def test_corrupt_switches_do_not_give_permission(self):
        with (
            tempfile.TemporaryDirectory() as home,
            patch.dict(os.environ, XDG_CONFIG_HOME=home),
        ):
            path = core.config_file()
            path.parent.mkdir()
            for value in (1, "yes", [True], {}, None):
                path.write_text(
                    json.dumps(
                        dict.fromkeys(
                            (
                                "output",
                                "single_line",
                                "terminal",
                                "spoken",
                                "replace_selection",
                            ),
                            value,
                        )
                    )
                )
                self.assertEqual(Preferences.load(), Preferences())


class ReadinessTests(unittest.TestCase):
    def report(self, pending=False, **overrides):
        from voicepad_linux.quick_output import describe

        info = dict(
            panel=False,
            terminal=False,
            output="auto",
            keys={"toggle": "Alt + M", "copy": "Alt + Shift + M"},
            state="idle",
            held=False,
            message="보관 내용은 표시하지 않음",
        )
        return describe({**info, **overrides}, pending)

    def test_status_never_implies_registration_means_a_live_bridge(self):
        self.assertIn("패널 꺼짐", self.report())
        message = self.report(True)
        self.assertEqual(len(message.splitlines()), 4)
        self.assertIn("연결 대기", message)
        self.assertIn("Alt + Shift + M", message)
        self.assertNotIn("준비됨", message)
        self.assertNotIn("보관 내용", message)
        self.assertNotIn("복사한 뒤", self.report(keys={}))
        self.assertIn("터미널 입력 꺼짐", self.report(panel=True))

    def test_connected_copy_mode_still_requires_a_manual_paste(self):
        for mode in ("copy", "hold"):
            msg = self.report(panel=True, terminal=True, output=mode, held=True)
            self.assertIn("설정에서", msg)
            self.assertNotIn("준비됨", msg)
            self.assertIn("마지막 문장", msg)
        msg = self.report(panel=True, terminal=True)
        self.assertIn("준비됨", msg)
        self.assertIn("Enter", msg)


class KeyboardTests(unittest.TestCase):
    def test_held_keys_do_not_paste_twice_or_stop_the_mic(self):
        from voicepad_linux.quick_output import KeyGuard

        now = 5.0
        guard = KeyGuard(500, 30, lambda: now)
        for name in ("insert", "toggle"):
            self.assertTrue(guard.accept(name))
            now += 0.51
            for _ in range(48):
                self.assertFalse(guard.accept(name))
                now += 0.03
            self.assertTrue(guard.accept("cancel"))
            now += 0.48
            self.assertTrue(guard.accept(name))
