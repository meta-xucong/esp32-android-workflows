"""Local summaries with incomplete statistics and synthetic soak snapshots."""

import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from phoneflow import runtime, tasks
from phoneflow.device.commands import Control
from phoneflow.shortcut import describe
from phoneflow.storage import open_store
from tools.soak_report import main, render, report


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with open_store(self.root) as store:
            self.rid = store.create({"flow": {"name": "test", "steps": []}})

    def abandon(self):
        with open_store(self.root) as store, self.assertRaises(SystemExit):
            with tasks.managed(store, self.rid, Control()):
                raise SystemExit

    def test_only_interrupted(self):
        self.abandon()
        report = tasks.stats(self.root, self.rid)
        self.assertNotIn("elapsed_ms", report)
        text = describe(report)
        self.assertIn("未完成统计 1 次", text)
        self.assertIn("暂无数据", text)
        self.assertNotIn("累计", text)
        self.assertNotIn("已完成", text)

    def test_completed_then_abandoned(self):
        runtime.execute(self.root, run_id=self.rid, build_actions=lambda _: {})
        self.assertIn("统计覆盖 1/1", describe(tasks.stats(self.root)))
        self.abandon()
        text = describe(tasks.stats(self.root))
        self.assertIn("统计覆盖 1/2", text)
        self.assertIn("未完成统计 1 次", text)
        self.assertIn("累计", text)

    def test_no_attempts(self):
        self.assertIn("暂无统计", describe(tasks.stats(self.root)))


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = datetime(2026, 1, 1, tzinfo=UTC)
        self.status = self.root / "status.json"
        self.data = {"updated_utc": self.now.isoformat(), "status": "running", "phases": []}

    def add_phase(self, name, cadence, count=5):
        folder = self.root / name
        folder.mkdir()
        phase = {"name": name, "status": "running", "cadence_s": cadence, "batches": count,
                 "completed": count - count // 5, "partial": count // 5}
        self.data["phases"].append(phase)
        path = folder / "samples.jsonl"
        with path.open("w", encoding="utf8") as file:
            for i in range(1, count + 1):
                if cadence or i in (1, count):
                    print(json.dumps({"batch": i, "elapsed_s": i * cadence, "rss_mib": 40 + i,
                                      "injected_timeouts": i % 5 == 0}), file=file)
        return path

    def finish(self):
        self.data["phases"][-1].update(status="passed", calls=0, submissions=0, database="ok")

    def get(self, seconds=0):
        self.status.write_text(json.dumps(self.data), encoding="utf8")
        return report(self.root, self.now + timedelta(seconds=seconds))

    def test_transition_and_stale_status_are_not_success(self):
        self.add_phase("quick", 0, 25)
        self.finish()
        self.add_phase("8h", 30)
        self.assertEqual(self.get(121)["status"], "unknown")
        self.finish()
        self.assertEqual(self.get()["status"], "running")
        self.add_phase("24h", 120, 0)
        result = self.get(160)
        self.assertEqual((result["status"], result["current"]), ("running", "24h"))
        self.assertEqual(self.get(241)["status"], "unknown")
        self.data["status"] = "passed"
        self.assertEqual(self.get()["status"], "unknown")

    def test_sparse_quick_and_dense_samples_are_read_only(self):
        self.add_phase("quick", 0, 25)
        self.finish()
        self.add_phase("8h", 30)
        self.finish()
        self.data["status"] = "passed"
        self.data["phases"][-1]["median_drift"] = {"rss_mib": 2}
        result = self.get(86400)
        self.assertEqual((result["source_status"], result["status"]), ("passed", "unknown"))
        self.assertEqual([p["expected_partial"] for p in result["phases"]], [5, 1])
        self.assertIn("首尾窗口中位数变化", render(result))
        self.assertEqual(result["phases"][-1]["change_since_first"]["rss_mib"], 4)
        def fingerprint():
            return [(p, p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.rglob("*") if p.is_file()]
        before = fingerprint()
        render(report(self.root, self.now))
        self.assertEqual(before, fingerprint())

    def test_truncated_tail_and_ahead_of_snapshot(self):
        self.add_phase("quick", 0)
        self.finish()
        path = self.add_phase("8h", 30)
        with path.open("ab") as file:
            file.write(b'{"batch":')
        self.assertIn("末行未写完", render(self.get()))
        with path.open("ab") as file:
            file.write(b'6,"rss_mib":99}\n')
        self.assertEqual(self.get()["phases"][-1]["resources"]["rss_mib"], 45)
        path.write_bytes(b"not json\n")
        self.finish()
        self.data["status"] = "passed"
        self.assertEqual(self.get()["status"], "unknown")

    def test_cli_and_bad_injection_counts(self):
        self.add_phase("quick", 0)
        self.finish()
        self.add_phase("8h", 30)
        self.finish()
        self.add_phase("24h", 120)
        self.finish()
        self.data["status"] = "passed"
        self.get()
        with patch("sys.argv", ["soak_report.py", str(self.root), "--json"]), redirect_stdout(StringIO()) as out:
            self.assertEqual(main(), 2)
            self.assertEqual(json.loads(out.getvalue())["status"], "unknown")
        self.data["phases"][-1].update(completed=5, partial=0)
        result = self.get()
        self.assertEqual(result["status"], "unknown")
        self.assertIn("预期故障数不符", render(result))

    def test_failure_stop_missing_and_invalid_records(self):
        self.assertEqual(report(self.root)["status"], "unknown")
        self.add_phase("8h", 30)
        for state in ("failed", "stopped"):
            self.data.update(status=state, error="InterruptedError")
            self.assertEqual(self.get(10000)["status"], state)
            self.assertIn("InterruptedError", render(self.get()))
        self.data["phases"][0]["name"] = "../other"
        self.assertEqual(self.get()["status"], "unknown")
        self.status.write_bytes(b"{")
        self.assertIn("待确认", render(report(self.root)))
