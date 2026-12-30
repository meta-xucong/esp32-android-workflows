"""A missing last IME report is not a reason to type twice. No real transport."""
from contextlib import contextmanager,nullcontext
import json
from unittest.mock import patch

from phoneflow.device import ble_navigation as ble, fleet_wire, hid_progress
from tests import test_m66_fleet as fleet
from tests.test_public_obstacles import Case,base,setup,pub,HidUncertain,plan,decide


class Gap(Case):
    def announced(self,prefix="搜索, "):
        row=setup.toolbar(word=prefix+self.s["keyword"])
        row.find("node")[0].set("class","android.widget.Button")
        row.find("node")[2].set("text","全部删除")
        row.find("node")[3].set("class","android.widget.Button")
        self.phone.layout.return_value=row
        return row.find("node")

    def native_row(self,word):
        tree=setup.toolbar(base.DY,word=word)
        tree.find("node")[1].set("resource-id",base.DY+":id/et_search_kw")
        tree.find("node")[3].set("clickable","false")
        return tree

    def native_search(self):
        self.job.platform=self.s["platform"]="douyin"
        self.job.package=base.DY
        self.feed.state.update(package=base.DY,activity="other.SearchResultActivity")
        self.phone._last=None
        self.phone.hid.target(base.DY)
        self.phone.require_focus(base.DY)
        self.phone.layout.return_value=self.native_row("")

    def setUp(self):
        super().setUp()
        self.s.update(stage="field",keyword="手机拍水珠教程",actions=0)
        self.phone.layout.return_value=setup.toolbar(word="")
        token=hid_progress.ACTIVE.set(pub.Issue(self.job))
        self.addCleanup(hid_progress.ACTIVE.reset,token)

    @contextmanager
    def lost(self,change=None,*,reason="no_reply",operation="frame",first=False):
        original=ble._exchange
        def drop(wire,line,accepts,*args,**kw):
            reply=original(wire,line,accepts,*args,**kw)
            if line.startswith("nav act ") and reply.get("op")==operation:
                if operation=="frame" and not first and line.split()[-1][0] not in "23":return reply
                self.phone.layout.return_value=setup.toolbar(self.job.package,self.s["keyword"])
                if change:change()
                raise ble.LinkError(reason)
            return reply
        with patch.object(ble,"_exchange",drop):yield

    def reject(self,*args,**kwargs):
        with self.lost(*args,**kwargs),self.assertRaises(HidUncertain):
            self.job.guarded_step()
        self.assertEqual(self.s["flight"],"frame")
        self.assertEqual(json.loads(self.job.path.read_text("utf8"))["flight"],"frame")
        self.assertFalse(any(op[0]!="frame" for op in self.radio.ops))
        with self.assertRaises(HidUncertain):self.phone.hid.key("ENTER")


