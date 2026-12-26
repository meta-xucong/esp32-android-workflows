"""Storage snapshots are opt-in, local, independent of the original work tree."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phoneflow import archive, stress, tasks
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.storage import open_store


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_ties_and_filters_are_applied_before_the_limit(self):
        with open_store(self.root) as store, store.db:
            for n in range(50):
                store.create({"flow": {"name": "f"}}, str(n))
            store.db.execute("UPDATE runs SET created_at='same',status='completed'")
            store.db.execute("UPDATE runs SET status='partial' WHERE run_id IN ('1','3','40')")
        self.assertEqual([r["run_id"] for r in archive.history(
            self.root, before="45", gaps=True, limit=2)["runs"]], ["40", "3"])
        self.assertEqual(archive.history(self.root, status="partial", before="3")["runs"][0]["run_id"], "1")

    def test_surviving_local_insert_order_and_cursor_after_sqlite_compaction(self):
        with open_store(self.root) as store:
            for name,stamp in (("first","2026-12-26T08:00:00+00:00"),("removed","2026-12-26T07:59:00+00:00"),("last","2026-12-26T07:58:00+00:00")):
                with patch("phoneflow.storage.timestamp",return_value=stamp):store.create({"flow":{"name":"f"}},name)
            with store.db:store.db.execute("DELETE FROM runs WHERE run_id='removed'")
            store.db.execute("VACUUM")
        self.assertEqual([r["run_id"] for r in archive.history(self.root)["runs"]],["last","first"])
        self.assertEqual([r["run_id"] for r in archive.history(self.root,before="last")["runs"]],["first"])
        with self.assertRaises(LookupError):archive.history(self.root,before="removed")

    def cli(self, *args):
        return dispatch(parse_args(["storage", "--work-dir", str(self.root), *args]))

    def test_archive_one_completed_read_rebuilds_without_duplicates(self):
        job = stress.start(self.root, topics=2, comments=4)
        rid = job["run_id"]
        other = stress.start(self.root, topics=1, comments=3, faults=True)
        with open_store(self.root) as store:
            self.assertLess(store.db.execute(
                "SELECT length(output) FROM steps WHERE run_id=? AND step_id='combined'", (rid,)).fetchone()[0], 100)
            self.assertEqual(len(store.load(rid)[1]["combined", "-"].output["rows"]), job["comments"])
        self.assertEqual(self.cli()["eligible"], 1)
        with self.assertRaises(PermissionError):
            self.cli("--archive", other["run_id"])
        with tasks.ownership(self.root, rid), self.assertRaises(tasks.AlreadyRunning):
            self.cli("--archive", rid)
        before = archive.snapshot(self.root, rid)
        copied = Path(self.cli("--archive", rid)["path"])
        self.assertEqual(archive.snapshot(copied, rid), before)
        self.assertEqual(len(archive.history(copied)["runs"]), 1)
        self.assertEqual(archive.export(copied, rid)["rows"], job["comments"])
        self.assertEqual(archive.snapshot(self.root, rid), before)

    def test_interrupted_copy_keeps_source(self):
        rid = stress.start(self.root, topics=1, comments=3)["run_id"]
        with patch("pathlib.Path.replace", side_effect=OSError("full")), self.assertRaises(OSError):
            self.cli("--archive", rid)
        self.assertFalse(list((self.root / ".local" / "archives").glob("*")))
        self.assertTrue(archive.export(self.root, rid)["rows"])

    def test_dispatch_or_unknown_state_is_protected(self):
        rid = stress.start(self.root, topics=1, comments=3)["run_id"]
        with open_store(self.root) as store, store.db:
            store.db.execute("INSERT INTO dispatches VALUES ('mock','q',?)", (rid,))
        with self.assertRaises(PermissionError):
            self.cli("--archive", rid)
        with open_store(self.root) as store, store.db:
            store.db.execute("DELETE FROM dispatches")
            store.db.execute("UPDATE steps SET status='unknown' WHERE run_id=?", (rid,))
        self.assertEqual(self.cli()["eligible"], 0)
