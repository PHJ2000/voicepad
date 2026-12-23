"""Run with system Python, VOICEPAD_GTK_TEST=1 and an isolated GTK display."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(os.getenv("VOICEPAD_GTK_TEST") == "1", "isolated GTK display")
class DeskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from voicepad_linux import gui

        cls.app = gui.App()
        cls.app.register(None)
        cls.addClassCleanup(cls.app.quit)

    def setUp(self):
        from voicepad_linux import gui

        app = self.app
        with (
            patch.object(gui, "Session"),
            patch.object(gui, "installed_models", return_value=["turbo"]),
            patch.object(
                gui.Preferences, "load", return_value=gui.Preferences(auto_copy=True)
            ),
            patch.object(gui.shortcut, "active", return_value=False),
            patch.object(gui.Desk, "refresh"),
        ):
            self.desk = gui.Desk(app)
        self.desk.session.state = "idle"
        self.addCleanup(self.desk.destroy)

    def test_preview_does_not_read_or_register_the_installed_shortcut(self):
        from voicepad_linux import shortcut

        with patch.object(shortcut, "PREVIEW", True):
            self.assertFalse(shortcut.active())
            for enabled in (True, False):
                with self.assertRaisesRegex(RuntimeError, "미리 실행"):
                    shortcut.set_enabled(enabled)

    def test_recovered_recording_appends_once_without_copy(self):
        desk = self.desk
        desk.append_text("기존 본문")
        desk.on_session("draft", "임시 문장")
        desk.on_session("state", "idle")
        with patch.object(desk, "copy") as copy:
            desk.on_session("recovered", "첫 구간", "잠시 후 다시 시도하세요.")
            copy.assert_not_called()
        self.assertFalse(desk.preview.get_visible())
        self.assertEqual(desk.get_text(), "기존 본문\n첫 구간")
        self.assertTrue(desk.changed)
        self.assertTrue(desk.warning.get_visible())
        self.assertIn("잠시 후", desk.warning.get_label())
        self.assertIn("복구", desk.warning.get_label())
        self.assertEqual(desk.last_text, "첫 구간")
        desk.buf.undo()
        self.assertEqual(desk.get_text(), "기존 본문")

    def test_spelling_applies_once_to_regular_recording_and_copy(self):
        desk = self.desk
        desk.prefs.corrections = (("소리 이음", "소리이음"), ("소리이음", "연주"))
        desk.append_text("처음 소리 이음")
        with patch.object(desk, "copy") as copy:
            desk.on_session("draft", "소리 이음")
            self.assertEqual(desk.get_text(), "처음 소리 이음")
            desk.on_session("text", "소리 이음을 연주해요", 4.5, 0.3, "stop", True)
            copy.assert_called_once_with("소리이음을 연주해요", automatic=True)
        self.assertEqual(desk.get_text(), "처음 소리 이음\n소리이음을 연주해요")
        self.assertIn("1곳 교정", desk.info.get_text())
        self.assertEqual(desk.original, "소리 이음을 연주해요")
        self.assertTrue(desk.original_btn.get_visible())
        desk.buf.undo()
        self.assertEqual(desk.get_text(), "처음 소리 이음")
        desk.clear_text()
        self.assertEqual(desk.original, "")
        self.assertFalse(desk.original_btn.get_visible())

    def test_disabled_recovered_and_subtitle_text_stay_literal(self):
        from voicepad_captions import Cue

        desk = self.desk
        desk.prefs.corrections = (("한 글", "한글"),)
        desk.prefs.corrections_enabled = False
        desk.on_session("text", "한 글", 1, 0.2, "stop", False)
        desk.prefs.corrections_enabled = True
        desk.on_session("recovered", "한 글", "인식이 중단됐어요.")
        desk.on_session("text", "한 글", 1, 0.2, "disconnected", False)
        desk.on_session("text", "한 글", 1, 0.2, "limit", False)
        desk.accept_file([Cue(0, 900, "한 글")], Path("한글.wav"), 0)
        self.assertEqual(desk.get_text(), "\n".join(["한 글"] * 5))
        self.assertFalse(desk.original_btn.get_visible())

    def test_no_spelling_modal_while_recording(self):
        desk = self.desk
        desk.accept_recording("한글", original="한 글")
        desk.session.state = "recording"
        desk.on_session("state", "recording")
        desk.wordbook()
        desk.show_original()
        self.assertFalse(desk.original_btn.get_sensitive())
        self.assertFalse(desk.book_btn.get_sensitive())
        self.assertIsNone(desk.get_visible_dialog())

    def test_wordbook_add_edit_pause_and_conflict(self):
        from voicepad_linux.wordbook import Wordbook

        desk = self.desk
        with patch.object(desk, "persist") as persist:
            book = Wordbook(desk.prefs, persist, " 보이스 패드 ")
            self.assertEqual(book.heard.get_text(), "보이스 패드")
            book.written.set_text("Voicepad <PC>")
            book.apply.emit("clicked")
            self.assertEqual(
                desk.prefs.corrections, (("보이스 패드", "Voicepad <PC>"),)
            )
            book.heard.set_text("보이스 패드")
            book.written.set_text("VP")
            book.apply.emit("clicked")
            self.assertIn("이미", book.feedback.get_text())
            book.rows[0].emit("activated")
            self.assertEqual(book.written.get_text(), "Voicepad <PC>")
            book.written.set_text("Voicepad")
            book.apply.emit("clicked")
            book.enabled.set_active(False)
            self.assertFalse(desk.prefs.corrections_enabled)
            self.assertEqual(desk.prefs.corrections, (("보이스 패드", "Voicepad"),))
            self.assertEqual(persist.call_count, 3)

    def test_late_save_keeps_new_recognition_unsaved(self):
        desk = self.desk
        desk.append_text("먼저 입력한 본문")
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(desk.files, "choose") as choose,
        ):
            path = Path(directory) / "받아쓰기.txt"
            desk.save_text()
            deliver = choose.call_args.args[1]
            desk.accept_recording("나중에 추가한 본문")
            deliver(path)
            self.assertEqual(path.read_text(), "먼저 입력한 본문")
            self.assertTrue(desk.changed)
            desk.save_text()
            choose.call_args.args[1](path)
            self.assertEqual(path.read_text(), "먼저 입력한 본문\n나중에 추가한 본문")
            self.assertFalse(desk.changed)
            desk.buf.undo()
            self.assertTrue(desk.changed)

    def test_closed_window_ignores_picker_and_duplicate_open(self):
        desk = self.desk
        from voicepad_linux import dialogs

        with (
            patch.object(dialogs.Gtk, "FileDialog") as picker,
            patch.object(desk, "read") as read,
        ):
            desk.load_file()
            self.assertTrue(desk.asking)
            desk.load_file()
            picker.assert_called_once()
            selected = picker.return_value.open.call_args.args[2]
            desk.shutdown()
            selected(picker.return_value, None)
            self.assertFalse(desk.asking)
            read.assert_not_called()
            picker.return_value.open_finish.assert_not_called()

    def test_remote_location_is_rejected_and_portal_can_retry(self):
        desk = self.desk
        from voicepad_linux import dialogs

        with (
            patch.object(dialogs.Gtk, "FileDialog") as picker,
            patch.object(desk, "read") as read,
        ):
            file = picker.return_value.open_finish.return_value
            for path in (None, "/tmp/local.wav"):
                file.get_path.return_value = path
                desk.load_file()
                selected = picker.return_value.open.call_args.args[2]
                selected(picker.return_value, None)
                self.assertFalse(desk.asking)
                if not path:
                    read.assert_not_called()
                    self.assertTrue(desk.warning.get_visible())
            read.assert_called_once_with(Path("/tmp/local.wav"))

    def test_real_menu_handles_unplug_and_selection_without_switching_devices(self):
        from voicepad_linux.core import Source

        desk = self.desk
        desk.prefs.source = "unplugged"
        with (
            patch.object(desk, "persist") as persist,
            patch("voicepad_linux.gui.installed_models", return_value=["turbo"]),
        ):
            desk._devices(
                [
                    Source("default", "기본 장치", 31, False, True),
                    Source("usb", "USB", 32, False, False),
                ],
                "",
            )
            self.assertIsNone(desk.selected_source())
            persist.assert_not_called()
            self.assertEqual(desk.prefs.source, "unplugged")
            with patch("voicepad_linux.gui.dispatch") as schedule:
                desk.input.set_selected(2)
                update, menu = schedule.call_args.args
            update(menu)
            self.assertEqual(desk.selected_source().name, "usb")
            self.assertEqual(desk.prefs.source, "usb")
            self.assertEqual(desk.input.get_model().get_n_items(), 2)
            desk.toggle()
            desk.session.toggle.assert_called_once_with(False, "usb")
            # A late menu callback cannot replace a newer scan.
            desk._devices([], "")
            update(menu)
            self.assertIsNone(desk.selected_source())
            self.assertEqual(desk.input.get_model().get_n_items(), 1)

    def test_selection_and_subtitle_export_never_mark_body_saved(self):
        from voicepad_captions import Cue, read_project

        desk = self.desk
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(desk.files, "choose") as choose,
        ):
            folder = Path(directory)
            cue = Cue(10, 1010, "복사할 부분")
            desk.accept_file((cue,), folder / "source.wav", 0.2)
            desk.append_text("추가한 내용")
            desk.buf.select_range(
                desk.buf.get_start_iter(), desk.buf.get_iter_at_offset(len(cue.text))
            )
            self.assertEqual(desk.get_text(True), cue.text)
            desk._choose_save("json")
            choose.call_args.args[1](folder / "편집.json")
            self.assertEqual(read_project(folder / "편집.json"), (cue,))
            self.assertTrue(desk.changed)
            self.assertEqual(desk.get_text(), "복사할 부분\n추가한 내용")

    def isolate_draft(self):
        from voicepad_linux.drafts import draft_path

        base = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.dict(os.environ, XDG_CONFIG_HOME=base, XDG_STATE_HOME=base)
        )
        self.addCleanup(self.desk.shutdown)
        return draft_path()

    def test_no_draft_before_consent_or_on_failed_opt_in(self):
        desk = self.desk
        path = self.isolate_draft()
        desk.accept_recording("기록 전")
        self.assertFalse(path.parent.exists())
        self.assertIsNone(desk.recovery.timer)
        with patch.object(desk.prefs, "save", side_effect=OSError):
            self.assertFalse(desk.set_draft(True))
        self.assertFalse(desk.prefs.keep_draft)
        self.assertFalse(path.exists())
        self.assertIsNone(desk.recovery.store)
        self.assertIsNone(desk.recovery.timer)

    def test_restore_never_sends_to_clipboard_or_starts_remote_recording(self):
        from voicepad_linux import gui
        from voicepad_linux.drafts import DraftFile

        path = self.isolate_draft()
        store = DraftFile()
        try:
            store.update("직접 고친 내용")
        finally:
            store.close()
        with (
            patch.object(gui, "Session"),
            patch.object(gui.Desk, "refresh"),
            patch.object(gui, "installed_models", return_value=[]),
            patch.object(
                gui.Preferences,
                "load",
                return_value=gui.Preferences(auto_copy=True, keep_draft=True),
            ),
            patch.object(gui.shortcut, "active", return_value=False),
            patch.object(gui.Desk, "copy") as copy,
            patch.object(gui, "ask_restore") as ask,
        ):
            other = gui.Desk(self.app)
            self.addCleanup(other.destroy)
            self.addCleanup(other.shutdown)
            self.assertEqual(ask.call_args.args[1], len("직접 고친 내용"))
            other.toggle(remote=True)
            other.session.toggle.assert_not_called()
            self.assertEqual(other.get_text(), "")
            ask.call_args.args[2](None, "restore")
            copy.assert_not_called()
            self.assertEqual(other.get_text(), "직접 고친 내용")
            self.assertTrue(other.changed)
            self.assertEqual(other.last_text, "")
            self.assertIsNone(other.cues)
            other.clear_text()
            self.assertFalse(path.exists())

    def test_only_current_plain_text_save_removes_draft(self):
        from voicepad_captions import Cue

        desk = self.desk
        path = self.isolate_draft()
        self.assertTrue(desk.set_draft(True))
        desk.accept_file([Cue(0, 1200, "자막")], path.with_suffix(".wav"), 0.3)
        with patch.object(desk.files, "choose") as choose:
            desk.save_text()
            save = choose.call_args.args[1]
            desk.append_text("뒤에 추가한 글")
            self.assertTrue(desk.recovery.flush(keep=True))
            save(path.with_suffix(".txt"))
            self.assertEqual(path.read_text(), "자막\n뒤에 추가한 글")
            desk._choose_save("json")
            choose.call_args.args[1](path.with_suffix(".json"))
            self.assertTrue(path.exists())
            desk.save_text()
            choose.call_args.args[1](path.with_suffix(".txt"))
            self.assertFalse(path.exists())
            self.assertFalse(desk.changed)
            self.assertIsNone(desk.recovery.timer)

    def test_pending_write_is_drained_before_disabling(self):
        from gi.repository import GLib

        path = self.isolate_draft()
        desk = self.desk
        desk.accept_recording("자동 보관할 본문")
        self.assertTrue(desk.set_draft(True))
        recovery = desk.recovery
        GLib.source_remove(recovery.timer)
        recovery._checkpoint()
        self.assertTrue(desk.set_draft(False))
        desk.append_text("비공개")
        self.assertFalse(path.exists())
        self.assertIsNone(recovery.timer)
        self.assertIsNone(recovery.store)
        self.assertIsNone(recovery.writing)

    def test_do_not_clobber_existing_draft_when_switching_on(self):
        from voicepad_linux.drafts import DraftFile

        path = self.isolate_draft()
        other = DraftFile()
        try:
            other.update("이전 글")
        finally:
            other.close()
        self.desk.append_text("지금 글")
        self.assertFalse(self.desk.set_draft(True))
        self.assertFalse(self.desk.prefs.keep_draft)
        self.assertEqual(path.read_text(), "이전 글")
        self.assertEqual(self.desk.get_text(), "지금 글")

    def test_close_with_failed_checkpoint_keeps_editor_open(self):
        desk = self.desk
        path = self.isolate_draft()
        self.assertTrue(desk.set_draft(True))
        desk.append_text("첫 문장")
        self.assertTrue(desk.recovery.flush(keep=True))
        desk.append_text("다음 문장")
        with patch("voicepad_linux.gui.ask_close") as ask:
            self.assertTrue(desk.close_request())
        with patch("voicepad_linux.drafts.write_text", side_effect=OSError):
            ask.call_args.args[2](None, "keep")
        self.assertFalse(desk.closed)
        self.assertEqual(path.read_text(), "첫 문장")
        self.assertEqual(desk.get_text(), "첫 문장\n다음 문장")
        self.assertTrue(desk.warning.get_visible())
        ask.call_args.args[2](None, "quit")
        self.assertFalse(path.exists())
        self.assertTrue(desk.closed)

    def open_saved_body(self):
        from voicepad_linux import gui
        from voicepad_linux.drafts import DraftFile

        path = self.isolate_draft()
        store = DraftFile()
        try:
            store.update("이미 보관한 본문")
        finally:
            store.close()
        desk = self.desk
        saved = desk.recovery.start(startup=True)
        ask = self.enterContext(patch.object(gui, "ask_restore"))
        desk._ask_restore(saved)
        return desk, path, ask

    def test_failed_restore_delete_never_replaces_the_previous_body(self):
        desk, path, ask = self.open_saved_body()
        reply = ask.call_args.args[2]
        with patch.object(desk.recovery.store, "update", side_effect=OSError):
            reply(None, "delete")
        self.assertTrue(desk.recovery.pending)
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(path.read_text(), "이미 보관한 본문")
        self.assertIsNone(desk.recovery.timer)
        desk.toggle(remote=True)
        desk.session.toggle.assert_not_called()
        ask.call_args.args[2](None, "delete")
        self.assertFalse(path.exists())
        self.assertFalse(desk.recovery.pending)

    def test_restore_does_not_rewrite_unchanged_text_or_process_a_late_reply(self):
        desk, path, ask = self.open_saved_body()
        reply = ask.call_args.args[2]
        reply(None, "restore")
        self.assertFalse(desk.recovery.pending)
        self.assertIsNone(desk.recovery.timer)
        self.assertEqual(desk.get_text(), path.read_text())
        reply(None, "delete")
        self.assertEqual(desk.get_text(), path.read_text())
        desk.append_text("추가")
        self.assertIsNotNone(desk.recovery.timer)
        self.assertTrue(desk.recovery.flush(keep=True))
        self.assertEqual(path.read_text(), "이미 보관한 본문\n추가")

    def test_failed_opt_out_delete_stops_future_writes_and_warns(self):
        from voicepad_linux.core import Preferences

        desk = self.desk
        path = self.isolate_draft()
        self.assertTrue(desk.set_draft(True))
        desk.append_text("저장된 문장")
        self.assertTrue(desk.recovery.flush(keep=True))
        with patch.object(desk.recovery.store, "update", side_effect=OSError):
            self.assertFalse(desk.set_draft(False))
        self.assertFalse(Preferences.load().keep_draft)
        self.assertIsNone(desk.recovery.store)
        desk.append_text("더 쓰지 않을 문장")
        self.assertIsNone(desk.recovery.timer)
        self.assertEqual(path.read_text(), "저장된 문장")
        self.assertIn("삭제", desk.warning.get_text())

    def test_recording_warning_clears_after_a_normal_level_and_resets(self):
        desk = self.desk
        desk.on_session("state", "starting")
        desk.on_session("state", "recording")
        normal = desk.info.get_text()
        desk.on_session("level", 3.1, 0.0, 0.0)
        self.assertIn("거의 없어요", desk.info.get_text())
        desk.on_session("level", 3.2, 0.1, 0.4)
        self.assertEqual(desk.info.get_text(), normal)
        desk.on_session("level", 4.0, 0.9, 1.0)
        self.assertIn("너무 커요", desk.info.get_text())
        desk.on_session("level", 4.2, 0.1, 0.4)
        self.assertIn("너무 커요", desk.info.get_text())
        desk.on_session("level", 7.0, 0.1, 0.4)
        self.assertEqual(desk.info.get_text(), normal)
        desk.on_session("state", "idle")
        desk.on_session("state", "starting")
        desk.on_session("state", "recording")
        desk.on_session("level", 3.1, 0.0, 0.0)
        self.assertIn("거의 없어요", desk.info.get_text())

    def test_quiet_input_hint_respects_setting_without_hiding_a_muted_mic(self):
        desk = self.desk
        for enabled in (False, True):
            desk.prefs.boost = enabled
            desk.on_session("state", "starting")
            desk.on_session("state", "recording")
            desk.on_session("level", 3.2, 0.0, 0.0)
            self.assertIn("음소거", desk.info.get_text())
            desk.on_session("level", 3.3, 0.0002, 0.0007)
            self.assertIn("켜져" if enabled else "켜 보세요", desk.info.get_text())
            desk.on_session("level", 3.5, 0.07, 0.5)
            self.assertEqual(desk.info.get_text(), desk.recording.normal)
            desk.on_session("state", "idle")

    def test_level_samples_only_update_clock_and_hint_when_they_change(self):
        desk = self.desk
        desk.on_session("state", "starting")
        desk.on_session("state", "recording")
        panel = desk.recording
        with (
            patch.object(panel.time, "set_text") as clock,
            patch.object(desk.info, "set_text") as hint,
        ):
            for i in range(100):
                desk.on_session("level", 61 + i / 100, 0.9, 1)
            clock.assert_called_once_with("01:01")
            hint.assert_called_once()
        self.assertEqual(len(panel.meter.levels), 100)
        desk.on_session("state", "idle")
        self.assertEqual(panel.time.get_text(), "00:00")
        self.assertFalse(panel.meter.levels)

    def test_format_error_preserves_saved_draft_and_shows_exporter_message(self):
        from voicepad_captions import Cue, export

        desk = self.desk
        path = self.isolate_draft()
        self.assertTrue(desk.set_draft(True))
        desk.accept_file([Cue(0, 500, "첫 마디")], Path("녹음.wav"), 0.1)
        self.assertTrue(desk.recovery.flush(keep=True))
        invalid = path.with_suffix(".txt")
        with self.assertRaises(ValueError) as error:
            export(desk.cues, "srt", invalid)
        with patch.object(desk.files, "choose") as choose:
            desk._choose_save("srt")
            choose.call_args.args[1](invalid)
        self.assertEqual(desk.warning.get_text(), str(error.exception))
        self.assertTrue(desk.changed)
        self.assertFalse(invalid.exists())
        self.assertEqual(path.read_text(), "첫 마디")
