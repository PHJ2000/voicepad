"""Preview must share the model folder without sharing settings or commands."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from voicepad_linux.core import ROOT


class PreviewTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.folder = Path(home.name) / "임시 사용자"
        self.env = dict(os.environ)
        for key in ("VOICEPAD_PREVIEW", "VOICEPAD_PYTHON", "VOICEPAD_MODELS"):
            self.env.pop(key, None)
        self.env.update(
            XDG_CONFIG_HOME=str(self.folder / "config"),
            XDG_DATA_HOME=str(self.folder / "data"),
        )

    def check_mode(self, preview):
        code = """
from voicepad_linux.core import APP_ID, config_file, Preferences, model_dir
from voicepad_linux.client import python_path
import json
p = Preferences.load()
old = p.words
p.words = APP_ID
p.save()
print(json.dumps([APP_ID, config_file().name, old, str(model_dir()), str(python_path())]))
"""
        output = subprocess.check_output(
            [sys.executable, "-B", "-s", "-c", code],
            cwd=ROOT,
            env={**self.env, "VOICEPAD_PREVIEW": str(int(preview))},
        )
        return json.loads(output)

    def test_preview_uses_independent_preferences_and_dbus_name(self):
        normal = self.check_mode(False)
        preview = self.check_mode(True)
        self.assertEqual(normal[:3], ["io.github.PHJ2000.Voicepad", "ubuntu.json", ""])
        self.assertEqual(preview[:3], [normal[0] + ".Preview", "preview.json", ""])
        self.assertEqual(self.check_mode(True)[2], preview[0])
        self.assertEqual(self.check_mode(False)[2], normal[0])
        data = self.folder / "data/voicepad"
        self.assertEqual(Path(normal[3]), data / "models")
        self.assertEqual(preview[3], normal[3])
        self.assertEqual(Path(normal[4]), ROOT / ".venv/bin/python")
        self.assertEqual(Path(preview[4]), data / ".venv/bin/python")

    def test_preview_respects_explicit_model_and_runtime(self):
        self.env.update(
            VOICEPAD_MODELS=str(self.folder / "models"),
            VOICEPAD_PYTHON=str(self.folder / "runtime"),
        )
        self.assertEqual(
            self.check_mode(True)[3:],
            [self.env["VOICEPAD_MODELS"], self.env["VOICEPAD_PYTHON"]],
        )

    @unittest.skipUnless(sys.platform == "linux", "Ubuntu launcher")
    def test_launcher_explains_missing_installation_before_starting_gtk(self):
        result = subprocess.run(
            ["sh", str(ROOT / "voicepad"), "--preview"],
            env=self.env,
            cwd=self.folder.parent,
            capture_output=True,
            timeout=8,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("UBUNTU.md", result.stderr.decode())
        self.assertFalse(self.folder.exists())
