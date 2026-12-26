"""Correlated, bounded serial framing for the isolated F8 bench only."""
import json
import re
import secrets
import time

from .bench_handshake import BenchError, INFO_FIELDS, RECEIPT_FIELDS, BENCH_PROFILES, boot_stage, parse
from .bench_ble_diag import ble_diagnostic, hid_diagnostic, adv_diagnostic, subscription_diagnostic

QUERY_FIELDS = INFO_FIELDS | {"query"}
DIAG_FIELDS = (INFO_FIELDS - {"firmware"}) | {"diagnostic", "query", "uptime", "edges",
    "raw_press", "raw_release", "stable_press", "stable_release", "raw_ms", "stable_ms",
    "info_q", "diag_q", "reason", "attempt", "attempt_mode", "attempt_state"}
DIAG_COUNTERS = {"uptime", "edges", "raw_press", "raw_release", "stable_press", "stable_release",
                 "raw_ms", "stable_ms", "info_q", "diag_q"}
DIAG_REASONS = {"await_release", "ready", "stable_press", "cancelled", "pair_window",
                "armed", "unknown_blocked", "not_ready", "link_blocked", "gate_blocked", "attempt_ready", "attempt_refused", "subscription_missing"}


def button_diagnostic(raw, *, correlated=False):
    fields = DIAG_FIELDS if correlated else DIAG_FIELDS - {"query"}
    value = parse(raw, fields=fields)
    if value["diagnostic"] != "button" or type(value["reason"]) is not str or value["reason"] not in DIAG_REASONS:
        raise BenchError("invalid button diagnostic")
    if type(value["paired"]) is not bool or value["state"] not in ("idle","armed","prepared","dispatched","unknown","rejected","unavailable"):
        raise BenchError("invalid diagnostic state")
    if type(value["generation"]) is not int or value["generation"] != 1:
        raise BenchError("invalid diagnostic generation")
    for name, size in (("board",12),("boot",8),("session",8),("attempt",8)):
        if type(value[name]) is not str or not re.fullmatch("[0-9a-f]{%s}"%size,value[name]):
            raise BenchError("invalid diagnostic identity")
    if value["attempt_mode"] not in ("none","observe","execute") or value["attempt_state"] not in ("idle","waiting","complete","expired"):
        raise BenchError("invalid attempt diagnostic")
    if any(type(value[n]) is not int or not 0<=value[n]<=0xffffffff for n in DIAG_COUNTERS):
        raise BenchError("invalid diagnostic counter")
    if correlated and (type(value["query"]) is not str or not re.fullmatch("[0-9a-f]{8}",value["query"]) or value["query"]=="00000000"):
        raise BenchError("invalid diagnostic query")
    return value


def correlated_info(raw, *, expected_firmware=BENCH_PROFILES["keyboard"]):
    value = parse(raw, fields=QUERY_FIELDS)
    token = value["query"]
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{8}", token) or token == "00000000":
        raise BenchError("invalid info query")
    if value["firmware"] != expected_firmware or type(value["paired"]) is not bool:
        raise BenchError("invalid info identity")
    if value["state"] not in ("idle", "armed", "prepared", "dispatched", "unknown", "rejected", "unavailable"):
        raise BenchError("invalid info state")
    return value


