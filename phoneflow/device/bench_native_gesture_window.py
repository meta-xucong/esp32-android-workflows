"""Finite C2/C3 neutral observation correlation; never a hardware receipt or gate.

The existing Android observer exports independent cumulative state, categories
and gesture rows. Join them only inside two stable, bounded brackets, then
assess a fresh zero-to-event candidate. No reader, transport, dispatch,
physical attribution, replay or permission is implemented here.
"""
from dataclasses import dataclass
from enum import Enum

from .bench_native_replay import COUNTERS as ACTIVITY_COUNTERS, parse_native_row
from .bench_native_gestures import COUNTERS as GESTURE_COUNTERS, parse_gestures
from .bench_native_categories import SUBTYPES, parse_categories
from .bench_visibility import VisibilityError

MAX_BRACKET_NS = 2_000_000_000
MAX_WINDOW_NS = 12_000_000_000
MAX_DRAG_MOVES = 64
VISIBLE = ("callbacks_registered", "awake", "display_on", "unlocked", "foreground", "visible")
CATEGORIES = (*SUBTYPES, "mouse_source_changes")
GESTURES = ("click_candidate", "hold_candidate", "drag_candidate", "scroll_up", "scroll_down")


class Scenario(str, Enum):
    CLICK = "click_candidate"
    HOLD = "hold_candidate"
    DRAG = "drag_candidate"
    SCROLL_UP = "scroll_up"
    SCROLL_DOWN = "scroll_down"


@dataclass(frozen=True, repr=False)
class Bracket:
    start_state: str
    gestures: str
    categories: str
    end_state: str


def _snapshot(frame):
    if type(frame) is not Bracket:
        raise VisibilityError("invalid gesture bracket")
    a = parse_native_row(frame.start_state)
    g = parse_gestures(frame.gestures)
    c = parse_categories(frame.categories)
    b = parse_native_row(frame.end_state)
    rows = (a, g, c, b)
    if any(r["instance_nonce"] != a["instance_nonce"] or r["epoch"] != a["epoch"] for r in rows):
        raise VisibilityError("observer or epoch changed inside bracket")
    times = [r["native_elapsed_ns"] for r in rows]
    if not all(x < y for x, y in zip(times, times[1:])) or times[-1] - times[0] > MAX_BRACKET_NS:
        raise VisibilityError("unordered or stale gesture bracket")
    if b["sequence"] != a["sequence"] + 1:
        raise VisibilityError("missing state sample inside bracket")
    if any(a[k] != b[k] for k in (*ACTIVITY_COUNTERS, "zero")):
        raise VisibilityError("activity counts changed inside bracket")
    if any(s["secure"] or not all(s[k] == 1 for k in VISIBLE) for s in (a, b)):
        raise VisibilityError("neutral visibility or callbacks unverified")
    if (sum(g[k] for k in ("down", "up", "button_press", "button_release", "moves")) != a["mouse_buttons"]
            or c["unclassified"] != a["unclassified"]
            or g["scroll_up"] + g["scroll_down"] != c["scroll"]):
        raise VisibilityError("view and activity counters disagree")
    return a, g, c, b


def assess(scenario, before, after):
    """Return only finite observer-candidate consistency for one fixed scenario.

    The caller-supplied rows are not an authenticated observation. This is a
    diagnostic contract for future independently authorized neutral testing,
    not proof of board input, physical causation, continuity or permission.
    """
    if type(scenario) is not Scenario:
        raise ValueError("fixed neutral scenario required")
    base = {"scenario": scenario.name.lower(), "candidate_observation": False,
            "strict_receipt_eligible": False, "execution_authorized": False,
            "physical_provenance": False, "certified": False, "continuity_verified": False,
            "authenticated_native_source": False}
    def reject(reason):
        return {**base, "reason": reason}
    try:
        a, g, c, b = _snapshot(before)
        d, h, j, e = _snapshot(after)
    except VisibilityError:
        return reject("invalid_snapshot_bracket")
    if a["instance_nonce"] != d["instance_nonce"]:
        return reject("different_observer")
    if (d["sequence"] != b["sequence"] + 1 or not b["native_elapsed_ns"] < d["native_elapsed_ns"]
            or e["native_elapsed_ns"] - a["native_elapsed_ns"] > MAX_WINDOW_NS):
        return reject("noncontiguous_or_stale_window")
    if (a["zero"] != 1 or any(g[k] for k in (*GESTURE_COUNTERS, "active"))
            or any(c[k] for k in CATEGORIES)):
        return reject("nonzero_or_incomplete_baseline")
    if h["active"] or h["invalid"] or j["mouse_source_changes"] or d["touch_pen"]:
        return reject("incomplete_or_mixed_source")
    # Each callback, unlike positive_x (a subset), advances the Activity epoch
    # once. Any extra lifecycle/focus/display callback invalidates this window.
    if d["epoch"] - a["epoch"] != sum(d[k] for k in ("mouse_moves", "mouse_buttons", "touch_pen", "unclassified")):
        return reject("intervening_lifecycle_or_unaccounted_event")
    if (d["mouse_moves"] or d["positive_x"] or any(j[k] for k in ("key", "other_mouse", "other_source"))
            or j["hover_enter"] > 1 or j["hover_exit"] > 1):
        return reject("unexpected_motion_or_category")
    # A fresh isolated lab is expected to contain only one target candidate.
    # Do not infer a physical report from Android's dual callback families.
    if any(h[k] != int(k == scenario.value) for k in GESTURES):
        return reject("missing_duplicate_or_wrong_candidate")
    if scenario in (Scenario.CLICK, Scenario.HOLD, Scenario.DRAG):
        if (h["down"], h["up"]) != (1, 1) or (h["button_press"], h["button_release"]) not in ((0, 0), (1, 1)):
            return reject("unbalanced_or_duplicate_button_callbacks")
        if scenario is Scenario.DRAG:
            if not 1 <= h["moves"] <= MAX_DRAG_MOVES:
                return reject("drag_motion_missing_or_unbounded")
        elif h["moves"]:
            return reject("motion_during_fixed_stationary_sample")
        pattern = "touch_stream_plus_generic_pair" if h["button_press"] else "touch_stream_only"
    else:
        if any(h[k] for k in ("down", "up", "button_press", "button_release", "moves")):
            return reject("button_event_during_scroll")
        pattern = "single_vertical_scroll_callback"
    return {**base, "candidate_observation": True, "reason": "finite_consistent_neutral_candidate",
            "callback_pattern": pattern, "observed_candidates": 1,
            "bounded_hover_callbacks": j["hover_enter"] + j["hover_exit"]}
