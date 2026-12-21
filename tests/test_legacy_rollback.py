"""Small synthetic legacy copies only. No device, process, or production directory."""
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from phoneflow import tasks
from phoneflow.storage import SCHEMA, open_store
from tools.backup_state import backup


class LegacyCopyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.old = self.root / "original" / ".local" / "runs.sqlite3"
        self.old.parent.mkdir(parents=True)
        self.rid = "a" * 32
        self.request = "00000000-0000-4000-8000-000000000001"
        self.step = {"action": "offline.probe", "id": "probe"}
        self.snapshot = {"flow": {"name": "legacy", "steps": [self.step]}}
        # Pin the historical subset rather than installing today's control schema.
        with closing(sqlite3.connect(self.old)) as db, db:
            db.executescript(SCHEMA.read_text("utf8"))
            db.executescript(SCHEMA.with_name("publish-v1.sql").read_text("utf8"))
            db.executescript("""
                CREATE TABLE button_events(source TEXT, boot TEXT, seq INTEGER, PRIMARY KEY(source,boot,seq));
                CREATE TABLE run_attempts(run_id TEXT, generation TEXT, started_at TEXT, version TEXT,
                    state TEXT, PRIMARY KEY(run_id,generation));
                INSERT INTO button_events VALUES('synthetic','boot0',2);
            """)
            db.execute("INSERT INTO runs VALUES (?,'legacy','mock','interrupted',?,'1','1')",
                       (self.rid, json.dumps(self.snapshot)))
            db.execute("INSERT INTO steps VALUES (?,'probe','-','offline.probe','unknown',1,NULL,?)",
                       (self.rid, "interrupted_submission"))
            db.execute("INSERT INTO dispatches VALUES ('mock',?,?)", (self.request, self.rid))
            db.execute("INSERT INTO run_attempts VALUES (?,'trial','1','old','abandoned')", (self.rid,))
        self.original = self.old.read_bytes()
        self.backup = backup(self.root / "original", timeout=5)

    def restore(self, name):
        root = self.root / name
        target = root / ".local" / "runs.sqlite3"
        target.parent.mkdir(parents=True)
        shutil.copyfile(self.backup, target)
        return root

    def test_idempotent_upgrade_preserves_history_and_unknown_result(self):
        root = self.restore("upgrade")
        for _ in range(2):
            with open_store(root) as store:
                snapshot, outcomes = store.load(self.rid)
                self.assertEqual(snapshot, self.snapshot)
                self.assertEqual(outcomes["probe", "-"].status, "unknown")
                self.assertFalse(store.claim("mock", self.request, self.rid, self.step, "-"))
                self.assertEqual(store.db.execute("SELECT * FROM button_events").fetchall(),
                                 [("synthetic", "boot0", 2)])
                self.assertEqual(store.db.execute("SELECT count(*) FROM button_boots").fetchone(), (0,))
                self.assertFalse(store.db.execute("PRAGMA foreign_key_check").fetchall())
            record = tasks.stats(root, self.rid)
            self.assertEqual(record["attempts"][0]["commit"], "unknown")
            self.assertIsNone(record["attempts"][0]["capabilities"])
            self.assertEqual(tasks.stats(root, self.rid, brief=True)["incomplete"], 1)
        self.assertEqual(self.old.read_bytes(), self.original)

    def test_rollback_is_a_separate_copy_and_newer_records_remain_intact(self):
        upgraded = self.restore("upgrade")
        with open_store(upgraded) as store:
            second = store.create(self.snapshot)
            self.assertTrue(store.claim("mock", "new-local-request", second, self.step, "-"))
        restored = self.restore("rollback") / ".local" / "runs.sqlite3"
        with closing(sqlite3.connect(restored.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(db.execute("SELECT run_id,status FROM runs").fetchall(), [(self.rid, "interrupted")])
            self.assertEqual(db.execute("SELECT request_id FROM dispatches").fetchall(), [(self.request,)])
            self.assertEqual(db.execute("SELECT status FROM steps").fetchone(), ("unknown",))
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"button_boots", "derived_inputs", "run_builds"}.isdisjoint(tables))
        with open_store(upgraded) as store:
            self.assertTrue(store.dispatched("mock", "new-local-request"))
            self.assertEqual(store.load(second)[1]["probe", "-"].status, "unknown")
        self.assertEqual(self.old.read_bytes(), self.original)
