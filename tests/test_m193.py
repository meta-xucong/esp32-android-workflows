import json
import subprocess
import sys

from test_m191 import OfflineCase

from phoneflow.assistant import api
from tools.install_skill import install


class SkillEntry(OfflineCase):
    def test_lost_private_source_returns_a_gap_without_reopening_phone(self):
        rid = self.run_fixture("wechat_recent", kind="group", target="项目讨论组")
        task = api.execute(
            self.work, "create", {"goal": "梳理", "kind": "message", "run_id": rid, "private": True}
        )
        report = next((self.work / "outputs" / rid).glob("*/wechat.json"))
        report.rename(report.with_suffix(".archived"))
        data = api.execute(self.work, "next", {"id": task["id"], "private": True})
        self.assertTrue(all(item["source_missing"] and item["content"] is None for item in data["items"]))

    def test_installed_skill_via_pipe(self):
        script = install(self.work) / "scripts" / "phone.py"

        def call(action, payload):
            result = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    "assistant",
                    action,
                    "--work-dir",
                    str(self.work),
                    "--input",
                    "-",
                ],
                input=json.dumps(payload, ensure_ascii=False).encode(),
                cwd=self.work,
                capture_output=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        made = call("create", {"run_id": self.run_fixture(posts=5), "goal": "比较意见", "limit": 3})
        batch = call("next", {"id": made["id"], "size": 2})
        self.assertEqual(len(batch["items"]), 2)
        self.assertTrue(batch["more"])
        self.assertFalse(batch["can_publish"])
        self.assertEqual(batch["mode"], "mock")
        self.assertEqual(batch["goal"], "比较意见")
        self.assertEqual(call("jobs", {})["jobs"][0]["id"], made["id"])

    def test_bounded_context_and_private_consent(self):
        rid = self.run_fixture("wechat_recent", kind="group", target="项目讨论组")
        task = api.execute(
            self.work, "create", {"goal": "梳理", "kind": "message", "run_id": rid, "private": True}
        )
        with self.assertRaises(PermissionError):
            api.execute(self.work, "next", {"id": task["id"]})
        with self.assertRaises(ValueError):
            api.execute(self.work, "next", {"id": task["id"], "private": True, "size": 41})
        self.assertTrue(api.execute(self.work, "next", {"id": task["id"], "private": True})["items"])
        self.assertNotIn("排期", str(api.execute(self.work, "show", {"id": task["id"]})))
        for action in ("publish", "ready", "run", "wechat.send"):
            with self.assertRaises(ValueError):
                api.execute(self.work, action, {})
