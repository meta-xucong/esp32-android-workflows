"""Isolated assistant HTTP tests. Only a temporary database and the fixture registry."""

import json
from contextlib import ExitStack, contextmanager
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from console_device import fixture_actions

from phoneflow import entry, live
from phoneflow.assistant.api import execute
from phoneflow.console.__main__ import Desktop
from phoneflow.console.access import AccessError
from phoneflow.device.queue import Foreground


@contextmanager
def isolated():
    with TemporaryDirectory() as folder, ExitStack() as stack:
        work = Path(folder)
        config = work / "test.toml"
        config.write_text('[device]\ndriver="adb"\nalias="办公手机"\nserial="fixture-only"\n', encoding="utf8")
        stack.enter_context(
            patch("phoneflow.device.commands.Process.run", side_effect=AssertionError("No ADB"))
        )
        stack.enter_context(
            patch("phoneflow.live.Foreground", lambda key: Foreground(key, work / ".local/locks"))
        )
        registry = stack.enter_context(patch.object(live, "registry"))

        def fixture(preset, **params):
            registry.return_value = fixture_actions(preset)
            return entry.launch(work, preset=preset, params=params, device="办公手机", config=config)["run_id"]

        server = stack.enter_context(Desktop(work, [config], 0))
        stack.enter_context(
            patch.object(server.local.access, "phones", return_value=[{"alias": "办公手机", "status": "ready"}])
        )
        stack.enter_context(patch.object(server.local.access, "require_connection"))
        # Never allow the fixture service to resolve a real device.
        stack.enter_context(
            patch("phoneflow.device.screen.connected_phone", side_effect=AssertionError("No phone"))
        )
        yield server, work, fixture


def seed(work, fixture):
    rid = fixture("cross_platform_review", posts=5)
    execute(
        work,
        "save-profile",
        {
            "name": "出行观察员",
            "revision": 0,
            "persona": "城市骑行爱好者",
            "rules": "只问具体路段，不猜测原因。",
            "style": "简洁、自然",
        },
    )
    task = execute(
        work,
        "create",
        {
            "run_id": rid,
            "goal": "找出骑行路上不方便的地方，拟好追问",
            "profile": "出行观察员",
            "policy": "draft",
            "limit": 2,
        },
    )
    data = execute(work, "next", {"id": task["id"]})
    decisions, drafts = [], []
    for item in data["items"]:
        text, n = item["content"]["text"], item["number"]
        match = "补水" in text or "颠" in text
        decisions.append(
            {
                "number": n,
                "choice": "candidate" if match else "skip",
                "reason": "提到了具体困难，可以了解位置。" if match else "这次先看其他问题。",
            }
        )
        if "补水" in text:
            drafts.append({"number": n, "text": "你说的那段骑行路线，哪里最不方便补水？"})
        if "颠" in text:
            drafts.append({"number": n, "fact": "这段路在哪里？需要补充路段信息。"})
    execute(work, "decide", {"id": task["id"], "revision": 1, "items": decisions})
    return execute(work, "draft", {"id": task["id"], "revision": 2, "items": drafts})


class Panel(TestCase):
    def setUp(self):
        self.server, self.work, self.fixture = self.enterContext(isolated())
        self.task = seed(self.work, self.fixture)
        worker = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(self.server.shutdown)

    def req(self, params="", body=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request(
                "POST" if body is not None else "GET",
                "/api/assistant" + params,
                json.dumps(body) if body is not None else None,
                {"X-PhoneFlow": "console", "Content-Type": "application/json"},
            )
            result = conn.getresponse()
            return result.status, json.loads(result.read())
        finally:
            conn.close()

    def test_scoped_http_review_and_stale_write(self):
        mock = entry.launch(self.work, preset="xhs_feedback")
        other = execute(self.work, "create", {"run_id": mock["run_id"], "goal": "不可见"})
        self.assertEqual(len(self.req()[1]["jobs"]), 1)
        self.assertEqual(self.req("?id=" + other["id"])[0], 400)
        self.assertEqual(self.req(body={"id": other["id"], "revision": 1, "operation": "pause"})[0], 400)
        path = "?id=" + self.task["id"]
        items = self.req(path + "&state=drafted")[1]["items"]
        self.assertEqual(len(items), 1)
        choice = {
            "id": self.task["id"],
            "revision": 3,
            "operation": "review",
            "choice": "keep",
            "number": items[0]["number"],
        }
        self.assertEqual(self.req(body=choice)[0], 200)
        self.assertIn("已经更新", self.req(body=choice)[1]["error"])
        self.assertEqual(self.req(path)[1]["counts"]["kept"], 1)
        self.assertEqual(self.req(body={**choice, "operation": "send"})[0], 400)
        self.assertEqual(self.req("?view=profiles")[1]["profiles"][0]["name"], "出行观察员")

    def test_private_count_only_and_disconnect(self):
        rid = self.fixture("wechat_recent", kind="group", target="项目讨论组")
        job = execute(
            self.work, "create", {"run_id": rid, "kind": "message", "private": True, "goal": "敏感事项"}
        )
        result = self.req("?id=" + job["id"])[1]
        self.assertFalse(result["items"])
        self.assertNotIn("敏感事项", str(self.req()))
        self.assertNotIn("项目讨论组", str(result))
        self.server.local.access.require_connection.side_effect = AccessError("offline", "未连接")
        self.assertEqual(self.req()[0], 409)
        code, saved=self.req("?id="+job["id"]+"&offline=1")
        self.assertEqual(code,200);self.assertFalse(saved["items"]);self.assertNotIn("项目讨论组",str(saved))
        self.assertEqual(self.req("?offline=1")[0],409)
        self.assertEqual(self.req(body={"operation": "pause"})[0], 409)

    def test_same_alias_reconfigured_cannot_access_old_tasks(self):
        path = self.server.local.devices["办公手机"][0]
        path.write_text(path.read_text(encoding="utf8").replace("fixture-only", "different"), encoding="utf8")
        self.assertFalse(self.req()[1]["jobs"])
        self.assertEqual(self.req("?id=" + self.task["id"])[0], 400)

    def test_attention_reaches_older_reviews(self):
        from phoneflow.assistant.records import database

        with database(self.work, write=True) as db:
            for i in range(51):
                db.execute(
                    """INSERT INTO jobs(id,source,goal,kind,policy,settings,max_targets,phase,created,updated)
                           SELECT ?,source,goal,kind,policy,settings,max_targets,'done',created,'2099' FROM jobs
                           WHERE id=?""",
                    (str(i), self.task["id"]),
                )
        self.assertTrue(self.req()[1]["more"])
        self.assertEqual([r["id"] for r in self.req("?view=attention")[1]["jobs"]], [self.task["id"]])
