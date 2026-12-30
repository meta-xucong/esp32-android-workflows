"""Offline BLE controls. No dependency on attached phones or a real COM port."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import time
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from phoneflow.__main__ import parse_args
from phoneflow.assistant import ble_navigation as nav
from phoneflow.assistant.orchestrator import Invalid
from phoneflow.device import ble_navigation as ble, ble_observation as obs


def state(**changes):
    return dict(v=1, type="nav", board="060504030201", boot=13, window=3, ttl=20000,
                link=1, paired=1, adv=0, mouse=1, keys=1, mw=1, kw=1, count=0, ticket=4) | changes


BOARD = ble.fingerprint(state())
LINK = ble.session(state(), BOARD)


def v2(**changes):
    return state(**({"v": 2, **dict.fromkeys(ble.V2_FIELDS, 0), "bonds": 1} | changes))


IDLE = v2(window=0, ttl=0, link=0, paired=0, mouse=0, keys=0, ticket=0, resume=8)
BOND = "  Bonded devices:\n    01:02:03:04:05:07 [  LE  ] PhoneFlow Bench Pointer\n"
SAMPLE = """  14: PhoneFlow Bench Pointer
    Path: /dev/input/event31
    Identifier: bus=0x0005, vendor=0x0000, uniqueId=01:02:03:04:05:07
  15: unrelated
    Path: /dev/input/event32
    Identifier: bus=0x0005, uniqueId=11:21:31:41:51:61
"""


class SplitHid(TestCase):
    def test_split_helper_never_replaces_other_phone_build(self):
        from tempfile import TemporaryDirectory
        from phoneflow.assistant import hid_setup as setup
        with TemporaryDirectory() as td:
            work=Path(td)
            key="a"*64
            base=work/".local"/"hid-tools"
            (base/key).mkdir(parents=True)
            for package,(name,_) in setup._PACKAGES.items():
                for folder,content in ((base,b"previous"),(base/key,b"split")):
                    artifact=folder/name
                    artifact.write_bytes(content)
                    artifact.with_suffix(".apk.sha256").write_text(hashlib.sha256(content).hexdigest(),encoding="ascii")
                self.assertEqual(setup._artifact(work,package,phone_id=key)[0].read_bytes(),b"split")
                self.assertEqual(setup._artifact(work,package,phone_id="b"*64)[0].read_bytes(),b"previous")
                with self.assertRaises(ble.LinkError):setup._artifact(work,package,phone_id="../other")
                (base/key/name).write_bytes(b"changed")
                with self.assertRaises(ble.LinkError):setup._artifact(work,package,phone_id=key)

    address = ble.address(state())
    raw = """    13: PhoneFlow Bench Pointer Mouse
      Classes: CURSOR | EXTERNAL
      Path: /dev/input/event9
      Identifier: bus=0x0005, bluetoothAddress=01:02:03:04:05:07
    14: PhoneFlow Bench Pointer Keyboard
      Path: /dev/input/event10
      Identifier: bus=0x0005, bluetoothAddress=01:02:03:04:05:07