class Product(Gap):
    def test_ordinary_field_does_not_refresh(self):
        with patch.object(self.phone,"renew_window") as renew:self.job.guarded_step()
        renew.assert_not_called()

    def test_announced_search_cannot_click_clear(self):
        with self.lost(self.announced):self.job.guarded_step()
        self.assertEqual(self.s["stage"],"results")
        self.assertEqual([op[0] for op in self.radio.ops],["frame","frame","tap"])
        self.assertNotIn("query_reset",[e["event"] for e in self.s["events"]])

    def test_native_toolbar_label_uses_original_search_target(self):
        self.native_search()
        def filled():self.phone.layout.return_value=self.native_row(self.s["keyword"])
        with self.lost(filled):self.job.guarded_step()
        self.assertEqual([v[0] for v in self.radio.ops],["frame","frame","tap"])
        self.assertEqual(self.s["stage"],"results")

    def test_scheduler_reconciles_then_reaches_local_draft(self):
        self.s["keyword"]=setup.NEW
        with self.lost():state=self.background(plan.CHOOSE,plan.DRAFT)
        self.assertEqual([r["event"] for r in state["events"]].count("search_frame_reconciled"),1)
        self.assertEqual(sum(op[0]=="frame" for op in self.radio.ops),1)
        self.assertFalse(any("ENTER" in op for op in self.radio.ops))

    def test_fleet_padding_loss_asks_for_the_original_receipt_only(self):
        bus=fleet.Bus()
        write=bus.write
        def padding(data):
            n=write(data)
            if b"nav act " in data:bus.data=b"\n\n\r\n"
            return n
        bus.write=padding
        wire=fleet_wire.FleetWire(fleet.profile())
        with (patch.object(ble,"physical_link",side_effect=lambda _:nullcontext(bus)),
              patch.object(fleet_wire,"info")):
            ack=ble._dispatch(wire,dict(boot=3,window=2,count=0,v=3),"nav act 3 2 8 1 tap x","tap",lambda:None)
        self.assertTrue(ack["board_accepted"])
        self.assertEqual([l.split(b" ",3)[-1].strip() for l in bus.requests],
                         [b"nav act 3 2 8 1 tap x",b"nav receipt 3 2 1"])

    def test_multi_packet_exact_text_one_explicit_search(self):
        with self.lost():self.job.guarded_step()
        self.assertEqual([v[0] for v in self.radio.ops],["frame","frame","tap"])
        self.assertEqual((self.s["stage"],self.s["issued_round"],self.s["sent"]),("results",1,0))
        self.assertEqual(self.s["actions"],3)
        self.assertEqual(self.phone.control.metrics["hid_search_reconciled"],1)
        self.assertIsNone(self.s["flight"])
        self.assertEqual(self.phone.layout.call_count,2)
        self.assertEqual(self.s["events"][-1]["event"],"search_frame_reconciled")

    def test_ordinary_search_keeps_its_only_read(self):
        self.job.guarded_step()
        self.assertEqual(self.phone.layout.call_count,1)
        self.assertEqual(self.radio.ops[-1],["key","ENTER"])
        self.assertFalse(self.phone.control.metrics["hid_search_reconciled"])


class Compatibility(Gap):
    def test_stale_hint_replaced_by_actual_spoken_value_only_on_refresh(self):
        def cached():
            self.phone.layout.return_value=setup.toolbar(word="输入提示")
            self.phone.layout.return_value.find("node")[1].set("showing-hint-text","true")
        def refresh(app):
            self.assertEqual(app,base.XHS)
            self.assertEqual(self.phone.layout.return_value.find("node")[1].get("showing-hint-text"),"true")
            self.announced()
        with self.lost(cached),patch.object(self.phone,"renew_window",side_effect=refresh) as renewed:
            self.job.guarded_step()
        renewed.assert_called_once()
        self.assertEqual(self.phone.layout.call_count,2)
        self.assertEqual([v[0] for v in self.radio.ops],["frame","frame","tap"])

    def test_fullwidth_separator_on_native_search(self):
        with self.lost(lambda:self.announced("搜索，")):self.job.guarded_step()
        self.assertEqual(self.s["stage"],"results")

    def test_moved_toolbar_label_is_not_reused(self):
        self.native_search()
        def changed():
            self.phone.layout.return_value=self.native_row(self.s["keyword"])
            self.phone.layout.return_value.find("node")[3].set("bounds","[850,99][990,231]")
        self.reject(changed)

    def test_combined_permission_after_frame_recovery(self):
        self.s["keyword"]=setup.NEW
        original=self.phone.tap
        def interrupt(x,y):
            if not any(v[0]=="frame" for v in self.radio.ops) or ["key","ESCAPE"] in self.radio.ops:
                return original(x,y)
            self.system()
            raise pub.hid.HidUnavailable("foreground_changed")
        dismiss=self.phone.hid.dismiss_request
        def escape(proof):
            result=dismiss(proof)
            self.feed.state.update(activity="pkg.SearchActivity",package=base.XHS)
            self.feed.state.pop("permission_window")
            self.phone._last=None
            return result
        with self.lost(),patch.object(self.phone,"tap",interrupt),patch.object(self.phone.hid,"dismiss_request",escape):
            state=self.background(decide("escape","request"),plan.CHOOSE,plan.DRAFT)
        self.assertEqual(self.radio.ops.count(["key","ESCAPE"]),1)
        self.assertEqual(sum(v[0]=="frame" for v in self.radio.ops),1)
        self.assertEqual(sum(e["event"]=="resume_unpressed_search" for e in state["events"]),1)

    def test_douyin_single_packet(self):
        self.job.platform=self.s["platform"]="douyin"
        self.job.package=base.DY
        self.feed.state.update(package=base.DY,activity="other.SearchResultActivity")
        self.phone._last=None
        self.phone.hid.target(base.DY)
        self.phone.layout.return_value=setup.toolbar(base.DY,word="")
        self.s["keyword"]="倒影"
        with self.lost(reason="serial_error"):self.job.guarded_step()
        self.assertEqual([v[0] for v in self.radio.ops],["frame","tap"])
        self.assertEqual(self.s["stage"],"results")

    def test_missing_first_frame_is_not_a_completed_query(self):
        self.reject(first=True)
        self.assertEqual(len(self.radio.ops),1)

    def test_manually_touched(self):
        self.reject(lambda:self.feed.state.update(touch=901))

    def test_app_changed(self):
        self.reject(lambda:self.feed.state.update(activity="another.SearchActivity"))

    def test_changed_board_session(self):
        self.reject(lambda:self.radio.s.update(boot=self.radio.s["boot"]+1))

    def test_incoming_call(self):
        self.reject(lambda:self.feed.state.update(call=True))

    def test_wrong_ime(self):
        self.reject(lambda:self.feed.state.update(decoder=False))


