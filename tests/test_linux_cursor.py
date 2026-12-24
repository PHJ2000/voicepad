"""Use system Python with VOICEPAD_GTK_TEST=1. Never reads the user's editor."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from voicepad_linux.core import Preferences


@unittest.skipUnless(os.environ.get("VOICEPAD_GTK_TEST") == "1", "system GTK")
class InputTests(unittest.TestCase):
    def setUp(self):
        from voicepad_linux import focus
        from voicepad_linux import quick_session as qs

        self.f = focus
        self.qs = qs
        self.prefs = Preferences()
        for item in (
            patch.object(qs, "preferences", return_value=self.prefs),
            patch.object(qs.quick_keys, "current", return_value=()),
            patch.object(qs, "Session"),
            patch.object(qs.GLib, "timeout_add"),
        ):
            item.start()
            self.addCleanup(item.stop)
        self.panel = Mock(focus=(10, 80))
        self.copy = Mock(return_value=True)
        self.q = qs.QuickSession(Mock(), self.copy, self.panel)
        self.q.session.state = "idle"
        self.q.session.active = self.prefs
        self.q.session.prefs = self.prefs
        self.field = Mock()
        self.field.app.bus_name = "fixture"
        self.field.path = "/a"
        self.pin = Mock(at=self.f.Position(False, 5, 9), field=self.field)
        self.pin.strategy.return_value = "paste"
        self.pin.valid.return_value = True
        self.pin.insert.return_value = "direct"
        self.q.memory.remember("문장")

    def start(self, mode="paste"):
        self.pin.strategy.return_value = mode
        with patch.object(self.f, "Pin", return_value=self.pin):
            self.q.action("insert")
        return self.q.job

    def sent(self, op):
        return [k.kwargs for k in self.panel.send.call_args_list if k.args[0] == op]

    def test_recheck_and_single_commit(self):
        job = self.start()
        self.assertEqual(self.sent("prepare"), [dict(job=job, mode="paste", epoch=10)])
        self.assertFalse(self.sent("write"))
        for key in (job - 1, job, job):
            self.q.reply(dict(op="ready", job=key))
        self.assertEqual(self.sent("write"), [dict(job=job, text="문장")])
        self.q.reply(dict(op="result", job=job, state="paste"))
        self.q.timeout(job)
        self.assertIn("붙여넣기", self.q.note)
        self.pin.close.assert_called_once()
        self.assertFalse(self.q.pending)
        self.assertFalse(self.q.payload)
        self.assertFalse(self.sent("copy"))
        self.assertNotIn("문장", str(self.sent("status")))

    def test_window_change_even_same_pid(self):
        job = self.start()
        self.panel.focus = (12, 80)
        self.q.reply(dict(op="ready", job=job))
        self.assertIn("위치", self.q.note)
        self.assertFalse(self.sent("write"))
        self.assertEqual(self.sent("discard"), [dict(job=job)])
        self.assertEqual(self.q.memory.read(), "문장")

    def test_reject_late_input_after_cancel_timeout_or_switch(self):
        for cause in ("cancel", "timeout", "switch"):
            with self.subTest(cause=cause):
                job = self.start("terminal")
                if cause == "cancel":
                    self.q.action("cancel")
                elif cause == "timeout":
                    self.q.timeout(job)
                else:
                    self.pin.valid.return_value = False
                self.q.reply(dict(op="ready", job=job))
                self.assertFalse(self.sent("write"))
                self.assertFalse(self.q.pending)
                self.assertFalse(self.sent("copy"))
                self.assertFalse(self.q.payload)

    def test_known_and_shell_password_targets_never_start_capture(self):
        with patch.object(self.f, "Pin", side_effect=self.f.Protected):
            self.q.action("toggle")
        self.panel.focus = (20, -1)
        with patch.object(self.f, "Pin") as pin:
            self.q.action("toggle")
            self.q.action("insert")
            pin.assert_not_called()
        self.q.session.toggle.assert_not_called()
        self.assertFalse(self.sent("prepare"))
        self.assertIn("비밀번호", self.q.note)

    def test_direct_continuation_does_not_touch_clipboard(self):
        self.start("direct")
        self.pin.insert.assert_called_once_with("문장")
        self.pin.at = self.f.Position(False, 7, 11)
        self.start("direct")
        self.pin.insert.assert_called_with(" 문장")
        self.field.path = "/b"
        self.start("direct")
        self.pin.insert.assert_called_with("문장")
        self.pin.insert.return_value = "partial"
        self.start("direct")
        self.assertIn("일부", self.q.note)
        self.assertIsNone(self.q.memory.previous)
        self.assertFalse(self.sent("prepare"))
        self.assertFalse(self.sent("copy"))
        self.copy.assert_not_called()

    def test_interrupted_take_stays_manual(self):
        self.prefs.output = "copy"
        for args in (
            ("text", "중간", 1.0, 0.3, "disconnected", True),
            ("recovered", "다른 중간", "연결 끊김"),
        ):
            with patch.object(self.f, "Pin", return_value=self.pin):
                self.assertTrue(self.q.capture())
            self.q.event(*args)
            self.assertEqual(self.q.memory.read(), args[1])
            self.assertIsNone(self.q.pin)
        self.assertFalse(self.sent("prepare"))
        self.assertFalse(self.sent("copy"))
        self.q.action("copy")
        self.assertEqual(self.sent("copy"), [dict(text="다른 중간")])
        self.q.cancel(forget=True, quiet=True)
        self.assertFalse(self.q.memory.read())

    def test_unknown_target_only_allows_manual_copy(self):
        self.q.panel = None
        with patch.object(self.f, "Pin", side_effect=self.f.Unavailable):
            self.q.action("toggle")
            self.q.event("text", "비공개", 1, 0.1, "stop", False)
            self.q.action("insert")
        self.assertNotIn("비공개", self.q.note)
        self.copy.assert_not_called()
        self.q.action("copy")
        self.copy.assert_called_once_with("비공개")
        self.assertFalse(self.panel.send.called)

    def test_strategies_do_not_leak_between_sessions(self):
        f = self.f
        for at, prefs, expected in (
            (f.Position(True), (True, True, False), "no-terminal"),
            (f.Position(True), (False, False, True), "no-terminal"),
            (f.Position(True), (False, True, True), "terminal"),
            (f.Position(False, uncertain=True), (False, True, True), "confirm"),
            (f.Position(False, uncertain=True), (False, True, True, True), "direct"),
            (f.Position(False, selection=(1, 3)), (False, False, True), "selection"),
            (f.Position(False, selection=(1, 3)), (True, False, True), "paste"),
            (f.Position(False, selection=(1, 3)), (True, False, False), "no-panel"),
        ):
            with self.subTest(expected=expected):
                self.pin.at = at
                self.assertEqual(f.Pin.strategy(self.pin, *prefs), expected)

    def test_panel_removal_requires_unmodified_local_files(self):
        from voicepad_linux import quick_panel as panel

        with (
            tempfile.TemporaryDirectory() as home,
            patch.object(panel, "check_version"),
            patch.dict(os.environ, XDG_DATA_HOME=home),
        ):
            fake = {
                "enabled-extensions": ["kept"],
                "disabled-extensions": [],
                "disable-user-extensions": False,
            }
            with (
                patch.object(panel, "settings", return_value=fake),
                patch.object(panel.Gio.Settings, "sync"),
            ):
                panel.configure(True)
                self.assertTrue(panel.enabled())
                panel.pause()
                self.assertEqual(fake["enabled-extensions"], ["kept"])
                panel.configure(True)
                note = Path(panel.folder()) / "mine"
                note.write_text("user")
                with self.assertRaises(RuntimeError):
                    panel.configure(False)
                self.assertEqual(note.read_text(), "user")
                note.unlink()
                panel.configure(False)
                self.assertFalse(panel.folder().exists())
                panel.configure(True)
                changed = panel.folder() / "extension.js"
                changed.write_text("user changes")
                for enable in (True, False):
                    with self.assertRaises(RuntimeError):
                        panel.configure(enable)
                self.assertEqual(changed.read_text(), "user changes")


@unittest.skipUnless(os.environ.get("VOICEPAD_GTK_TEST") == "1", "system GTK")
class KeysTests(unittest.TestCase):
    def setUp(self):
        from gi.repository import Gio

        from voicepad_linux import quick_keys as keys
        from voicepad_linux import shortcut

        self.keys, self.shortcut = keys, shortcut
        schemas = Gio.SettingsSchemaSource.get_default()
        if not all(
            schemas.lookup(name, True) for name in (shortcut.MANAGER, shortcut.CUSTOM)
        ):
            self.skipTest("GNOME shortcut schemas unavailable")
        backend = Gio.memory_settings_backend_new()

        def fresh(name, path=None):
            return Gio.Settings.new_full(schemas.lookup(name, True), backend, path)

        self.manager = fresh(shortcut.MANAGER)
        self.before = [shortcut.SLOT]
        self.manager[shortcut.FIELD] = self.before
        self.entry = fresh(shortcut.CUSTOM, shortcut.SLOT)
        self.entry["binding"] = shortcut.SHORTCUT
        self.entry["command"] = "unrelated"
        for p in (
            patch.object(shortcut, "manager_settings", return_value=self.manager),
            patch.object(Gio.Settings, "new_with_path", side_effect=fresh),
            patch.object(Gio.Settings, "new", side_effect=fresh),
            patch.object(Gio.Settings, "sync"),
            patch.object(keys, "BETA", True),
        ):
            p.start()
            self.addCleanup(p.stop)

    def test_conflicting_primary_and_manually_changed_entries_are_preserved(self):
        keys = self.keys
        items = keys.enable()
        self.assertEqual(items, keys.bindings(True))
        self.assertEqual(keys.enable(), items)
        self.assertEqual(len(self.manager[self.shortcut.FIELD]), 5)
        self.assertIn("--beta --quick key-toggle", keys.slot(items[0])["command"])
        keys.slot(items[1])["command"] = "manual"
        keys.disable()
        self.assertFalse(keys.current())
        self.assertEqual(self.entry["command"], "unrelated")
        self.assertEqual(
            self.manager[self.shortcut.FIELD], self.before + [items[1].path]
        )
        self.assertEqual(keys.slot(items[1])["command"], "manual")

    def test_no_partial_registration_when_both_sets_are_taken(self):
        conflict = self.shortcut.SLOT[:-1] + "-second/"
        second = self.keys.Gio.Settings.new_with_path(self.shortcut.CUSTOM, conflict)
        second["binding"] = self.keys.bindings(True)[0].accelerator
        self.manager[self.shortcut.FIELD] = self.before + [conflict]
        with self.assertRaises(RuntimeError):
            self.keys.enable()
        self.assertEqual(self.manager[self.shortcut.FIELD], self.before + [conflict])
        self.assertFalse(self.keys.current())
        for entry in self.keys.bindings():
            self.assertFalse(self.keys.slot(entry)["command"])

    def test_stale_lock_screen_option_prevents_activation(self):
        slot = self.keys.slot(self.keys.bindings()[1])
        if not slot.get_property("settings-schema").has_key("enable-in-lockscreen"):
            self.skipTest("older GNOME schema")
        slot["enable-in-lockscreen"] = True
        with self.assertRaises(RuntimeError):
            self.keys.enable()
        self.assertTrue(slot["enable-in-lockscreen"])
        self.assertEqual(self.manager[self.shortcut.FIELD], self.before)
