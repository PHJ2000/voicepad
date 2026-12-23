"""Exercise real command dispatch without a clipboard, keyboard or Windows UI."""

import unittest
from unittest.mock import Mock

from codex_dictation_app_commands import AppCommandActionsMixin
from codex_dictation_app_output import AppOutputMixin
from codex_dictation_commands import SLOT_NUMBER_WORDS


class BufferCommands(AppCommandActionsMixin, AppOutputMixin):
    def __init__(self):
        self.internal_buffer = "일반"
        self.buffer_slots = {}
        self.log = Mock()
        self._paste_payload = Mock(return_value=True)
        self._copy_hotkeys = Mock(return_value=["copy"])
        self._cut_hotkeys = Mock(return_value=["cut"])
        self._capture_selection_text = Mock(return_value="선택")


class BufferCommandTests(unittest.TestCase):
    def test_recognition_and_execution_agree_on_every_slot(self):
        for word, slot in SLOT_NUMBER_WORDS.items():
            with self.subTest(word=word):
                app = BufferCommands()
                for text in (
                    f"복사 {word}번",
                    f"{word}번 잘라내기!",
                    f"붙여 넣기 {word}번",
                ):
                    self.assertTrue(app.is_voice_command_text(text))
                    self.assertTrue(app.handle_voice_command(text))
                app._capture_selection_text.assert_called_with(["cut"], remove=True)
                self.assertEqual(app.buffer_slots, {slot: "선택"})
                self.assertEqual(app.internal_buffer, "일반")
                app._paste_payload.assert_called_once_with("선택")

    def test_unnumbered_commands_keep_slots_and_empty_slots_do_not_paste(self):
        app = BufferCommands()
        app.buffer_slots[2] = "이전"
        self.assertFalse(app.handle_voice_command("한번 붙여넣기"))
        app._paste_payload.assert_not_called()
        self.assertTrue(app.handle_voice_command("복사"))
        app._capture_selection_text.assert_called_once_with(["copy"])
        self.assertTrue(app.handle_voice_command("붙여넣기"))
        app._paste_payload.assert_called_once_with("선택")
        app._capture_selection_text.return_value = ""
        self.assertFalse(app.handle_voice_command("두번 잘라"))
        self.assertEqual(app.buffer_slots, {2: "이전"})