class Counterexamples(Gap):
    def test_field_changed_during_cache_refresh(self):
        def change(app):
            self.phone.layout.return_value=setup.toolbar(word="不同的查询")
        with patch.object(self.phone,"renew_window",side_effect=change):
            self.reject()

    def test_different_controller_or_recreated_loss_cannot_release_latch(self):
        original=self.phone.hid.reconcile_search_frame
        def forge(loss,word,field):
            original(pub.hid.SearchFrameLost(loss.origin,loss.resource),word,field)
        with patch.object(self.phone.hid,"reconcile_search_frame",forge):
            self.reject()

    def test_reading_label_must_match_action(self):
        self.reject(lambda:self.announced("分享, "))

    def test_label_needs_independent_safe_back(self):
        self.reject(lambda:self.announced()[0].set("text","发布"))

    def test_two_announcements_cannot_be_stripped(self):
        self.reject(lambda:self.announced("搜索, 搜索, "))

    def test_no_unprepared_toolbar_or_duplicate(self):
        self.native_search()
        tree=self.native_row(self.s["keyword"])
        self.assertIsNone(pub.hid_navigation.pending_search_button(
            self.phone,tree,base.DY,self.s["keyword"]))
        def duplicate():
            self.phone.layout.return_value=self.native_row(self.s["keyword"])
            parent=self.phone.layout.return_value.find("node")
            parent.append(parent[3])
        self.reject(duplicate)

    def test_stop_before_ack_does_not_clear_fence(self):
        self.reject(lambda:self.job.stop.set())

    def test_replayed_submission_round(self):
        self.s["issued_round"]=self.s["round"]
        self.reject()

    def test_rotated_display(self):
        self.reject(lambda:self.feed.state.update(rotation=1))

    def test_scope_lost(self):
        self.reject(lambda:self.feed.state.update(mask=2))

    def test_old_search_with_same_text_but_extra_editor(self):
        def duplicate():
            parent=self.phone.layout.return_value.find("node")
            parent.append(parent[1])
        self.reject(duplicate)

    def test_mismatched_text(self):
        self.reject(lambda:self.phone.layout.return_value.find("node")[1].set("text","手机拍水珠"))

    def test_stale_hint(self):
        self.reject(lambda:self.phone.layout.return_value.find("node")[1].set("showing-hint-text","true"))

    def test_unrelated_field(self):
        self.reject(lambda:self.phone.layout.return_value.find("node")[1].set("resource-id","other_search"))

    def test_another_sequence(self):
        self.reject(lambda:self.radio.s.update(count=self.radio.s["count"]+1))

    def test_wrong_receipt(self):
        self.reject(reason="inconsistent_reply")

    def test_ambiguous_search(self):
        self.reject(lambda:self.phone.layout.return_value.find("node")[3].set("text","发送"))

    def test_unknown_submit_itself_never_reconciled(self):
        with self.lost(operation="key"),self.assertRaises(HidUncertain):self.job.guarded_step()
        self.assertEqual(self.s["flight"],"key")
        self.assertEqual(self.radio.ops[-1],["key","ENTER"])
        self.assertFalse(self.phone.control.metrics["hid_search_reconciled"])

    def test_no_recovery_outside_public_task(self):
        with self.lost(),self.assertRaises(HidUncertain):self.job.step()
        self.assertFalse(self.phone.control.metrics["hid_search_reconciled"])
        self.assertTrue(all(op[0]=="frame" for op in self.radio.ops))
