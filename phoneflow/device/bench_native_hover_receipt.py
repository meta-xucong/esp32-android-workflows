"""Independent finite pointer category assessment; never a receipt or execution permit."""
from .bench_native_categories import parse_categories
from .bench_native_replay import parse_native_row
from .bench_visibility import VisibilityError

MAX_NS=2_000_000_000
VISIBLE=("callbacks_registered","awake","display_on","unlocked","foreground","visible")


def assess_pointer_hover(before_state_row, after_state_row, after_category_row):
    """Evaluate only this new attempt's finite local callback evidence.

    The caller separately proves bound installation, device and host timing.
    No earlier unknown receipt is promoted, and no returned field can certify
    physical provenance, authorize execution, or alter the original aggregate.
    """
    result={"candidate_observation":False,"strict_receipt_eligible":False,
            "execution_authorized":False,"physical_provenance":False,"certified":False}
    def reject(reason):
        return {**result,"reason":reason}
    try:
        before=parse_native_row(before_state_row)
        after=parse_native_row(after_state_row)
        detail=parse_categories(after_category_row)
    except VisibilityError:
        return reject("malformed_native_evidence")
    # Preserve all unknown and mouse counts even when rejecting the candidate.
    result.update({k:after[k] for k in ("mouse_moves","positive_x","mouse_buttons","touch_pen","unclassified")})
    result.update({k:detail[k] for k in ("hover_enter","hover_exit","scroll","key","other_mouse","other_source","mouse_source_changes")})
    if (before["instance_nonce"]!=after["instance_nonce"] or
            after["instance_nonce"]!=detail["instance_nonce"] or
            after["epoch"]!=detail["epoch"] or after["unclassified"]!=detail["unclassified"]):
        return reject("different_observer_or_epoch")
    if (before["zero"]!=1 or before["secure"] or after["secure"]
            or not all(v[k]==1 for v in (before,after) for k in VISIBLE)):
        return reject("baseline_or_visibility_lost")
    if (after["sequence"]!=before["sequence"]+1 or
            not 0<after["native_elapsed_ns"]-before["native_elapsed_ns"]<=MAX_NS or
            not 0<=detail["native_elapsed_ns"]-after["native_elapsed_ns"]<=MAX_NS or
            detail["native_elapsed_ns"]-before["native_elapsed_ns"]>MAX_NS):
        return reject("noncontiguous_or_stale")
    if (after["mouse_buttons"] or after["touch_pen"] or detail["mouse_source_changes"] or
            any(detail[k] for k in ("scroll","key","other_mouse","other_source")) or
            detail["hover_enter"]>1 or detail["hover_exit"]>1):
        return reject("unexpected_event_or_source")
    if not 0<after["positive_x"]<=after["mouse_moves"]:
        return reject("no_positive_mouse_movement")
    if (after["epoch"]-before["epoch"]!=after["mouse_moves"]+after["unclassified"] or
            detail["hover_enter"]+detail["hover_exit"]!=after["unclassified"]):
        return reject("intervening_epoch_or_unknown_event")
    return {**result,"candidate_observation":True,"reason":"finite_mouse_and_hover_candidate"}