"""
    listing = BOND.replace("LE  ]", "LE  ][ 0x000500 ]")

    def test_android15_keyboard_mouse(self):
        self.assertTrue(obs.has_bond(self.listing,self.address))
        paths = obs.bound_nodes(self.raw,self.address)
        self.assertEqual(set(paths),{"/dev/input/event9","/dev/input/event10"})
        phone = Mock()
        def caps(*args):
            mode,keys = (("Mouse","BTN_MOUSE REL_X REL_Y REL_WHEEL") if args[-1].endswith("9")
                         else ("Keyboard","KEY_F8 KEY_TAB KEY_DOWN KEY_PAGEDOWN KEY_HOMEPAGE"))
            return f'add device 1: {args[-1]}\n  name: "{obs.NAME} {mode}"\n  {keys}\n'.encode()
        phone.shell.side_effect = caps
        self.assertTrue(obs.composite_hid(phone,paths,extra=("REL_Y","BTN_LEFT","KEY_HOMEPAGE")))
        self.assertFalse(obs.composite_hid(phone,paths,extra=("KEY_PAUSECD",)))

    def test_reject_partial_or_spliced_nodes(self):
        for bad in (self.raw.replace(self.address,"11:22:33:44:55:66",1),
                    self.raw.replace("event10","event9"),self.raw.replace(" Keyboard"," Trackpad"),
                    self.raw.replace("bluetoothAddress=","otherbluetoothAddress="),self.raw*2):
            with self.assertRaises(ble.LinkError):obs.bound_nodes(bad,self.address)
        for bad in (self.listing.replace("0x000500","other"),self.listing.replace("LE ","BR "),
                    self.listing.replace("Bonded devices:","History:"),self.listing.replace("Pointer","Pointer copy")):
            self.assertFalse(obs.has_bond(bad,self.address))


class Wire:
    def __init__(self):
        self.lines = []
        self.buf = bytearray()
        self.receipt = dict(type="result", boot=13, window=3, seq=1, op="scroll", accepted=1)

    def write(self, packet):
        self.lines.append(packet.decode().strip())
        if packet.startswith((b"nav resume ", b"nav restore ", b"nav target ")):
            return len(packet)
        response = self.receipt
        if packet.startswith(b"nav status "):
            self.buf.extend(b'bad\n{"type":"nav","query":0}\n')
            response = state(query=int(packet.split()[-1]))
        self.buf.extend(json.dumps(response).encode()+b"\n")
        return len(packet)

    @property
    def in_waiting(self):
        return min(27, len(self.buf))

    def read(self, n):
        chunk = bytes(self.buf[:n])
        del self.buf[:n]
        return chunk


class Protocol(TestCase):
    def test_directed_resume_after_one_of_two_bonds_disappears(self):
        tag="0123456789abcdef01234567"
        ext=dict(v=3,ext=1,consumer=1,bonds=1)
        wire=Wire()
        with patch.object(ble,"status",return_value=v2(**ext)):
            ble.connect(wire,IDLE|ext,BOARD,guard=Mock(),pause=Mock(),bonded=lambda _:True,peer_tag=lambda:tag)
        self.assertEqual(wire.lines,["nav target 13 8 "+tag])

    def test_unmatched_last_record_never_falls_back_to_another_phone(self):
        idle=IDLE|dict(v=3,ext=1,consumer=1,bonds=1)
        for resolve in (None,lambda:None,lambda:"f"*24):
            wire=Wire()
            with patch.object(ble,"status",return_value=idle),self.assertRaises(ble.LinkError):
                ble.connect(wire,idle,BOARD,guard=Mock(),pause=Mock(),bonded=lambda _:True,peer_tag=resolve)
            self.assertFalse(any("nav resume" in line or "nav act" in line for line in wire.lines))
            self.assertEqual(len(wire.lines),int(bool(resolve and resolve())))

    def test_only_targeted_multi_bond_reconnect(self):
        tags="0123456789abcdef01234567"
        ext=dict(v=3,bonds=2,ext=1,consumer=1)
        idle=IDLE | ext
        wire=Wire()
        with patch.object(ble, "status", return_value=v2(**ext)):
            ble.connect(wire,idle,BOARD,guard=Mock(),pause=Mock(),bonded=lambda _:True,peer_tag=lambda:tags)
        self.assertEqual(wire.lines,["nav target 13 8 "+tags])
        for change,tag in [({"ext":0},tags),({"held":1},tags),({"bonds":9},tags),
                           ({},None),({},""),({},tags+"\n"),({},"*"*24)]:
            wire=Wire()
            with self.assertRaises(ble.LinkError):
                ble.connect(wire,idle|change,BOARD,guard=Mock(),pause=Mock(),bonded=lambda _:True,peer_tag=lambda:tag)
            self.assertFalse(wire.lines)

    def test_v2_can_pass_24_legacy_cannot(self):
        wire = Wire()
        wire.receipt["seq"] = 25
        with patch.object(ble, "_exchange", return_value=v2(count=24, query=9)):
            st = ble.status(wire)
        self.assertEqual(ble.send(wire, st, "scroll", BOARD, ble.session(st, BOARD),
                                  lambda: None)["sequence"], 25)
        self.assertEqual(wire.lines, ["nav do 13 3 4 25 scroll"])
        for invalid in [state(count=25), state(v=2), v2(held=True), v2(resume=8),
                        v2(bonds=2, window=0, ticket=0, paired=0, resume=8), v2(v=3)]:
            with patch.object(ble, "_exchange", return_value=invalid | {"query": 1}):
                with self.assertRaises(ble.LinkError):
                    ble.status(None)

    def test_resume_one_usb_request_no_input_even_while_subscribing(self):
        wire = Wire()
        guard = Mock()
        with patch.object(ble, "status", side_effect=[v2(adv=1, paired=0, keys=0), v2()]):
            st, link = ble.connect(wire, IDLE, BOARD, guard=guard, pause=Mock(),
                                   bonded=lambda a: obs.has_bond(BOND, a))
        self.assertEqual(link, ble.session(st, BOARD))
        self.assertEqual(guard.call_count, 3)
        self.assertEqual(wire.lines, ["nav resume 13 8"])

    def test_no_resume_on_physical_stop_foreign_phone_or_v1(self):
        for st, listing in [(IDLE | {"held": 1}, BOND), (IDLE | {"bonds": 0}, BOND),
                            (IDLE | {"bonds": 2}, BOND), (IDLE | {"board":"010203040506"}, BOND),
                            (state(window=0), BOND), (IDLE, BOND.replace("07 ", "09 ")),
                            (IDLE, BOND.replace("Bonded devices:", "Scans:")),
                            (IDLE, BOND.replace("Pointer", "Pointer mock"))]:
            wire = Wire()
            with self.assertRaises(ble.LinkError):
                ble.connect(wire, st, BOARD, guard=Mock(), pause=Mock(),
                            bonded=lambda a: obs.has_bond(listing, a))
            self.assertFalse(wire.lines)

    def test_cancel_restart_or_switched_connection_during_resume(self):
        for states in ([v2(boot=9)], [v2(held=1)], [IDLE], [v2(keys=0), v2(window=4)],
                       [v2(board="010203040506")], [state()]):
            wire = Wire()
            with self.assertRaises(ble.LinkError), patch.object(ble, "status", side_effect=states):
                ble.connect(wire, IDLE, BOARD, guard=Mock(), pause=Mock(), bonded=lambda a: True)
            self.assertEqual(wire.lines, ["nav resume 13 8"])
        wire = Wire()
        with self.assertRaises(nav.StopRequested):
            ble.connect(wire, IDLE, BOARD, guard=Mock(side_effect=nav.StopRequested()),
                        pause=Mock(), bonded=lambda a: True)
        self.assertFalse(wire.lines)

    def test_restored_device_needs_both_real_android_capabilities(self):
        phone = Mock()
        node = "/dev/input/event31"
        data = (f'add device 1: {node}\n  name: "PhoneFlow Bench Pointer"\n'
                '  REL_X REL_WHEEL KEY_TAB KEY_DOWN KEY_PAGEDOWN KEY_F8').encode()
        phone.shell.return_value = data
        self.assertTrue(obs.composite_hid(phone, [node]))
        for missing in (b"KEY_TAB", b"REL_WHEEL", b"KEY_F8", b"event31", b"PhoneFlow"):
            phone.shell.return_value = data.replace(missing, b"other")
            self.assertFalse(obs.composite_hid(phone, [node]))
        self.assertFalse(obs.composite_hid(phone, [node + " ; exit"]))

    def test_restore_only_on_proven_bond_and_dual_capability(self):
        pending = v2(mouse=0, keys=0, mw=0, kw=0, ticket=0, restore=9)
        restored = pending | {"cached": 1, "ticket": 10, "restore": 0}
        for supported in (False, True):
            wire = Wire()
            with patch.object(ble, "status", side_effect=[pending, restored]):
                def connect():
                    return ble.connect(wire, IDLE, BOARD, guard=Mock(), pause=Mock(),
                                       bonded=lambda a: True, restored=lambda a: supported)
                if supported:
                    st, link = connect()
                    self.assertEqual(link, ble.session(st, BOARD))
                    self.assertEqual(wire.lines, ["nav resume 13 8", "nav restore 13 3 9"])
                else:
                    with self.assertRaisesRegex(ble.LinkError, "no_restored_hid"):
                        connect()
                    self.assertEqual(wire.lines, ["nav resume 13 8"])
        for change in (dict(held=1), dict(bonds=2), dict(paired=0), dict(mouse=1),
                       dict(restore=8), dict(window=0), dict(link=0)):
            with patch.object(ble, "_exchange", return_value=restored | change | {"query": 8}):
                with self.assertRaises(ble.LinkError):
                    ble.status(None)

    def test_fragmented_status_and_single_request(self):
        wire = Wire()
        current = ble.status(wire)
        self.assertEqual(current["board"], state()["board"])
        receipt = ble.send(wire, current, "scroll", BOARD, LINK, lambda: None)
        self.assertTrue(receipt["board_accepted"])
        self.assertEqual(wire.lines[1:], ["nav do 13 3 4 1 scroll"])

    def test_changed_or_missing_binding_never_writes(self):
        for delta in (dict(boot=7), dict(window=4), dict(window=0), dict(ttl=0), dict(link=2),
                      dict(keys=0), dict(kw=0), dict(mouse=0), dict(mw=2), dict(paired=0),
                      dict(adv=1), dict(count=24), dict(ticket=0), dict(board="010203040506")):
            wire = Wire()
            with self.subTest(delta=delta), self.assertRaises(ble.LinkError):
                ble.send(wire, state(**delta), "tab", BOARD, LINK, lambda: None)
            self.assertEqual(wire.lines, [])

    def test_false_receipt_or_wrong_identity_is_uncertain_no_resend(self):
        for bad in (dict(accepted=0), dict(accepted=True), dict(seq=True), dict(seq=0),
                    dict(boot=66), dict(window=18), dict(op="down")):
            wire = Wire()
            wire.receipt.update(bad)
            with self.assertRaises(ble.Uncertain):
                ble.send(wire, state(), "scroll", BOARD, LINK, lambda: None)
            self.assertEqual(len(wire.lines), 1)
        with patch.object(ble, "_exchange", side_effect=OSError) as exchange:
            with self.assertRaises(ble.Uncertain):
                ble.send(Wire(), state(), "scroll", BOARD, LINK, lambda: None)
            exchange.assert_called_once()

    def test_read_only_timeout_rearms_query_once(self):
        with patch.object(ble, "_exchange", side_effect=[ble.LinkError("no_reply"), state(query=5)]) as exchange:
            self.assertEqual(ble.status(None)["count"], 0)
            self.assertEqual(exchange.call_count, 2)
            self.assertTrue(all(c.args[1].startswith("nav status ") for c in exchange.call_args_list))
        with patch.object(ble, "_exchange", side_effect=ble.LinkError("no_reply")) as exchange:
            with self.assertRaises(ble.LinkError):
                ble.status(None)
            self.assertEqual(exchange.call_count, 2)

    def test_usb_full_packet_retry_changes_length_and_rejects_old_ticket(self):
        queries=[]
        def exchange(wire,line,accepts,*,timeout):
            self.assertEqual(timeout,.20 if not queries else 1.3)
            query=int(line.split()[-1])
            queries.append(query)
            if len(queries)==1:
                raise ble.LinkError("no_reply")
            self.assertFalse(accepts(state(query=queries[0],ticket=22)))
            latest=state(query=query,ticket=33)
            self.assertTrue(accepts(latest))
            return latest
        for top in (False,True):
            queries.clear()
            with patch.object(ble,"_exchange",side_effect=exchange), \
                    patch.object(ble.secrets,"randbelow",side_effect=lambda n:n-1 if top else 0):
                self.assertEqual(ble.status(None)["ticket"],33)
            self.assertEqual([len(str(q)) for q in queries],[6,10])
            self.assertLessEqual(max(queries),0xffffffff)

    def test_usb_stall_only_releases_original_reply_never_reissues_action(self):
        class Stalled(Wire):
            def write(self, packet):
                count = super().write(packet)
                if packet.startswith(b"nav do "):
                    self.rest = self.buf[12:]
                    self.buf = self.buf[:12]
                else:
                    self.buf = self.rest + self.buf
                return count
        wire = Stalled()
        with patch.object(ble.time, "monotonic", side_effect=[0, .01, .02, .8] + [1]*25):
            result = ble.send(wire, state(), "scroll", BOARD, LINK, lambda: None)
        self.assertTrue(result["board_accepted"])
        self.assertEqual(len(wire.lines), 2)
        self.assertTrue(wire.lines[0].startswith("nav do "))
        self.assertTrue(wire.lines[1].startswith("nav status "))

    def test_bad_status_and_duplicate_fields_are_rejected(self):
        with self.assertRaises(ValueError):
            ble._unique([("accepted", 0), ("accepted", 1)])
        for changed in (dict(board="ffffffffffff"), dict(ttl=600001), dict(v=True), dict(keycode=4)):
            with patch.object(ble, "_exchange", return_value=state(query=5, **changed)):
                with self.assertRaises(ble.LinkError):
                    ble.status(None)

    def test_evidence_is_not_just_ack(self):
        raw = b"EV_REL REL_X 00000010\nEV_KEY KEY_TAB DOWN\nEV_KEY KEY_TAB UP\n"
        self.assertTrue(obs.matches(raw, ("move", "tab"))["matched"])
        self.assertFalse(obs.matches(raw, ("scroll", "tab"))["matched"])
        self.assertFalse(obs.matches(raw[:-16], ("move", "tab"))["matched"])
        self.assertEqual(obs.matches(raw[:-16], ("move", "tab"))["observed_prefix"], 1)
        partial = obs.matches(b"EV_REL REL_WHEEL fffffffc\n", ("scroll", "scroll"))
        self.assertEqual(partial["observed_prefix"], 1)
        self.assertFalse(partial["matched"])
        down = obs.matches(b"EV_KEY KEY_DOWN DOWN\nEV_KEY KEY_DOWN UP\n", ("down",))
        self.assertTrue(down["matched"])
        self.assertEqual(down["observed_prefix"], 1)
        self.assertEqual(obs.layout_delta({"title a":450}, {"title a":250})["same_labels_moved_up"], 1)
        self.assertEqual(obs.layout_delta({}, {}), {"observed":False})

    def test_target_not_picked_by_name_or_neighbor(self):
        addr = ble.address(state())
        self.assertEqual(addr, "01:02:03:04:05:07")
        self.assertEqual(obs.bound_nodes(SAMPLE, addr), ["/dev/input/event31"])
        with self.assertRaises(ble.LinkError):
            obs.bound_nodes(SAMPLE, "11:21:31:41:51:61")
        with self.assertRaises(ble.LinkError):
            obs.bound_nodes(SAMPLE.replace("Bench Pointer", "Other"), addr)
        with self.assertRaises(ble.LinkError):
            obs.bound_nodes(SAMPLE.replace(addr, addr + "0"), addr)

    def test_android_10_indented_eventhub_and_inactive_display(self):
        data = ("    8: PhoneFlow Bench Pointer\n      Path: /dev/input/event6\n"
                "      UniqueId: 01:02:03:04:05:07\n      Identifier: bus=0x0005\n"
                "  Device 8: PhoneFlow Bench Pointer\n    KeyboardType: 2\n")
        self.assertEqual(obs.bound_nodes(data, ble.address(state())), ["/dev/input/event6"])
        focused = (b"Display: mDisplayId=95555\n  mCurrentFocus=null\n  Display: mDisplayId=0\n"
                   b"  mCurrentFocus=Window{abc u0 com.xingin.xhs/.Home}\n  mTopFocusedDisplayId=0\n")
        self.assertEqual(obs.main_focus(focused), ("com.xingin.xhs", ".Home"))
        self.assertIsNone(obs.main_focus(focused.replace(b"null", b"Window{xx u0 unrelated/.Home}")))
        self.assertIsNone(obs.main_focus(focused.replace(b"mTopFocusedDisplayId=0", b"mTopFocusedDisplayId=95555")))
        self.assertIsNone(obs.main_focus(focused.replace(b"mTopFocusedDisplayId=0", b"")))

    def test_no_focus_claim_when_unobserved_or_ambiguous(self):
        marker = (2, "button", "[50,20][60,40]")
        self.assertEqual(obs.focus_delta([], []), "unobserved")
        self.assertEqual(obs.focus_delta([marker], []), "unobserved")
        self.assertEqual(obs.focus_delta([], [marker]), "gained")
        self.assertEqual(obs.focus_delta([marker], [marker]), "unchanged")
        self.assertEqual(obs.focus_delta([marker], [marker, marker]), "unobserved")
        self.assertEqual(obs.focus_delta([marker], [(3, "other", "[70,20][80,40]")]), "changed")


class Capability(TestCase):
    def test_long_plan_through_real_commander_opens_once_and_preserves_order(self):
        motions = ["scroll", "down", "tab", "move"] * 8 + ["page"]
        args = parse_args(["ble-navigate", "--configured", "--device", "demo", "--app", "xhs",
                           "--launch", *motions])
        def act(access, link, alias, app, actions, **kw):
            self.assertEqual((alias, app), ("demo", "xhs"))
            return {"status": "ok", "actions": [{"action": a} for a in actions],
                    "adb_launched_app": kw["setup"]}
        with patch.object(nav, "route", return_value=(None, {})), \
             patch.object(nav, "execute", side_effect=act) as execute:
            out = nav.command(args)
        self.assertEqual(out["status"], "completed")
        self.assertEqual([r["action"] for r in out["actions"]], motions)
        self.assertEqual([c.kwargs["setup"] for c in execute.call_args_list], [True] + [False]*8)

    def test_no_replay_of_unknown_action_or_future_batch_after_stop(self):
        actions = ["move"]*4 + ["down", "scroll", "tab", "page", "scroll"]
        args = parse_args(["ble-navigate", "--configured", "--device", "demo", "--app", "xhs", *actions])
        done = {"status":"ok", "actions":[{"action":"move"}]*4}
        unknown = {"status":"blocked", "actions":[], "uncertain":True, "unknown_action":"down"}
        with patch.object(nav, "route", return_value=(None, {})), \
             patch.object(nav, "execute", side_effect=[done, unknown]) as execute:
            out = nav.command(args)
        self.assertEqual(execute.call_count, 2)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["unissued"], actions[5:])
        self.assertEqual(len(out["actions"]), 4)

    def test_ai_replans_from_last_receipt_and_may_end_early(self):
        def plan(request, deadline):
            if request["task_epoch"] == 1:
                return nav.SelectedBatch(["move"]).complete(request, deadline)
            self.assertTrue(request["context"]["previous_batch"]["restored_hid"])
            return {k:request[k] for k in ("task_id", "task_epoch", "decision_id")} | {
                "kind":"complete", "reason":"finished"}
        with patch.object(nav, "route", return_value=(None, {})), \
             patch.object(nav, "execute", return_value={"status":"ok", "restored_hid":True}) as run:
            report = nav.drive(".", "demo", "douyin", Mock(complete=plan),
                               goal="browse", max_batches=100)
        self.assertEqual(report["status"], "complete")
        self.assertEqual(len(report["results"]), 1)
        run.assert_called_once()

    def test_commander_routes_explicit_platform_scope(self):
        for app in ("douyin", "xhs"):
            with patch.object(nav, "route", return_value=(None, {})), \
                 patch.object(nav, "execute", return_value={"status":"ok"}) as run:
                report = nav.drive(Path("."), "demo", app, nav.SelectedBatch(["move","tab"]), goal="browse")
                self.assertEqual(report["status"], "navigated")
                self.assertEqual(run.call_args.args[2:5], ("demo", app, ("move", "tab")))
                self.assertFalse(run.call_args.kwargs["setup"])
                self.assertFalse(run.call_args.kwargs["diagnose"])

    def test_no_freeform_keys_or_wechat_or_model_routing(self):
        run = Mock()
        t = nav.navigation_tool("douyin", run)
        for params in ("", "down,click", "ENTER", "move\nnav stop", "move,"*4+"tab", "f8"):
            self.assertEqual(t.handler(motions=params)["status"], "blocked")
        run.assert_not_called()
        with self.assertRaises(ble.LinkError):
            nav.navigation_tool("wechat", run)
        with self.assertRaises(ble.LinkError):
            nav.SelectedBatch(["tab", "move,scroll"])
        class Foreign(nav.SelectedBatch):
            def complete(self, r, deadline):
                decision = super().complete(r, deadline)
                decision["actions"][0]["args"]["device"] = "another"
                return decision
        with patch.object(nav, "route", return_value=(None, {})), patch.object(nav, "execute") as execute:
            with self.assertRaises(Invalid):
                nav.drive(".", "demo", "xhs", Foreign(["tab"]), goal="read")
            execute.assert_not_called()

    def test_cli_requires_explicit_phone_and_real_mode(self):
        args = ["ble-navigate", "--device", "demo", "--app", "xhs", "tab"]
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            parse_args(args)
        self.assertEqual(parse_args(args+["--configured"]).motions, ["tab"])


class Binding(TestCase):
    def setUp(self):
        self.access = Mock()
        self.phone = Mock()
        self.phone.owner_first = False
        self.phone.shell.side_effect = lambda *a: {
            ("getprop", "ro.serialno"): b"test-usb\n",
            ("dumpsys", "input"): SAMPLE.encode(),
            ("sh", "-c", obs.FOCUS_QUERY):
                b"mCurrentFocus=Window{a u0 com.xingin.xhs/.Home}",
        }[a]
        self.access.target.side_effect = lambda *a, **kw: contextlib.nullcontext((self.phone, {}))
        self.link = dict(port="COM1", board_sha256=BOARD,
                         phone_sha256=hashlib.sha256(b"test-usb").hexdigest())
        self.wire = Wire()
        self.stop = Event()

    def execute(self, actions=("scroll",)):
        with patch.object(ble, "serial_link", return_value=contextlib.nullcontext(self.wire)), \
             patch.object(nav.screen, "prepare", return_value=Mock(status="ready")):
            result = nav.execute(self.access, self.link, "demo", "xhs", actions, stop=self.stop,
                                 deadline=time.monotonic()+20)
        for method in ("key", "tap", "swipe", "text", "start", "launch", "layout"):
            getattr(self.phone, method).assert_not_called()
        return result

    def test_navigation_uses_serial_only_and_no_default_ui_reads(self):
        self.assertEqual(self.execute()["status"], "ok")
        self.assertEqual(self.wire.lines[-1], "nav do 13 3 4 1 scroll")
        self.assertEqual(sum("mCurrentFocus" in c.args[-1] for c in self.phone.shell.call_args_list), 1)

    def test_offline_resume_keeps_receipts_and_only_sends_remaining_suffix(self):
        first = {"status": "blocked", "reason": "offline", "adb_launched_app": True,
                 "actions": [{"action":"move","sequence": 24}], "unissued": ["scroll"],
                 "android": obs.matches(b"EV_REL REL_X 00000010", ("move", "scroll"))}
        second = {"status": "ok", "auto_resumed": True, "actions":[{"action":"scroll","sequence": 1}],
                  "android": obs.matches(b"EV_REL REL_WHEEL fffffffc", ("scroll",))}
        with patch.object(nav, "execute", side_effect=[first, second]) as run, \
             patch.object(nav, "_reconnect_observer") as reconnect, \
             patch.object(self.stop, "wait", return_value=False):
            result = nav._run_batch(self.access, self.link, "demo", "xhs", ("move","scroll"),
                                    stop=self.stop, deadline=time.monotonic()+10, setup=True, diagnose=True)
        self.assertEqual([c.args[-1] for c in run.call_args_list], [("move","scroll"), ("scroll",)])
        self.assertFalse(run.call_args.kwargs["setup"])
        self.assertEqual([a["sequence"] for a in result["actions"]], [24,1])
        self.assertTrue(result["adb_launched_app"] and result["auto_resumed"] and result["android"]["matched"])
        reconnect.assert_called_once()

    def test_no_auto_resume_after_stop_human_or_foreign_target(self):
        for reason in ("physical_stop","wrong_phone","wrong_board","human","foreground_changed",
                       "boot_required","receipt_unknown","sequence_changed"):
            blocked = {"status":"blocked", "reason":reason, "actions":[]}
            with patch.object(nav, "execute", return_value=blocked) as run, patch.object(self.stop,"wait") as wait:
                nav._run_batch(self.access, self.link, "demo", "xhs", ("move",), stop=self.stop,
                               deadline=time.monotonic()+10, setup=False, diagnose=False)
            run.assert_called_once()
            wait.assert_not_called()

    def test_interrupt_recovery_wait_does_not_restart(self):
        with patch.object(nav, "execute", return_value={"status":"blocked", "reason":"call",
                          "unissued":["tab"]}) as run, patch.object(self.stop, "wait", return_value=True):
            row = nav._run_batch(self.access, self.link, "demo", "xhs", ("tab",), stop=self.stop,
                                 deadline=time.monotonic()+10, setup=True, diagnose=False)
        run.assert_called_once()
        self.assertEqual(row["unissued"], ["tab"])

    def test_observer_can_only_fall_back_to_opted_in_exact_usb(self):
        settings = {"device":{"usb_serial":"target-usb"}}
        with patch.object(nav.screen.Process, "run", return_value=Mock(output=b"another-usb device\ntarget-usb device\n")):
            with self.assertRaises(nav.screen.DeviceOffline):
                nav.screen.connected_phone(settings, "192.0.2.1:5555", None)
            selected = nav.screen.connected_phone(settings, "192.0.2.1:5555", None, allow_bound_usb=True)
            self.assertEqual(selected.transport.prefix, ("adb", "-s", "target-usb"))
            with self.assertRaises(nav.screen.DeviceOffline):
                nav.screen.connected_phone({"device":{"usb_serial":"missing"}}, "192.0.2.1:5555",
                                           None, allow_bound_usb=True)

    def test_link_loss_pre_send_can_resume_but_cannot_repeat_completed_motion(self):
        link1 = v2(count=23)
        self.wire.receipt.update(op="move", seq=24)
        real_shell = self.phone.shell.side_effect
        self.phone.shell.side_effect = lambda *a: (BOND.encode() if a==("dumpsys","bluetooth_manager")
                                                  else real_shell(*a))
        old_write = self.wire.write
        def write(packet):
            if packet.startswith(b"nav do 13 9"):
                self.wire.receipt.update(op="scroll", window=9, seq=1)
            return old_write(packet)
        self.wire.write = write
        new = v2(window=9, link=3)
        with patch.object(ble, "status", side_effect=[link1,link1,IDLE,new,new]):
            result = self.execute(("move", "scroll"))
        self.assertTrue(result["auto_resumed"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual([a["sequence"] for a in result["actions"]], [24,1])
        self.assertEqual(self.wire.lines, ["nav do 13 3 4 24 move", "nav resume 13 8",
                                           "nav do 13 9 4 1 scroll"])

    def test_phone_switch_does_not_even_wake_the_app(self):
        self.link["phone_sha256"] = "0"*64
        self.assertEqual(self.execute()["reason"], "wrong_phone")
        self.assertEqual(self.wire.lines, [])

    def test_changed_generation_interruption_and_unknown_stop_pending_batch(self):
        for changed in (dict(window=9), dict(link=2), dict(count=4)):
            with patch.object(ble, "status", side_effect=[state(),state(**changed)]):
                self.assertEqual(self.execute()["status"], "blocked")
            self.assertEqual(self.wire.lines, [])
        self.wire.receipt["seq"] = 9
        result = self.execute(("scroll","page"))
        self.assertTrue(result["uncertain"])
        self.assertEqual(result["unknown_sequence"], 1)
        self.assertEqual(result["unknown_action"], "scroll")
        self.assertEqual(result["reply_issue"], "inconsistent_reply")
        self.assertEqual(result["unissued"], ["page"])
        self.assertEqual(result["actions"], [])
        self.assertEqual(sum(s.startswith("nav do ") for s in self.wire.lines), 1)

    def test_delayed_serial_reply_is_not_an_implicit_retry(self):
        with patch.object(ble, "_exchange", side_effect=ble.LinkError("no_reply")) as exchange:
            with self.assertRaisesRegex(ble.Uncertain, "no_reply"):
                ble.send(self.wire, state(), "scroll", BOARD, LINK, lambda: None)
            self.assertEqual(exchange.call_args.kwargs["timeout"], 3.0)
            exchange.assert_called_once()

    def test_cancel_before_acquisition(self):
        self.stop.set()
        self.assertEqual(self.execute()["reason"], "cancelled")
        self.access.target.assert_not_called()

    def test_wrong_foreground_no_serial_motion_and_no_adb_fallback(self):
        with patch.object(obs, "main_focus", return_value=("com.ss.android.ugc.aweme", ".Home")):
            blocked = self.execute()
        self.assertEqual(blocked["reason"], "foreground_changed")
        self.assertEqual(blocked["actions"], [])
        self.assertFalse(any(line.startswith("nav do ") for line in self.wire.lines))
