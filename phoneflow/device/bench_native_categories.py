"""Offline/diagnostic-only observer event detail. Never an execution or receipt gate."""
import re
from .bench_native_replay import parse_native_row, MAX_LONG
from .bench_visibility import VisibilityError

FIELDS=("version","source_kind","instance_nonce","native_elapsed_ns","epoch","unclassified",
        "hover_enter","hover_exit","scroll","key","other_mouse","other_source","mouse_source_changes","consistent")
SUBTYPES=("hover_enter","hover_exit","scroll","key","other_mouse","other_source")

def parse_categories(raw):
    if type(raw) is not str or not 0<len(raw)<=1024 or not raw.startswith("Row: 0 "):
        raise VisibilityError("category row absent")
    parts=raw.rstrip("\r\n")[7:].split(", ")
    if len(parts)!=len(FIELDS):raise VisibilityError("category schema mismatch")
    v={}
    for key,part in zip(FIELDS,parts):
        if not part.startswith(key+"="):raise VisibilityError("category schema mismatch")
        value=part[len(key)+1:]
        if key in ("source_kind","instance_nonce"):v[key]=value
        else:
            if not re.fullmatch(r"0|[1-9][0-9]{0,18}",value) or int(value)>MAX_LONG:
                raise VisibilityError("category integer malformed")
            v[key]=int(value)
    if (v["version"]!=1 or v["source_kind"]!="native_lab_categories" or
        not re.fullmatch(r"[0-9a-f]{32}",v["instance_nonce"]) or not int(v["instance_nonce"],16) or
        v["native_elapsed_ns"]<=0 or v["consistent"]!=1 or
        sum(v[k] for k in SUBTYPES)!=v["unclassified"]):
        raise VisibilityError("inconsistent category evidence")
    return v

def summarize_categories(state_row,category_row):
    """Separate diagnostic counts; never relabel unknown in earlier reports."""
    state=parse_native_row(state_row);detail=parse_categories(category_row)
    if any(state[k]!=detail[k] for k in ("instance_nonce","epoch","unclassified")):
        raise VisibilityError("category evidence not same observer/epoch")
    # Samples are finite, no claim of continuity. A later diagnostic sample can
    # explain the subtype only when the aggregate and epoch still match.
    if not 0<=detail["native_elapsed_ns"]-state["native_elapsed_ns"]<=2_000_000_000:
        raise VisibilityError("category evidence not fresh")
    return {k:detail[k] for k in (*SUBTYPES,"mouse_source_changes","unclassified")} | {
        "mouse_moves":state["mouse_moves"],"positive_x":state["positive_x"],
        "strict_receipt_eligible":False,"execution_authorized":False}
