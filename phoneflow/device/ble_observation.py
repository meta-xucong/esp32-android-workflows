"""Opt-in test instrumentation. Observe only the selected BLE input node."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import re
import subprocess

from . import human_priority,call_state
from .ble_navigation import LinkError
from .commands import CommandError

NAME = "PhoneFlow Bench Pointer"
INPUT_NAME = re.escape(NAME) + r"(?: (Mouse|Keyboard))?"
NODE = r"/dev/input/event[0-9]+"
EVENTS = {
    "move": (("REL_X", "00000010"),),
    "scroll": (("REL_WHEEL", "fffffffc"),),
    "tab": (("KEY_TAB", "DOWN"), ("KEY_TAB", "UP")),
    "down": (("KEY_DOWN", "DOWN"), ("KEY_DOWN", "UP")),
    "page": (("KEY_PAGEDOWN", "DOWN"), ("KEY_PAGEDOWN", "UP")),
    "f8": (("KEY_F8", "DOWN"), ("KEY_F8", "UP")),
    "tap": (("BTN_LEFT", "DOWN"), ("BTN_LEFT", "UP")),
    "next": (("BTN_LEFT", "DOWN"), ("REL_Y", "UPWARD"), ("BTN_LEFT", "UP")),
}


def primary_window(raw):
    """Match a single active window on display 0, ignoring only inactive mirrors."""
    display = None
    top = []
    windows = []
    for line in raw.splitlines():
        if match := re.search(rb"\bDisplay: mDisplayId=(\d+)\b", line):
            display = int(match[1])
        if match := re.search(rb"\bmTopFocusedDisplayId=(\d+)\b", line):
            top.append(int(match[1]))
        if b"mCurrentFocus=" in line:
            windows.append((display, line.strip()))
    if top and top != [0]:
        return None
    if len(windows) == 1 and windows[0][0] in (None, 0):
        return windows[0][1]
    if top != [0] or any(d is None or (d != 0 and entry != b"mCurrentFocus=null")
                         for d, entry in windows):
        return None
    active=[entry for d,entry in windows if d==0]
    return active[0] if len(active)==1 else None


def main_focus(raw):
    return human_priority.focus(primary_window(raw) or b"")


LOCK_QUERY = "dumpsys window | grep -E 'Display: mDisplayId=|mTopFocusedDisplayId=|mCurrentFocus='"
FOCUS_QUERY = ("dumpsys window | grep -E 'Display: mDisplayId=|mTopFocusedDisplayId=|mCurrentFocus="
               "|Window #[0-9]+ Window\\{|mAttrs=|^[[:space:]]+fl='")

# One read-only process for the two observations a physical press already
# requires. The short telephony/audio result is printed as one framed block.
CALL_FOCUS_QUERY=("(pf_call=$("+call_state.QUERY+"); "
                  "printf '\\nPF_CALL_BEGIN\\n%s\\nPF_CALL_END\\n' \"$pf_call\") & "
                  +FOCUS_QUERY+"; wait")

def call_and_focus(phone):
    raw=phone._send(("shell","-T",CALL_FOCUS_QUERY),timeout=5).replace(b"\r\n",b"\n")
    return parse_call_focus(phone,raw)

def parse_call_focus(phone,raw):
    from .commands import PhoneCallActive,PhoneCallStateUnknown
    before,mark,rest=raw.partition(b"\nPF_CALL_BEGIN\n")
    data,end,after=rest.partition(b"\nPF_CALL_END\n")
    if not mark or not end or b"PF_CALL_" in before+data+after:
        raise PhoneCallStateUnknown
    phone.control.metrics["call_checks"]+=1
    state=call_state.parse(data)
    if state=="active":raise PhoneCallActive
    if state!="idle":raise PhoneCallStateUnknown
    return before+b"\n"+after


def modal_hint(raw):
    """Reuse focus metadata. A dimmed background is a hint, never a click target."""
    ids = re.findall(rb"\bmCurrentFocus=Window\{([0-9a-fA-F]+)\b", raw)
    if len(ids) != 1:
        return False
    active = False
    for line in raw.splitlines():
        window = re.search(rb"Window #\d+ Window\{(\w+)\b", line)
        if window:
            active = window[1] == ids[0]
        elif active and (line.lstrip().startswith(b"fl=") or b"mAttrs=" in line):
            if re.search(rb"\b(?:DIM_BEHIND|APPLICATION_ATTACHED_DIALOG|APPLICATION_PANEL)\b", line):
                return True
    return False


def covering_sheets(tree,package,display):
    """A panel backed by either a full shade or a separate dismissal region.

    This is evidence of occlusion only. It never authorizes a tap. A
    single tree may still expose every card under the foreground sheet.
    """
    from .views import bounds,label
    w,h=display.width,display.height
    def visible(n):
        if (n.get("package")!=package or n.get("visible-to-user")=="false" or
                n.get("enabled")!="true" or n.get("password")=="true" or
                "-" in n.get("bounds","")):return False
        box=bounds(n)
        return len(box)==4 and 0<=box[0]<box[2]<=w and 0<=box[1]<box[3]<=h
    for parent in tree.iter("node"):
        if len(parent)<2:continue
        # Declarative UI can expose the backdrop first, clipped to the
        # panel's lower edge. The underlying list remains fully readable.
        if len(parent)==2 and visible(parent):
            base,pane=parent
            if (len(base)==1 and len(pane) and not len(base[0]) and
                    all(visible(n) and not label(n) for n in (base,pane)) and
                    visible(base[0]) and base[0].get("clickable")=="true" and
                    bounds(base[0])==bounds(base) and not base[0].get("text") and
                    re.match(r"^(关闭|收起|close\b|dismiss\b)",label(base[0]),re.I)):
                l,t,r,b=bounds(parent)
                start=bounds(base)[1]
                end=bounds(pane)[3]
                if (r-l>=.8*w and b-t>=.5*h and b>=.9*h and
                        bounds(base)==(l,start,r,b) and bounds(pane)==(l,t,r,end) and
                        t+.12*h<=start<=end<=b-.12*h and end-start<=.2*h):
                    yield parent,base[0],pane
        layer=parent[-1]
        if len(layer)!=2 or layer.get("clickable")!="true" or not visible(layer):continue
        shade,panel=layer
        if len(shade) or label(shade) or not visible(shade) or not visible(panel):continue
        a,u,c,v=bounds(layer)
        sl,st,sr,sb=bounds(shade)
        l,t,r,b=bounds(panel)
        if (a<=sl<=l<r<=sr<=c and u<=st<=t<b<=sb<=v and sr-sl>=.8*w and sb-st>=.5*h
                and r-l>=.35*w and b-t>=.10*h and (sr-sl)*(sb-st)>(r-l)*(b-t)):
            yield layer,shade,panel


def dialog_boxes(tree,package,display):
    """An isolated window or a named native panel on an existing business read."""
    from .views import bounds
    root=tree.find("node")
    if root is None or root.get("package")!=package:
        return
    w,h=display.width,display.height
    for n in tree.iter("node"):
        named=n.get("class","").endswith(("Dialog","PopupWindow")) or n.get(
            "resource-id","").rsplit("/",1)[-1] in {
                "parentPanel","alert_dialog","dialog_root","dialog_container","popup_root"}
        if n is not root and not named:
            continue
        rect=bounds(n)
        if len(rect)!=4 or "-" in n.get("bounds",""):continue
        l,t,r,b=rect
        if 0<=l<r<=w and 0<=t<b<=h and r-l>=w*.38 and h*.10<=b-t<=h*.80 and (
                named or 0<l and 0<t and r<w and b<h):
            yield n,rect


def foreground(phone):
    if getattr(phone,"cast_only",False) is True:return phone.foreground()
    raw = getattr(phone,"_hid_current_focus",None)
    if isinstance(raw,bytes):
        phone._hid_current_focus=None
    else:
        raw = phone.shell("sh", "-c", FOCUS_QUERY)
    component = main_focus(raw)
    phone._hid_modal_hint = modal_hint(raw)
    phone.owner_state.guard(phone.owner_stamp)
    return component


def require_target(phone, package):
    component = foreground(phone)
    if human_priority.classify(component, package, during=True) != "target":
        raise LinkError("foreground_changed")


def adapter_address(raw):
    """Only the local Bluetooth service header, never a bonded peer or log."""
    header=raw.partition("Bonded devices:")[0].splitlines()[:12]
    addresses={m[1] for line in header if (m:=re.fullmatch(
        r"(?i)\s*address:\s*((?:[a-f0-9]{2}:){5}[a-f0-9]{2})\s*",line))}
    return addresses.pop() if len(addresses)==1 else None


def has_bond(raw, address):
    """Require the exact Android bonded-devices entry, not a historic scan or log."""
    listing = False
    for line in raw.splitlines():
        if line.strip() == "Bonded devices:":
            listing = True
            continue
        if not listing:
            continue
        if not re.match(r"^\s+[0-9a-fA-F:]{17}\s+\[", line):
            return False
        if re.fullmatch(re.escape(address) + r"\s+\[\s*(?:LE|DUAL)\s*\](?:\s*\[\s*0x[0-9a-f]{6}\s*\])?\s+" + re.escape(NAME),
                        line.strip(), re.IGNORECASE):
            return True
    return False


def bound_nodes(raw, address):
    """Use only EventHub entries carrying the board name and its public address."""
    nodes = set()
    parts = {}
    # Android 10 EventHub nests devices four spaces deep. InputReader uses
    # two and repeats the name without the hardware address or evdev path.
    for block in re.split(r"(?m)(?=^[ \t]+(?:Device )?-?\d+: )", raw):
        title = block.split("\n", 1)[0].strip()
        match = re.fullmatch(r"(?:Device )?\d+: " + INPUT_NAME, title)
        if not match:
            continue
        node = re.search(r"(?m)^\s*Path:\s*(" + NODE + r")\s*$", block)
        marker = re.search(r"(?i)\b(?:uniqueId|address|bluetoothAddress)\s*[:=]\s*['\"]?"
                           + re.escape(address) + r"""(?=[\s,'"]|$)""", block)
        if node and marker:
            nodes.add(node[1])
            if match[1]:
                if match[1] in parts:
                    raise LinkError("input_identity_missing")
                parts[match[1]] = node[1]
    # Android 15 can split one Bluetooth HID into two evdev nodes. Never
    # complete a partial pair with a neighbouring device of the same name.
    if parts and (set(parts) != {"Mouse","Keyboard"} or len(nodes) != 2
                  or len(set(parts.values())) != 2):
        raise LinkError("input_identity_missing")
    if not 1 <= len(nodes) <= 3:
        raise LinkError("input_identity_missing")
    return sorted(nodes)


def _key_name(value):
    # Linux input-event code 0x110 has two names. Android 10 getevent
    # prints BTN_MOUSE on vivo, other builds use BTN_LEFT.
    return "BTN_LEFT" if value == "BTN_MOUSE" else value


def composite_hid(phone, nodes, *, extra=()):
    """Prove an Android-restored input device advertises both sets of controls."""
    if getattr(phone,"cast_only",False) is True:return phone.composite(extra)
    required = {code for name, events in EVENTS.items() if name not in ("tap","next") for code, value in events}
    required.update(extra)
    for node in nodes:
        if not re.fullmatch(NODE, node):
            return False
        caps = phone.shell("timeout", "3", "getevent", "-lp", node).decode("utf8", "replace")
        if (not re.search(r'(?m)^\s*name:\s*"' + INPUT_NAME + r'"\s*$', caps)
                or not re.search(r"(?m)^add device \d+: " + re.escape(node) + r"\s*$", caps)):
            return False
        required.difference_update(_key_name(k) for k in re.findall(r"\b(?:KEY|REL|BTN)_\w+\b", caps))
    return not required


def matches(raw, actions):
    """Count only navigation events from the preselected keyboard/mouse."""
    events = re.findall(rb"\bEV_(?:KEY|REL)\s+(KEY_TAB|KEY_DOWN|KEY_PAGEDOWN|KEY_F8|REL_X|REL_Y|REL_WHEEL|BTN_LEFT|BTN_MOUSE)\s+(\w+)", raw)
    observed = []
    pressed = sliding = False
    for k,v in events:
        key,value = _key_name(k.decode("ascii")), v.decode("ascii")
        if key=="BTN_LEFT":
            pressed,sliding=value=="DOWN",False
        if key=="REL_Y":
            if ("next" not in actions or not pressed or sliding or
                    not re.fullmatch(r"[89a-fA-F][a-fA-F0-9]{7}",value)):
                continue
            value,sliding="UPWARD",True
        if key=="REL_X" and (tuple(actions)==("tap",) or "next" in actions and
                ("move" not in actions or pressed or value!="00000010")):
            continue
        observed.append({"code":key,"value":value})
    return match_events(observed, actions)


def match_events(events, actions):
    actual = [(event["code"], event["value"]) for event in events]
    expected = [event for op in actions for event in EVENTS[op]]
    prefix = 0
    offset = 0
    for op in actions:
        end = offset + len(EVENTS[op])
        if actual[offset:end] != list(EVENTS[op]):
            break
        prefix += 1
        offset = end
    return {"matched": bool(expected) and actual == expected,
            "observed_prefix": prefix,
            "events": [{"code": k, "value": v} for k, v in actual[:12]]}


@contextmanager
def monitor(phone, nodes, actions, evidence):
    prefix = human_priority.transport_prefix(phone)
    if not prefix or not nodes or not all(re.fullmatch(NODE, n) for n in nodes):
        raise LinkError("no_observer")
    streams = []
    duration = 42 if "next" in actions else 14
    # A calibrated drag sends many relative movements before BTN_LEFT. Drain
    # all observed nodes concurrently, otherwise the Windows pipe can fill
    # before the first press and termination loses the whole gesture.
    readers = ThreadPoolExecutor(max_workers=len(nodes))
    try:
        for node in nodes:
            stream = subprocess.Popen(
                [*prefix, "shell", "-T", f"timeout {duration} getevent -lt " + node],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            streams.append((stream,readers.submit(stream.communicate,timeout=duration+3)))
        phone.pause(.38)
        yield
        phone.pause(.42)
    finally:
        lines = []
        for stream,_ in streams:
            if stream.poll() is None:
                stream.terminate()
        try:
            for stream,reader in streams:
                try:
                    data, _ = reader.result(timeout=2)
                except (subprocess.TimeoutExpired,TimeoutError):
                    stream.kill()
                    continue
                lines.extend(data.splitlines())
        finally:
            readers.shutdown(wait=False)
        evidence["android"] = matches(b"\n".join(sorted(lines, key=lambda x: x.split(b"]", 1)[0])), actions)


def anchors(phone, package, *, focus=None, on_tree=None):
    """Transient layout comparison. No content or private identifier is returned."""
    try:
        tree = phone.layout(timeout=6)
    except CommandError:
        return {}
    if on_tree is not None:
        on_tree(tree)
    seen, duplicates = {}, set()
    for index, n in enumerate(tree.iter("node")):
        if n.get("package") != package:
            continue
        if focus is not None and n.get("focused") == "true":
            focus.append((index, n.get("resource-id"), n.get("bounds")))
        label = (n.get("text") or n.get("content-desc") or "").strip()
        pos = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds", ""))
        if not pos or len(label) < 5:
            continue
        if label in seen:
            duplicates.add(label)
        seen[label] = int(pos[2])
    return {k: v for k, v in seen.items() if k not in duplicates}


def focus_delta(before, after):
    """Expose only whether one UI node gained or moved focus, never its contents."""
    if len(after) != 1 or len(before) > 1:
        return "unobserved"
    if not before:
        return "gained"
    return "unchanged" if before == after else "changed"


def layout_delta(before, after):
    if not before or not after:
        return {"observed": False}
    common = before.keys() & after.keys()
    return {"observed": True, "same_labels_moved_up": sum(before[k] - after[k] >= 40 for k in common),
            "old_labels_gone": len(before) - len(common), "new_labels": len(after) - len(common)}
