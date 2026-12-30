"""Synthetic phones, actual command protocol, a loopback-only model endpoint and isolated worker state."""
import json
import os
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch
from xml.etree import ElementTree as ET

from phoneflow.__main__ import parse_args
from phoneflow.assistant import public_review as pub,public_plan as plan,model
from phoneflow.assistant.scheduler import Scheduler,ScopeChanged,database
from tests import test_m56_public as base

CHOOSE=("review.choose",dict(number=1,reason="适合"))
DRAFT=("review.draft",dict(items='[[1,"蓝天真给面子","贴合天气"]]'))
AGAIN=("review.again",dict(reason="再看一篇"))
SKIP=("review.skip",dict(reason="不合适"))
FINISH=("review.finish",dict(reason="够了"))


def args(*argv):
    return parse_args(["public-review","--configured","--device","test","--app","xhs",*argv])


class Session(TestCase):
    def setUp(self):
        base.Job.setUp(self)
        self.package=base.XHS
        self.p.layout=Mock(return_value=ET.fromstring(base.UI.format(self.package)))
        self.pages=[["a","b","c"],["c","d"]]
        self.read=[]
        self.empty=set()
        self.ambiguous=set()
        case=self
        def scene(*words):
            tree=base.scene(*words)
            for n in tree.iter("node"):n.set("package",case.package)
            return tree
        class Adapter:
            def __init__(self,p,settings):self.p=p
            def read_list(self):
                self.visible={k:(dict(base.POST,ref=k,title="天气"+k,platform=case.job.platform),(250,428))
                              for k in case.pages[self.position-1]}
            def select(self,ctx,ref):
                if ref in case.ambiguous:raise pub.AmbiguousNote
                assert ctx.item["ref"]==ref
                case.read.append(ref)
                self.p.tap(250,428)
                self.p.layout.return_value=scene("天气"+ref,"作者")
            def require_view(self,tree):return tree
            def public_panel(self,post,tree):return (760,2080),0 if post["ref"] in case.empty else 8
            def read_panel(self):return scene("甲","今天没下雨")
            def public_rows(self,post,tree):
                return [dict(post_ref=post["ref"],id=post["ref"]+"-1",commenter_name="甲",text="今天没下雨")]
            def back(self):
                self.p.key("BACK")
                self.p.layout.return_value=ET.fromstring(base.UI.format(case.package))
        self.use(patch.dict(pub.APPS,{"xhs":Adapter,"douyin":Adapter}))

    def use(self,item):
        result=item.start()
        self.addCleanup(item.stop)
        return result

    def batch(self,posts=2,rounds=1,result_pages=1,keyword="sky"):
        self.s.update(pub.new_task("test","xhs","风景",keyword,1,1,500,"local",
                       posts=posts,rounds=rounds,result_pages=result_pages))
        return self.s

    def run_batch(self,*calls):
        self.provider.calls=list(calls)
        self.job.run()
        self.assertFalse(self.provider.calls)
        self.assertEqual(self.s,json.loads(self.job.path.read_text(encoding="utf8")))
        return pub.summary(self.job.path,self.s)


