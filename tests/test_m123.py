"""Small in-memory time series written only inside a temporary directory."""
import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tools.soak_report import report, render


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.start = datetime(2026, 1, 1, tzinfo=UTC)
        self.data = {"started_utc": self.start.isoformat(), "version": "test", "status": "passed", "phases": []}
        self.add("quick", 300, 0, 0)

    def add(self, name, n, cadence, target):
        folder = self.root / name
        folder.mkdir()
        events = ["crash_unknown", "disconnect_resume", "locked_export", "process_contention"]
        checks = 0
        with (folder / "samples.jsonl").open("w", encoding="utf8") as stream:
            for i in range(1, n + 1):
                if not target and i != 1 and i % 25:
                    continue
                faults = cadence and (i - 1) % (3600 // cadence) == 0
                checks += int(faults)
                row = {"batch": i, "elapsed_s": round(1 + (i - 1) * target / n, 2) if target else i / 10,
                       "injected_timeouts": i % 5 == 0, "events": events if faults else [],
                       "rss_mib": 50, "handles": 12, "threads": 1, "size_mib": 2, "active": 0}
                print(json.dumps(row), file=stream)
        phase = {"name": name, "batches": n, "completed": n - n // 5, "partial": n // 5,
                 "target_s": target, "elapsed_s": target or 30, "cadence_s": cadence, "last": row,
                 "fault_checks": checks, "status": "passed", "calls": 0, "submissions": 0, "database": "ok",
                 "comments": n * 384 - 32 * (n // 5), "gaps": n // 5}
        if cadence:
            phase["median_drift"] = dict.fromkeys(["rss_mib", "handles", "threads"], 0)
        self.data["phases"].append(phase)

    def read(self, **options):
        self.data.setdefault("updated_utc", (self.start + timedelta(seconds=115230)).isoformat())
        (self.root / "status.json").write_text(json.dumps(self.data), encoding="utf8")
        return report(self.root, **options)

    def test_one_second_and_missing_stage_are_inconclusive(self):
        self.add("8h", 5, 30, 28800)
        self.data["phases"][-1]["elapsed_s"] = 1
        self.assertEqual(self.read()["status"], "unknown")

    def test_explicit_quick_cannot_be_mistaken_for_long(self):
        self.assertEqual(self.read()["status"], "unknown")
        quick = self.read(scope="quick")
        self.assertEqual((quick["scope"], quick["status"], quick["commit"]), ("quick", "passed", "unknown"))
        self.assertIn("仅快测", render(quick))
        self.assertEqual(quick["phases"][0]["samples"], 13)

    def test_full_minimum_counts_and_wall_time(self):
        self.add("8h", 951, 30, 28800)
        self.assertEqual(self.read()["status"], "unknown")
        self.add("24h", 713, 120, 86400)
        result = self.read()
        self.assertEqual((result["status"], result["evidence"]), ("passed", "sufficient"), render(result))
        self.assertEqual([p["fault_checks"] for p in result["phases"]], [0, 8, 24])
        self.data["updated_utc"] = (self.start + timedelta(seconds=1)).isoformat()
        self.assertEqual(self.read()["status"], "unknown")

    def test_malformed_series_or_inconsistent_totals_do_not_pass(self):
        self.add("8h", 960, 30, 28800)
        self.add("24h", 720, 120, 86400)
        self.assertEqual(self.read()["status"], "passed")
        phase = self.data["phases"][-1]
        for k, v in (("comments", 0), ("fault_checks", 0), ("submissions", 1), ("calls", 1), ("database", "bad"),
                     ("elapsed_s", 1), ("last", {}), ("median_drift", {"threads": 5})):
            with self.subTest(field=k):
                old, phase[k] = phase[k], v
                self.assertEqual(self.read()["status"], "unknown")
                phase[k] = old
        path = self.root / "24h" / "samples.jsonl"
        lines = path.read_bytes().splitlines(keepends=True)
        for k, v in (("batch", 2), ("events", ["wrong"]), ("active", 1), ("injected_timeouts", True),
                     ("elapsed_s", 1), ("elapsed_s", 800), ("handles", -10)):
            with self.subTest(sample=k):
                row = dict(json.loads(lines[2]), **{k: v})
                path.write_bytes(b"".join(lines[:2] + [json.dumps(row).encode() + b"\n"] + lines[3:]))
                result = self.read()
                self.assertEqual((result["status"], result["source_status"]), ("unknown", "passed"))
        path.write_bytes(b"".join(lines)[:-1])
        self.assertEqual(self.read()["status"], "unknown")

    def test_less_than_ninety_nine_percent(self):
        self.add("8h", 950, 30, 28800)
        self.add("24h", 712, 120, 86400)
        result = self.read()
        self.assertTrue(all(p["warnings"] for p in result["phases"][1:]))

    def test_missing_start_or_wrong_stage_order(self):
        self.data.pop("started_utc")
        self.assertEqual(self.read(scope="quick")["status"], "unknown")
        self.data["started_utc"] = self.start.isoformat()
        self.add("24h", 720, 120, 86400)
        self.add("8h", 960, 30, 28800)
        self.assertEqual(self.read()["status"], "unknown")

    def test_quick_requires_sparse_anchors_and_explicit_version_is_preserved(self):
        self.data["commit"] = "abcd123"
        result = self.read(scope="quick")
        self.assertEqual((result["version"], result["commit"]), ("test", "abcd123"))
        path = self.root / "quick" / "samples.jsonl"
        path.write_bytes(b"".join(path.read_bytes().splitlines(keepends=True)[1:]))
        self.assertEqual(self.read(scope="quick")["status"], "unknown")
