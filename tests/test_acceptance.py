"""Acceptance report tests use only local synthetic evidence or mocks."""
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from phoneflow import __version__
from tools import acceptance, check_release


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plan = self.root / "plan.json"
        self.check = {"name": "trial", "kind": "unittest", "environment": "Windows",
                      "file": "run.log", "version": __version__, "commit": "a" * 40}
        self.log = self.root / self.check["file"]

    def read(self, text=None, **changes):
        if text is not None:
            self.log.write_text(text, encoding="utf-8-sig")
        self.plan.write_text(json.dumps({"checks": [{**self.check, **changes}]}), "utf8")
        return acceptance.compare(self.plan)[0]

    def cli(self, *args):
        with redirect_stdout(StringIO()) as output:
            code = acceptance.main([str(self.plan), *args])
        return code, output.getvalue()

    def test_separate_versions_and_omissions(self):
        expected = self.read("...\nRan 3 tests in 0.073s\n\nOK\n", planned=3)
        self.assertEqual([expected[k] for k in acceptance.COUNTS], [3, 0, 0, 0])
        self.assertEqual(self.cli("--json")[0], 0)
        self.assertEqual(self.read(commit=None)["status"], "unknown")
        self.assertEqual(self.read(environment=None)["status"], "unknown")
        self.assertEqual(self.read(planned=5)["untested"], 2)
        missing = self.read(file="other.log", planned=4)
        self.assertEqual((missing["untested"], missing["passed"]), (4, None))
        self.assertEqual(self.cli()[0], 2)

    def test_skips_failures_interruption_and_malformed_input(self):
        for end, state, code in [("OK (skipped=1)", "skipped", 2),
                                 ("FAILED (errors=1, failures=1)", "failed", 1),
                                 ("OK (skipped=5)", "unknown", 2), ("", "stopped", 2)]:
            with self.subTest(end=end):
                row = self.read("private\nRan 3 tests in 1.007s\n" + end)
                self.assertEqual(row["status"], state)
                actual, report = self.cli()
                self.assertEqual(actual, code)
                self.assertNotIn("private", report)
        self.assertEqual(self.read("KeyboardInterrupt")["status"], "stopped")
        self.assertEqual(self.read("Ran 1 test in 1s\nFAILED (failures=3)")["status"], "failed")
        self.assertEqual(self.read("Ran 1 test in 1s\nOK\n" * 2)["status"], "unknown")
        self.assertEqual(self.read("Ran 0 tests in 0.01s\nOK")["status"], "unknown")

    def test_incomplete_soak_and_absent_samples(self):
        root = self.root / "long"
        root.mkdir()
        data = dict(status="passed", version=__version__, commit=self.check["commit"],
                    started_utc="2026-01-01T00:00:00+00:00", updated_utc="2026-01-01T00:00:32+00:00",
                    phases=[dict(name="quick", status="passed", batches=300, completed=240, partial=60,
                                 cadence_s=0, target_s=0, elapsed_s=30, last={})])
        (root / "status.json").write_text(json.dumps(data), "utf8")
        result = self.read(kind="soak", file="long")
        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["passed"])

    def test_soak_uses_long_scope_and_requires_matching_identity(self):
        root = self.root / "long"
        root.mkdir()
        source = dict(status="passed", evidence="sufficient", version=__version__,
                      commit=self.check["commit"], phases=[{"elapsed_s": 30}, {"elapsed_s": 28800},
                                                         {"elapsed_s": 86400}])
        with patch.object(acceptance.soak_report, "report", return_value=source) as report:
            row = self.read(kind="soak", file="long")
            report.assert_called_once_with(root.resolve(), scope="long")
            self.assertEqual((row["seconds"], row["passed"]), (115230, 1))
            source["commit"] = "unknown"
            row = self.read(kind="soak", file="long")
            self.assertEqual((row["status"], row["source_status"]), ("unknown", "passed"))
            self.assertIsNone(row["passed"])
            source.update(status="stopped", evidence="incomplete", commit=self.check["commit"])
            self.assertEqual(self.read(kind="soak", file="long")["status"], "stopped")

    def test_release_json_and_failure_redaction_without_invoking_a_process(self):
        with patch.object(check_release, "command", side_effect=AssertionError), \
                patch.object(check_release, "check", return_value="PhoneFlow " + __version__) as check:
            for fault, code in [(None, 0), (RuntimeError("private"), 1)]:
                check.side_effect = fault
                with redirect_stdout(StringIO()) as output:
                    self.assertEqual(check_release.main(["--json"]), code)
                text = output.getvalue()
                self.assertNotIn("private", text)
                payload = json.loads(text)
                # Synthetic release identity is independent of Git availability.
                payload["commit"] = self.check["commit"]
                row = self.read(json.dumps(payload), kind="release")
                self.assertEqual(row["status"], "passed" if code == 0 else "failed")
                self.assertEqual(self.cli()[0], code)
                self.assertEqual(self.read(kind="release", commit="b" * 40)["status"],
                                 "unknown" if code == 0 else "failed")

    def test_template_and_distinct_sources(self):
        template = Path(__file__).resolve().parents[1] / "docs" / "acceptance-template.json"
        self.plan.write_bytes(template.read_bytes())
        rows = acceptance.compare(self.plan)
        self.assertEqual({r["status"] for r in rows}, {"untested"})
        self.assertIn("未测", acceptance.render(rows))
        self.plan.write_text(json.dumps({"checks": [self.check, self.check]}), "utf8")
        with self.assertRaises(ValueError):
            acceptance.compare(self.plan)
        with self.assertRaises(ValueError):
            self.read(file="../outside.log")
