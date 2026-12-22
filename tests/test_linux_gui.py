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
