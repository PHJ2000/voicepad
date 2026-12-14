"""Synthetic input, no system keyboard, speech engine or clipboard required."""
import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

import codex_dictation_app_output as output
import codex_dictation_app_actions as actions
import codex_dictation_targeting as targeting
from codex_dictation_audio import AlwaysListen
from codex_dictation_output_state import OutputState
from codex_dictation_settings import Settings
from codex_dictation_targeting import RecordingTarget, WinInfo
from tests.test_always_listen_regressions import _RuntimeHarness
from tests.test_history_browser import _HistoryHarness


A = RecordingTarget((456, 999, 123), 1, ("type", False, "ctrl+v"), False, False)
OTHER = replace(A, context=(456, 999, 234))


def result(target=A, message="보내"):
    return "done", dict(text=message, target=target, source="manual", elapsed=0.4,
                        audio_seconds=1.0, history_enabled=False)


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.app = _RuntimeHarness([])
        self.app.capture_target = Mock(return_value=A)
        self.app.delivery_notice = Mock()
        self.app.is_voice_command_text = Mock(return_value=True)
        self.app.handle_voice_command = Mock(return_value=True)
        self.app.target_generation = 1

    def test_changed_destination_or_output_blocks_commands_and_insert(self):
        for target in (None, OTHER, replace(A, generation=0), replace(A, context=None),
                       replace(A, review=True), replace(A, output=("paste", True, "ctrl+v"))):
            with self.subTest(target=target):
                self.app.delivery_paused = False
                self.app.res_q.put(result(target))
                self.app.poll()
                self.assertTrue(self.app.delivery_paused)
                self.assertTrue(self.app.last.endswith("보내"))
        self.app.handle_voice_command.assert_not_called()
        self.app.is_voice_command_text.assert_not_called()
        self.assertFalse(self.app.emitted)
        self.assertNotIn("보내", "".join(self.app.logs))

    def test_held_queue_and_resume_never_replays(self):
        self.app.is_voice_command_text.return_value = False
        for i in range(100):
            self.app.res_q.put(result(OTHER if not i else A, str(i)))
        self.app.poll()
        self.assertEqual(self.app.last.splitlines(), list(map(str, range(100))))
        self.assertFalse(self.app.emitted)
        self.app.resume_delivery()
        self.app.capture_target.return_value = replace(A, generation=2)
        self.app.res_q.put(result(A, "old"))
        self.app.res_q.put(result(replace(A, generation=2), "new"))
        self.app.poll()
        self.assertEqual(self.app.emitted, ["new"])

    def test_output_failure_is_visible_and_following_results_are_held(self):
        self.app.is_voice_command_text.return_value = False
        self.app.emit_text = Mock(return_value=False)
        self.app.res_q.put(result(A, "미확인"))
        self.app.res_q.put(result(A, "추가"))
        self.app.poll()
        self.app.emit_text.assert_called_once_with("미확인", expected_context=A.context)
        self.app.delivery_notice.grid.assert_called_once()
        self.assertEqual(self.app.last, "미확인\n추가")

    def test_manual_recording_pins_policy_before_stop(self):
        app = self.app
        app.listen = SimpleNamespace(on=False)
        app.rec = Mock(on=False)
        app.rec.stop.return_value = np.ones(90, dtype=np.float32)
        app.save_from_ui = Mock(return_value=True)
        app.capture_target.return_value = replace(A, review=True)
        app.toggle_recording()
        app.capture_target.return_value = OTHER
        app.stop_recording()
        _, source, capture, target = app.jobs.get_nowait()
        self.assertEqual(source, "manual")
        self.assertEqual(target.context, A.context)
        self.assertTrue(capture.review_only)
        self.assertFalse(capture.history_enabled)

    def test_always_listen_preserves_first_destination(self):
        target = Mock(return_value=A)
        output_audio = Mock()
        s = Settings(sample_rate=100, input_gain=1, noise_gate_threshold=0,
                     voice_trigger_consecutive_blocks=1, auto_stop_silence_seconds=0.65)
        listener = AlwaysListen(s, lambda _: None, output_audio, target)
        listener._cb(np.full((45, 1), 0.2, dtype=np.float32), 45, None, None)
        target.return_value = OTHER
        listener._cb(np.zeros((70, 1), dtype=np.float32), 70, None, None)
        self.assertEqual(output_audio.call_args.args[2], A)

    def test_register_fails_midway_and_old_callback_survives(self):
        app = self.app
        for method in ("paste_last", "toggle_enter", "cycle_output", "toggle_recording"):
            setattr(app, method, Mock())
        pending = []
        app.root = Mock()
        app.root.after.side_effect = lambda delay, action: pending.append(action)
        keyboard = Mock()
        keyboard.add_hotkey.side_effect = lambda key, callback, **kwargs: callback
        self.assertTrue(app._bind_hotkeys(keyboard))
        old = app._hotkey_handles[1]
        self.assertEqual([c.args[0] for c in keyboard.add_hotkey.call_args_list],
                         ["f7", "f8", "f9", "f10", "f11"])
        keyboard.add_hotkey.side_effect = [1, 2, RuntimeError()]
        self.assertFalse(app._bind_hotkeys(keyboard))
        self.assertEqual(keyboard.remove_hotkey.call_count, 2)
        old()
        pending.pop()()
        app.toggle_recording.assert_called_once()
        old()
        keyboard.add_hotkey.side_effect = lambda key, callback, **kwargs: callback
        self.assertTrue(app._bind_hotkeys(keyboard))
        pending.pop()()
        old()
        self.assertFalse(pending)
        app.toggle_recording.assert_called_once()

    def test_wrong_window_after_history_focus_is_rejected(self):
        app = _HistoryHarness()
        app.last_target_window = WinInfo(12, 123, "A", "", "")
        with patch.object(actions, "fg_info", side_effect=[None, WinInfo(12, 124, "B", "", "")]), \
                patch.object(actions, "focus_window", return_value=True):
            self.assertFalse(app.paste_selected_history())
        self.assertFalse(app.emitted)
        self.assertFalse(app.clipboard)