class Research(Session):
    def test_longer_douyin_run_exceeds_twenty_four_radio_actions(self):
        self.batch(10)
        self.package=self.p.transport.package=self.job.package=base.DY
        self.s["platform"]=self.job.platform="douyin"
        self.p.layout.return_value=ET.fromstring(base.UI.format(base.DY))
        self.pages=[list("abcdefghij")]
        result=self.run_batch(*([CHOOSE,DRAFT]*10))
        self.assertEqual(self.read,self.pages[0])
        self.assertGreater(len(self.radio.ops),24)
        self.assertEqual(result["hid_actions"],len(self.radio.ops))
        self.assertEqual(result["drafted"],10)
        self.assertFalse(result["sent"])

    def test_untrusted_existing_field_is_left_alone(self):
        s=self.batch()
        s.update(stage="field",previous_keyword="rain",round=2)
        tree=self.p.layout.return_value
        field=list(tree.iter("node"))[-1]
        field.set("text","my draft")
        with self.job.device(),patch.object(self.p,"focused_component",return_value=(b"0",b".Search")):
            self.assertFalse(self.job.leave_previous_search(tree))
            field.set("text","rain")
            self.assertTrue(self.job.leave_previous_search(tree))
            self.assertFalse(self.job.leave_previous_search(tree))
        self.assertEqual(self.radio.ops,[["key","ESCAPE"]])

    def test_per_work_limit_skips_redundant_page(self):
        self.batch().update(stage="read",post=base.POST,pages=3,comment_limit=1)
        self.job.consume([dict(post_ref="p",id=k,text=k) for k in ("one","two")])
        self.assertEqual(self.s["stage"],"draft")
        self.assertEqual([row["id"] for row in self.s["comments"]],["one"])

    def test_same_post_must_be_reidentified_after_foreground_change(self):
        self.batch().update(stage="scroll",post=base.POST,detail_scope="old")
        self.p.layout.return_value=base.scene("天气","作者")
        with self.job.device():
            with patch.object(self.job.app,"public_panel",side_effect=pub.LayoutUnavailable):
                self.assertFalse(self.job.restore_post())
            self.assertTrue(self.job.restore_post())
            self.assertEqual(self.s["stage"],"scroll")
            self.assertFalse(self.job.restore_post())
        self.assertFalse(self.radio.ops)

    def test_two_rounds_from_search_to_drafts_no_repeated_post_or_implicit_send(self):
        self.batch(2,2,2)
        result=self.run_batch(CHOOSE,DRAFT,CHOOSE,DRAFT,AGAIN,CHOOSE,DRAFT,CHOOSE,DRAFT)
        self.assertEqual(self.read,list("abcd"))
        self.assertEqual([row["round"] for row in result["items"]],[1,1,2,2])
        self.assertEqual([result[k] for k in ("selected","observed","drafted","with_comments","sent")],[4,4,4,4,0])
        self.assertEqual([x["drafts"][0]["comment_id"] for x in self.s["works"]],["a-1","b-1","c-1","d-1"])
        self.assertEqual([x[0] for x in self.radio.ops].count("type"),1)
        self.assertEqual([x[0] for x in self.radio.ops].count("wheel"),1)
        self.assertFalse(any("send" in str(x["available_tools"]) for x in self.provider.requests))

    def test_planner_changes_query_only_when_unpinned(self):
        self.batch(1,2,1,"")
        self.run_batch(("review.search",{"keyword":"sky"}),CHOOSE,DRAFT,
                       ("review.next",{"keyword":"rain","reason":"换词"}),CHOOSE,DRAFT)
        self.assertEqual([x["keyword"] for x in self.s["history"]],["sky","rain"])
        self.assertEqual(self.read,["a","b"])

    def test_one_explicit_more_can_finish_early(self):
        self.batch(1,4,2)
        result=self.run_batch(("review.more",{}),CHOOSE,DRAFT,FINISH)
        self.assertEqual(self.read,["c"])
        self.assertEqual(result["rounds_completed"],1)
        self.assertNotIn("review.next",str(self.provider.requests[-1]["available_tools"]))

    def test_zero_and_failed_are_separate_from_read(self):
        self.batch(3)
        self.empty.add("b")
        self.ambiguous.add("a")
        result=self.run_batch(CHOOSE,CHOOSE,CHOOSE,DRAFT)
        self.assertEqual(result["failed"],1)
        self.assertEqual(result["with_comments"],1)
        self.assertEqual([row["total"] for row in result["items"]],[None,0,8])
        self.assertEqual(self.read,["b","c"])

    def test_no_suitable_post(self):
        self.batch(3,2)
        result=self.run_batch(SKIP,FINISH)
        self.assertEqual(result["result"],"empty")
        self.assertFalse(self.read)

    def test_persisted_next_has_no_old_post_and_no_repetition(self):
        s=self.batch(1,2)
        self.job.scheduled=True
        self.run_batch(CHOOSE,DRAFT)
        self.assertEqual(s["stage"],"next")
        self.assertNotIn("post",s)
        self.job.state=json.loads(self.job.path.read_text(encoding="utf8"))
        self.provider.calls=[AGAIN,CHOOSE,DRAFT]
        self.job.run()
        self.assertEqual(self.read,["a","b"])
        self.assertEqual(self.job.state["stage"],"done")

    def test_pinned_keyword_cannot_be_overridden_even_by_second_model_attempt(self):
        self.batch(1,2)
        bad=("review.next",{"keyword":"new","reason":"改词"})
        with self.assertRaises(pub.LinkError):self.run_batch(SKIP,bad,bad)
        self.assertEqual(self.s["keyword"],"sky")
        self.assertFalse(self.read)

    def test_budget_and_flight_before_action(self):
        for opt in ("posts","rounds","result_pages"):
            with self.assertRaises(ValueError):self.batch(**{opt:0})
        self.batch()["flight"]="tap"
        with self.assertRaises(pub.LinkError):self.job.run()
        self.assertFalse(self.radio.ops)

    def test_cli_compatible_new_args(self):
        parsed=args("--goal","风景","--rounds","2","--posts","3","--result-pages","2")
        self.assertEqual((parsed.rounds,parsed.posts,parsed.result_pages),(2,3,2))
        self.assertIsNone(args("--goal","原任务").rounds)
        self.assertEqual(pub.command(args("--enable-plan"))["reason"],"plan_required")


