"""Installer contract. Use a disposable home, never a real skill library."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import install


class SkillInstallTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="imagedpi test ")
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "测试 用户"
        self.codex = self.home / "custom" / "skills" / install.NAME
        self.buddy = self.home / ".workbuddy" / "skills" / install.NAME
        self.env = patch.dict(os.environ, {"CODEX_HOME": str(self.home / "custom")})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_targets(self):
        self.assertEqual(install.targets("codex", self.home), [self.codex])
        self.assertEqual(install.targets("workbuddy", self.home), [self.buddy])
        with patch.dict(os.environ, {"CODEX_HOME": ""}):
            self.assertEqual(install.targets("codex", self.home),
                             [self.home / ".codex" / "skills" / install.NAME])

    def test_both_and_duplicate(self):
        with patch.object(install, "runtime", return_value=Path(sys.executable)):
            install.deploy("both", self.home)
        for folder in (self.buddy, self.codex):
            self.assertTrue((folder / "SKILL.md").is_file())
            scripts = folder / "scripts"
            self.assertTrue((scripts / "engine" / "image_label.py").is_file())
            self.assertEqual((scripts / "python.txt").read_text(encoding="utf8").strip(), sys.executable)
            self.assertFalse(list(folder.rglob("*.pyc")))
        marker = self.codex / "SKILL.md"
        marker.write_text("custom", encoding="utf8")
        with self.assertRaises(FileExistsError):
            install.deploy("both", self.home)
        self.assertEqual(marker.read_text(encoding="utf8"), "custom")

    def test_conflict_before_runtime(self):
        self.buddy.mkdir(parents=True)
        with patch.object(install, "runtime") as runtime:
            with self.assertRaises(FileExistsError):
                install.deploy("both", self.home)
            runtime.assert_not_called()
        self.assertFalse(self.codex.exists())

    def test_reject_alias(self):
        with patch.dict(os.environ, {"CODEX_HOME": str(self.home / ".workbuddy")}):
            with self.assertRaises(ValueError):
                install.deploy("both", self.home)

    def test_runtime_is_local_and_checked(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.home / "local")}), \
                patch.object(install.subprocess, "run") as runner:
            executable = install.runtime(self.home)
        self.assertTrue(executable.is_relative_to(self.home / "local"))
        setup, dependencies, probe = runner.call_args_list
        self.assertIn("venv", setup.args[0])
        self.assertIn("--only-binary=:all:", dependencies.args[0])
        self.assertEqual(probe.args[0][0], str(executable))
        self.assertTrue(all(call.kwargs["check"] for call in runner.call_args_list))

    def test_isolated_entry(self):
        # Requires the skill's Python dependencies.
        with patch.object(install, "runtime", return_value=Path(sys.executable)):
            install.deploy("workbuddy", self.home)
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8",
             str(self.buddy / "scripts" / "prepare.py"), "--help"],
            cwd=self.home, capture_output=True, encoding="utf8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--ready", result.stdout)
