"""Pure parser for neutral native gesture counters. No reader or input authority."""
import re
from .bench_native_replay import MAX_LONG,parse_native_row
from .bench_visibility import VisibilityError


COUNTERS=("down","up","button_press","button_release","moves","click_candidate","hold_candidate",
          "drag_candidate","scroll_up","scroll_down","invalid")
FLAGS=("active","exhausted","strict_receipt_eligible","execution_authorized")
FIELDS=("version","source_kind","instance_nonce","epoch","native_elapsed_ns",*COUNTERS,*FLAGS)


def parse_gestures(raw):
    if type(raw) is not str or not 0<len(raw)<=1024 or not raw.startswith("Row: 0 "):
        raise VisibilityError("gesture row absent")
    parts=raw.rstrip("\r\n")[7:].split(", ")
    if len(parts)!=len(FIELDS):raise VisibilityError("gesture schema mismatch")
    values={}
    for key,part in zip(FIELDS,parts):
        if not part.startswith(key+"="):raise VisibilityError("gesture schema mismatch")
        value=part[len(key)+1:]
        if key in ("source_kind","instance_nonce"):values[key]=value
        else:
            if not re.fullmatch(r"0|[1-9][0-9]{0,18}",value) or int(value)>MAX_LONG:
                raise VisibilityError("gesture integer malformed")
            values[key]=int(value)
    if (values["version"]!=1 or values["source_kind"]!="native_lab_gestures"
            or not re.fullmatch(r"[0-9a-f]{32}",values["instance_nonce"])
            or not int(values["instance_nonce"],16) or not values["native_elapsed_ns"]
            or any(values[k] not in (0,1) for k in FLAGS)
            or values["strict_receipt_eligible"] or values["execution_authorized"]
            or values["exhausted"]
            or sum(values[k] for k in ("click_candidate","hold_candidate","drag_candidate"))>min(values["down"],values["up"])
            or values["drag_candidate"]>values["moves"]):
        raise VisibilityError("gesture evidence inconsistent")
    return values


def summarize_gestures(state_row,gesture_row):
    """Join finite samples of the same instance/epoch without asserting provenance.

    Down/up and generic button callbacks are separate counters, never added to
    estimate physical report count. Results cannot be promoted to a permit.
    """
    state=parse_native_row(state_row);detail=parse_gestures(gesture_row)
    if any(state[k]!=detail[k] for k in ("instance_nonce","epoch")):
        raise VisibilityError("gesture evidence not same observer/epoch")
    if not 0<=detail["native_elapsed_ns"]-state["native_elapsed_ns"]<=2_000_000_000:
        raise VisibilityError("gesture evidence not fresh")
    # The fixed View sees only a subset of Activity callbacks. This verifies
    # event-counter consistency, not how many physical reports caused them.
    if (sum(detail[k] for k in ("down","up","button_press","button_release","moves"))>state["mouse_buttons"]
            or detail["scroll_up"]+detail["scroll_down"]>state["unclassified"]):
        raise VisibilityError("gesture evidence exceeds activity totals")
    return {k:detail[k] for k in (*COUNTERS,"active","exhausted")} | {
        "visible_sample":all(state[k] for k in ("awake","display_on","unlocked","foreground","visible")),
        "strict_receipt_eligible":False,"execution_authorized":False,"certified":False,"physical_provenance":False}
