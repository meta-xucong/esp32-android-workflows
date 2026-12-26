"""Offline C4-C6 neutral observation vocabulary; never an execution/authorization gate.

Anonymous caller-supplied receipts exercise shape and consistency, not provenance.
No device reader, input command, source of real evidence, or certification API.
"""
from dataclasses import dataclass
from enum import Enum
import re

from .hardware_lab import EvidenceKind

# Public Android InputDevice and MotionEvent constants; exact event classifications.
SOURCE_TOUCHSCREEN=0x1002
SOURCE_KEYBOARD=0x101
TOOL_TYPE_FINGER=1


class Scenario(str, Enum):
    DIRECT_TOUCH="direct_touch"
    ASCII_EDITOR="ascii_editor"
    IME_EDITOR="ime_editor"
    NORMAL_NAVIGATION="normal_navigation"
    NONSECURE_LOCK="nonsecure_lock"


class Window(str, Enum):
    NEUTRAL_START="neutral_start"
    NEUTRAL_TARGET="neutral_target"
    NEUTRAL_EDITOR="neutral_editor"
    NORMAL_LOCK="normal_lock"
    UNKNOWN="unknown"


class DisplayEvidence(str, Enum):
    WINDOW_ONLY="window_only"
    EVENT_AND_WINDOW="event_and_window"
    UNKNOWN="unknown"


class PeripheralEvidence(str, Enum):
    UNKNOWN="unknown"
    EXTERNAL_NONVIRTUAL_MATCH="external_nonvirtual_match"
    OTHER="other"


class CandidateEvidence(str, Enum):
    UNKNOWN="unknown"
    INDEPENDENT_NEUTRAL_OBSERVATION="independent_neutral_observation"


@dataclass(frozen=True, repr=False)
class Observation:
    # Local random observer instance, never a physical ID, address, or account.
    instance_nonce:str
    sequence:int
    elapsed_ms:int
    device_epoch:int
    display_id:int
    display_epoch:int
    rotation:int
    window:Window
    awake:bool
    display_on:bool
    call_idle:bool
    device_locked:bool
    secure_device:bool
    keyguard_showing:bool
    secure_keyguard:bool


COMMON={"unexpected","cancelled","synthetic","device_changes","display_changes","rotation_changes","owner_interference"}
SCENARIO_FIELDS={
    Scenario.DIRECT_TOUCH:{"source","tool_type","max_pointers","down","up","same_neutral_target","absolute_axes","event_display_match"},
    Scenario.ASCII_EDITOR:{"source","matches","composing","paste_or_other_input","layout_unchanged","editor_unchanged"},
    Scenario.IME_EDITOR:{"source","matches","composing","paste_or_other_input","layout_unchanged","editor_unchanged","ime_unchanged","owner_selected_ime"},
    Scenario.NORMAL_NAVIGATION:{"normal_system_observed","owner_observed","target_verified"},
    Scenario.NONSECURE_LOCK:{"normal_system_observed","owner_observed","target_verified","credential_challenge"},
}


def _sample_ok(p):
    int_fields=(p.sequence,p.elapsed_ms,p.device_epoch,p.display_id,p.display_epoch,p.rotation)
    bool_fields=(p.awake,p.display_on,p.call_idle,p.device_locked,p.secure_device,p.keyguard_showing,p.secure_keyguard)
    return (type(p.instance_nonce) is str and re.fullmatch(r"[0-9a-f]{32}",p.instance_nonce) is not None
            and int(p.instance_nonce,16)>0 and all(type(v) is int and 0<=v<=2**53-1 for v in int_fields)
            and p.rotation in (0,1,2,3) and type(p.window) is Window and all(type(v) is bool for v in bool_fields))


