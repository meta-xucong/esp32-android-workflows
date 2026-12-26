"""Isolated, explicitly approved bench utility. Never called by PhoneFlow.

A real operator must choose a serial port and confirm the connected test page.
The board's normal pairing and physical button consent remain required.
"""
import argparse
import json
import math
import re
import time
import sys

from phoneflow.device.bench_handshake import probe, BenchError, parse, INFO_FIELDS, Identity, BENCH_PROFILES, require_visibility
from phoneflow.device.bench_serial import SerialBenchExchange, button_diagnostic
from phoneflow.device.bench_ble_diag import ble_diagnostic, hid_diagnostic, adv_diagnostic, subscription_diagnostic, assess_sdk_delta
from phoneflow.device.bench_native_replay import NativeReplayGate, NativeReplayFrame
from phoneflow.device.bench_native_vivo import NativeVivoReader, NativeVivoFiniteWitness


def observe_button(exchange, *, clock, sleep, ready=lambda:None, timeout=180, expected_board_boot=None):
    baseline=button_diagnostic(exchange(b"v2 begin observe\n",1))
    if expected_board_boot is not None and (baseline["board"],baseline["boot"])!=expected_board_boot:
        raise BenchError("observation identity changed")
    if not baseline["paired"] or baseline["state"] not in ("idle","rejected") or baseline["attempt_mode"]!="observe" or baseline["attempt_state"]!="waiting":
        raise BenchError("button observation requires quiescent paired board")
    ready()
    deadline=clock()+timeout
    last=baseline
    while clock()<deadline:
        try:
            value=button_diagnostic(exchange(b"v2 diag\n",min(1,deadline-clock())))
        except TimeoutError:
            continue
        if (value["board"],value["boot"])!=(baseline["board"],baseline["boot"]):
            raise BenchError("board restarted during observation")
        if value["attempt"]!=baseline["attempt"] or value["attempt_mode"]!="observe":raise BenchError("button attempt changed")
        if value["diag_q"]<=last["diag_q"] or value["uptime"]<last["uptime"]:
            raise BenchError("diagnostic sequence changed")
        last=value
        presses=value["stable_press"]-baseline["stable_press"]
        releases=value["stable_release"]-baseline["stable_release"]
        if not 0<=presses<=1 or not 0<=releases<=1 or value["state"] not in ("idle","rejected","armed"):
            raise BenchError("unexpected button or action state during observation")
        if presses==1 and releases==1:
            # Wait for any arm to expire (no prepare/execute): allow a later fresh physical consent.
            if value["state"] in ("idle","rejected"):
                grant=(value["state"]=="rejected" and value["session"]!=baseline["session"] and value["reason"]=="armed" and value["attempt_state"]=="complete")
                return {"status":"observed","grant_observed":grant,"initial":baseline,"final":value,"certified":False}
        sleep(.15)
    return {"status":"not_observed","initial":baseline,"final":last,"certified":False}


def preview_native_observation(target, frames):
    """Offline native evidence replay for C1. No exchange or command builder accepted.

    This records finite positive observations only. Never use the resulting
    dictionary as authorization or as a successful physical guard.
    """
    gate=NativeReplayGate(target)
    if type(frames) is not tuple or not 1<=len(frames)<=600:
        raise BenchError("finite native replay required")
    count=0
    try:
        for frame in frames:
            if type(frame) is not NativeReplayFrame:
                raise BenchError("invalid finite replay frame")
            gate.inspect(frame,now=frame.finished_at)
            count+=1
    except Exception:
        gate.cancel()
        return {"status":"blocked","observations":count,"continuity_verified":False,"execution_authorized":False}
    return {"status":"observed_finite","observations":count,"continuity_verified":False,"execution_authorized":False}

