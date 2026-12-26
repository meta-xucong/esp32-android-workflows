"""Explicit read-only Vivo native observer preflight: no serial, no hardware action."""
import argparse
import json
from pathlib import Path
import time
from phoneflow.device.bench_native_vivo import NativeVivoReader,NativeVivoFiniteWitness
from phoneflow.device.bench_visibility import VisibilityError


def preflight(reader,*,clock=time.monotonic,samples=12):
    if type(reader) is not NativeVivoReader or type(samples) is not int or not 1<=samples<=12:
        raise VisibilityError("explicit bounded Vivo preflight required")
    witness=NativeVivoFiniteWitness(reader,clock=clock)
    durations=[]
    try:
        reader.verify_install()
        for _ in range(samples):
            witness("read-only-preflight")
            f=witness.previous;durations.append(round((f.finished_at-f.started_at)*1000,1))
        reader.verify_bound_install()
        # 500ms is only a necessary timing screen: 600ms board window minus
        # 100ms host margin. Serial transit also consumes time and is not measured.
        return {"status":"observed_finite","samples":len(durations),"min_ms":min(durations),"max_ms":max(durations),
                "all_below_500ms":all(dt<500 for dt in durations),"observer_profile":"diagnostic_0.3" if reader.target.diagnostic_candidate else "verified_v1","continuity_verified":False,"execution_authorized":False}
    finally:witness.cancel()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--adb-path",required=True);p.add_argument("--native-transport-id",type=int,required=True)
    p.add_argument("--diagnostic-candidate",action="store_true",help="opt in to exact signed 0.3 neutral observer")
    p.add_argument("--native-device-id",required=True);p.add_argument("--native-nonce",required=True)
    a=p.parse_args()
    if not Path(a.adb_path).is_file():p.error("explicit local adb binary missing")
    r=NativeVivoReader(a.adb_path,a.native_transport_id,a.native_device_id,a.native_nonce,diagnostic_candidate=a.diagnostic_candidate)
    print(json.dumps(preflight(r)))
if __name__=='__main__':main()
