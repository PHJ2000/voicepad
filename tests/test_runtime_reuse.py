"""Windows app logic with no microphone, model, keyboard or file writes."""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import codex_dictation_settings as settings
from codex_dictation_app_runtime import AppRuntimeMixin
from codex_dictation_app_status import AppStatusMixin
from codex_dictation_audio import AlwaysListen, AlwaysListenTuningSuggestion
from codex_dictation_postedit import (
    AICorrectionPrefetchEntry,
    AICorrectionPrefetchState,
)
from codex_dictation_settings import (
    AI_PREFETCH_CACHE_SIZE,
    AUDIO_PRESET_VALUES,
    Settings,
)


class Runtime(AppRuntimeMixin, AppStatusMixin):
    def __init__(self):
        self.s = Settings()
        self.ai_prefetch = AICorrectionPrefetchState()
        self.ai_prefetch_lock = threading.Lock()
        self.posteditor = Mock()
        self.log = Mock()
        self.listen = Mock()
        self.rec = Mock()
        self.vars = {"audio_preset": Mock(), "input_gain": Mock()}
        self.refresh_audio_status = Mock()
        self.refresh_status = Mock()
        self.refresh_tuning_status = Mock()


class RuntimeTests(unittest.TestCase):
    def test_display_and_saved_hotkeys_keep_their_order_defaults_and_aliases(self):
        s = Settings(
            record_hotkey="Ctrl + F10",
            launcher_show_hotkey="Win + Z",
            paste_last_hotkey="",
        )
        items = settings.hotkey_items(s)
        self.assertEqual(
            tuple(item["field"] for item in items),
            settings.ALL_CONFIGURABLE_HOTKEY_FIELDS,
        )
        self.assertEqual(
            [item["default"] for item in items],
            ["f7", "f8", "f9", "f10", "f11", "f1", "f2", "f3", "f4"],
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            with (
                patch.object(settings, "SETTINGS_PATH", path),
                patch.object(settings, "ensure_runtime_paths"),
            ):
                settings.save_settings(s)
                saved = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(settings.hotkey_items(settings.load_settings()), items)
        for item in items:
            self.assertEqual(saved[item["field"]], item["value"])
        self.assertEqual(saved["launcher_show_hotkey"], "win+z")
        self.assertEqual(saved["paste_last_hotkey"], "f9")

    def test_immediate_and_waited_corrections_consume_only_the_latest_match(self):
        app = Runtime()
        sig = app._prefetch_model_signature()
        older = AICorrectionPrefetchEntry("테스트 문장", "이전", sig)
        stale = AICorrectionPrefetchEntry("테스트 문장", "다른 모델")
        other = AICorrectionPrefetchEntry("다른 문장", "다른 결과", sig)
        for read in (
            app._consume_ai_prefetch,
            lambda text: app._await_ai_prefetch(text, 1),
        ):
            newest = AICorrectionPrefetchEntry("테스트\n문장", "최신", sig)
            app.ai_prefetch.entries = [older, newest, stale, other]
            self.assertEqual(read(" 테스트  문장 "), ("corrected", "최신"))
            self.assertEqual(read("테스트 문장"), ("corrected", "이전"))
            self.assertEqual(read("테스트 문장"), ("", ""))
            self.assertEqual(app.ai_prefetch.entries, [stale, other])

    def test_prefetch_preserves_spacing_for_unchanged_text_and_discards_late_jobs(self):
        app = Runtime()
        sig = app._prefetch_model_signature()
        source = "오늘  날씨"
        app.ai_prefetch = AICorrectionPrefetchState(
            active_source_text=source, in_flight=True, job_id=2
        )
        app.posteditor.correct.return_value = "오늘 날씨"
        app._ai_prefetch_worker(1, source, sig)
        self.assertTrue(app.ai_prefetch.in_flight)
        self.assertEqual(app.ai_prefetch.entries, [])
        app._ai_prefetch_worker(2, source, sig)
        self.assertFalse(app.ai_prefetch.in_flight)
        self.assertEqual(app._consume_ai_prefetch("오늘 날씨"), ("same", source))

    def test_prefetch_limit_and_failed_correction(self):
        app = Runtime()
        sig = app._prefetch_model_signature()
        for i in range(AI_PREFETCH_CACHE_SIZE + 1):
            source = str(i)
            app.ai_prefetch.active_source_text = source
            app.posteditor.correct.return_value = "정정 " + source
            app._ai_prefetch_worker(0, source, sig)
        self.assertEqual(len(app.ai_prefetch.entries), AI_PREFETCH_CACHE_SIZE)
        self.assertEqual(app._consume_ai_prefetch("0"), ("", ""))
        app.posteditor.correct.return_value = ""
        app._ai_prefetch_worker(0, source, sig)
        self.assertEqual(
            app._consume_ai_prefetch(source), ("corrected", "정정 " + source)
        )

    @patch("codex_dictation_app_runtime.save_settings")
    def test_tuning_and_revert_update_widgets_and_audio_together(self, save):
        app = Runtime()
        initial = app.s.input_gain
        app.listen.tuning_snapshot.return_value = AlwaysListenTuningSuggestion(
            "테스트", {"input_gain": 1.6}
        )
        app.apply_always_listen_tuning()
        self.assertEqual(app.s.input_gain, 1.6)
        app.vars["input_gain"].set.assert_called_with("1.6")
        app.revert_always_listen_tuning()
        self.assertEqual(app.s.input_gain, initial)
        app.vars["input_gain"].set.assert_called_with(str(initial))
        app.revert_always_listen_tuning()
        self.assertEqual(save.call_count, 2)
        self.assertEqual(app.listen.reset_tuning_stats.call_count, 2)
        self.assertIs(app.s, app.listen.s)
        self.assertIs(app.s, app.rec.s)

    @patch("codex_dictation_app_runtime.save_settings")
    def test_preset_does_not_reset_tuning_statistics(self, save):
        app = Runtime()
        app.vars["audio_preset"].get.return_value = "시끄러운 방"
        app.apply_audio_preset()
        self.assertEqual(app.s.audio_preset, "noisy")
        for key, value in AUDIO_PRESET_VALUES["noisy"].items():
            self.assertEqual(getattr(app.s, key), value)
        save.assert_called_once_with(app.s)
        app.listen.reset_tuning_stats.assert_not_called()
        app.refresh_audio_status.assert_called_once()

    def test_reset_clears_capture_state_and_retains_learning(self):
        listener = AlwaysListen(Settings(), Mock(), Mock(), Mock())
        initial = listener.meter_snapshot()
        listener.tuning_stats.observed_blocks = 19
        listener.pre.append("recording")
        listener.trailing_silence.append("tail")
        listener.segment_target = object()
        listener.last_peak = 1.0
        listener.reset()
        self.assertIsNone(listener.segment_target)
        self.assertFalse(listener.pre)
        self.assertFalse(listener.trailing_silence)
        self.assertEqual(listener.meter_snapshot(), initial)
        self.assertEqual(listener.tuning_stats.observed_blocks, 19)