def run_neutral_session(exchange, *, expected_board, authorized, guard, clock, sleep, ready,
                        observation_timeout=180, execution_timeout=180, trace=None):
    """One C1 pointer trial on ONE supplied serial exchange.

    Offline harness entry only: a trusted page witness is required, and is
    checked across both waiting phases and immediately before PREPARE/EXECUTE.
    No live CLI route is exposed until a real witness provider is certified.
    A failed trial is abandoned, not re-armed, and an unknown send is never
    replayed or claimed delivered. The two physical presses are independent.
    """
    if (authorized is not True or type(expected_board) is not str
            or not re.fullmatch(r"[0-9a-f]{12}", expected_board) or not int(expected_board,16)
            or not callable(exchange) or not callable(guard) or not callable(ready)
            or any(type(t) not in (int,float) or not math.isfinite(t) or not 0<t<=180
                   for t in (observation_timeout,execution_timeout))):
        raise BenchError("explicit neutral-session authorization and witness required")

    # Reject clock reversal instead of extending a physical authorization.
    previous=None
    def now():
        nonlocal previous
        t=clock()
        if type(t) not in (int,float) or not math.isfinite(t) or t<0 or (previous is not None and t<previous):
            raise BenchError("invalid neutral-session clock")
        previous=t
        return t

    def checked_query(message, deadline, phase):
        require_visibility(guard,phase+"-before")
        sent=now()
        if sent>=deadline:
            raise BenchError("neutral-session deadline elapsed")
        try:
            raw=exchange(message,min(1,deadline-sent))
        except TimeoutError:
            require_visibility(guard,phase+"-timeout")
            raise
        require_visibility(guard,phase+"-after")
        if now()>=deadline:
            raise BenchError("neutral-session deadline elapsed")
        return raw,sent

    firmware=BENCH_PROFILES["pointer"]
    info_raw,_=checked_query(b"v2 info\n",now()+4,"session-info")
    initial=parse(info_raw,fields=INFO_FIELDS)
    if (initial["firmware"]!=firmware or initial["board"]!=expected_board
            or initial["paired"] is not True or initial["state"] not in ("idle","rejected")
            or type(initial["boot"]) is not str or not re.fullmatch(r"[0-9a-f]{8}",initial["boot"])
            or not int(initial["boot"],16) or type(initial["session"]) is not str
            or not re.fullmatch(r"[0-9a-f]{8}",initial["session"])
            or type(initial["generation"]) is not int or initial["generation"]!=1):
        raise BenchError("new neutral pointer trial requires a quiescent paired board")
    board_boot=(initial["board"],initial["boot"])
    used_sessions={initial["session"]}
    used_attempts=set()

    def identity_check(value):
        if (value["board"],value["boot"])!=board_boot or value["paired"] is not True:
            raise BenchError("neutral board or pairing changed")

    def wait_attempt(mode,prior,timeout):
        deadline=now()+timeout
        message=("v2 begin "+mode+"\n").encode("ascii")
        raw,_=checked_query(message,deadline,mode+"-begin")
        baseline=button_diagnostic(raw)
        identity_check(baseline)
        if (baseline["state"]!=prior["state"] or baseline["session"]!=prior["session"]
                or baseline["attempt_mode"]!=mode or baseline["attempt_state"]!="waiting"
                or baseline["reason"]!="attempt_ready" or baseline["attempt"]=="00000000"
                or baseline["attempt"] in used_attempts
                or baseline["stable_press"]!=baseline["stable_release"]
                or (mode=="execute" and (baseline["diag_q"]<=prior["diag_q"]
                    or baseline["uptime"]<prior["uptime"]
                    or any(baseline[n]!=prior[n]
                           for n in ("stable_press","stable_release","raw_press","raw_release"))))):
            raise BenchError("fresh released-state attempt not accepted")
        used_attempts.add(baseline["attempt"])
        require_visibility(guard,mode+"-ready")
        if now()>=deadline:
            raise BenchError("neutral-session authorization deadline elapsed")
        ready(mode)
        require_visibility(guard,mode+"-ready-after")
        last=baseline
        armed_session=None
        while now()<deadline:
            try:
                raw,sent=checked_query(b"v2 diag\n",deadline,mode+"-poll")
            except TimeoutError:
                # Only correlated read-only polling may continue; never retry
                # BEGIN, PREPARE or EXECUTE after even an ambiguous response.
                sleep(.15)
                continue
            value=button_diagnostic(raw)
            identity_check(value)
            if value["attempt"]!=baseline["attempt"] or value["attempt_mode"]!=mode:
                raise BenchError("physical attempt changed")
            if (value["diag_q"]<=last["diag_q"] or value["uptime"]<last["uptime"]
                    or any(value[n]<last[n] for n in
                           ("stable_press","stable_release","raw_press","raw_release","stable_ms","raw_ms"))):
                raise BenchError("stale physical evidence")
            last=value
            presses=value["stable_press"]-baseline["stable_press"]
            releases=value["stable_release"]-baseline["stable_release"]
            if not 0<=releases<=presses<=1:
                raise BenchError("additional or inconsistent physical input")
            if value["attempt_state"]=="waiting":
                if (value["state"]!=baseline["state"] or value["session"]!=baseline["session"]
                        or (presses,releases)==(1,1)):
                    raise BenchError("waiting authorization state changed")
                sleep(.15)
                continue
            if (value["attempt_state"]!="complete" or (presses,releases)!=(1,1)
                    or value["raw_press"]<=baseline["raw_press"]
                    or value["raw_release"]<=baseline["raw_release"]
                    or value["stable_ms"]<=baseline["stable_ms"]
                    or value["reason"]!="armed" or value["session"]=="00000000"
                    or value["session"] in used_sessions):
                raise BenchError("fresh physical press/release not established")
            if armed_session is not None and value["session"]!=armed_session:
                raise BenchError("physical authorization session changed")
            armed_session=value["session"]
            elapsed=value["uptime"]-value["stable_ms"]
            if elapsed<0:
                raise BenchError("invalid physical authorization time")
            if mode=="observe":
                # An observation session is never sent to probe. Its board-side
                # five-second arm must naturally expire before a new attempt:
                # cancellation, an early rejection or clock reversal is unsafe.
                if value["state"]=="armed" and elapsed<5000:
                    sleep(.15)
                    continue
                if value["state"]!="rejected" or elapsed<5000:
                    raise BenchError("observation arm did not naturally expire")
                used_sessions.add(armed_session)
                return value,None
            if value["state"]!="armed" or elapsed>=5000:
                raise BenchError("independent execution arm expired")
            used_sessions.add(armed_session)
            # The board timestamp was sampled after the host sent DIAG. Use
            # that earlier host instant so late replies cannot extend its arm.
            arm_deadline=min(deadline,sent+(5000-elapsed)/1000)
            return value,arm_deadline
        raise BenchError("physical authorization deadline elapsed")

    observed,_=wait_attempt("observe",initial,observation_timeout)
    armed,arm_deadline=wait_attempt("execute",observed,execution_timeout)
    result=probe(exchange,expected_board=expected_board,authorized=True,
                 clock=now,deadline=min(now()+4,arm_deadline),guard=guard,
                 expected_identity=Identity.from_info(armed),expected_firmware=firmware,trace=trace)
    return {"status":result,"certified":False,"observation_session":observed["session"],
            "execution_session":armed["session"]}


