"""Dual HID and multi-board capacity. No real COM ports, phones or model calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
from threading import Barrier
from unittest import TestCase
from unittest.mock import Mock,patch

from phoneflow.assistant import dispatch,hid_setup,scheduler
from phoneflow.assistant_worker import MAX_PARALLEL_PLANS
from phoneflow.device import ble_navigation as ble, fleet_wire, hid_control, hid_profile
from tests import test_m65_auto as m65


def profile(n=1,board=0):
    return dict(port="COM4",board_sha256=f"{board+1:064x}",phone_sha256=f"{n:064x}",peer=f"{n:024x}")


def routed(n=1,board=0):
    p=profile(n,board)
    return dict(device="phone"+str(n),identity=str(n),esp32_board=p["board_sha256"],
                esp32_phone=p["phone_sha256"],esp32_peer=p["peer"])


class Bus:
    def __init__(self):
        self.data=b""
        self.requests=[]
        self.stale=False
    def write(self,b):
        self.requests.append(b)
        prefix,tag,q,line=b.rstrip().split(b" ",3)
        if line.startswith(b"nav act "):reply=dict(type="working")
        elif line.startswith(b"nav receipt "):
            reply=dict(type="result",boot=3,window=2,seq=1,op="tap",accepted=1)
        elif line==b"!":reply=dict(type="closed")
        else:reply=dict(type="unknown")
        payload=json.dumps(reply).encode()+b"\n"
        self.data=b"pf4 "+b"9"*24+b" "+q+b" "+payload
        if not self.stale:self.data+=b" ".join((prefix,tag,q,payload))
        return len(b)

    @property
    def in_waiting(self):return len(self.data)

    def read(self,n):
        out,self.data=self.data[:n],self.data[n:]
        return out


class JobTests(m65.Lease):
    def setUp(self):
        super().setUp()
        # These fixtures have no credentials or model destination. Exercise the
        # real lease/epoch/occurrence checks without calling a model provider.
        self.sch.configuration_valid=Mock(return_value=True)

    def install(self,n,b):
        spec=self.seed(str(n),phone="phone"+str(n))
        spec.update(routed(n,b))
        with scheduler.database(self.root,True) as db:
            db.execute("UPDATE plans SET spec=? WHERE id=?",(scheduler.encode(spec),str(n)))


class Product(JobTests):
    def test_two_missing_receipts_after_started_tap_only_read_the_same_sequence(self):
        wire=fleet_wire.FleetWire(profile())
        wire.request=Mock(side_effect=[dict(type="working"),ble.LinkError("no_reply"),ble.LinkError("no_reply"),
                                      dict(type="result",boot=3,window=2,seq=1,op="tap",accepted=1)])
        action="nav act 3 2 8 1 tap x"
        result=ble._dispatch(wire,dict(boot=3,window=2,count=0,v=3),action,"tap",lambda:None)
        self.assertTrue(result["board_accepted"])
        self.assertEqual([c.args[0] for c in wire.request.call_args_list],[action]+["nav receipt 3 2 1"]*3)

    def test_missing_first_ack_is_recovered_only_by_receipt(self):
        wire=fleet_wire.FleetWire(profile())
        wire.request=Mock(side_effect=[ble.LinkError("no_reply"),
            dict(type="result",boot=3,window=2,seq=1,op="tap",accepted=1)])
        action="nav act 3 2 8 1 tap x"
        ack=ble._dispatch(wire,dict(boot=3,window=2,count=0,v=3),action,"tap",lambda:None)
        self.assertTrue(ack["board_accepted"])
        self.assertEqual([x.args[0] for x in wire.request.call_args_list],[action,"nav receipt 3 2 1"])

    def test_really_claim_sixteen_phones_without_sharing_leases(self):
        for n in range(16):self.install(n,n//2)
        self.assertGreaterEqual(MAX_PARALLEL_PLANS,16)
        start=Barrier(16)
        def take(_):
            start.wait(10)
            return self.sch.claim()
        with ThreadPoolExecutor(16) as pool:running=list(pool.map(take,range(16)))
        self.assertEqual({str(i) for i in range(16)},{r["plan"] for r in running})
        self.assertFalse(self.sch.claim())
        self.sch.finish(running[0],"device_wait","recover")
        self.assertTrue(all(self.sch.current(r) for r in running[1:]))

    def test_ack_is_scoped_to_queued_operation(self):
        bus=Bus()
        with patch.object(ble,"physical_link",side_effect=lambda _:nullcontext(bus)),patch.object(fleet_wire,"info"):
            with ble.bound_link(profile()) as wire:
                result=ble._dispatch(wire,dict(boot=3,window=2,count=0,v=3),"nav act 3 2 8 1 tap x","tap",lambda:None)
        self.assertTrue(result["board_accepted"])
        self.assertEqual(sum(b"nav act " in r for r in bus.requests),1)
        self.assertTrue(all(r.startswith(b"pf4 "+profile()["peer"].encode()+b" ") for r in bus.requests))

    def test_only_configuration_can_enable_parallelism(self):
        spec=dict(kind="public_review",platforms=["xhs"],device="p",config="file",esp32_peer="a"*24)
        with patch.object(dispatch.live,"binding",return_value=({"ble_navigation":profile()},)):
            self.assertEqual(dispatch.lane(dispatch.enroll(spec)),dispatch.lane(routed()))
        with patch.object(dispatch.live,"binding",return_value=({"ble_navigation":{"board_sha256":"b"*64}},)):
            self.assertIsNone(dispatch.lane(dispatch.enroll(spec)))


class Compatibility(JobTests):
    def test_host_delayed_past_window_can_read_exact_started_receipt_once(self):
        wire=fleet_wire.FleetWire(profile(2))
        action="nav act 3 2 8 1 frame x"
        wire.request=Mock(side_effect=[dict(type="working"),
                                      dict(type="result",boot=3,window=2,seq=1,op="frame",accepted=1)])
        with patch.object(fleet_wire.time,"monotonic",side_effect=[2.,8.]):
            self.assertTrue(ble._dispatch(wire,dict(boot=3,window=2,count=0,v=3),
                                         action,"frame",lambda:None)["board_accepted"])
        self.assertEqual([c.args[0] for c in wire.request.call_args_list],[action,"nav receipt 3 2 1"])

    def test_middle_receipt_loss_and_no_receipt(self):
        wire=fleet_wire.FleetWire(profile())
        wire.request=Mock(side_effect=[dict(type="working"),ble.LinkError("no_reply"),
            dict(type="result",boot=3,window=2,seq=1,op="tap",accepted=1)])
        action="nav act 3 2 8 1 tap x"
        ble._dispatch(wire,dict(boot=3,window=2,count=0,v=3),action,"tap",lambda:None)
        self.assertEqual([x.args[0] for x in wire.request.call_args_list],[action]+["nav receipt 3 2 1"]*2)
        wire.request=Mock(side_effect=ble.LinkError("no_reply"))
        with self.assertRaises(ble.LinkError):wire.exchange("nav status 7",bool,2,None,None)
        self.assertEqual(wire.request.call_count,1)

    def test_sleeping_usb_only_retries_discovery_with_distinct_query(self):
        meta=dict(type="fleet",v=4,slots=2,board="ab"*6,bonds=2,held=0)
        lines=[]
        def exchange(wire,line,accepts,timeout):
            lines.append(line)
            if len(lines)==1:raise ble.LinkError("no_reply")
            self.assertFalse(accepts(dict(meta,query=int(lines[0].split()[-1]))))
            fresh=dict(meta,query=int(line.split()[-1]))
            self.assertTrue(accepts(fresh))
            return fresh
        with patch.object(ble,"_exchange",exchange):
            self.assertEqual(fleet_wire.info(object(),ble.fingerprint(meta))["slots"],2)
        self.assertEqual(len(lines),2)
        self.assertTrue(all(line.startswith("nav status ") for line in lines))

    def test_same_phone_or_old_board_remains_exclusive(self):
        one,two=routed(1),routed(2)
        self.assertTrue(dispatch.available(two,[one]))
        self.assertFalse(dispatch.available(two,[one,two]))
        self.assertFalse(dispatch.available(routed(3),[one,two]))
        for change in ({"esp32_peer":None},{"esp32_phone":one["esp32_phone"]},
                       {"esp32_peer":one["esp32_peer"]},{"device":one["device"]},{"identity":one["identity"]}):
            self.assertFalse(dispatch.available(two|change,[one]))
            self.assertFalse(dispatch.available(one,[two|change]))
        self.assertTrue(dispatch.available(routed(3,1),[one,two]))
        self.assertFalse(dispatch.available(routed(1,1),[one]))

    def test_other_lane_survives_owner_stop(self):
        self.install(1,0);self.install(2,0)
        one,two=self.sch.claim("1"),self.sch.claim("2")
        self.sch.cancel("1")
        self.assertFalse(self.sch.current(one))
        self.assertTrue(self.sch.current(two))

    def test_profile_update_leaves_pointer_and_user_fields(self):
        path=self.root/"phone.toml"
        link=profile()
        tag=link.pop("peer")
        body=("label = 'home'\n[ble_navigation]\n"+"".join(f'{k}="{v}"\n' for k,v in link.items())).encode()
        path.write_bytes(body)
        hid_setup.update_config(path,body,link,dict(peer=tag))
        self.assertTrue(path.read_bytes().startswith(body))
        self.assertIn(tag,path.read_text())


class Counterexamples(TestCase):
    def test_final_read_cannot_extend_deadline_or_substitute_a_result(self):
        wire=fleet_wire.FleetWire(profile())
        action="nav act 3 2 8 1 tap x"
        for outcome in (dict(type="working"),ble.LinkError("no_reply"),dict(type="unknown"),
                        dict(type="result",boot=3,window=2,seq=1,op="tap",accepted=0),
                        dict(type="result",boot=4,window=2,seq=1,op="tap",accepted=1)):
            wire.request=Mock(side_effect=[dict(type="working"),outcome])
            with patch.object(fleet_wire.time,"monotonic",side_effect=[2.,8.]),self.assertRaises(ble.Uncertain):
                ble._dispatch(wire,dict(boot=3,window=2,count=0,v=3),action,"tap",lambda:None)
            self.assertEqual([c.args[0] for c in wire.request.call_args_list],[action,"nav receipt 3 2 1"])

    def test_stop_still_interrupts_before_final_read(self):
        wire=fleet_wire.FleetWire(profile())
        wire.request=Mock(side_effect=[dict(type="working"),ble.LinkError("no_reply"),
                                      ble.LinkError("no_reply"),dict(type="closed")])
        guard=Mock(side_effect=[None,None,None,RuntimeError()])
        with self.assertRaises(ble.Uncertain):
            ble._dispatch(wire,dict(boot=3,window=2,count=0,v=3),"nav act 3 2 8 1 tap x","tap",guard)
        self.assertEqual([c.args[0] for c in wire.request.call_args_list],
                         ["nav act 3 2 8 1 tap x","nav receipt 3 2 1","nav receipt 3 2 1","!"])

    def test_wrong_or_missing_receipt_after_timeout_remains_unknown(self):
        for second in (ble.LinkError("no_reply"),dict(type="result",boot=3,window=2,seq=2,op="tap",accepted=1),
                       dict(type="result",boot=3,window=2,seq=1,op="frame",accepted=1)):
            wire=fleet_wire.FleetWire(profile())
            wire.request=Mock(side_effect=[ble.LinkError("no_reply"),second])
            action="nav act 3 2 8 1 tap x"
            with self.assertRaises(ble.Uncertain):
                ble._dispatch(wire,dict(boot=3,window=2,count=0,v=3),action,"tap",lambda:None)
            self.assertEqual([x.args[0] for x in wire.request.call_args_list],[action,"nav receipt 3 2 1"])

    def test_wrong_board_and_panic_do_not_wake_or_select_a_lane(self):
        meta=dict(type="fleet",v=4,slots=2,board="ab"*6,bonds=2,held=0)
        for board,held,reason in (("cd"*6,0,"wrong_board"),("ab"*6,1,"physical_stop")):
            with patch.object(ble,"_exchange",return_value=dict(meta,board=board,held=held)) as read:
                with self.assertRaisesRegex(ble.LinkError,reason):
                    fleet_wire.info(object(),ble.fingerprint(meta))
            read.assert_called_once()

    def test_same_board_wrong_radio_profile(self):
        p=Mock(_fleet_local_peer=profile(2)["peer"])
        p.shell.return_value=b"same"
        link=profile()|dict(phone_sha256=hid_control.sha256(b"same").hexdigest())
        with self.assertRaisesRegex(ble.LinkError,"wrong_phone"):hid_control.check_phone(p,link)
        for value in ("glob",None,"0"*24+"\n!",0):
            with self.assertRaises(ble.LinkError):hid_profile.validate_binding(link|dict(peer=value))

    def test_other_route_ack_cannot_satisfy_ours(self):
        bus=Bus();bus.stale=True
        with (patch.object(ble,"physical_link",side_effect=lambda _:nullcontext(bus)),
              patch.object(fleet_wire,"info"),ble.bound_link(profile()) as wire):
            with self.assertRaises(ble.Uncertain):
                ble._dispatch(wire,dict(boot=3,window=2,count=0,v=3),"nav act 3 2 8 1 tap x","tap",lambda:None)
        self.assertEqual(len(bus.requests),1)

    def test_stop_scoped_to_one_channel(self):
        bus=Bus()
        guard=Mock(side_effect=[None,ValueError("interrupted")])
        with (patch.object(ble,"physical_link",side_effect=lambda _:nullcontext(bus)),
              patch.object(fleet_wire,"info"),ble.bound_link(profile()) as wire):
            with self.assertRaises(ble.Uncertain):
                ble._dispatch(wire,dict(boot=3,window=2,count=0,v=3),"nav act 3 2 8 1 tap x","tap",guard)
        self.assertTrue(bus.requests[-1].endswith(b" !\n"))
        self.assertTrue(bus.requests[-1].startswith(b"pf4 "+profile()["peer"].encode()+b" "))
        self.assertEqual(len(bus.requests),2)
