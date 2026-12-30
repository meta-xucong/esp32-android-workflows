"""Multiplex independently authenticated BLE peers on one short-lived USB link."""
from contextlib import contextmanager
import json
import re
import secrets
import time

from . import ble_navigation as ble
from .queue import Foreground

TAG = re.compile("[0-9a-f]{24}")


def info(wire, expected):
    # Reuse the bounded, read-only cold USB recovery. It changes the query
    # width on a timeout, never retries a peer frame or a gesture.
    data=ble.status(wire,discovery=True)
    if data.get("type")!="fleet" or not isinstance(data.get("board"),str):
        raise ble.LinkError("fleet_firmware_required")
    ble.check_board(data,expected)
    return data


@contextmanager
def exclusive(key,seconds):
    lock=Foreground(key)
    until=time.monotonic()+seconds
    while not lock.try_acquire():
        if time.monotonic()>=until:raise ble.LinkError("serial_unavailable")
        time.sleep(.008)
    try:yield
    finally:lock.release()


@contextmanager
def routed(link):
    tag=link["peer"]
    if not isinstance(tag,str) or not TAG.fullmatch(tag):raise ble.LinkError("invalid_peer")
    # One operation stream per physical destination, across processes. Never
    # keep the board mutex during layout, AI inference or a long mouse move.
    with exclusive("hid-peer/"+link["board_sha256"]+"/"+tag,2):
        yield FleetWire(link)


class FleetWire:
    def __init__(self,link):
        self.link=link.copy()
        self.board=link["board_sha256"]
        self.tag=link["peer"]
        self.verified=False

    def request(self,line):
        if not line.isascii() or not line.isprintable() or len(line)>111:
            raise ble.LinkError("invalid_frame")
        with exclusive("hid-radio/"+self.board,1.6):
            with ble.physical_link(self.link) as wire:
                if not self.verified:
                    info(wire,self.board)
                    self.verified=True
                prefix=f"pf4 {self.tag} {secrets.token_hex(4)} ".encode("ascii")
                frame=prefix+line.encode("ascii")+b"\n"
                if wire.write(frame)!=len(frame):raise ble.LinkError("short_write")
                deadline=time.monotonic()+.95
                pending=bytearray()
                unmatched=False
                while time.monotonic()<deadline:
                    pending.extend(wire.read(max(1,min(wire.in_waiting,768))))
                    if len(pending)>2048:raise ble.LinkError("bad_frame")
                    while b"\n" in pending:
                        row,_,pending=pending.partition(b"\n")
                        # The S3 finishes a routed reply with extra newlines
                        # to flush USB. Padding alone is not a competing reply.
                        if row in (b"",b"\r"):
                            continue
                        if not row.startswith(prefix):
                            unmatched=True
                            continue
                        try:data=json.loads(row[len(prefix):],object_pairs_hook=ble._unique)
                        except (ValueError,RecursionError):raise ble.LinkError("bad_frame") from None
                        if not isinstance(data,dict):raise ble.LinkError("bad_frame")
                        if data.get("type")=="held":raise ble.LinkError("physical_stop")
                        if data.get("type")=="no_lane":raise ble.LinkError("board_capacity")
                        return data
        if (unmatched or pending) and line.startswith(("nav act ","nav receipt ")):
            raise ble.LinkError("inconsistent_reply")
        raise ble.LinkError("no_reply")

    def write(self,data):
        line=data.decode("ascii").removesuffix("\n")
        expected={"target":"opening","restore":"restored","stop":"closed","keep":"kept",
                  "pair":"await_button","standby":"standby"}
        op="stop" if line=="!" else line.split(" ")[1]
        if op not in expected:raise ble.LinkError("invalid_frame")
        reply=self.request(line)
        if reply.get("type")!=expected[op]:
            raise ble.LinkError("peer_not_enrolled" if reply.get("type")=="bond_unavailable" else "connection_changed")
        return len(data)

    def exchange(self,line,accepts,timeout,receipt,guard):
        until=time.monotonic()+timeout
        # Only a routed 'working' response proves this peer started the job.
        # A lost USB response alone permits just one read of the receipt.
        lost=False
        started=False
        final=False
        command=line
        while True:
            try:
                reply=self.request(command)
            except ble.LinkError as exc:
                if not receipt or final or str(exc)!="no_reply" or (lost and not started):raise
                final=lost
                lost=True
            else:
                if not receipt or reply.get("type")!="working":break
                if reply!={"type":"working"}:raise ble.LinkError("inconsistent_reply")
                if final:raise ble.LinkError("no_reply")
                started=True
            if guard:
                try:guard()
                except Exception as exc:
                    try:self.write(b"!\n")
                    except (ble.LinkError,OSError):pass
                    raise ble.Uncertain("interrupted_after_write") from exc
            # A busy board can finish while the host misses its USB read
            # window. Allow a single final bounded read, only for a job the
            # board reported as started. Never replay the HID command.
            if time.monotonic()>=until:
                if not started:raise ble.LinkError("no_reply")
                final=True
            if not final:time.sleep(.036)
            command="nav receipt %d %d %d"%receipt
        if not accepts(reply):raise ble.LinkError("inconsistent_reply")
        return reply
