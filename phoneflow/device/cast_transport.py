"""Local read-only observation. Pin before sending even the first pairing code."""
from ctypes import Structure, POINTER, byref, c_ubyte, c_uint32, cast, string_at
from hashlib import sha256
from hmac import compare_digest
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import struct
import time

from .commands import DeviceOffline
from .hid_profile import validate_binding

PORT = 38567
PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
HEX = re.compile("[a-f0-9]{64}")
READ = re.compile(r"STATE|LOCK|BOARD (?:[A-F0-9]{2}:){5}[A-F0-9]{2}|(?:TREE|PNG|SHEET) [a-zA-Z][\w.]{1,129}"
                  r"|HOVER [a-zA-Z][\w.]{1,129} (?:0|[1-9][0-9]{0,14})",re.ASCII)


def address(host):
    if type(host) is not str or not any(IPv4Address(host) in block for block in PRIVATE):
        raise ValueError("private_wifi_required")
    return host


def scope(device, link):
    # An edited IP may find the same TLS identity. A different alias, HID peer,
    # physical board or phone may never use this connection's credentials.
    return {k: device[k] for k in ("alias", "cast_pin")} | {
        k: link[k] for k in ("phone_sha256", "peer", "board_sha256")}


def validate(settings):
    d = settings["device"]
    if (d.get("driver") != "cast" or type(d.get("cast_pin")) is not str
            or not HEX.fullmatch(d["cast_pin"])):
        raise ValueError("cast_identity")
    address(d.get("cast_host"))
    try:
        link = validate_binding(settings.get("ble_navigation"))
    except RuntimeError:
        raise ValueError("cast_hid_required") from None
    if "peer" not in link or link["phone_sha256"] != sha256(
            (d.get("usb_serial") or d["serial"]).encode("utf8")).hexdigest():
        raise ValueError("cast_hid_required")
    return scope(d, link)


class _Blob(Structure):
    _fields_ = [("size", c_uint32), ("data", POINTER(c_ubyte))]


def _dpapi(data, tag, *, seal):
    if os.name != "nt":
        raise DeviceOffline
    from ctypes import windll, c_void_p, c_int, memset
    def blob(raw):
        return _Blob(len(raw), (c_ubyte * len(raw)).from_buffer_copy(raw))
    src, secret, dst = blob(data), blob(tag), _Blob()
    fn = windll.crypt32["CryptProtectData" if seal else "CryptUnprotectData"]
    fn.argtypes=[POINTER(_Blob),c_void_p,POINTER(_Blob),c_void_p,c_void_p,c_uint32,POINTER(_Blob)]
    fn.restype=c_int
    try:
        if not fn(byref(src), None, byref(secret), None, None, 1, byref(dst)):
            raise DeviceOffline
        return string_at(dst.data, dst.size)
    finally:
        memset(src.data,0,src.size)
        if dst.data:
            memset(dst.data,0,dst.size)
            free=windll.kernel32["LocalFree"]
            free.argtypes=[c_void_p]
            free.restype=c_void_p
            free(cast(dst.data, c_void_p))


def vault(identity, *, pending=False, value=None):
    tag = json.dumps(identity, sort_keys=True).encode()
    tag += b"/candidate" if pending else b"/bound"
    path = Path.home()/".phoneflow"/"cast"/(sha256(tag).hexdigest()+".dat")
    if value is not None:
        if not HEX.fullmatch(value):
            raise ValueError("invalid_key")
        data = _dpapi(value.encode("ascii"), tag, seal=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix("."+secrets.token_hex(8)+".tmp")
        try:
            temp.write_bytes(data)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    try:
        item = _dpapi(path.read_bytes(), tag, seal=False).decode("ascii")
        if HEX.fullmatch(item):
            return item
    except (OSError, UnicodeError):
        pass
    raise DeviceOffline


def _receive(stream, length, remaining):
    result = bytearray()
    while len(result)<length:
        stream.settimeout(remaining())
        buf=stream.recv(min(65536,length-len(result)))
        if not buf:
            raise DeviceOffline
        result.extend(buf)
    return bytes(result)


def _request(host, pin, line, control, *, pairing=False):
    if not re.fullmatch("[0-9a-f]{16}" if pairing else "[0-9a-f]{64}",pin):
        raise ValueError("cast_identity")
    host=address(host)
    end=time.monotonic()+min(control.remaining(),control.call_timeout,6.5)
    def remaining():
        left=min(control.remaining(),end-time.monotonic())
        if left<=0:
            raise DeviceOffline
        return left
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    # AndroidKeyStore generates one self-signed cert per installation. Trust
    # only the out-of-band fingerprint below, never a DNS or CA substitution.
    ctx.check_hostname=False
    ctx.verify_mode=ssl.CERT_NONE
    try:
        with socket.create_connection((host,PORT), timeout=remaining()) as conn:
            conn.settimeout(remaining())
            with ctx.wrap_socket(conn) as stream:
                cert=sha256(stream.getpeercert(binary_form=True)).hexdigest()
                if not compare_digest(cert[:len(pin)],pin):
                    raise DeviceOffline
                stream.settimeout(remaining())
                stream.sendall(line.encode("ascii")+b"\n")
                size,=struct.unpack(">I",_receive(stream,4,remaining))
                limit=16_000_000 if " PNG " in line or " SHEET " in line else 3_500_000 if " TREE " in line else 4096
                if size>limit:
                    raise DeviceOffline
                return cert,_receive(stream,size,remaining)
    except (OSError,ValueError):
        raise DeviceOffline from None


def pair(host, prefix, code, control):
    if not re.fullmatch("[0-9]{8}",code):
        raise ValueError("invalid_code")
    token=secrets.token_hex(32)
    pin,reply=_request(host,prefix,"PAIR "+code+" "+token,control,pairing=True)
    if reply!=b"OK":
        raise DeviceOffline
    vault({"cast_pin":pin},pending=True,value=token)
    return pin,token


class Client:
    def __init__(self, host, pin, token):
        self.host=address(host)
        if not HEX.fullmatch(pin) or not HEX.fullmatch(token):
            raise DeviceOffline
        self.pin,self._token=pin,token

    @classmethod
    def configured(cls, settings):
        identity=validate(settings)
        return cls(settings["device"]["cast_host"],identity["cast_pin"],vault(identity))

    def read(self, command, control):
        if not READ.fullmatch(command):
            raise ValueError("not_read_only")
        return _request(self.host,self.pin,self._token+" "+command,control)[1]

    def metadata(self, command, control):
        try:
            data=json.loads(self.read(command,control))
            if type(data) is dict:
                return data
        except (ValueError,RecursionError):
            pass
        raise DeviceOffline
