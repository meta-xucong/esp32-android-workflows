"""Candidate packaging and state hand-off. All workspaces and data are synthetic."""

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

from phoneflow import __version__, tasks
from tools.backup_state import backup
from tools.build_release import pack, public_path
from tools.install_skill import install

ROOT = Path(__file__).resolve().parents[1]


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="PhoneFlow 测试 ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_wal_records_are_in_single_file_and_old_snapshots_survive(self):
        local = self.root / ".local"
        local.mkdir()
        with closing(sqlite3.connect(local / "runs.sqlite3")) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA wal_autocheckpoint=0")
            db.execute("CREATE TABLE demo (n INTEGER)")
            for n in (1, 2):
                with db:
                    db.execute("INSERT INTO demo VALUES (?)", (n,))
                self.assertTrue((local / "runs.sqlite3-wal").exists())
                path = backup(self.root)
                if n == 1:
                    before = path
            self.assertNotEqual(path, before)
            with self.assertRaises(TimeoutError):
                backup(self.root, timeout=0)
            self.assertEqual(len(list(path.parent.iterdir())), 2)
        for saved, count in ((before, 1), (path, 2)):
            with closing(sqlite3.connect(saved.as_uri() + "?mode=ro&immutable=1", uri=True)) as restored:
                self.assertEqual(restored.execute("SELECT count(*) FROM demo").fetchone(), (count,))

    def test_missing_database_is_not_created(self):
        with self.assertRaises(FileNotFoundError):
            backup(self.root)
        self.assertFalse((self.root / ".local").exists())

    def test_version_line_accepts_crlf_worktree_bytes(self):
        stream=io.BytesIO()
        raw=(ROOT / "phoneflow/__init__.py").read_bytes().replace(b"\r\n",b"\n").replace(b"\n",b"\r\n")
        with tarfile.open(fileobj=stream,mode="w") as tar:
            member=tarfile.TarInfo("phoneflow/__init__.py");member.size=len(raw)
            tar.addfile(member,io.BytesIO(raw))
        target=pack(stream.getvalue(),"a"*40,1700000000,self.root)
        self.assertIn(__version__,target.name)

    def test_package_is_repeatable_and_windows_launchers_use_crlf(self):
        def build(index, newline):
            stream = io.BytesIO()
            version = (ROOT / "phoneflow/__init__.py").read_bytes()
            with tarfile.open(fileobj=stream, mode="w") as tar:
                for name, data in [("phoneflow/__init__.py", version), ("中文.cmd", b"@echo off" + newline)]:
                    entry = tarfile.TarInfo(name)
                    entry.size = len(data)
                    tar.addfile(entry, io.BytesIO(data))
            folder = self.root / str(index)
            folder.mkdir()
            return pack(stream.getvalue(), "a" * 40, 1700000000, folder)

        first = build(1, b"\n")
        second = build(2, b"\r\n")
        self.assertIn(__version__, first.name)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with ZipFile(first) as package:
            self.assertEqual(package.read(first.stem + "/中文.cmd"), b"@echo off\r\n")
            self.assertEqual(package.comment, b"a" * 40)

    def test_public_archive_excludes_local_files_and_parent_paths(self):
        self.assertTrue(public_path("config/local.example.toml"))
        self.assertTrue(public_path("phoneflow/local.py"))
        for name in (".local/input/data", "config/local.toml", "outputs/a.json", "X/LOGS/a",
                     ".env", "private.pem", "demo.sqlite3", "project.local.txt", "screenshots/a.png",
                     "docs/extra.jpg", "console/public/screen.png", "new.jpeg", "photo.webp",
                     "secrets/key.json", "runtime/tokens.json", "artifacts/private.json", "x.local.toml",
                     "private.p12", "private.har", "capture.mp4", "messages.jsonl", "export.csv",
                     "assistant.sqlite3-wal", "adbkey-old", "venv/file.py", "node_modules/pkg/index.js",
                     "../a", "D:/sensitive", "dir\\file", "/outside"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                public_path(name)

    def test_private_media_never_in_source_package(self):
        for extension in ("wav","mp3","m4a","aac","flac","ogg","opus","webm","mkv","mov","mp4","wma","aiff","amr"):
            with self.subTest(extension=extension),self.assertRaises(ValueError):
                public_path("assets/private-original."+extension)

    def test_changed_asset_under_reviewed_name_cannot_enter_package(self):
        path = "console/public/mark.png"
        self.assertEqual(public_path(path).as_posix(), path)
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as tar:
            entry = tarfile.TarInfo(path)
            entry.size = 7
            tar.addfile(entry, io.BytesIO(b"changed"))
        with self.assertRaisesRegex(ValueError, "Review changed public asset"):
            pack(stream.getvalue(), "a" * 40, 1700000000, self.root)

    @unittest.skipUnless(shutil.which("git"), "Git is required to test source selection")
    def test_reviewed_assets_are_visible_to_git_but_other_captures_stay_private(self):
        # Test a fresh checkout's rules, including paths already tracked in this one.
        shutil.copyfile(ROOT / ".gitignore", self.root / ".gitignore")
        subprocess.run(["git", "init", "--quiet"], cwd=self.root, timeout=10, check=True)
        assets = json.loads((ROOT / "contracts/public-assets.json").read_text(encoding="utf-8"))
        private = {"docs/m47-unified-ai/ui-evidence/private.png",
                   "docs/m48-spectrum/ui-evidence/private.png",
                   "docs/m49-wechat-service/ui-evidence/private.png",
                   "config/local.vivo.toml", ".local/vivo-ble-lab/before.bin"}
        data = "\0".join([*assets, *sorted(private)]) + "\0"
        ignored = subprocess.check_output(
            ["git", "check-ignore", "--no-index", "-z", "--stdin"], cwd=self.root,
            input=data.encode("utf-8"), timeout=10)
        self.assertEqual(set(ignored.decode("utf-8").strip("\0").split("\0")), private)

    def test_version_runs_without_state_or_configuration(self):
        out = subprocess.check_output([sys.executable, "-m", "phoneflow", "--version"],
                                      cwd=self.root, env={**os.environ, "PYTHONPATH": str(ROOT)}, timeout=15)
        self.assertEqual(out.decode().strip(), "PhoneFlow " + __version__)
        self.assertFalse((self.root / ".local").exists())

    def test_installed_skill_and_shortcut_run_stress_offline(self):
        skill = install(self.root / "codex") / "scripts" / "phone.py"
        args = ["stress", "--topics", "2", "--comments", "5", "--work-dir", str(self.root)]
        summary = subprocess.check_output([sys.executable, str(skill), *args], cwd=self.root, timeout=35)
        result = json.loads(summary)
        self.assertEqual((result["mode"], result["comments"]), ("mock", 30))
        self.assertEqual(tasks.stats(self.root, result["run_id"])["device_calls"], 0)
        env = {**os.environ, "PYTHONUTF8": "1"}
        output = subprocess.check_output([sys.executable, "-m", "phoneflow.shortcut", *args],
                                         cwd=ROOT, env=env, timeout=35).decode("utf-8")
        self.assertIn("离线模拟", output)
        self.assertIn("stress.json", output)
        self.assertEqual(tasks.status(self.root)["comments"], 30)
        self.assertEqual(tasks.stats(self.root)["device_calls"], 0)