class PasteTests(unittest.TestCase):
    def setUp(self):
        self.app = output.AppOutputMixin()
        self.app.root = Mock()
        self.app.s = Settings(output_mode="paste", auto_enter=False)
        self.app.log = Mock()
        self.app.output_state = OutputState()
        self.keys = Mock()
        self.app._keyboard = Mock(return_value=self.keys)
        self.app._target_matches = Mock(return_value=True)
        self.enterContext(patch.object(output, "fg_info", return_value=None))
        self.enterContext(patch.object(output.time, "sleep"))
        self.revision = self.enterContext(patch.object(output, "clipboard_revision", return_value=12))
        self.snapshot = self.enterContext(patch.object(output, "clipboard_snapshot",
                                                       side_effect=[(11, "원래"), (12, "입력")]))
        self.write = self.enterContext(patch.object(output, "set_clipboard_text", return_value=True))

    def emit(self):
        return self.app.emit_text("입력", expected_context=A.context, remember=False)

    def test_clipboard_before_and_after(self):
        self.assertTrue(self.emit())
        self.keys.press_and_release.assert_called_once_with("ctrl+v")
        self.assertEqual([(x.args[0], x.kwargs["expected_revision"]) for x in self.write.call_args_list],
                         [("입력", 11), ("원래", 12)])

    def test_standard_edit_does_not_send_a_second_paste(self):
        with patch.object(output, "native_edit_paste", return_value=True) as native:
            self.assertTrue(self.emit())
        native.assert_called_once_with(A.context, "ctrl+v")
        self.keys.press_and_release.assert_not_called()
        self.assertEqual(self.write.call_count, 2)

    def test_unconfirmed_edit_never_replays_as_keys_or_enter(self):
        self.app.s.auto_enter = True
        with patch.object(output, "native_edit_paste", return_value=False):
            self.assertFalse(self.emit())
        self.keys.press_and_release.assert_not_called()
        self.assertEqual(self.write.call_args.args[0], "원래")

    def test_native_control_styles(self):
        user = Mock()
        for style in [0, 0x50000020, 0x50000800, 0x58000000]:
            user.GetWindowLongW.return_value = style
            self.assertFalse(targeting._editable_control(user, 71))
        user.GetWindowLongW.return_value = 0x50800080
        self.assertTrue(targeting._editable_control(user, 71))
        user.GetWindowLongW.assert_called_with(71, -16)

    def test_native_paste_requires_the_identical_focused_control(self):
        field = (100, 55, 72, 72, "Edit", "Edit")
        info = WinInfo(100, 55, "demo", "example", "test.exe")
        import ctypes
        user = Mock()
        user.GetWindowLongW.return_value = 0x50000000
        user.SendMessageTimeoutW.return_value = 1
        with (patch.object(targeting, "os", SimpleNamespace(name="nt")),
              patch.object(ctypes, "windll", SimpleNamespace(user32=user), create=True),
              patch.object(targeting, "fg_info", return_value=info),
              patch.object(targeting, "target_context_key", return_value=field) as current,
              patch.object(targeting, "is_target_window", return_value=True)):
            self.assertIsNone(targeting.native_edit_paste(field, "shift+insert"))
            self.assertTrue(targeting.native_edit_paste(field, "ctrl+v"))
            self.assertEqual(user.SendMessageTimeoutW.call_args.args[:2], (72, 0x302))
            current.return_value = (100, 55, 73, 73, "Edit", "Edit")
            self.assertFalse(targeting.native_edit_paste(field, "ctrl+v"))
            user.SendMessageTimeoutW.assert_called_once()

    def test_newer_copy_before_paste(self):
        self.revision.return_value = 13
        self.assertFalse(self.emit())
        self.keys.press_and_release.assert_not_called()
        self.write.assert_called_once()

    def test_newer_copy_after_paste(self):
        self.revision.side_effect = [12, 13]
        self.assertTrue(self.emit())
        self.write.assert_called_once()

    def test_rich_clipboard_preserved(self):
        self.snapshot.side_effect = [None]
        self.assertFalse(self.emit())
        self.write.assert_not_called()
        self.keys.press_and_release.assert_not_called()

    def test_changed_focus_before_key(self):
        self.app._target_matches.side_effect = [True, True, True, False]
        self.assertFalse(self.emit())
        self.keys.press_and_release.assert_not_called()
        self.assertEqual(self.write.call_count, 2)

    def test_no_enter_after_change(self):
        self.app.s.auto_enter = True
        self.app.s.output_mode = "type"
        self.app._target_matches.side_effect = [True, True, False]
        self.assertFalse(self.emit())
        self.keys.write.assert_called_once()
        self.keys.press_and_release.assert_not_called()

    def test_unicode_and_compare_before_clear(self):
        import ctypes
        api = Mock()
        kernel = api.kernel32
        kernel.GlobalAlloc.return_value = 11
        buf = ctypes.create_string_buffer(64)
        kernel.GlobalLock.return_value = ctypes.addressof(buf)
        api.user32.OpenClipboard.return_value = True
        with patch.object(ctypes, "windll", api, create=True), \
                patch.object(targeting, "clipboard_revision", return_value=35):
            self.assertFalse(targeting.set_clipboard_text("낡음", expected_revision=34))
            api.user32.EmptyClipboard.assert_not_called()
            self.assertTrue(targeting.set_clipboard_text("한🍊", expected_revision=35, owner=98))
            self.assertEqual(buf.raw[:8], "한🍊\0".encode("utf-16-le"))
            self.assertEqual(kernel.GlobalAlloc.call_args.args[1], 8)
            api.user32.OpenClipboard.assert_called_with(98)