def run_native_vivo_once(exchange, *, reader, expected_board, authorized, clock, sleep, ready, collect_sdk=False):
    """Explicit neutral-only one-report trial; finite observations, never delivery certification."""
    if authorized is not True or type(reader) is not NativeVivoReader:
        raise BenchError("explicit verified Vivo neutral lab required")
    witness=NativeVivoFiniteWitness(reader,clock=clock)
    attempted=False;trace=[];sdk_before=None;sdk_boot=None
    def tracked(message,timeout):
        nonlocal attempted,sdk_boot
        if message.startswith(b"v2 execute "):
            if attempted:raise BenchError("another execution is forbidden")
            attempted=True # mark before transport; any timeout is unknown, never replay
        raw=exchange(message,timeout)
        if collect_sdk and message==b"v2 info\n":
            current=parse(raw,fields=INFO_FIELDS)
            if sdk_boot is None:
                sdk_boot=current["boot"]
                if sdk_before is None or sdk_before["boot"]!=sdk_boot:raise BenchError("SDK baseline boot changed before physical consent")
            elif sdk_boot!=current["boot"]:raise BenchError("SDK observation board boot changed")
        return raw
    try:
        if reader.path is None:reader.verify_install()
        for _ in range(3):
            witness("native-lab-preflight")
            # 600ms receiver window minus 100ms host margin; necessary
            # timing screen only. Actual serial/prepare deadline remains strict.
            if witness.previous.finished_at-witness.previous.started_at>=.5:
                raise BenchError("native observer too slow for the physical permit")
        if collect_sdk:
            sdk_before=hid_diagnostic(exchange(b"v2 hid\n",1))
            if sdk_before["board"]!=expected_board:raise BenchError("SDK observation board mismatch")
        result=run_neutral_session(tracked,expected_board=expected_board,authorized=True,
                                   guard=witness,clock=clock,sleep=sleep,ready=ready,trace=trace)
        result["execute_attempted"]=attempted
        result["native_receipt"]=witness.receive_once() if attempted else "not_attempted"
        result["continuity_verified"]=False
        result["observer_profile"]="diagnostic_0.3" if reader.target.diagnostic_candidate else "verified_v1"
        if reader.target.diagnostic_candidate:result["category_observation"]=witness.category_observation
        if collect_sdk:
            sdk_after=None
            if attempted:
                try:sdk_after=hid_diagnostic(exchange(b"v2 hid\n",1))
                except (BenchError,TimeoutError,OSError):pass
            result["board_sdk_evidence"]=assess_sdk_delta(sdk_before,sdk_after,expected_board=expected_board,expected_boot=sdk_boot,attempted=attempted)
        result["timing_trace"]=trace
        result["board_receipt"]=next((v["stage"].removeprefix("execute_receipt_") for v in reversed(trace) if v["stage"].startswith("execute_receipt_")),"not_attempted" if not attempted else "unavailable")
        return result
    finally:witness.cancel()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--board")
    parser.add_argument("--profile",choices=tuple(BENCH_PROFILES),default="keyboard")
    parser.add_argument("--observed-boot", help="boot returned by successful observation-only pass")
    parser.add_argument("--observed-session", help="expired session returned by successful observation-only pass")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--native-vivo-lab",action="store_true",help="one explicit Vivo neutral pointer trial, finite evidence only")
    parser.add_argument("--diagnostic-candidate",action="store_true",help="opt in to exact signed 0.3 neutral observer; fixed pointer lab only")
    parser.add_argument("--adb-path",help="explicit existing trusted adb binary")
    parser.add_argument("--native-transport-id",type=int,help="operator-selected exact existing ADB transport")
    parser.add_argument("--native-device-id",help="authorized Vivo S6 physical serial")
    parser.add_argument("--native-nonce",help="visible native lab instance nonce")
    modes.add_argument("--inspect", action="store_true", help="read bench identity only")
    modes.add_argument("--observe-button", action="store_true", help="observe one physical press/release, no HID command")
    modes.add_argument("--diagnose-button", action="store_true", help="read counters once, no HID command")
    modes.add_argument("--diagnose-ble", action="store_true", help="read anonymous BLE diagnostic once, no HID command")
    modes.add_argument("--diagnose-adv",action="store_true",help="read anonymous SDK advertisement stage, no command")
    modes.add_argument("--diagnose-subscription",action="store_true",help="live standard notification readiness; no input")
    modes.add_argument("--diagnose-hid", action="store_true", help="read anonymous fixed-report stage once, no HID command")
    parser.add_argument("--confirm-isolated-test-page", action="store_true")
    args = parser.parse_args()
    read_only = args.inspect or args.observe_button or args.diagnose_button or args.diagnose_ble or args.diagnose_hid or args.diagnose_adv or args.diagnose_subscription
    if args.profile=="pointer" and not read_only and not args.native_vivo_lab:
        parser.error("pointer execution disabled: trusted neutral-page observer not available")
    if not read_only and (not args.confirm_isolated_test_page or not isinstance(args.board,str) or not re.fullmatch("[0-9a-f]{12}", args.board)):
        parser.error("explicit isolated-page and board confirmation required")
    if args.native_vivo_lab and (args.profile!="pointer" or args.board=="000000000000" or not args.adb_path or not args.native_transport_id or not args.native_device_id or not args.native_nonce or args.observed_boot or args.observed_session):
        parser.error("native lab requires exact Vivo, observer instance and new independent physical consents")
    if not args.native_vivo_lab and (args.diagnostic_candidate or any(v is not None for v in (args.adb_path,args.native_transport_id,args.native_device_id,args.native_nonce))):
        parser.error("native parameters restricted to the explicit Vivo neutral lab")
    if not read_only and not args.native_vivo_lab and not all(
            isinstance(v,str) and re.fullmatch("[0-9a-f]{8}",v) and int(v,16) for v in (args.observed_boot,args.observed_session)):
        parser.error("successful observation-only boot and expired session required")
    reader=None
    if args.native_vivo_lab:
        from pathlib import Path
        if not Path(args.adb_path).is_file():parser.error("explicit local adb binary missing")
        reader=NativeVivoReader(args.adb_path,args.native_transport_id,args.native_device_id,args.native_nonce,persistent=True,diagnostic_candidate=args.diagnostic_candidate)
        try:reader.verify_install()
        except Exception:reader.cancel();raise
    # Imported only after explicit invocation. Never enumerate or select ports.
    import serial
    connection = serial.Serial(port=None, baudrate=115200, timeout=.1, write_timeout=.2)
    connection.port = args.port
    connection.dtr = False
    connection.rts = False
    try:
        connection.open()
        connection.reset_input_buffer()  # Discard stale unsolicited bench status before the fresh request.
        exchange = SerialBenchExchange(connection, diagnostic=lambda msg: print(msg, file=sys.stderr),expected_firmware=BENCH_PROFILES[args.profile])
        if args.native_vivo_lab:
            value=run_native_vivo_once(exchange,reader=reader,expected_board=args.board,authorized=True,clock=time.monotonic,sleep=time.sleep,
                 ready=lambda mode:print(f"{mode}: fresh physical press/release now",file=sys.stderr,flush=True),collect_sdk=True)
            print(json.dumps(value));return
        if args.inspect:
            value=parse(exchange(b"v2 info\n",1),fields=INFO_FIELDS)
            print(json.dumps(value));return
        # A diagnostic is not itself a profile identity; verify an actual fresh info first.
        profile_info=parse(exchange(b"v2 info\n",1),fields=INFO_FIELDS)
        if args.diagnose_button or args.diagnose_ble or args.diagnose_hid or args.diagnose_adv or args.diagnose_subscription:
            if args.diagnose_subscription:result=subscription_diagnostic(exchange(b"v2 sub\n",1))
            elif args.diagnose_adv:result=adv_diagnostic(exchange(b"v2 adv\n",1))
            elif args.diagnose_hid:result=hid_diagnostic(exchange(b"v2 hid\n",1))
            elif args.diagnose_ble:result=ble_diagnostic(exchange(b"v2 ble\n",1))
            else:result=button_diagnostic(exchange(b"v2 diag\n",1))
            if (result["board"],result["boot"],result["generation"])!=(profile_info["board"],profile_info["boot"],profile_info["generation"]):raise BenchError("diagnostic identity changed")
            print(json.dumps(result));return
        if args.observe_button:
            result=observe_button(exchange,clock=time.monotonic,sleep=time.sleep, expected_board_boot=(profile_info["board"],profile_info["boot"]),
                                  ready=lambda:print("observe only: physically press BOOT once now",file=sys.stderr,flush=True))
            print(json.dumps(result));return
        # Opening the serial port can reset some boards. Wait only for
        # a fresh physical confirmation; never request pairing or re-arm.
        initial = parse(exchange(b"v2 info\n",1),fields=INFO_FIELDS)
        if (initial["board"]!=args.board or initial["paired"] is not True or initial["state"]!="rejected"
                or initial["boot"]!=args.observed_boot or initial["session"]!=args.observed_session):
            raise BenchError("fresh expired observation-only session required")
        initial_boot = initial["boot"]
        baseline_session = initial["session"]
        started=button_diagnostic(exchange(b"v2 begin execute\n",1))
        if (started["board"]!=args.board or started["boot"]!=initial_boot or started["session"]!=baseline_session
                or started["attempt_mode"]!="execute" or started["attempt_state"]!="waiting"):
            raise BenchError("board attempt identity differs")
        attempt_id=started["attempt"]
        print("physically press BOOT once now", file=sys.stderr, flush=True)
        until=time.monotonic()+180
        while time.monotonic()<until:
            try:
                value=button_diagnostic(exchange(b"v2 diag\n",1))
                if value["board"]!=args.board or value["boot"]!=initial_boot or value["attempt"]!=attempt_id or value["attempt_mode"]!="execute":
                    raise BenchError("different board, boot or attempt")
                if value["attempt_state"]=="expired":raise BenchError("board attempt expired")
                if value["paired"] is True and value["state"]=="armed" and value["session"]!=baseline_session and value["attempt_state"]=="complete":
                    armed_identity=Identity.from_info(value);break
            except TimeoutError:pass
            time.sleep(.15)
        else:raise BenchError("no physical bench authorization")
        result = probe(exchange, expected_board=args.board, authorized=True,
                       clock=time.monotonic, deadline=time.monotonic()+4, expected_identity=armed_identity,expected_firmware=BENCH_PROFILES[args.profile])
        print(json.dumps({"status":result,"certified":False}))
    finally:
        if connection.is_open:
            connection.close()


if __name__ == "__main__":
    main()
