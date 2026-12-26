"""M17 targeted offline checks. No physical device, server on loopback only."""
import json
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from phoneflow import entry, offline, tasks
from console_device import fixture_actions, fixture_phone
from phoneflow.console.__main__ import Desktop
from phoneflow.console.catalog import DEFAULTS, RequestError
from phoneflow.console.service import Console


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app, self.actions = fixture_phone(self, self.work)
        self.addCleanup(self.wait)

    def wait(self):
        until = time.monotonic() + 8
        while self.app.busy and time.monotonic() < until:
            time.sleep(.01)
        self.assertFalse(self.app.busy)

    def run_task(self, preset, **params):
        self.actions.return_value = fixture_actions(preset)
        job = self.app.start(dict(preset=preset, params={**DEFAULTS[preset], **params}, device="test"))
        self.wait()
        return self.app.detail(job["run_id"])

    def test_all_console_presets_use_configured_device_and_hide_fixtures(self):
        legacy = entry.launch(self.work, preset="douyin_feed")
        self.assertEqual(self.app.history()["runs"], [])
        with self.assertRaises(RequestError):
            self.app.detail(legacy["run_id"])
        for name in DEFAULTS:
            with self.subTest(name=name):
                row = self.run_task(name)
                self.assertEqual(row["mode"], "adb")
                self.assertIn(row["status"], ("completed", "partial"))
                self.assertEqual(row["form"]["preset"], name)
        self.assertEqual(len(self.app.history()["runs"]), len(DEFAULTS))

    def test_feedback_form_result_and_workbook(self):
        r = self.run_task("xhs_feedback", sort="comments", threads=1, min_likes=1000)
        self.assertTrue(r["feedback"])
        self.assertEqual(r["form"]["params"]["sort"], "comments")
        self.assertEqual(r["items"][0]["title"], "城市通勤车春天的路线")
        comments = [c for n in r["items"] for c in n["comments"]]
        self.assertTrue(all(c["commenter_name"] for c in comments))
        self.assertEqual(next(c for c in comments if c["id"] == "c07")["negators"], "不")
        self.assertEqual(sum(c["opinion"] in ("疑似负面", "褒贬并存") for c in comments), 4)
        report = self.app.action("export", {"run_id": r["run_id"], "format": "feedback"})
        book = load_workbook(self.app.file(report["token"]), read_only=True)
        self.addCleanup(book.close)
        self.assertIn("主题汇总", book.sheetnames)
        for params in ({"sort": "hidden"}, {"threads": 13}, {"min_likes": -5}, {"rules": "../demo.toml"}):
            with self.assertRaises(RequestError):
                self.app.start({"preset": "xhs_feedback", "params": params})

    def test_topic_modes_match_history_details_and_saved_workbook(self):
        # Deliberately include duplicate screen overlap, a short work and an empty one.
        posts = []
        for i, n in enumerate([14, 8, 3, 0, 12]):
            rows = [dict(id=str(j), text=f"第 {j} 条", screen=1 + j // 2, depth=int(j % 2))
                    for j in range(n)]
            posts.append(dict(ref=f"topic-{i}", title=f"AI培训 {i}", likes=10 - i, author_name="测试",
                              author_ref="author", comments_total=n, comments=rows[:1] + rows))
        self.actions.return_value = offline.registry({"fixture": {"xhs": posts}})
        for cap, expected in [(7, [7, 7, 3, 0, 7]), (-1, [14, 8, 3, 0, 12])]:
            with self.subTest(cap=cap):
                params = dict(keyword="AI培训", posts=5, comment_limit=cap)
                rid = self.app.start(dict(preset="xhs_feedback", params=params, device="test"))["run_id"]
                self.wait()
                result = self.app.detail(rid)
                self.assertEqual(result["form"]["params"]["comment_limit"], cap)
                self.assertEqual([len(p["comments"]) for p in result["items"]], expected)
                self.assertEqual(result["items"][3]["comment_reason"], "页面显示零评论")
                recent = self.app.history()["runs"][0]
                self.assertEqual((recent["run_id"], recent["posts"], recent["comments"]), (rid, 5, sum(expected)))
                self.assertEqual(recent["comment_limit"], cap)
                report = self.app.action("export", {"run_id": rid, "format": "feedback"})
                book = load_workbook(self.app.file(report["token"]), read_only=True)
                self.addCleanup(book.close)
                self.assertIn(f"选中 5 篇作品，其中 4 篇采到评论，合计 {sum(expected)} 条", book["采集概览"]["A2"].value)
                self.assertEqual([row[6] for row in book["作品明细"].iter_rows(min_row=5, values_only=True)], expected)
                self.assertEqual(len(list(book["评论原文"].iter_rows(min_row=5))), sum(expected))
                self.assertEqual([book["采集概览"][col+"5"].value for col in "BCDE"], [5, 4, sum(expected), 1])

    def test_douyin_forms_and_counts(self):
        result = self.run_task("douyin_interests", collect_limit=1, count=0, seconds=60)
        self.assertEqual((result["matched"], result["collected"], result["passed"]), (4, 1, 2))
        self.assertEqual(result["form"]["params"]["collect_limit"], 1)
        profile = self.run_task("douyin_creator", sort="likes", account="rider_demo")
        self.assertEqual(profile["shortfall"], 0)
        self.assertEqual([p["likes"] for p in profile["items"]], [920, 230])
        self.assertTrue(profile["items"][1]["pinned"])
        for key, params in (("douyin_interests", {"seconds": 0, "count": 0}),
                            ("douyin_creator", {"sort": "published"}), ("douyin.like", {})):
            with self.assertRaises(RequestError):
                self.app.start({"preset": key, "params": params})

    def test_cli_and_console_share_runs_and_export(self):
        self.actions.return_value = fixture_actions("cross_platform_review")
        run = entry.launch(self.work, preset="cross_platform_review", **self.app.access.binding("test"))
        rid = self.app.history()["runs"][0]["run_id"]
        self.assertEqual(rid, run["run_id"])
        self.assertEqual(self.app.detail(rid)["form"]["preset"], "cross_platform_review")
        report = self.app.action("export", dict(run_id=rid, format="json"))
        self.assertTrue(json.loads(self.app.file(report["token"]).read_text(encoding="utf8")))
        self.assertNotEqual(report["path"], run["path"])
        with self.assertRaises(RequestError):
            self.app.file(run["path"])

    def test_same_reference_two_platforms_repair_only_selected_then_other(self):
        posts = {p: [dict(ref="same", title="demo", author_ref=p, likes=5,
                          comments=[dict(id="one", text=p, screen=2)])] for p in ("douyin", "xhs")}
        for values in posts.values():
            values[0].update(screen=1, search_screens=1, keyword="demo")
        self.actions.return_value = offline.registry({"fixture": posts})
        run = entry.launch(self.work, preset="cross_platform_review", **self.app.access.binding("test"),
                           params={"keyword":"demo","comment_screens":1})
        rid, original = run["run_id"], Path(run["path"]).read_bytes()
        self.assertEqual(self.app.detail(rid)["gaps"], 2)
        for i, key in enumerate(("xhs", "douyin"), 1):
            rid = self.app.action("repair",dict(run_id=rid,platform=key,ref="same",device="test"))["run_id"]
            self.wait()
            dr = self.app.detail(rid)
            self.assertEqual(dr["gaps"], 2-i)
            self.assertEqual(dr["added"], 1)
            self.assertEqual(dr["events"][0]["action"], key + ".review")
            self.assertEqual(dr["events"][0]["count"], 1)
        result = self.app.action("export", {"run_id":rid})
        wb = load_workbook(result["path"],read_only=True)
        self.addCleanup(wb.close)
        self.assertEqual({r[1] for r in wb["评论原文"].iter_rows(min_row=5,values_only=True)}, {"xhs","douyin"})
        self.assertEqual(original,Path(run["path"]).read_bytes())

    def test_old_detail_keeps_view_and_export_without_repair_or_resume(self):
        from phoneflow.storage import open_store
        row=self.run_task("xhs_note_review",comment_screens=1)
        rid=row["run_id"]
        self.assertIs(row["history_resume_ready"],True)
        availability=[item["interaction_available"] for item in row["items"]]
        with open_store(self.work) as store:
            snap=store.snapshot(rid);snap.pop("source_input")
            with store.db:store.db.execute("UPDATE runs SET snapshot=? WHERE run_id=?",(json.dumps(snap),rid))
        with patch.object(self.app.access,"ready") as ready:
            detail=self.app.detail(rid)
            self.assertIs(detail["history_resume_ready"],False)
            self.assertFalse(any(item["eligible"] for item in detail["items"]))
            self.assertEqual([item["interaction_available"] for item in detail["items"]],availability)
            report=self.app.action("export",{"run_id":rid,"format":"json"})
            self.assertTrue(self.app.file(report["token"]).is_file())
            ready.assert_not_called()

    def test_invalid_target_never_silently_selects_next(self):
        row = self.run_task("xhs_note_review", posts=10)
        child = self.app.action("repair",dict(run_id=row["run_id"], platform="xhs",ref="missing",device="test"))
        self.wait()
        with self.assertRaises(RequestError):
            self.app.detail(child["run_id"])
        self.assertEqual(len(self.app.history()["runs"]),1)

    def test_stop_scoped_and_resume_original_number(self):
        reached = threading.Event()
        def slow(ctx, **kwargs):
            reached.set()
            ctx.control.pause(4)
            raise TimeoutError
        from phoneflow.runner import Action
        actions = fixture_actions("open_primary_wechat")
        with patch.dict(actions, {"wechat.open": Action(slow)}):
            self.actions.return_value = actions
            job = self.app.start({"preset":"open_primary_wechat","device":"test"})
            self.assertTrue(reached.wait(3))
            self.assertEqual(self.app.detail(job["run_id"])["status"], "running")
            with self.assertRaises(RequestError):
                self.app.start({"preset":"douyin_feed","device":"test"})
            self.assertEqual(self.app.action("stop",job)["status"], "stop_requested")
            self.wait()
        self.assertEqual(self.app.detail(job["run_id"])["status"],"interrupted")
        self.assertEqual(self.app.action("resume",dict(job,device="test")),job)
        self.wait()
        self.assertEqual(tasks.status(self.work,job["run_id"])["status"],"completed")

    def test_batch_copy_and_template_persistence(self):
        row = self.run_task("cross_platform_review", keyword="城市骑行，跑步,跑步", budget_s=20)
        self.assertEqual(row["workflow"],"batch_review")
        form = row["form"]
        self.assertEqual(form["params"]["keyword"],"城市骑行，跑步")
        self.assertEqual(form["params"]["budget_s"],20)
        saved = self.app.templates.update(dict(form, title="通勤",pinned=True,device="real",permit="secret"))
        fresh = Console(self.work)
        self.assertEqual(fresh.options()["templates"],saved)
        self.assertEqual(set(saved[0]),{"preset","params","id","title","pinned"})
        renamed = fresh.templates.update(dict(saved[0],title="改名"))
        self.assertEqual(len(renamed),1)
        self.assertEqual(self.app.templates.update(renamed[0],remove=True),[])

    def test_rejects_other_actions_devices_params(self):
        for body in [dict(preset="wechat.send"),dict(preset="douyin_feed",params={"count":-1}),
                     dict(preset="xhs_note_review",params={"permit":"x"}),
                     dict(preset="douyin_feed",device="not-configured")]:
            with self.assertRaises(RequestError):
                self.app.start(body)
        self.assertFalse(self.app.history()["runs"])

    def test_failure_releases_device_for_next_task(self):
        with patch("phoneflow.entry.launch", side_effect=PermissionError("private location")):
            job = self.app.start({"preset": "douyin_feed", "device":"test"})
            self.wait()
        with self.assertRaises(RequestError) as failed:
            self.app.detail(job["run_id"])
        self.assertNotIn("private", str(failed.exception))
        self.assertEqual(self.run_task("douyin_feed")["status"], "completed")

    def test_empty_result_and_reopened_workspace(self):
        result = self.run_task("cross_platform_review", keyword="找不到的关键词")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["state"], "empty")
        self.assertEqual(Console(self.work).detail(result["run_id"])["items"], [])

    def test_original_device_required_for_resume(self):
        from phoneflow.storage import open_store
        with open_store(self.work) as store:
            rid = store.create({"mode":"adb", "device":"phone-A", "flow":{"name":"douyin_feed","steps":[]}})
        with patch("phoneflow.live.execute") as live:
            with self.assertRaises(RequestError):
                self.app.action("resume", {"run_id":rid, "device":"phone-B"})
            live.assert_not_called()

    def test_two_configured_aliases_profile_only_no_devices_touched(self):
        configs = []
        for alias in ("A","B"):
            path=self.work / (alias+".toml")
            path.write_text(f'[device]\ndriver="adb"\nserial="fake-private-{alias}"\nalias="{alias}"\n[apps.wechat]\nprofile="main"\nallowed_recipients=["private"]',encoding="utf8")
            configs.append(path)
        with patch("phoneflow.live.execute") as live:
            opts=Console(self.work,configs).options()
            self.assertEqual([i["alias"] for i in opts["devices"]],["A","B"])
            self.assertNotIn("private",json.dumps(opts))
            self.assertNotIn("demo",opts)
            live.assert_not_called()

    def test_http_export_offline_preserves_the_whole_report(self):
        row = self.run_task("xhs_feedback", comment_limit=2)
        request = {"run_id": row["run_id"], "format": "feedback"}
        with Desktop(self.work, [], 0) as server:
            server.local = self.app
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def export():
                    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=8)
                    try:
                        conn.request("POST", "/api/export", json.dumps(request),
                                     {"Content-Type": "application/json", "X-PhoneFlow": "console"})
                        res = conn.getresponse()
                        return res.status, json.loads(res.read())
                    finally:
                        conn.close()

                with patch("phoneflow.console.access.screen.connected_phone", side_effect=OSError) as connected:
                    status, file = export()
                    connected.assert_not_called()
                    for token,expected in ((file["token"],200),("not-a-token",400)):
                        conn=HTTPConnection("127.0.0.1",server.server_port,timeout=4)
                        try:
                            conn.request("GET","/api/download?token="+token)
                            res=conn.getresponse();self.assertEqual(res.status,expected);res.read()
                        finally:conn.close()
                    connected.assert_not_called()
                self.assertEqual(status, 200)
                book = load_workbook(self.app.file(file["token"]), read_only=True)
                self.addCleanup(book.close)
                rows = list(book["评论原文"].iter_rows(min_row=5, values_only=True))
                self.assertEqual(len(rows), sum(len(item["comments"]) for item in row["items"]))
                self.assertGreater(len(rows), 0)
                self.assertTrue(all(len(item["comments"]) <= 2 for item in row["items"]))
            finally:
                server.shutdown()
                thread.join(3)

    def test_http_scoping_and_legacy_routes(self):
        with Desktop(self.work, [], 0) as server:
            t=threading.Thread(target=server.serve_forever,daemon=True)
            t.start()
            try:
                def request(path, body=None, **extra):
                    with self.subTest(path=path):
                        conn=HTTPConnection("127.0.0.1",server.server_port,timeout=8)
                        try:
                            conn.request("POST" if body else "GET",path,body=json.dumps(body) if body else None,
                                         headers={"Content-Type":"application/json","X-PhoneFlow":"console",**extra})
                            res=conn.getresponse()
                            return res.status,res.read()
                        finally:
                            conn.close()
                self.assertEqual(request("/api/start",{"preset":"douyin_feed"},Origin="http://example.invalid")[0],403)
                for _ in range(16):
                    self.assertEqual(request("/api/start",{"preset":"douyin_feed"},Origin="http://example.invalid")[0],403)
                    self.assertEqual(request("/api/demo/start",{"preset":"douyin_feed"})[0],404)
                    self.assertEqual(request("/api/start",{"preset":"douyin_feed"},**{"X-PhoneFlow":""})[0],403)
                self.assertEqual(request("/api/history",Host="example.invalid")[0],403)
                self.assertEqual(request("/api/history",**{"X-PhoneFlow":""})[0],403)
                self.assertEqual(request("/../config/local.toml")[0],404)
                for path in ("/api/demo/history", "/api/demo/export", "/api/demo/download?token=x",
                             "/api/demo/start", "/api/no/start"):
                    self.assertEqual(request(path)[0], 404)
                self.assertEqual(request("/api/demo/start",{"preset":"douyin_feed"})[0], 404)
                self.assertEqual(request("/api/start",{"preset":"douyin_feed"})[0], 400)
                self.assertEqual(request("/api/save",{"preset":"douyin_feed","title":"a"})[0],409)
                self.assertEqual(json.loads(request("/api/phones")[1]),{"phones":[]})
                self.assertEqual(json.loads(request("/api/history")[1])["runs"],[])
            finally:
                server.shutdown()
                t.join(3)