@contextmanager
def api(provider):
    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path=="/v1/chat/completions"
            content=json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"][-1]["content"]
            decision=provider.complete(json.loads(content if isinstance(content,str) else content[0]["text"]),None)
            data=json.dumps(dict(choices=[dict(message=dict(content=json.dumps(decision)))])).encode()
            self.send_response(200)
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(("127.0.0.1",0),Endpoint)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:yield f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


class Background(Session):
    def setUp(self):
        super().setUp()
        self.now=[int(time.time())]
        self.sch=Scheduler(self.root,clock=lambda:self.now[0])
        self.profile.update(device_id="test",profile_name="sample",revision=1,profile_revision=1,knowledge_scope=None)
        self.job.access.binding=lambda alias:dict(config=self.root/"fixture.toml")
        self.use(patch.object(pub.navigation,"route",return_value=(self.job.access,self.cfg["ble_navigation"])))
        self.use(patch.object(pub.live,"binding",return_value=(self.cfg,None,None)))
        self.use(patch.object(pub.reply_context,"resolve",return_value=self.profile))
        self.use(patch.dict(os.environ,{model.KEY_ENV:""}))
        self.config=model.Settings("http://127.0.0.1:1/v1/chat/completions","offline",allow_social_private=True)
        self.load=self.use(patch.object(model,"load_settings",side_effect=lambda work:self.config))
        self.opts=args("--plan","--goal","天气","--keyword","sky","--pages","1","--rounds","2","--runs","4","--interval-minutes","1")
        self.opts.work_dir=self.root

    def enable(self):
        p=plan.create(self.sch,self.opts)
        self.assertFalse(p["enabled"])
        self.ident=p["id"]
        self.path=plan.journal(self.root,self.ident)
        self.sch.enable(self.ident,True,authorized=True,configuration=self.config)

    def test_actual_loopback_api_worker_restart_resume_no_harness(self):
        with api(self.provider) as endpoint:
            self.config=plan.replace(self.config,endpoint=endpoint)
            self.enable()
            self.provider.calls=[CHOOSE,DRAFT,AGAIN,CHOOSE,DRAFT]
            tick=self.sch.tick()
            self.assertEqual(tick["outcome"],"partial",tick)
            self.assertEqual(self.sch.get(self.ident)["last"]["used_calls"],2)
            self.assertEqual(self.sch.get(self.ident)["last"]["used_items"],1)
            self.assertEqual(json.loads(self.path.read_text("utf8"))["stage"],"next")
            self.now[0]+=60
            worker=Scheduler(self.root,clock=self.sch.clock)
            tick=worker.tick()
            self.assertEqual(tick["outcome"],"done",tick)
            self.assertFalse(worker.get(self.ident)["enabled"])
            self.assertEqual(self.read,["a","b"])
            self.assertEqual(worker.get(self.ident)["sent_attempts"],0)
            self.assertFalse(self.provider.calls)
            self.assertNotIn("image_url",self.path.read_text(encoding="utf8"))
            view=plan.progress(self.root,worker.get(self.ident))
            self.assertEqual(view["items"][0]["replies"][0]["source"],"今天没下雨")
            self.assertEqual(view["drafted"],2)

    def test_provider_loss_restores_same_draft_without_extra_read(self):
        self.enable()
        original=self.provider.complete
        self.provider.calls=[CHOOSE,DRAFT,FINISH]
        def down(request,deadline):
            if request["context"]["stage"]=="draft":raise model.ModelTimeout()
            return original(request,deadline)
        self.assertEqual(self.sch.tick(lambda _:SimpleNamespace(complete=down))["outcome"],"device_wait")
        self.assertEqual(self.sch.get(self.ident)["runs"],0)
        self.assertEqual(json.loads(self.path.read_text("utf8"))["stage"],"draft")
        self.now[0]+=60
        self.assertEqual(self.sch.tick(lambda _:self.provider)["outcome"],"partial")
        self.assertEqual(self.read,["a"])
        self.now[0]+=60
        self.assertEqual(self.sch.tick(lambda _:self.provider)["outcome"],"done")

    def test_no_external_auth_or_harness_fallback(self):
        p=plan.create(self.sch,self.opts)
        for config in (model.Settings("local://harness","local",allow_private=True,provider="harness"),
                       model.Settings(self.config.endpoint,"no-consent")):
            self.config=config
            with self.assertRaises((ValueError,model.ModelUnavailable)):
                self.sch.enable(p["id"],True,authorized=True,configuration=config)
        self.assertFalse(self.radio.ops)

    def test_swap_binding_or_consent_after_enable_pauses(self):
        self.enable()
        self.cfg["ble_navigation"]["port"]="COM78"
        self.assertEqual(self.sch.tick(lambda _:self.provider)["outcome"],"scope_changed")
        self.assertFalse(self.sch.get(self.ident)["enabled"])
        self.assertFalse(self.radio.ops)

    def test_pause_during_decision_no_open(self):
        self.enable()
        def pause(request,deadline):
            self.sch.enable(self.ident,False)
            return base.Provider(CHOOSE).complete(request,deadline)
        self.assertEqual(self.sch.tick(lambda _:SimpleNamespace(complete=pause))["outcome"],"cancelled")
        self.assertFalse(self.read)

    def test_same_physical_lease_and_no_send_even_with_injected_grant(self):
        self.enable()
        run=self.sch.claim()
        with database(self.root) as db:
            self.assertEqual(db.execute("SELECT resource FROM plans").fetchone()[0],"mobile-agent/unit")
        self.assertIsNone(self.sch.reserve_send(run,"someone","r","draft"))
        run["spec"]["auto"]={"targets":["someone"],"texts":["draft"],"max_sends":1}
        self.assertIsNone(self.sch.reserve_send(run,"someone","r","draft"))
        with self.assertRaises(ScopeChanged):self.sch.reserve_call(run,0)

    def test_foreign_uncertain_journal_never_replayed(self):
        self.enable()
        pub.save(self.path,dict(scope="other",flight="tap"))
        self.assertEqual(self.sch.tick(lambda _:self.provider)["outcome"],"scope_changed")
        self.assertFalse(self.radio.ops)

    def test_freeze_model_revision_on_resume(self):
        self.enable()
        self.sch.enable(self.ident,False)
        self.config=plan.replace(self.config,model="other")
        with self.assertRaises(ValueError):
            self.sch.enable(self.ident,True,authorized=True,configuration=self.config)

    def test_platform_profile_change_isolated_to_that_platform(self):
        self.cfg["apps"]={"xhs":{"profile":"a"},"douyin":{"profile":"b"}}
        self.enable()
        spec=self.sch.spec(self.ident)
        self.cfg["apps"]["douyin"]["profile"]="c"
        plan.unchanged(self.root,spec)
        self.cfg["apps"]["xhs"]["profile"]="c"
        with self.assertRaises(ScopeChanged):plan.unchanged(self.root,spec)
        self.assertFalse(self.radio.ops)

    def test_revoke_permission_between_rounds(self):
        self.enable()
        self.config=plan.replace(self.config,allow_social_private=False)
        self.assertEqual(self.sch.tick(lambda _:self.provider)["outcome"],"scope_changed")
        self.assertFalse(self.radio.ops)

    def test_busy_or_call_release_phone_and_resume_same_plan(self):
        self.enable()
        original=self.job.access.target
        self.job.access.target=Mock(side_effect=pub.AccessError("call","busy"))
        self.assertEqual(self.sch.tick(lambda _:self.provider)["outcome"],"device_wait")
        plan_view=self.sch.get(self.ident)
        self.assertEqual(plan_view["runs"],0)
        self.assertFalse(self.radio.ops)
        self.now[0]=plan_view["next"]
        self.job.access.target=original
        self.provider.calls=[CHOOSE,DRAFT]
        self.assertEqual(self.sch.tick(lambda _:self.provider)["outcome"],"partial")
        self.assertEqual(self.read,["a"])

    def test_journal_cannot_replace_pinned_keyword_or_bounds(self):
        self.enable()
        self.provider.calls=[CHOOSE,DRAFT]
        self.assertEqual(self.sch.tick(lambda _:self.provider)["outcome"],"partial")
        spec=self.sch.spec(self.ident)
        s=json.loads(self.path.read_text("utf8"))
        for change in (dict(keyword="different"),dict(posts=5),dict(comment_limit=800),
                       dict(seen=[]),dict(plan="another-plan"),dict(round=200),dict(sent=1)):
            self.assertFalse(pub.batch.matches_plan(s|change,spec,self.ident))
        pub.save(self.path,s|dict(flight="tap"))
        count=len(self.radio.ops)
        self.now[0]+=60
        self.assertEqual(self.sch.tick(lambda _:self.provider)["outcome"],"scope_changed")
        self.assertEqual(len(self.radio.ops),count)
        self.assertFalse(self.sch.get(self.ident)["enabled"])

    def test_external_tool_cannot_send_or_choose_private_scope(self):
        self.enable()
        self.provider.calls=[("social.send",{"text":"junk"}),("ui.tap",{"x":42,"y":133})]
        self.assertEqual(self.sch.tick(lambda _:self.provider)["outcome"],"partial")
        self.assertEqual(self.read,[])
        self.assertEqual(self.sch.get(self.ident)["sent_attempts"],0)
        self.assertEqual([op[0] for op in self.radio.ops],["tap","type","key"])

    def test_console_selection_ready_gate_and_no_implicit_start(self):
        from phoneflow.console import plans
        from phoneflow.console.catalog import RequestError
        app=SimpleNamespace(access=self.job.access,work=self.root,devices={"test":None})
        self.job.access.ready=Mock(side_effect=pub.AccessError("offline","offline"))
        create=dict(op="create-review",app="xhs",device="test",goal="天气")
        with patch.object(plans,"view",side_effect=lambda app:self.sch.list()),patch.object(plans,"launch_worker") as launch:
            with self.assertRaises(pub.AccessError):plans.change(app,create)
            self.assertEqual(self.sch.list(),[])
            self.job.access.ready.side_effect=None
            with self.assertRaises(RequestError):plans.change(app,create|dict(auto=True))
            p=plans.change(app,create)[0]
            self.assertFalse(p["enabled"])
            launch.assert_not_called()
            with patch.object(model,"status",return_value={"ready":True}):
                op=dict(id=p["id"],op="enable",authorized=True,device="test")
                with self.assertRaises(RequestError):plans.change(app,op|dict(device="other"))
                self.assertTrue(plans.change(app,op)[0]["enabled"])
                launch.assert_called_once()
                self.assertFalse(plans.change(app,dict(id=p["id"],op="pause"))[0]["enabled"])
        self.assertFalse(self.radio.ops)

    def test_cli_public_plan_one_platform_only_without_provider_work(self):
        self.enable()
        for op in ("--status","--stop","--cancel-plan"):
            opts=args("--plan",op)
            opts.work_dir=self.root
            result=pub.command(opts)
            self.assertEqual(result["plan"]["platforms"],["xhs"])
            self.assertEqual(result["sent"],0)
        self.assertEqual(self.sch.get(self.ident)["state"],"cancelled")
        self.assertFalse(self.radio.ops)
