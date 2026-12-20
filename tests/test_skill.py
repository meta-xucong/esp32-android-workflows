"""Exercise the skill from outside the repository. Never use a live device."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.install_skill import install


class SkillTests(unittest.TestCase):
    def test_reinstall_from_same_project_and_execute_outside_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            folder = install(home)
            self.assertEqual(folder, install(home))
            script = folder / "scripts" / "phone.py"
            result = subprocess.run([sys.executable, str(script), "quick", "cross_platform_review",
                                     "--param", "keyword=城市骑行", "--param", "posts=5",
                                     "--work-dir", str(home)], cwd=home, timeout=25, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = json.loads(result.stdout)
            self.assertEqual(summary["rows"], 7)
            self.assertTrue(Path(summary["path"]).is_file())
            rejected = subprocess.run([sys.executable, str(script), "run", "examples/publish/wechat-send.yaml"],
                                      cwd=home, capture_output=True, timeout=10)
            self.assertEqual(json.loads(rejected.stdout)["error"], "UnsupportedShortcut")
            (folder / "project.local.txt").write_text(str(home), encoding="utf-8")
            with self.assertRaises(FileExistsError):
                install(home)