@unittest.skipUnless(os.environ.get("VOICEPAD_GUI_TEST") == "1", "isolated Tk display")
class DeliveryGuiTests(unittest.TestCase):
    def test_pending_notice_and_resume(self):
        import tkinter as tk
        from tkinter import ttk
        from codex_dictation_app_ui import AppUIMixin
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.geometry("800x610")
        app = _RuntimeHarness([])
        app.root = root
        app.bools = {k: tk.BooleanVar() for k in ("review_only", "history_enabled")}
        app.quick_start_summary = tk.StringVar()
        app.copy_last = Mock()
        app.reset_text = Mock()
        frame = ttk.Frame(root)
        frame.pack(fill="both", expand=True)
        AppUIMixin._current(app, frame)
        root.update()
        self.assertFalse(app.delivery_notice.winfo_ismapped())
        app.res_q.put(result(OTHER, "검토할 문구"))
        app.poll()
        root.update()
        self.assertEqual(app.txt.get("1.0", "end-1c"), "검토할 문구")
        self.assertTrue(app.delivery_notice.winfo_ismapped())
        app.delivery_notice.winfo_children()[-1].invoke()
        root.update()
        self.assertFalse(app.delivery_notice.winfo_ismapped())
        self.assertEqual(app.txt.get("1.0", "end-1c"), "검토할 문구")
        self.assertEqual(app.emitted, [])