def assess(scenario, *, kind, before, after, counts, peripheral, display_evidence,
           candidate_evidence=CandidateEvidence.UNKNOWN):
    """Assess an isolated fixed sample; no actual observation or identity claim.

    The enums describe independently supplied hypothetical evidence. This code has
    no authenticated source for C4-C6; even complete native-labelled input is
    merely a consistent candidate, never accepted as actual hardware capability.
    """
    if (type(scenario) is not Scenario or type(kind) is not EvidenceKind
            or type(before) is not Observation or type(after) is not Observation
            or type(peripheral) is not PeripheralEvidence or type(display_evidence) is not DisplayEvidence
            or type(candidate_evidence) is not CandidateEvidence):raise ValueError("invalid observation schema")
    if (not _sample_ok(before) or not _sample_ok(after) or type(counts) is not dict
            or set(counts)!=COMMON|SCENARIO_FIELDS[scenario]
            or any(type(v) is not int or not 0<=v<=(0x7fffffff if k=="source" else 10000)
                   for k,v in counts.items())):
        raise ValueError("invalid observation fields")
    base={"scenario":scenario.value,"kind":kind.value,"result":"mismatch","certified":False,
          "production_ready":False,"execution_authorized":False,"actual_native_source_available":False}
    def result(label):return {**base,"result":label}
    if kind is EvidenceKind.BROWSER:return result("native_evidence_required")
    if (before.instance_nonce!=after.instance_nonce or not 0<after.sequence-before.sequence<=10000
            or not 0<after.elapsed_ms-before.elapsed_ms<=30000
            or before.device_epoch!=after.device_epoch or before.display_id!=after.display_id
            or before.display_epoch!=after.display_epoch or before.rotation!=after.rotation
            or any(counts[k] for k in COMMON)
            or not all(p.awake and p.display_on and p.call_idle for p in (before,after))):
        return base
    if scenario is Scenario.NONSECURE_LOCK:
        if any(p.secure_device or p.secure_keyguard or p.device_locked for p in (before,after)):
            return result("secure_or_unknown_lock_not_eligible")
        if (before.window is not Window.NORMAL_LOCK or not before.keyguard_showing
                or after.window is not Window.NEUTRAL_TARGET or after.keyguard_showing or counts["credential_challenge"]):return base
    elif any(p.keyguard_showing or p.device_locked for p in (before,after)):
        return base
    if scenario in (Scenario.NORMAL_NAVIGATION,Scenario.NONSECURE_LOCK):
        if scenario is Scenario.NORMAL_NAVIGATION and (before.window,after.window)!=(Window.NEUTRAL_START,Window.NEUTRAL_TARGET):return base
        if not all(counts[k]==1 for k in ("normal_system_observed","owner_observed","target_verified")):return base
        # Ordinary system/window state transitions do not prove HID causation.
        return result("simulation_pass" if kind is EvidenceKind.SIMULATION else "candidate_system_observation")
    if peripheral is not PeripheralEvidence.EXTERNAL_NONVIRTUAL_MATCH:
        return result("independent_peripheral_evidence_required")
    if scenario is Scenario.DIRECT_TOUCH:
        if display_evidence is not DisplayEvidence.EVENT_AND_WINDOW:return result("event_display_evidence_required")
        if ((before.window,after.window)!=(Window.NEUTRAL_TARGET,Window.NEUTRAL_TARGET)
                or counts["source"]!=SOURCE_TOUCHSCREEN or counts["tool_type"]!=TOOL_TYPE_FINGER
                or not all(counts[k]==1 for k in ("max_pointers","down","up","same_neutral_target","absolute_axes","event_display_match"))):return base
    else:
        if ((before.window,after.window)!=(Window.NEUTRAL_EDITOR,Window.NEUTRAL_EDITOR)
                or counts["source"]!=SOURCE_KEYBOARD or counts["matches"]!=1 or counts["composing"]
                or counts["paste_or_other_input"] or counts["layout_unchanged"]!=1 or counts["editor_unchanged"]!=1):return base
        if scenario is Scenario.IME_EDITOR:
            if counts["ime_unchanged"]!=1 or counts["owner_selected_ime"]!=1:return base
            if candidate_evidence is not CandidateEvidence.INDEPENDENT_NEUTRAL_OBSERVATION:
                return result("ime_candidate_evidence_required")
    return result("simulation_pass" if kind is EvidenceKind.SIMULATION else "candidate_observation")
