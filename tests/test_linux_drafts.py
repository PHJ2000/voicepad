"""Use an isolated profile directory for every recovery test."""

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

if sys.platform.startswith("linux"):
    from voicepad_linux import drafts
    from voicepad_linux.core import Preferences, config_file


@unittest.skipUnless(sys.platform.startswith("linux"), "Ubuntu")
class DraftTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.dict(os.environ, XDG_STATE_HOME=temp, XDG_CONFIG_HOME=temp)
        )
        self.path = drafts.draft_path()

    def open_draft(self):
        store = drafts.DraftFile()
        self.addCleanup(store.close)
        return store

    def test_explicit_opt_in_only_even_for_previous_settings(self):
        self.assertFalse(Preferences.load().keep_draft)
        config_file().parent.mkdir()
        for invalid in ["true", 1, [], None]:
            import json

            config_file().write_text(json.dumps({"keep_draft": invalid}))
            self.assertFalse(Preferences.load().keep_draft)
        Preferences(keep_draft=True).save()
        self.assertTrue(Preferences.load().keep_draft)
        self.assertFalse(self.path.exists())

    def test_one_private_file_and_no_concurrent_access(self):
        file = self.open_draft()
        self.assertEqual(file.read(), "")
        file.update("이전")
        file.update("가야금과 해금\n본문🎵\n")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(file.read(), "가야금과 해금\n본문🎵\n")
        with self.assertRaises(BlockingIOError):
            drafts.DraftFile()
        file.update("")
        self.assertFalse(self.path.exists())

    def test_preview_is_independent(self):
        with patch.object(drafts, "PREVIEW", False):
            regular = self.open_draft()
            regular.update("일반")
        with patch.object(drafts, "PREVIEW", True):
            preview = self.open_draft()
            self.assertFalse(preview.read())
            preview.update("시험")
        self.assertEqual(regular.read(), "일반")
        self.assertEqual(preview.read(), "시험")

    def test_conflict_does_not_replace_or_remove_another_file(self):
        file = self.open_draft()
        file.update("초안")
        self.path.write_text("편집기에서 새로 작성한 글")
        for text in ["덮어쓰기", ""]:
            with self.assertRaises(OSError):
                file.update(text)
        self.assertEqual(self.path.read_text(), "편집기에서 새로 작성한 글")

    def test_failed_write_keeps_previous_draft_and_cleans_temporary_file(self):
        file = self.open_draft()
        file.update("기존")
        with patch("voicepad_storage.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                file.update("새 본문")
        self.assertEqual(file.read(), "기존")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        file.update("재시도")
        self.assertEqual(file.read(), "재시도")

    def test_external_files_are_never_imported_by_link(self):
        self.path.parent.mkdir(mode=0o700, parents=True)
        external = self.path.with_name("개인 문서")
        external.write_text("별도 문서")
        external.chmod(0o600)
        for link in (self.path.symlink_to, self.path.hardlink_to):
            link(external)
            with self.assertRaises(OSError):
                drafts.DraftFile()
            self.path.unlink()
        self.assertEqual(external.read_text(), "별도 문서")
        self.path.parent.chmod(0o755)
        with self.assertRaises(PermissionError):
            drafts.DraftFile()

    def test_limit_is_utf8_bytes_and_invalid_content_is_left_alone(self):
        file = self.open_draft()
        with patch.object(drafts, "MAX_BYTES", 6):
            file.update("한글")
            for wrong in ["한글!", "a\x00b"]:
                with self.assertRaises(ValueError):
                    file.update(wrong)
            self.assertEqual(file.read(), "한글")

    def test_damaged_draft_can_still_be_rescued_outside_the_app(self):
        self.path.parent.mkdir(mode=0o700, parents=True)
        for invalid in (b"\xff", b"zero\x00", b"", b"abc" * 3):
            self.path.write_bytes(invalid)
            self.path.chmod(0o600)
            with patch.object(drafts, "MAX_BYTES", 8):
                file = drafts.DraftFile()
                try:
                    with self.assertRaises(ValueError):
                        file.read()
                finally:
                    file.close()
            self.assertEqual(self.path.read_bytes(), invalid)
