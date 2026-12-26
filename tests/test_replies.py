"""T10. No real device, serial port, model, credentials or external messages."""

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from phoneflow import entry, offline, replies, tasks
from phoneflow.device.commands import DeviceOffline
from phoneflow.device.queue import Foreground
from phoneflow.publishing import Permit, TargetUnavailable
from phoneflow.runner import Action
from phoneflow.storage import open_store

REQUEST, DRAFT, RESULT = json.loads((entry.EXAMPLES / "reply-events.json").read_text(encoding="utf-8"))
RID = REQUEST["request_id"]


class ReplyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run_id = entry.launch(self.root, preset="cross_platform_review", params={"posts": 5})["run_id"]
        self.tap = Mock()
        self.prepare = Mock(return_value=self.tap)

    def ask(self, event=REQUEST, **kwargs):
        return replies.request(self.root, self.run_id, event, **kwargs)

    def expire(self, rid=RID):
        with open_store(self.root) as store, store.db:
            store.db.execute("UPDATE reply_routes SET expires_at='0' WHERE request_id=?", (rid,))

    def count(self, rid=RID):
        with open_store(self.root) as store:
            return store.db.execute(
                "SELECT count(*) FROM dispatches WHERE request_id=?", (rid,)).fetchone()[0]

    def gestures(self):
        execute = offline.execute
        actions = {name: Action(self.prepare, device=True, publish=True) for name in replies.FLOWS}
        return patch.object(offline, "execute",
                            lambda work_dir, **kwargs: execute(work_dir, build_actions=lambda _: actions, **kwargs))

    def test_roundtrip_only_local_address_no_model_no_wait_no_text_in_result(self):
        pending = self.ask()
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(self.ask(ttl=60), pending)  # No extension on re-registration.
        self.assertEqual(tasks.status(self.root, active=True)["active"], [])
        lock = Foreground("mock/mock", self.root / ".local" / "locks")
        self.assertTrue(lock.try_acquire())
        lock.release()
        with self.gestures(), patch("phoneflow.live.execute") as live:
            first = replies.ready(self.root, DRAFT)
            self.assertEqual(first, {**RESULT, "status": "simulated"})
            self.assertEqual(replies.ready(self.root, {**DRAFT, "text": "replacement"}), first)
            self.assertEqual(replies.result(self.root, RID, cancel=True), first)
            live.assert_not_called()
        self.prepare.assert_called_once()
        args = self.prepare.call_args.kwargs
        self.assertEqual(args["target"]["ref"], REQUEST["target_ref"])
        self.assertEqual(args["comment_ref"]["id"], REQUEST["comment_ref"])
        self.assertEqual(args["comment_ref"]["screen"],1)
        self.assertEqual(args["text"], DRAFT["text"])
        self.tap.assert_called_once_with()
        self.assertEqual(self.count(), 1)
        with open_store(self.root) as store:
            data = "\n".join(store.db.iterdump())
            self.assertNotIn(DRAFT["text"], data)
            self.assertNotIn(json.dumps(DRAFT["text"])[1:-1], data)

    def test_saved_source_preserves_thread_scope_and_rejects_read_only_or_orphan(self):
        event={"platform":"xhs","target_ref":"p","comment_ref":"c"}
        post={"platform":"xhs","ref":"p","title":"synthetic","author_name":"author","keyword":"test","search_screens":1}
        row={"platform":"xhs","post_ref":"p","id":"c","text":"comment","depth":1,"thread_ref":"root","commenter_name":"person"}
        db=Mock()
        def output(r):
            db.execute.return_value=[(json.dumps({"notes":[{**post,"comments":[r]}]}),)]
        output(row)
        _,args=replies.address(db,"run",event,{},"adb")
        self.assertEqual(args["comment_ref"]["thread_ref"],"root")
        for change in ({"thread_ref":None},{"post_ref":"different"},{"read_scope":"visible_compose_threads"},
                       {"thread_ref":"c"},{"depth":True},{"screen":False}):
            output({**row,**change})
            with self.subTest(change=change), self.assertRaises(TargetUnavailable):
                replies.address(db,"run",event,{},"adb")

    def test_legacy_pending_route_with_stripped_scope_cannot_launch(self):
        self.ask()
        with open_store(self.root) as store, store.db:
            args=json.loads(store.db.execute("SELECT args FROM reply_routes WHERE request_id=?",(RID,)).fetchone()[0])
            args["comment_ref"]={k:args["comment_ref"][k] for k in ("id","text")}
            store.db.execute("UPDATE reply_routes SET args=? WHERE request_id=?",(json.dumps(args,sort_keys=True),RID))
        with patch("phoneflow.entry.launch") as launch, self.assertRaises(PermissionError):
            replies.ready(self.root,DRAFT)
        launch.assert_not_called()
        self.assertEqual(self.count(),0)

    def test_same_comment_id_on_two_platforms_stays_bound_to_original_post(self):
        self.ask()
        other = {**REQUEST, "platform": "douyin", "target_ref": "dy-01"}
        with self.assertRaises(PermissionError):
            self.ask(other)
        self.ask({**other, "request_id": "separate"})
        with self.gestures():
            for rid in (RID, "separate"):
                replies.ready(self.root, {**DRAFT, "request_id": rid, "text": "$item.ref"})
        first, second = [call.kwargs for call in self.prepare.call_args_list]
        self.assertEqual((first["target"]["platform"], second["target"]["platform"]), ("xhs", "douyin"))
        self.assertNotEqual(first["comment_ref"]["text"], second["comment_ref"]["text"])
        self.assertEqual(second["text"], "$item.ref")

    def test_reject_redirect_wrong_device_unknown_id_or_missing_target(self):
        for key in ("target_ref", "comment_ref"):
            with self.assertRaises(TargetUnavailable):
                self.ask({**REQUEST, key: "missing"})
        with self.assertRaises(ValueError):
            self.ask(ttl=0)
        with self.assertRaises(LookupError):
            replies.ready(self.root, DRAFT)
        self.ask()
        with patch("phoneflow.entry.launch") as launch:
            for injected in ({"v": True}, {"text": " "}, {"text": {}}, {"platform": "wechat"},
                             {"target": "other"}, {"action": "wechat.send"}, {"event": "reply.result"}):
                with self.assertRaises(ValueError):
                    replies.ready(self.root, {**DRAFT, **injected})
            with self.assertRaises(PermissionError):
                replies.ready(self.root, DRAFT, device="other")
            launch.assert_not_called()
        self.assertEqual(self.count(), 0)

    def test_single_cancel_timeout_and_source_stop_do_not_revive(self):
        self.ask()
        for rid in ("late", "one", "two"):
            self.ask({**REQUEST, "request_id": rid})
        self.expire("late")
        with patch("phoneflow.entry.launch") as launch:
            self.assertEqual(replies.result(self.root, RID, cancel=True)["reason"], "cancelled")
            self.assertEqual(replies.ready(self.root, {**DRAFT, "request_id": "late"})["reason"], "expired")
            self.assertEqual(tasks.stop(self.root, self.run_id)["replies_cancelled"], 2)
            for rid in (RID, "one", "two"):
                self.assertEqual(replies.ready(self.root, {**DRAFT, "request_id": rid})["reason"], "cancelled")
                self.assertEqual(self.count(rid), 0)
            self.assertEqual(self.ask()["reason"], "cancelled")
            launch.assert_not_called()

    def test_cancel_or_expire_during_preparation_wins_before_final_gesture(self):
        for reason in ("cancelled", "expired"):
            self.ask({**REQUEST, "request_id": reason})
            def prepare(ctx, **kwargs):
                if reason == "expired":
                    self.expire(reason)
                else:
                    replies.result(self.root, reason, cancel=True)
                return self.tap
            self.prepare.side_effect = prepare
            with self.gestures():
                result = replies.ready(self.root, {**DRAFT, "request_id": reason})
            self.assertEqual(result["reason"], reason)
            self.assertEqual(self.count(reason), 0)
        self.tap.assert_not_called()

    def test_cancel_while_queued_releases_without_acquiring_device(self):
        self.ask()
        lock = Foreground("mock/mock", self.root / ".local" / "locks")
        self.assertTrue(lock.try_acquire())
        waiting = threading.Event()
        acquire = Foreground.acquire
        def wait(lease, control):
            waiting.set()
            return acquire(lease, control)
        with self.gestures(), patch.object(Foreground, "acquire", wait), ThreadPoolExecutor(1) as pool:
            try:
                job = pool.submit(replies.ready, self.root, DRAFT)
                self.assertTrue(waiting.wait(3))
                self.assertEqual(replies.ready(self.root, DRAFT)["status"], "preparing")
                self.assertEqual(tasks.stop(self.root, self.run_id)["replies_cancelled"], 1)
                self.assertEqual(job.result(timeout=3)["reason"], "cancelled")
            finally:
                lock.release()
        self.prepare.assert_not_called()

    def test_unknown_survives_disconnect_and_late_cancel_does_not_rewrite_history(self):
        self.ask()
        in_flight = []
        def during_tap():
            in_flight.append(replies.result(self.root, RID, cancel=True)["status"])
            raise DeviceOffline
        self.tap.side_effect = during_tap
        with self.gestures():
            for _ in range(2):
                self.assertEqual(replies.ready(self.root, DRAFT)["status"], "unknown")
        self.assertEqual(self.count(), 1)
        self.assertEqual(in_flight, ["submitting"])
        self.tap.assert_called_once_with()

    def test_failed_target_skips_only_this_request(self):
        self.ask()
        self.ask({**REQUEST, "request_id": "second"})
        self.prepare.side_effect = [TargetUnavailable, self.tap]
        with self.gestures():
            self.assertEqual(replies.ready(self.root, DRAFT)["status"], "skipped")
            self.assertEqual(replies.ready(self.root, DRAFT)["status"], "skipped")
            self.assertEqual(replies.ready(self.root, {**DRAFT, "request_id": "second"})["status"], "simulated")
        self.assertEqual(self.count(), 0)
        self.tap.assert_called_once_with()

    def test_cli_two_processes_one_claim_and_one_line_each(self):
        def event_file(event):
            path = self.root / (event["event"] + ".json")
            path.write_text(json.dumps(event, ensure_ascii=False), encoding="utf-8-sig")
            return str(path)
        def run(*args):
            completed = subprocess.run(
                [sys.executable, "-m", "phoneflow", "reply", *args, "--work-dir", str(self.root)],
                capture_output=True, text=True, timeout=20, check=True)
            self.assertEqual(len(completed.stdout.splitlines()), 1)
            return json.loads(completed.stdout)
        self.assertEqual(run("request", self.run_id, event_file(REQUEST))["status"], "pending")
        callback = event_file(DRAFT)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: run("ready", callback), range(2)))
        self.assertIn("simulated", {r["status"] for r in results})
        self.assertEqual(run("result", RID), {**RESULT, "status": "simulated"})
        self.assertEqual(self.count(), 1)
        with open_store(self.root) as store:
            self.assertEqual(store.db.execute("SELECT count(*) FROM runs").fetchone()[0], 2)

    def test_direct_m5_cannot_reuse_a_cancelled_or_pending_m7_id(self):
        self.ask()
        grant = Permit(RID, "wechat.send", {"account": "demo", "target": "example", "text": "test"})
        with self.gestures():
            for cancel in (False, True):
                replies.result(self.root, RID, cancel=cancel)
                run = entry.launch(self.root, workflow=entry.EXAMPLES / "publish/wechat-send.yaml",
                                   permit=grant)
                self.assertEqual(run["errors"], {"request_used": 1})
        self.prepare.assert_not_called()
        self.assertEqual(self.count(), 0)
        self.assertEqual(replies.result(self.root, RID)["reason"], "cancelled")

    def test_pending_and_terminal_results_do_not_need_the_writer_lock(self):
        pending = self.ask()
        with open_store(self.root) as writer, writer.db:
            writer.db.execute("BEGIN IMMEDIATE")
            self.assertEqual(replies.result(self.root, RID), pending)
        done = replies.ready(self.root, DRAFT)
        with open_store(self.root) as writer, writer.db:
            writer.db.execute("BEGIN IMMEDIATE")
            self.assertEqual(replies.ready(self.root, DRAFT), done)

    def test_concurrent_first_opens_keep_all_progress(self):
        root = self.root / "new"
        barrier = threading.Barrier(8, timeout=10)
        def create(index):
            barrier.wait()
            with open_store(root) as store:
                self.assertEqual(store.db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertEqual(store.db.execute("PRAGMA synchronous").fetchone()[0], 2)
                store.create({"flow": {"name": "fixture", "steps": []}}, str(index))
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(create, range(8)))
        with open_store(root) as store:
            self.assertEqual(store.db.execute("SELECT count(*) FROM runs").fetchone()[0], 8)

    def test_m5_used_request_cannot_be_registered_as_m7(self):
        grant = Permit(RID, "wechat.send", {"account": "demo", "target": "example", "text": "test"})
        entry.launch(self.root, workflow=entry.EXAMPLES / "publish/wechat-send.yaml", permit=grant)
        with self.assertRaises(PermissionError):
            self.ask()
        self.assertEqual(self.count(), 1)

    def test_wechat_local_alias_and_exact_permit_with_synthetic_driver(self):
        rid = str(uuid4())
        event = {"v": 1, "event": "reply.requested", "request_id": rid, "platform": "wechat",
                 "account_ref": "main", "target_ref": "chat_demo", "context": "Sample question"}
        draft = {**DRAFT, "request_id": rid}
        cfg = self.root / "test.toml"
        device = {"device": "fake", "config": cfg}
        config = ('[device]\ndriver="adb"\nalias="fake"\nserial="synthetic"\n'
                  '[reply]\nenabled=false\n[reply.wechat_targets]\nchat_demo="Demo Contact"\n')
        cfg.write_text(config, encoding="utf-8")
        from phoneflow import live, ownership
        self.enterContext(patch.object(ownership, "authority_path", return_value=self.root / "ledger.sqlite3"))
        identity = live.binding(cfg, "fake")[0]["_binding"]
        scope = live.enroll(self.root, cfg, "fake")["scope"]
        with open_store(self.root) as store, store.db:
            self.run_id = store.create({"flow": {"name": "fake_source", "steps": []},
                                        "mode": "adb", "device": "fake", "binding": identity})
            store.db.execute("UPDATE runs SET status='completed' WHERE run_id=?", (self.run_id,))
        with self.assertRaises(PermissionError):
            self.ask(event, **device)
        cfg.write_text(config.replace("false", "true"), encoding="utf-8")
        self.ask(event, **device)
        grant = Permit(rid, "wechat.send", {"account": "main", "target": "Demo Contact", "text": draft["text"]}, scope=scope)
        with patch("phoneflow.live.Android.adb", return_value=object()) as fake, \
                patch("phoneflow.live.Foreground", return_value=Foreground("demo", self.root)), \
                patch("phoneflow.live.registry", return_value={
                    "wechat.send": Action(self.prepare, publish=True, device=True)}):
            for wrong in (None, Permit(rid, grant.action, {**grant.args, "text": "other"}),
                          Permit(rid, grant.action, {**grant.args, "target": "other"}),
                          Permit(str(uuid4()), grant.action, grant.args)):
                with self.assertRaises(PermissionError):
                    replies.ready(self.root, draft, **device, permit=wrong)
            with self.assertRaises(PermissionError):
                replies.ready(self.root, draft, permit=grant)
            fake.assert_not_called()
            submitted = replies.ready(self.root, draft, **device, permit=grant)
            self.assertEqual(submitted, {**RESULT, "request_id": rid})
            self.assertEqual(replies.ready(self.root, draft), submitted)
            self.assertEqual(self.prepare.call_args.kwargs, grant.args)
            self.tap.assert_called_once_with()
            fake.assert_called_once()

    def test_demo_is_isolated_and_never_opens_adb(self):
        with patch("phoneflow.live.execute") as live:
            demo = replies.demo()
        self.assertEqual((demo["status"], demo["repeat"], demo["simulated_dispatches"]),
                         ("simulated", "simulated", 1))
        self.assertEqual(self.count(), 0)
        live.assert_not_called()

    def test_concurrent_duplicates_and_cancels_leave_no_pending_or_double_dispatches(self):
        ids = [f"sample_{i}" for i in range(40)]
        for rid in ids:
            self.ask({**REQUEST, "request_id": rid})
        def work(job):
            index, repeat = job
            if repeat == 0 and index % 2 == 0:
                return replies.result(self.root, ids[index], cancel=True)
            return replies.ready(self.root, {**DRAFT, "request_id": ids[index]})
        with ThreadPoolExecutor(8) as pool:
            responses = list(pool.map(work, [(i, j) for i in range(len(ids)) for j in range(5)]))
        self.assertEqual(len(responses), 200)
        with open_store(self.root) as store:
            finals = dict(store.db.execute("SELECT request_id,status FROM reply_events"))
            claims = [r[0] for r in store.db.execute("SELECT request_id FROM dispatches")]
        self.assertLessEqual(set(finals.values()), {"simulated", "cancelled"})
        self.assertEqual(set(finals), set(ids))
        self.assertCountEqual(claims, [rid for rid in ids if finals[rid] == "simulated"])
        self.assertGreaterEqual(len(claims), len(ids) // 2)
        self.assertEqual(tasks.status(self.root, active=True)["active"], [])

    def test_process_dies_before_or_after_claim_no_orphan_or_replay(self):
        program = """
import os, sys
from pathlib import Path
from phoneflow import offline, replies
from phoneflow.runner import Action
def prepare(ctx, **kwargs):
    if sys.argv[2] == 'before':
        os._exit(31)
    return lambda: os._exit(32)
run = offline.execute
def simulated(root, **kwargs):
    actions = {'xhs.reply': Action(prepare, device=True, publish=True)}
    return run(root, **kwargs, build_actions=lambda _: actions)
offline.execute = simulated
replies.ready(Path(sys.argv[1]), {'v': 1, 'event': 'reply.ready', 'request_id': sys.argv[2], 'text': 'test'})
"""
        for rid, code, expected, taps in (("before", 31, "skipped", 0), ("after", 32, "unknown", 1)):
            self.ask({**REQUEST, "request_id": rid})
            child = subprocess.run([sys.executable, "-c", program, str(self.root), rid],
                                   capture_output=True, timeout=15)
            self.assertEqual(child.returncode, code, child.stderr)
            with patch("phoneflow.entry.launch") as launch:
                state = replies.ready(self.root, {**DRAFT, "request_id": rid})
                self.assertEqual(state["status"], expected)
                launch.assert_not_called()
            self.assertEqual(tasks.status(self.root, active=True)["active"], [])
            self.assertEqual(self.count(rid), taps)
