"""Offline, non-executing M54-C lab evidence contract.

Never imported by a device executor or used to activate hardware mode.
Synthetic tests exercise the same narrow evidence predicates but cannot become
physical certification. No free text, coordinates, device ID, or key payload.
"""
from dataclasses import dataclass
from enum import Enum


class LabScenario(str, Enum):
    MOUSE_CLICK = "mouse_click"
    MOUSE_HOLD = "mouse_hold"
    MOUSE_DRAG = "mouse_drag"
    MOUSE_WHEEL = "mouse_wheel"
    DIRECT_TOUCH = "direct_touch"
    ASCII_SAMPLE = "ascii_sample"
    IME_SAMPLE = "ime_sample"
    SYSTEM_NAVIGATION = "system_navigation"


class EvidenceKind(str, Enum):
    SIMULATION = "simulation"
    BROWSER = "browser"
    ANDROID_NATIVE = "android_native"


@dataclass(frozen=True)
class Rule:
    source: str
    required: frozenset
    zeros: frozenset
    ones: frozenset
    positive: frozenset = frozenset()
    native_only: bool = False


COMMON = frozenset({"unexpected", "cancel", "synthetic"})
RULES = {
    LabScenario.MOUSE_CLICK:Rule("mouse", COMMON|{"down","up","same_target","moved","hold_ms"}, COMMON|{"moved"}, frozenset({"down","up","same_target"})),
    LabScenario.MOUSE_HOLD:Rule("mouse", COMMON|{"down","up","same_target","moved","hold_ms"}, COMMON|{"moved"}, frozenset({"down","up","same_target"})),
    LabScenario.MOUSE_DRAG:Rule("mouse",COMMON|{"down","up","source_target","dest_target","moves"},COMMON,frozenset({"down","up","source_target","dest_target"}),frozenset({"moves"})),
    # Browser WheelEvent lacks a reliable physical device identity; do not
    # convert browser scroll into native mouse-axis evidence.
    LabScenario.MOUSE_WHEEL:Rule("mouse",COMMON|{"down","up","wheel_positive"},COMMON|{"down","up"},frozenset(),frozenset({"wheel_positive"}),True),
    LabScenario.DIRECT_TOUCH:Rule("touchscreen",COMMON|{"down","up","same_target","device_bound"},COMMON,frozenset({"down","up","same_target","device_bound"}),native_only=True),
    LabScenario.ASCII_SAMPLE:Rule("keyboard",COMMON|{"matches","composing"},COMMON|{"composing"},frozenset({"matches"}),native_only=True),
    LabScenario.IME_SAMPLE:Rule("ime",COMMON|{"matches","composing","ime_selected","candidate_confirmed"},COMMON|{"composing"},frozenset({"matches","ime_selected","candidate_confirmed"}),native_only=True),
    # Cannot be inferred from a browser or generic key events.
    LabScenario.SYSTEM_NAVIGATION:Rule("system",COMMON|{"normal_system","explicit_owner","target_verified"},COMMON,frozenset({"normal_system","explicit_owner","target_verified"}),native_only=True),
}


def assess(scenario, *, kind, source, counts):
    """Check an observation shape only; no file, device, API or transition.

    Human/physical evidence is independently reviewed outside the fixture.
    Browser/native labels are inputs to this predicate, never trusted attestations.
    """
    if type(scenario) is not LabScenario or type(kind) is not EvidenceKind:
        raise ValueError("unknown lab evidence")
    rule=RULES[scenario]
    if type(counts) is not dict or set(counts)!=rule.required or any(type(v) is not int or not 0<=v<=10000 for v in counts.values()):
        raise ValueError("invalid lab counters")
    result={"scenario":scenario.value,"kind":kind.value,"result":"mismatch","production_ready":False,"certified":False}
    if rule.native_only and kind==EvidenceKind.BROWSER:
        return {**result,"result":"native_evidence_required"}
    if type(source) is not str or source!=rule.source:
        return result
    if (any(counts[k]!=0 for k in rule.zeros) or any(counts[k]!=1 for k in rule.ones)
            or any(counts[k]<1 for k in rule.positive)):
        return result
    if scenario==LabScenario.MOUSE_CLICK and not 0<=counts["hold_ms"]<500:
        return result
    if scenario==LabScenario.MOUSE_HOLD and not 500<=counts["hold_ms"]<=2000:
        return result
    return {**result,"result":"simulation_pass" if kind==EvidenceKind.SIMULATION else "candidate_observation"}


def lab_progress():
    """Static research state, not a claim about the currently selected phone."""
    return {
        "scope":"neutral_lab_only",
        "production_ready":False,
        "stages":{
            "fixed_key":"sample_verified",
            # A separate neutral Vivo trial proved one positive-X movement,
            # but an additional unclassified event prevented strict receipt.
            # Never promote this global lab observation to a device capability.
            "relative_pointer":"movement_observed_strict_pending",
            "mouse_click_hold_drag_wheel":"observation_only",
            "direct_touch":"native_evidence_required",
            "text_ime":"layout_ime_required",
            "system_navigation":"separate_authorization",
        },
    }