class SerialBenchExchange:
    """Only read-only queries may resynchronize; never retransmit an action."""
    def __init__(self, connection, *, clock=time.monotonic, nonce=lambda: secrets.token_hex(4), diagnostic=lambda message: None, expected_firmware=BENCH_PROFILES["keyboard"]):
        if expected_firmware not in BENCH_PROFILES.values():raise BenchError("unknown bench profile")
        self.expected_firmware=expected_firmware
        self.connection = connection
        self.clock = clock
        self.nonce = nonce
        self.diagnostic = diagnostic
        self.pending = bytearray()
        self.discard = False
        self.known = set()

    def line(self, deadline):
        while self.clock() < deadline:
            chunk = self.connection.read(1)
            if not chunk:
                continue
            if chunk == b"\n":
                if self.discard:
                    self.discard = False
                    return b""  # Oversized line completely discarded, not truncated into a receipt.
                value = bytes(self.pending) + b"\n"
                self.pending.clear()
                return value
            if not self.discard:
                if len(self.pending) >= 511:
                    self.pending.clear()
                    self.discard = True
                else:
                    self.pending.extend(chunk)
        raise TimeoutError("serial frame incomplete or absent")

    def __call__(self, message, timeout):
        if timeout <= 0:
            raise TimeoutError
        end = self.clock() + min(timeout, 1.0)
        read_only = message in (b"v2 info\n", b"v2 diag\n", b"v2 ble\n", b"v2 hid\n", b"v2 adv\n", b"v2 sub\n")
        begin_mode = {b"v2 begin observe\n":"observe",b"v2 begin execute\n":"execute"}.get(message)
        reading = read_only or begin_mode is not None
        diagnostic_query = message == b"v2 diag\n" or begin_mode is not None
        ble_query = message == b"v2 ble\n"
        hid_query = message == b"v2 hid\n"
        adv_query = message == b"v2 adv\n"
        sub_query = message == b"v2 sub\n"
        token = None
        if reading:
            token = self.nonce()
            if not re.fullmatch("[0-9a-f]{8}", token) or token == "00000000" or token in self.known:
                raise BenchError("duplicate or invalid query nonce")
            if len(self.known) >= 2048:
                raise BenchError("query budget exhausted")
            self.known.add(token)
            if begin_mode is not None:
                message=f"v2 begin {token} {begin_mode}\n".encode("ascii")
            else:
                kind = "sub" if sub_query else "adv" if adv_query else "hid" if hid_query else "ble" if ble_query else "diag" if diagnostic_query else "info"
                message = f"v2 {kind} {token}\n".encode("ascii")
        if self.connection.write(message) != len(message):
            raise OSError("partial bench write")
        for _ in range(9):
            frame = self.line(end)
            stage = boot_stage(frame)
            if stage is not None:
                self.diagnostic("boot stage: " + stage)
                if not read_only:
                    raise BenchError("board restarted during command")
                continue
            try:
                info = correlated_info(frame, expected_firmware=self.expected_firmware)
            except BenchError:
                info = None
                try:
                    unknown_profile=parse(frame,fields=QUERY_FIELDS)
                except BenchError:
                    pass
                else:
                    if unknown_profile["firmware"]!=self.expected_firmware:
                        raise BenchError("wrong fixed bench profile")
            diag = None
            if info is None:
                try:
                    diag = button_diagnostic(frame, correlated=True)
                except BenchError:
                    pass
            ble = None
            if info is None and diag is None:
                try:
                    ble = ble_diagnostic(frame, correlated=True)
                except BenchError:
                    pass
            hid = None
            if info is None and diag is None and ble is None:
                try:
                    hid = hid_diagnostic(frame, correlated=True)
                except BenchError:
                    pass
            adv = None
            if all(v is None for v in (info,diag,ble,hid)):
                try:adv=adv_diagnostic(frame,correlated=True)
                except BenchError:pass
            sub = None
            if all(v is None for v in (info,diag,ble,hid,adv)):
                try:sub=subscription_diagnostic(frame,correlated=True)
                except BenchError:pass
            value = next((v for v in (info,diag,ble,hid,adv,sub) if v is not None),None)
            if value is not None:
                if value["query"] == token:
                    if diagnostic_query != (diag is not None) or ble_query != (ble is not None) or hid_query != (hid is not None) or adv_query != (adv is not None) or sub_query != (sub is not None):
                        raise BenchError("query response type mismatch")
                    if begin_mode is not None and value["reason"]=="subscription_missing":
                        raise BenchError("HID notification subscription not ready; no physical press needed")
                    if begin_mode is not None and (value["attempt"]!=token or value["attempt_mode"]!=begin_mode or value["attempt_state"]!="waiting" or value["reason"]!="attempt_ready"):
                        raise BenchError("board did not accept a fresh released-state attempt")
                    del value["query"]
                    return json.dumps(value, separators=(",", ":")).encode("ascii")
                if value["query"] in self.known:
                    self.diagnostic("late info frame ignored")
                    continue
                raise BenchError("unrecognized correlated query")
            if read_only:
                # A valid command receipt during read polling is crossed protocol state.
                try:
                    parse(frame, fields=RECEIPT_FIELDS)
                except BenchError:
                    self.diagnostic(f"malformed read-only frame ignored ({len(frame)} bytes)")
                    continue
                raise BenchError("unexpected action receipt during read")
            # No resynchronization or retry for ambiguous action responses.
            parse(frame, fields=RECEIPT_FIELDS)
            return frame
        raise BenchError("serial frame budget exhausted")
