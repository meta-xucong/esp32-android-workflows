"""Synthetic C5 fixed ASCII fixture consistency only; no runtime authority.

No real Android keyboard adapter exists. This module compares anonymous
synthetic Java rows with existing state/category fixtures, not an editor or
KeyEvent query. It deliberately rejects any real-source claim or alternate
text, including IME composition. Never imported by an input executor.
"""
from dataclasses import dataclass
import json
import re

from .bench_native_replay import parse_native_row, COUNTERS as ACTIVITY_COUNTERS
from .bench_native_categories import parse_categories, SUBTYPES
from .bench_visibility import VisibilityError

MAX_BRACKET_NS=2_000_000_000
MAX_WINDOW_NS=12_000_000_000
VISIBLE=("callbacks_registered","awake","display_on","unlocked","foreground","visible")
COUNTERS=("down","up","matched","invalid","source_changes")
FLAGS=("active","editor_observed","editor_matches","composing","editor_focused",
       "strict_receipt_eligible","execution_authorized")
FIELDS=set(COUNTERS+FLAGS+("version","source_kind","instance_nonce","epoch","native_elapsed_ns"))


@dataclass(frozen=True,repr=False)
class Bracket:
    start_state:str
    ascii_fixture:str
    categories:str
    end_state:str


def parse_ascii_fixture(raw):
    if type(raw) is not str or not 0<len(raw)<=1500:raise VisibilityError("invalid ASCII fixture")
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result:raise VisibilityError("duplicate ASCII field")
            result[k]=v
        return result
    try:v=json.loads(raw,object_pairs_hook=unique)
    except (ValueError,TypeError):raise VisibilityError("invalid ASCII fixture JSON") from None
    if (type(v) is not dict or set(v)!=FIELDS or type(v["version"]) is not int or v["version"]!=1
            or v["source_kind"]!="synthetic_ascii_sequence" or type(v["instance_nonce"]) is not str
            or re.fullmatch("[0-9a-f]{32}",v["instance_nonce"]) is None or not int(v["instance_nonce"],16)
            or any(type(v[k]) is not int or not 0<=v[k]<=100 for k in COUNTERS)
            or any(type(v[k]) is not int or v[k] not in (0,1) for k in FLAGS)
            or any(type(v[k]) is not int or not 0<=v[k]<=2**63-1 for k in ("epoch","native_elapsed_ns"))
            or v["strict_receipt_eligible"] or v["execution_authorized"]):
        raise VisibilityError("invalid ASCII fixture fields")
    return v


def snapshot(b):
    if type(b) is not Bracket:raise VisibilityError("invalid ASCII bracket")
    a=parse_native_row(b.start_state);k=parse_ascii_fixture(b.ascii_fixture)
    c=parse_categories(b.categories);d=parse_native_row(b.end_state)
    rows=(a,k,c,d)
    if any(r["instance_nonce"]!=a["instance_nonce"] or r["epoch"]!=a["epoch"] for r in rows):
        raise VisibilityError("mixed observer or epoch")
    ts=[r["native_elapsed_ns"] for r in rows]
    if not all(x<y for x,y in zip(ts,ts[1:])) or ts[-1]-ts[0]>MAX_BRACKET_NS:
        raise VisibilityError("stale or unordered ASCII bracket")
    if d["sequence"]!=a["sequence"]+1 or any(a[n]!=d[n] for n in (*ACTIVITY_COUNTERS,"zero")):
        raise VisibilityError("changed ASCII bracket")
    if any(s["secure"] or not all(s[x]==1 for x in VISIBLE) for s in (a,d)):
        raise VisibilityError("visibility unverified")
    if c["unclassified"]!=a["unclassified"] or c["key"]!=k["down"]+k["up"]:
        raise VisibilityError("uncorrelated key count")
    return a,k,c,d


def assess(before,after):
    base={"scenario":"fixed_ascii_sample","simulation_candidate":False,"native_receipt":"not_verified",
          "certified":False,"production_ready":False,"strict_receipt_eligible":False,
          "physical_provenance":False,"execution_authorized":False,"continuity_verified":False,
          "authenticated_native_source":False}
    def reject(reason):return {**base,"reason":reason}
    try:a,k,c,b=snapshot(before);d,m,j,e=snapshot(after)
    except VisibilityError:return reject("invalid_bracket")
    if a["instance_nonce"]!=d["instance_nonce"] or d["sequence"]!=b["sequence"]+1 or not b["native_elapsed_ns"]<d["native_elapsed_ns"] or e["native_elapsed_ns"]-a["native_elapsed_ns"]>MAX_WINDOW_NS:
        return reject("different_or_stale_window")
    if a["zero"]!=1 or any(k[n] for n in COUNTERS+FLAGS) or any(c[n] for n in (*SUBTYPES,"mouse_source_changes")):
        return reject("baseline_not_zero")
    if (d["epoch"]-a["epoch"]!=6 or d["unclassified"]!=6 or any(d[n] for n in ("mouse_moves","mouse_buttons","touch_pen","positive_x"))
            or j["key"]!=6 or any(j[n] for n in (*SUBTYPES,"mouse_source_changes") if n!="key")):
        return reject("mixed_or_unaccounted_callbacks")
    if (m["down"],m["up"],m["matched"])!=(3,3,3) or any(m[n] for n in ("invalid","source_changes","active","composing")) or not all(m[n]==1 for n in ("editor_observed","editor_matches","editor_focused")):
        return reject("sequence_or_editor_unverified")
    return {**base,"simulation_candidate":True,"reason":"synthetic_ascii_sequence_and_editor_consistent"}
