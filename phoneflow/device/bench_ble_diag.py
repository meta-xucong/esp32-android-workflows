"""Read-only anonymous aggregate BLE diagnostics for the isolated bench.

These records cannot authorize an action or certify input. Raw address/key or
PIN fields are not part of this protocol. SDK codes remain numeric evidence,
not a diagnosis of the handset's compatibility.
"""
import re
from .bench_handshake import BenchError, parse

COUNTERS = {"windows", "connects", "rejects", "enc_requests", "auth_events",
            "auth_ok", "auth_fail", "disconnects", "security_rejects",
            "key_prompts", "confirm_rejects"}
BLE_FIELDS = COUNTERS | {"v", "diagnostic", "query", "board", "boot", "generation",
                         "certified", "connect_reason", "enc_result", "auth_mode",
                         "auth_error", "auth_outcome", "disconnect_reason"}
MAX = 0xffffffff


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def ble_diagnostic(raw, *, correlated=False):
    value = parse(raw, fields=BLE_FIELDS if correlated else BLE_FIELDS - {"query"})
    if value["diagnostic"] != "ble" or not _integer(value["generation"], 1, 1):
        raise BenchError("invalid BLE diagnostic type")
    for name, n in (("board", 12), ("boot", 8)) + ((("query", 8),) if correlated else ()):
        text = value[name]
        if type(text) is not str or not re.fullmatch("[0-9a-f]{%s}" % n, text) or not int(text, 16):
            raise BenchError("invalid BLE diagnostic identity")
    if not all(_integer(value[name], 0, MAX) for name in COUNTERS):
        raise BenchError("invalid BLE counter")
    if not (_integer(value["connect_reason"], 0, 3) and _integer(value["auth_outcome"], 0, 5)
            and _integer(value["enc_result"], -2147483648, 2147483647)
            and _integer(value["disconnect_reason"], 0, 65535)
            and _integer(value["auth_mode"], 0, 255) and _integer(value["auth_error"], 0, 255)):
        raise BenchError("invalid BLE code")
    if (value["rejects"] > value["connects"]
            or value["auth_events"] != min(MAX, value["auth_ok"] + value["auth_fail"])
            or value["connect_reason"] == 0 and value["connects"] != 0
            or value["connect_reason"] != 0 and value["connects"] == 0
            or value["auth_outcome"] == 0 and value["auth_events"] != 0
            or value["auth_outcome"] != 0 and value["auth_events"] == 0
            or value["auth_outcome"] == 1 and value["auth_ok"] == 0
            or value["auth_outcome"] > 1 and value["auth_fail"] == 0
            or value["auth_outcome"] == 2 and value["auth_mode"] != 0
            or value["auth_outcome"] != 2 and value["auth_error"] != 0):
        raise BenchError("inconsistent BLE diagnostic")
    return value



HID_COUNTERS = {"actions", "neutrals", "sdk_calls", "sdk_accepted"}
HID_FIELDS = HID_COUNTERS | {"v", "diagnostic", "query", "board", "boot", "generation",
                             "certified", "stage", "sdk_result", "interface_known", "notify_enabled"}


def hid_diagnostic(raw, *, correlated=False):
    """Last fixed non-neutral stage, never a phone delivery confirmation."""
    value = parse(raw, fields=HID_FIELDS if correlated else HID_FIELDS - {"query"})
    if value["diagnostic"] != "hid" or not _integer(value["generation"], 1, 1):
        raise BenchError("invalid HID diagnostic type")
    for name, n in (("board", 12), ("boot", 8)) + ((("query", 8),) if correlated else ()):
        text = value[name]
        if type(text) is not str or not re.fullmatch("[0-9a-f]{%s}" % n, text) or not int(text, 16):
            raise BenchError("invalid HID diagnostic identity")
    if not all(_integer(value[k], 0, MAX) for k in HID_COUNTERS):
        raise BenchError("invalid HID counter")
    if (not _integer(value["stage"], 0, 8) or not _integer(value["sdk_result"], -2147483648, 2147483647)
            or type(value["interface_known"]) is not bool or type(value["notify_enabled"]) is not bool):
        raise BenchError("invalid HID code")
    stage=value["stage"];code=value["sdk_result"]
    iface=value["interface_known"];notify=value["notify_enabled"]
    if (not 0<=value["sdk_accepted"]<=value["sdk_calls"]<=value["actions"]
            or (stage==0)!=(value["actions"]==0)
            or stage==0 and (iface or notify)
            or stage<7 and code!=0
            or stage==5 and notify
            or stage==6 and (iface or not notify)
            or stage in (7,8) and (not iface or not notify or value["sdk_calls"]==0)
            or stage==7 and (code!=0 or value["sdk_accepted"]==0)
            or stage==8 and code==0):
        raise BenchError("inconsistent HID diagnostic")
    return value

ADV_CODES={"adv_rc","rsp_rc","adv_status","rsp_status","start_rc","start_status","stop_rc","stop_status"}
ADV_FIELDS=ADV_CODES|{"v","diagnostic","query","board","boot","generation","certified","starts","stops","start_pending","stop_pending","active"}
ADV_UNSEEN=-2147483648


def adv_diagnostic(raw,*,correlated=False):
    """SDK request and asynchronous GAP result only; not RF or pairing proof."""
    v=parse(raw,fields=ADV_FIELDS if correlated else ADV_FIELDS-{"query"})
    if v["diagnostic"]!="adv" or not _integer(v["generation"],1,1):raise BenchError("invalid advertising diagnostic type")
    for name,n in (("board",12),("boot",8))+((("query",8),) if correlated else ()):
        if type(v[name]) is not str or not re.fullmatch("[0-9a-f]{%s}"%n,v[name]) or not int(v[name],16):raise BenchError("invalid advertising diagnostic identity")
    if not all(_integer(v[k],-2147483648,2147483647) for k in ADV_CODES):raise BenchError("invalid advertising code")
    if not all(_integer(v[k],0,MAX) for k in ("starts","stops")) or v["stops"]>v["starts"]:raise BenchError("invalid advertising counts")
    if not all(type(v[k]) is bool for k in ("start_pending","stop_pending","active")):raise BenchError("invalid advertising state")
    if (v["starts"]==0 and (v["start_rc"]!=ADV_UNSEEN or v["start_status"]!=ADV_UNSEEN or v["start_pending"] or v["active"])
            or v["stops"]==0 and (v["stop_rc"]!=ADV_UNSEEN or v["stop_status"]!=ADV_UNSEEN or v["stop_pending"])
            or v["active"] and v["start_status"]!=0):raise BenchError("inconsistent advertising evidence")
    return v
