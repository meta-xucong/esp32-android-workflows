import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phoneflow import entry, fleet, fleet_store, templates
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.console.service import Console
from phoneflow.storage import open_store


class TemplateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "plan.json"
        self.devices = {"one": "unused-A", "two": "unused-B"}
        self.form = self.cli("save", "--title", "双平台", "--preset", "cross_platform_review",
                             "--param", "posts=1", "--param", "keyword=城市骑行")["template"]

    def cli(self, *args):
        return dispatch(parse_args(["template", *args, "--work-dir", str(self.root)]))

    def test_save_copy_edit_and_override_share_console_store(self):
        uid = self.form["id"]
        self.assertEqual(Console(self.root).options()["templates"][0], self.form)
        clone = self.cli("copy", "--id", uid, "--param", "posts=3")["template"]
        self.assertNotEqual(clone["id"], uid)
        self.cli("edit", "--id", uid, "--param", "posts=2", "--title", "修改")
        with patch("phoneflow.live.execute", side_effect=AssertionError):
            run = self.cli("run", "--id", uid, "--param", "posts=4")
        self.assertEqual(run["status"], "completed")
        with open_store(self.root) as store:
            self.assertEqual(store.snapshot(run["run_id"])["flow"]["params"]["posts"], 4)
        self.assertEqual(self.cli("show", "--id", uid)["template"]["params"]["posts"], 2)
        self.assertEqual(self.cli("show", "--id", clone["id"])["template"]["params"]["posts"], 3)
        self.assertEqual(len(self.cli("list")["templates"]), 2)

    def test_distribute_and_all_with_repeated_keywords(self):
        spec = {"template_id": self.form["id"], "keywords": [" A ", "B", "A", "C"], "params": {"posts": 3}}
        tasks = templates.split(self.root, self.devices, spec, fleet.PRESETS)
        self.assertEqual([(t["device"], t["params"]["keyword"]) for t in tasks],
                         [("one", "A"), ("two", "B"), ("one", "C")])
        self.assertTrue(all(t["params"]["posts"] == 3 for t in tasks))
        spec.update(allocation="all")
        tasks = templates.split(self.root, self.devices, spec, fleet.PRESETS)
        self.assertEqual([t["device"] for t in tasks], ["one", "two"] * 3)

    def test_queued_jobs_keep_their_snapshot_even_after_template_change(self):
        uid = self.form["id"]
        plan = {"workers": 1, "devices": self.devices, "split": {"template_id": uid,
                "keywords": ["城市骑行", "骑行"]}}
        self.path.write_text(json.dumps(plan), encoding="utf8")
        launch = entry.launch
        called = []
        def stop(*args, **kwargs):
            if called:
                raise KeyboardInterrupt
            called.append(1)
            return launch(*args, **kwargs)
        with patch("phoneflow.entry.launch", side_effect=stop):
            first = fleet.run(self.root, self.path)
        self.cli("edit", "--id", uid, "--param", "posts=4")
        resumed = fleet.resume(self.root, first["fleet_id"])
        new = fleet.run(self.root, self.path)
        with open_store(self.root) as store:
            def values(result):
                return [store.snapshot(j["run_id"])["flow"]["params"]["posts"] for j in result["jobs"]]
            self.assertEqual(values(resumed), [1, 1])
            self.assertEqual(values(new), [4, 4])
            _, plan = fleet_store.load(store, resumed["fleet_id"])
            self.assertEqual(len(plan["templates"]), 1)
            self.assertNotIn("template_id", plan["jobs"][0])

    def test_no_implicit_device_or_write_action(self):
        for spec in ({"preset": "wechat.send"}, {"template_id": self.form["id"], "keywords": []},
                     {"preset": "douyin_feed"}, {"preset": "cross_platform_review", "params": {"permit": "x"}},
                     {"template_id": self.form["id"], "allocation": "automatic"}):
            with self.assertRaises((ValueError, templates.RequestError)):
                templates.split(self.root, self.devices, spec, fleet.PRESETS)
        self.assertNotIn("device", self.form)
        self.assertNotIn("permit", self.form)
