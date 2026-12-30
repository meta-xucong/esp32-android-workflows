"""Identify authorized Android transports. Never scan, pair or inject input."""
from dataclasses import dataclass
from hashlib import sha256
from ipaddress import ip_address
import re

from .commands import Process,CommandError,DeviceOffline

TLS=r"adb-([a-zA-Z0-9_.-]+)-[A-Za-z0-9]+(?: \([1-9]\d*\))?"
SERIAL=r"[A-Za-z0-9_.-]{3,128}"


@dataclass(frozen=True,repr=False)
class Route:
    name:str
    index:str
    model:str

    def matches(self,serial):
        instance=re.fullmatch(TLS+r"\._adb-tls-connect\._tcp\.?",self.name)
        return self.name==serial or bool(instance and instance[1]==serial)


def devices(rows):
    seen=set()
    for line in rows.decode("utf8","replace").splitlines():
        entry=re.fullmatch(r"(.+?)\s+device\s+(.+)",line.strip())
        if not entry:continue
        ids=re.findall(r"(?:^|\s)transport_id:(\d+)(?=\s|$)",entry[2])
        if len(ids)!=1 or ids[0] in seen:raise DeviceOffline
        seen.add(ids[0])
        m=re.search(r"(?:^|\s)model:([\w.-]{1,60})(?=\s|$)",entry[2])
        yield Route(entry[1],ids[0],m[1] if m else "Android")


def physical(path,item,control):
    transport=Process(path,"-t",item.index)
    serial=transport.run(("shell","getprop","ro.serialno"),control).output.strip().decode("ascii","replace")
    if not re.fullmatch(SERIAL,serial) or serial.lower() in ("unknown","null","none","0000000000000000"):
        raise DeviceOffline
    return serial,transport


def candidates(path,control,*,only_model=None,serial_hint=None,endpoint=None):
    found={}
    rows=Process(path).run(("devices","-l"),control).output
    for route in devices(rows):
        if only_model and route.model!=only_model:continue
        if serial_hint and not route.matches(serial_hint) and route.name!=endpoint:
            if (not endpoint or not re.fullmatch(r"[\d.]+:\d+",route.name)
                    or route.name.rsplit(":",1)[0]!=endpoint.rsplit(":",1)[0]):continue
        try:serial,transport=physical(path,route,control)
        except CommandError:continue
        if serial_hint and serial!=serial_hint:continue
        key=sha256(serial.encode()).hexdigest()
        if key not in found or route.name==serial:
            found[key]=(serial,route,transport)
    return found


def advertised(raw,serial):
    endpoints=set()
    for line in raw.decode("utf8","replace").splitlines():
        hit=re.fullmatch(TLS+r"\s+_adb-tls-connect\._tcp\.?\s+([\d.]+):([1-9]\d{0,4})",line.strip())
        if not hit or hit[1]!=serial or int(hit[3])>65535:continue
        try:addr=ip_address(hit[2])
        except ValueError:continue
        if not addr.is_private or addr.is_loopback or addr.is_unspecified or addr.is_multicast:continue
        endpoints.add(hit[2]+":"+hit[3])
    return endpoints


def recover(path,rows,serial,control,*,endpoint=None):
    """An old port went away. Select by physical ID, never by model/IP alone."""
    def select(data,targets=()):
        options=[r for r in devices(data) if r.matches(serial) or r.name in targets]
        # Prefer USB, then the newest authenticated transport for this serial.
        for item in sorted(options,key=lambda r:(r.name==serial,int(r.index)),reverse=True)[:4]:
            try:actual,transport=physical(path,item,control)
            except CommandError:continue
            if actual!=serial:raise DeviceOffline
            control.metrics["wireless_rebindings"]+=1
            return transport
        return None
    transport=select(rows)
    if transport:return transport
    # An operator may already have connected a rotated port before the mDNS
    # cache refreshes. Only consider existing routes on the original host.
    if endpoint and re.fullmatch(r"[\d.]+:\d+",endpoint):
        host_ip=endpoint.rsplit(":",1)[0]
        pinned={r.name for r in devices(rows) if re.fullmatch(r"[\d.]+:\d+",r.name)
                and r.name.rsplit(":",1)[0]==host_ip}
        if len(pinned)==1:
            transport=select(rows,pinned)
            if transport:return transport
    host=Process(path)
    endpoints=advertised(host.run(("mdns","services"),control).output,serial)
    if not endpoints:raise DeviceOffline
    transport=select(rows,endpoints)
    if transport:return transport
    # Android can advertise both an expired and a live port for one serial.
    # Never guess between hosts or contact a port absent from the TLS records.
    if len(endpoints)>3 or len({s.rsplit(":",1)[0] for s in endpoints})!=1:raise DeviceOffline
    for addr in sorted(endpoints,key=lambda s:(s==endpoint,s)):
        try:host.run(("connect",addr),control)
        except CommandError:continue
        transport=select(host.run(("devices","-l"),control).output,{addr})
        if transport:return transport
    raise DeviceOffline
