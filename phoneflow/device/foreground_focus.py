"""Conservative primary display focus evidence; no display names or content retained."""
import re

from .commands import CommandError

_COMPONENT = rb"([A-Za-z0-9_.]+)/([A-Za-z0-9_.$]+)"
_TOP = "dumpsys window windows | grep -E '^[[:space:]]*mTopFocusedDisplayId='"
_DISPLAYS = "dumpsys window displays | grep -E '^[[:space:]]*Display: mDisplayId=|mCurrentFocus='"
DISPLAY_FOCUS_QUERY = ("printf 'PF_TOP_BEFORE\\n'; " + _TOP + "; printf 'PF_DISPLAYS\\n'; " + _DISPLAYS
                       + "; printf 'PF_TOP_AFTER\\n'; " + _TOP)



def normalize(package, activity):
    if activity.startswith(b"."):
        activity = package + activity
    return package, activity


def current_focus(raw):
    rows = [line for line in raw.splitlines() if b"mCurrentFocus=" in line]
    if len(rows) != 1:
        return None
    match = re.search(rb"\bu([0-9]+)\s+" + _COMPONENT + rb"(?:\s|\})", rows[0])
    if not match:
        return None
    user, package, activity = match.groups()
    return (user, *normalize(package, activity))


def default_display_focus(raw):
    """Prove focused display zero, including OEM virtual displays.

    Require independent top-display reads surrounding one display-grouped
    focus snapshot. A null virtual display is not a competing focus. Never
    select the first non-null component from a global dumpsys output.
    """
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if (len(lines) < 7 or lines[0] != b"PF_TOP_BEFORE" or lines[1] != b"mTopFocusedDisplayId=0"
            or lines[2] != b"PF_DISPLAYS" or lines[-2:] != [b"PF_TOP_AFTER",b"mTopFocusedDisplayId=0"]):
        return None
    found = {}
    display = None
    for line in lines[3:-2]:
        header = re.match(rb"Display:\s+mDisplayId=([0-9]+)\b",line)
        if header:
            display=int(header[1])
            if display in found:return None
            found[display]=[]
        elif b"mCurrentFocus=" in line:
            if display is None:return None
            found[display].append(line)
        else:return None
    if 0 not in found or any(len(values)!=1 for values in found.values()):return None
    # Be conservative if an additional display is actively focused. The goal
    # controls the original main display, not unrelated virtual windows.
    if any(values[0]!=b"mCurrentFocus=null" for key,values in found.items() if key!=0):return None
    return current_focus(found[0][0])


def observed_default_focus(phone):
    if getattr(phone,"cast_only",False) is True:
        from .hid_launcher import canonical
        # Use the scoped foreground observation, never request shell data.
        state=phone.state()
        if not state["primary"] or not state["awake"] or state["locked"]:return None
        component=canonical(phone.foreground())
        if not component or getattr(phone,"_hid_modal_hint",False):return None
        return b"0",component[0].encode("ascii"),component[1].encode("ascii")
    return default_display_focus(phone.shell("sh","-c",DISPLAY_FOCUS_QUERY))


def ambiguous_virtual_focus(phone, raw):
    """Only recover an OEM global snapshot with one known and null extra focus.

    Fast-path one-line reads stay unchanged. Never choose an arbitrary
    non-null component or rescue two active windows by their order.
    """
    rows=[line.strip() for line in raw.splitlines() if b"mCurrentFocus=" in line]
    if len(rows)<2 or rows.count(b"mCurrentFocus=null")!=len(rows)-1:return None
    candidates=[current_focus(line) for line in rows if current_focus(line) is not None]
    if len(candidates)!=1:return None
    try:
        confirmed=observed_default_focus(phone)
        return confirmed if confirmed==candidates[0] else None
    except CommandError:return None
