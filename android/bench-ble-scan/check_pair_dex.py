"""Inspect the actual signed APK DEX: one public bond call only via explicit button."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

def require(condition,message):
    if not condition:raise ValueError(message)

def validate(disassembly):
    starts=list(re.finditer(r"(?m)^\w+:\s+\|\[\w+\] ([\w.$-]+):([^\r\n]+)$",disassembly))
    blocks={m.group(1):disassembly[m.end():starts[i+1].start() if i+1<len(starts) else len(disassembly)] for i,m in enumerate(starts)}
    cls="org.phoneflow.benchblescan.ScanActivity"
    pair=blocks.get(cls+".requestPair","")
    needle="Landroid/bluetooth/BluetoothDevice;.createBond:()Z"
    require(disassembly.count(needle)==1 and needle in pair,"not exactly one public no-argument bond call")
    steps=[";.hasWindowFocus:()Z","PairGate;.consume:(J)Z","ScanActivity;.stop:","BluetoothDevice;.getBondState:()I",needle]
    offsets=[pair.find(s) for s in steps]
    require(all(x>=0 for x in offsets) and offsets==sorted(offsets),"compiled call order missing")
    link=[(k,v) for k,v in blocks.items() if "ScanActivity;.requestPair:()V" in v]
    require(len(link)==1 and link[0][0].startswith(cls+".lambda$onCreate$"),"unexpected pairing caller")
    link_name=link[0][0].split(".")[-1]
    click=[(k,v) for k,v in blocks.items() if k.endswith(".onClick") and f"ScanActivity;.{link_name}:" in v]
    require(len(click)==1,"explicit click dispatch absent")
    actual=click[0][0].rsplit(".",1)[0].replace(".","/")
    on_create=blocks.get(cls+".onCreate","")
    require("L"+actual+";" in on_create and "Button;.setOnClickListener:" in on_create,"listener not installed by Activity")
    for token in ("BluetoothDevice;.setPin:","BluetoothDevice;.setPairingConfirmation:","BluetoothDevice;.removeBond:","BluetoothDevice;.cancelBondProcess:","BluetoothDevice;.createBond:(I)","BluetoothDevice;.connectGatt:"):
        require(token not in disassembly,"unexpected privileged/connection mechanism")
    require("BluetoothDevice;.getBondState:()I" in blocks.get(cls+".readBondState",""),"terminal public state validation missing")
    return {"actual_public_createBond_calls":1,"button_listener_linked":True,"freshness_and_stop_before_pair":True,"public_bond_readback":True,"hardware_verified":False}

def inspect(apk,dexdump):
    with tempfile.TemporaryDirectory(prefix="pair-dex-") as temp:
        path=Path(temp)/"classes.dex"
        with zipfile.ZipFile(apk) as z:path.write_bytes(z.read("classes.dex"))
        r=subprocess.run([str(dexdump),"-d",str(path)],capture_output=True,text=True,encoding="utf-8",errors="replace",check=True,timeout=30)
        return validate(r.stdout)  # Never persist/output raw disassembly (contains private bound address).

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--apk",type=Path,required=True);p.add_argument("--dexdump",type=Path,required=True)
    a=p.parse_args();print(inspect(a.apk,a.dexdump))
