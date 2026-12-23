import io
import os
import tempfile
import unittest
from unittest.mock import patch

from voicepad_linux.core import Clip, Preferences
from voicepad_linux.dictionary import MAX_RULES, correct, entry, read_rules, revised
from voicepad_linux.protocol import Request, read_request


class DictionaryTests(unittest.TestCase):
    def test_longest_literal_and_particle_in_one_pass(self):
        rules = (("보이스", "voice"), ("보이스 패드", "Voicepad"), ("Voicepad", "VP"))
        self.assertEqual(
            correct("보이스 패드를 썼다. 보이스 패드로 녹음, Voicepad!", rules),
            ("Voicepad를 썼다. Voicepad로 녹음, VP!", 3),
        )
        self.assertEqual(
            correct("보이스는 '보이스 패드'에서도", rules),
            ("voice는 'Voicepad'에서도", 2),
        )

    def test_no_partial_words_identifiers_mail_or_web_addresses(self):
        rules = (("파이", "π"), ("git", "깃"))
        text = "파이썬 파이프 구파이 파이널 github git.net me@git git@abc /git/ git-ops git_1 .git https://git.io"
        self.assertEqual(correct(text, rules), (text, 0))
        self.assertEqual(correct("파이, git.", rules), ("π, 깃.", 2))

    def test_no_interpretation_of_patterns_or_replacement_syntax(self):
        rules = (
            entry("C++", r"씨 플러스 \1"),
            entry("x.y", "$1"),
            entry("x", "y"),
            entry("y", "x"),
        )
        self.assertEqual(correct("C++ x.y x y", rules), (r"씨 플러스 \1 $1 y x", 4))
        self.assertEqual(correct("C++x xay", rules), ("C++x xay", 0))

    def test_no_rule_leaves_unusual_spacing_and_unicode_untouched(self):
        text = "가  문자열\n2행"
        self.assertEqual(correct(text, ()), (text, 0))
        self.assertEqual(correct(text, (("다른", "말"),)), (text, 0))

    def test_malformed_or_ambiguous_file_rules_are_not_applied(self):
        for item in (
            [["a", "b"], ["a", "c"]],
            [["a", 3]],
            "x",
            {},
            ["ab"],
            [["", "b"]],
            [["x", "x"]],
            [["x", "a\nb"]],
            [["x", "e" * 65]],
            [["..", "."]],
            [[1, "x"]],
            [["x", "b"]] * (MAX_RULES + 1),
        ):
            with self.subTest(value=item):
                self.assertEqual(read_rules(item), ())

    def test_revision_preserves_order_and_rejects_conflicts(self):
        rules = revised((), " 소리 이음 ", "소리이음")
        more = revised(rules, "우 분 투", "우분투")
        with self.assertRaises(ValueError):
            revised(more, "소리 이음", "새 이름")
        with self.assertRaises(ValueError):
            revised(more, "우 분 투", "다른 이름", editing="소리 이음")
        self.assertEqual(
            revised(more, "소리 이음", "Sorieum", editing="소리 이음")[0],
            ("소리 이음", "Sorieum"),
        )
        with self.assertRaises(ValueError):
            revised(tuple((str(i), "말") for i in range(MAX_RULES)), "이름", "표기")

    def test_preferences_roundtrip_without_sending_rules_to_worker(self):
        p = Preferences(corrections=(("사전", "개인 표기"),))
        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(os.environ, XDG_CONFIG_HOME=d),
        ):
            p.save()
            self.assertEqual(Preferences.load(), p)
        stream = io.BytesIO()
        Request(1, p, "pcm", Clip(0, b"00")).send(stream)
        stream.seek(0)
        fields, audio = read_request(stream)
        self.assertNotIn("corrections", fields)
        self.assertNotIn("개인 표기", str(fields))
        self.assertNotIn("개인 표기", repr(p))
        self.assertEqual(audio, b"00")
