"""Run with system Python, VOICEPAD_GTK_TEST=1 and an isolated GTK display."""

import os
import unittest
from unittest.mock import patch


@unittest.skipUnless(os.getenv("VOICEPAD_GTK_TEST") == "1", "isolated GTK display")
class DeskTests(unittest.TestCase):
    def setUp(self):
        from voicepad_linux import gui

        app = gui.App()
        app.register(None)
        self.addCleanup(app.quit)
        with (
            patch.object(gui, "Session"),
            patch.object(gui, "installed_models", return_value=["turbo"]),
            patch.object(gui.Preferences, "load", return_value=gui.Preferences(auto_copy=True)),
            patch.object(gui.shortcut, "active", return_value=False),
            patch.object(gui.Desk, "refresh"),
        ):
            self.desk = gui.Desk(app)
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
