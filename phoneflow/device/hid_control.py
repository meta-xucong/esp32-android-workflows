"""Physical HID transport shared by the M52 host, native adapters and skill."""
from contextlib import ExitStack, nullcontext
from hashlib import sha256
import re
import shlex
import time
from typing import Optional

from . import ble_navigation as ble, ble_observation as observe, human_priority, hid_cursor
from .android import LayoutUnavailable
from .commands import DeviceOffline, UserActionRequired, HidUncertain
from .hid_profile import Display, MEDIA, Operation, encode_text, validate_binding, GUIDED

IME = "org.phoneflow.hid/.PhysicalInput"
APPS = frozenset(human_priority.APPS.values())
ORIENTATION_QUERY = ("dumpsys input | grep -m1 -E "
                     "'SurfaceOrientation:|Viewport INTERNAL: *displayId=0,' || true")
ROTATION_QUERY = ("dumpsys window displays | grep -m1 -E "
                  "'^[[:space:]]*mCurrentRotation=ROTATION_(0|90|180|270)$' || true")


def display_angle(raw):
    # Older Android exposes SurfaceOrientation, newer EventHub dumps name
    # the physical viewport. Never take a rotation from a mirrored display.
    old = re.search(rb"\bSurfaceOrientation:\s*([0-3])\b", raw)
    angle = old or re.search(rb"\bViewport INTERNAL:\s*displayId=0,[^\r\n]*?\borientation=([0-3])\b", raw)
    if not angle:
        raise HidUnavailable("display_unavailable")
    return int(angle[1])


def screen_angle(phone):
    if getattr(phone,"cast_only",False) is True:return phone.state()["rotation"]
    try:
        return display_angle(phone.shell("sh","-c",ORIENTATION_QUERY))
    except HidUnavailable as exc:
        if str(exc)!="display_unavailable":raise
        raw=phone.shell("sh","-c",ROTATION_QUERY)
        match=re.fullmatch(rb"\s*mCurrentRotation=ROTATION_(0|90|180|270)\s*",raw)
        if not match:raise
        return int(match[1])//90


class HidUnavailable(UserActionRequired):
    """Preserve the pending job. Never substitute an Android input command."""


class PointerMiss(HidUnavailable):
    """Only a failed measurement before the button command was issued."""
    reasons=frozenset(("pointer_too_far","pointer_stale","pointer_unavailable"))

    def __init__(self,reason,moves):
        if reason not in self.reasons or moves not in (0,1,2):
            raise ValueError("invalid positioning failure")
        self.moves=moves
        super().__init__(reason)


class _LastFrameLost(HidUncertain):
    """The final physical decoder frame lacks a receipt. Never repeat it."""


class OpenTapLost(HidUncertain):
    """Ephemeral witness to a public tap, never a general retry permit."""


class SearchFrameLost(HidUncertain):
    """Ephemeral origin for one cast public search. Never persisted or sent to a model."""
    def __init__(self,origin,resource):
        super().__init__()
        self.token=object()
        self.origin=origin
        self.resource=resource


def search_origin(phone,state,word):
    from .hid_progress import digest
    return digest([phone.owner_stamp,state["package"],state["activity"],state["touch"],
                   state["width"],state["height"],state["rotation"],word])


class DialogInterrupted(LayoutUnavailable):
    """A public browsing motion has not left the host yet."""

    def __init__(self,tree=None):
        super().__init__()
        self.tree=tree


def launcher_package(args):
    """The only ADB app preparation is opening a launcher, never a deep link."""
    args = tuple(args)
    if args[:1] == ("-W",):
        args = args[1:]
    intent = ("-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER")
    if args[:4] == intent:
        args = args[4:]
    if len(args) == 2 and args[0] == "-p" and args[1] in APPS:
        return args[1]
    if len(args) == 2 and args[0] == "-n":
        pkg, sep, component = args[1].partition("/")
        if sep and re.fullmatch(r"[\w.$]+", component):
            if pkg in APPS:
                return pkg
            if pkg == "org.phoneflow.benchneutral":
                return None
    raise HidUnavailable("adb_app_action_disabled")


def auxiliary(args, stdin, *, system=False, test_launch=False):
    """Bound phones never use Android input injection, including keyguard."""
    from . import screen
    from .text_input import SNAPSHOT_COMMAND
    if system:
        raise HidUnavailable("invalid_lock_operation")
    if stdin is not None:
        if args == ("shell", "-T", SNAPSHOT_COMMAND):
            return
        raise HidUnavailable("adb_write_disabled")
    if args in (("shell", "-T", screen.STATE), ("shell", "-T", screen.FOCUS),
                ("shell","-T",observe.CALL_FOCUS_QUERY),
                ("shell", "-tt", "uiautomator dump /dev/tty"), ("exec-out", "screencap", "-p")):
        return
    if len(args) != 2 or args[0] != "shell":
        raise HidUnavailable("adb_action_disabled")
    command = args[1]
    if command in ("am get-current-user","wm size", "true", "getprop ro.serialno",
                   "settings get secure default_input_method", "settings get secure bluetooth_address", "dumpsys bluetooth_manager",
                   "dumpsys input", "dumpsys input_method", "dumpsys window"):
        return
    if re.fullmatch(r"timeout 3 getevent -lp /dev/input/event\d+", command):
        return
    from .foreground_focus import DISPLAY_FOCUS_QUERY
    if command in {shlex.join(["sh","-c",query]) for query in (DISPLAY_FOCUS_QUERY,
            human_priority.FOCUS_QUERY, human_priority.TOUCH_QUERY, observe.FOCUS_QUERY, observe.LOCK_QUERY,
            "dumpsys input | grep -m1 'TouchStates:'",
            ORIENTATION_QUERY,ROTATION_QUERY)}:
        return
    # Only the explicitly requested bench --launch helper uses am start.
    words = tuple(shlex.split(command))
    if shlex.join(words) == command:
        intent = ("-a","android.intent.action.MAIN","-c","android.intent.category.LAUNCHER")
        if test_launch and words[:8] == ("am","start","-W",*intent,"-n") and len(words) == 9:
            launcher_package(words[2:])
            return
        if words[:4] == ("cmd","package","resolve-activity","--brief"):
            suffix=("-a","android.intent.action.MAIN","-c","android.intent.category.HOME")
            if words[4:]==suffix or (words[4:5]==("--user",) and words[6:]==suffix and re.fullmatch("[0-9]+",words[5])):
                return
            if words[4:8] == intent and words[8:-1] in ((),("-p",)) and words[-1] in APPS | {"org.phoneflow.benchneutral"}:
                return
        if words[:3]==("cmd","package","query-activities"):
            from .hid_launcher import BROWSER_QUERY
            if words==BROWSER_QUERY:return
        if words[:3] == ("content", "query", "--uri") and len(words) == 6 and words[4:] == (
                "--projection", "_id:mime_type:_size") and words[3].startswith("content://"):
            return
        if (words[:3] == ("content","query","--uri") and len(words) in (6,8)
                and words[4:6] == ("--projection","_id:mime_type:_size:_display_name")):
            base = r"content://media/(?:external|external_primary)/"
            if len(words)==6 and re.fullmatch(base+r"(?:file|images/media|downloads)/[1-9]\d*", words[3]):
                return
            if (len(words)==8 and re.fullmatch(base+"file",words[3]) and words[6]=="--where"
                    and re.fullmatch(r"_display_name = '[\w .()_-]{1,160}'",words[7])):
                return
    raise HidUnavailable("adb_action_disabled")


def check_phone(phone, link):
    if getattr(phone,"cast_only",False) is True:return phone.verify_phone(link)
    serial = phone.shell("getprop", "ro.serialno").strip()
    if not serial or sha256(serial).hexdigest() != link["phone_sha256"]:
        raise ble.LinkError("wrong_phone")
    if "peer" in link:
        if getattr(phone,"_fleet_local_peer",None) is None:
            header=phone.shell("dumpsys","bluetooth_manager").decode("utf8","replace")
            phone._fleet_local_peer=peer_tag(phone,observe.adapter_address(header))
        if phone._fleet_local_peer!=link["peer"]:raise ble.LinkError("wrong_phone")


def bound_usb(settings):
    usb = settings.get("device", {}).get("usb_serial")
    link = settings.get("ble_navigation")
    if not (usb and isinstance(usb,str) and isinstance(link,dict)):
        return False
    return sha256(usb.encode()).hexdigest() == link.get("phone_sha256")


def guard(phone):
    phone.control.remaining()
    if phone.owner_state is None:
        raise ble.LinkError("missing_owner_guard")
    phone.owner_state.guard(phone.owner_stamp)


def peer_tag(phone,local_address):
    address=local_address or phone.shell("settings","get","secure","bluetooth_address").decode("ascii","replace").strip()
    if not re.fullmatch(r"(?:[a-fA-F0-9]{2}:){5}[a-fA-F0-9]{2}",address):
        raise ble.LinkError("bond_unavailable")
    value=bytes.fromhex(address.replace(":",""))
    if value in (b"\0"*6,b"\xff"*6,b"\x02"+b"\0"*5):
        raise ble.LinkError("bond_unavailable")
    return sha256(value).hexdigest()[:24]


def bind(phone, wire, current, board, result):
    """A reconnect must match the original phone, board and physical HID nodes."""
    if getattr(phone,"cast_only",False) is True:
        return phone.bind_radio(wire,current,board,result)
    resumed = current["v"] >= 2 and not current["window"]
    nodes = []
    local_address = None

    def bonded(address):
        nonlocal local_address
        raw = phone.shell("dumpsys", "bluetooth_manager")
        text=raw.decode("utf8","replace")
        local_address=observe.adapter_address(text)
        return observe.has_bond(text, address)

    def inputs(address):
        for attempt in range(2):
            raw = phone.shell("dumpsys", "input").decode("utf8", "replace")
            try:
                return observe.bound_nodes(raw, address)
            except ble.LinkError:
                if attempt:
                    raise
                phone.pause(.8)

    def restored(address):
        if not resumed and not bonded(address):
            return False
        nodes.extend(inputs(address))
        return observe.composite_hid(phone, nodes, extra=("BTN_LEFT", "REL_Y") if current["v"] == 3 else ())

    current, identity = ble.connect(wire, current, board, bonded=bonded,
                                    guard=lambda: guard(phone), pause=phone.pause, restored=restored,
                                    **({"peer_tag":lambda:peer_tag(phone,local_address)} if current.get("ext")==1 else {}))
    if resumed:
        result["auto_resumed"] = True
    if current.get("cached"):
        result["restored_hid"] = True
    return current, identity, nodes or inputs(ble.address(current))


def attach(phone, settings):
    if "ble_navigation" in settings:
        from .android import SerialBoundTcp,Process
        try:
            phone.hid = Controller(phone, validate_binding(settings["ble_navigation"]))
            dev=settings.get("device",{})
            if (bound_usb(settings) and isinstance(getattr(phone,"transport",None),Process)
                    and dev.get("serial")==dev["usb_serial"]):
                phone.transport=SerialBoundTcp(dev.get("adb_path","adb"),dev["serial"],dev["usb_serial"])
            if isinstance(getattr(phone, "transport", None), SerialBoundTcp):
                phone.transport.allow_bound_usb = bound_usb(settings)
        except ble.LinkError as exc:
            raise HidUnavailable(str(exc)) from exc
    return phone


def controller(phone):
    obj = getattr(phone, "hid", None)
    return obj if isinstance(obj, Controller) else None


def require_binding(phone, link):
    hid = controller(phone)
    if not hid or hid.link != {**link, "pointer": link.get("pointer", {})}:
        raise ble.LinkError("wrong_board")
    return hid


class Controller:
    """Use only from an existing owner session. Hold COM only for a physical batch."""
    def __init__(self, phone, link):
        self.phone = phone
        self.link = {**link, "pointer": dict(link.get("pointer", {}))}
        self.package: Optional[str] = None
        self._display = None
        self._session = None
        self._count = None
        self._nodes = None
        self._uncertain = None
        self._search_loss = None
        self._open_loss = None
        self.recover_screen = None
        self.browsing = False

    def target(self, package):
        if package not in APPS or self.phone.owner_package and self.phone.owner_package != package:
            raise HidUnavailable("wrong_app")
        if getattr(self.phone,"cast_only",False) is True:self.phone.allow(package)
        self.package = package
        snapshot = package if package in (human_priority.APPS["xhs"],human_priority.APPS["douyin"]) else None
        if getattr(self.phone,"_social_snapshot_package",None)!=snapshot:
            self.phone._social_snapshot_package=snapshot
            self.phone._social_snapshot_fast=False

    def open_app(self, package, *, launcher_only=False):
        from . import hid_launcher
        return hid_launcher.open_app(self,package,launcher_only=launcher_only)

    def scroll_content(self,direction=1,*,at=None):
        """No button down. Long presses on image cards can open a sharing sheet."""
        if not self.link.get("pointer"):
            raise HidUnavailable("calibration_required")
        if direction not in (1,-1):raise HidUnavailable("invalid_direction")
        d=self.display()
        point=at or (int(d.width*.66),int(d.height*.64))
        return self.run((d.gesture("point",*point),Operation("wheel",str(-4*direction))))

    def app_key(self,name):
        """Only explicit refusal before dispatch permits an alternate transport action."""
        try:return self.key(name)
        except HidUnavailable as exc:
            if (str(exc)!="consumer_unavailable" or name!="BACK"
                    or self.package not in (human_priority.APPS["xhs"],human_priority.APPS["douyin"])):
                raise
        if self.phone.owner_package or getattr(self.phone,"_social_private",False):
            return self.key("ESCAPE")
        from ..assistant.visual_interruptions import leave_without_consumer
        return leave_without_consumer(self.phone,self.package)[0]

    def display(self):
        if getattr(self.phone,"cast_only",False) is True:
            self._display=self.phone.display(self.link["pointer"])
            return self._display
        if self._display is None:
            raw = self.phone.shell("wm", "size")
            dims = re.findall(rb"(?m)^\s*(?:Override|Physical) size:\s*(\d+)x(\d+)\s*$", raw)
            if not dims:
                raise HidUnavailable("display_unavailable")
            w, h = map(int, dims[-1])
            if screen_angle(self.phone) % 2:
                w, h = h, w
            try:
                self._display = Display.from_profile(self.link["pointer"], w, h)
            except ble.LinkError as exc:
                raise HidUnavailable(str(exc)) from exc
        return self._display

    def pointer(self, name, x, y, *, end=None, ms=0):
        if end is not None and (int(x), int(y)) == (int(end[0]), int(end[1])):
            name, end, ms = "hold", None, max(350, ms)
        op = self.display().gesture(name, x, y, end=end, ms=ms)
        return self.run((op,))

    def interrupted_view(self, tree, package):
        # Adapter already has both the screen and calibrated size.
        return (self._display is not None and self.package==package and
                next(observe.dialog_boxes(tree,package,self._display),None) is not None)

    def key(self, name):
        return self.run((Operation("key", name),))

    def prepare_text(self, value, package=None, *, search=False, search_field=None):
        try:
            keyboard = self.link.get("keyboard", "us")
            ops = encode_text(value, "phoneflow" if keyboard=="managed" else keyboard)
        except ble.LinkError as exc:
            raise HidUnavailable(str(exc)) from exc

        def write(*, verified_field=None, expected_prefix=None):
            editor_app = package or self.package or self.phone.owner_package
            self.target(editor_app)
            if expected_prefix is not None and (editor_app != human_priority.APPS["wechat"] or value != "@"):
                raise HidUnavailable("append_not_allowed")
            editor = self.require_editor(editor_app, search=search, verified_field=verified_field,
                                         expected_prefix=expected_prefix)
            if search and search_field:
                search_field(*editor)
            if keyboard in ("phoneflow","managed") and getattr(self.phone,"cast_only",False) is True:
                state=self.phone.state()
                if not state["decoder"]:raise HidUnavailable("physical_ime_not_selected")
                try:return self.run(ops)
                except _LastFrameLost as lost:
                    if (not search or getattr(self.phone,"public_read",False) is not True or state["package"]!=editor_app
                            or editor_app not in (human_priority.APPS["xhs"],human_priority.APPS["douyin"])):
                        raise
                    loss=SearchFrameLost(search_origin(self.phone,state,value),editor[1].get("resource-id",""))
                    self._search_loss=loss.token
                    raise loss from lost
            if keyboard == "phoneflow":
                selected = self.phone.shell("settings", "get", "secure", "default_input_method")
                if selected.strip() != IME.encode():
                    raise HidUnavailable("physical_ime_not_selected")
            if keyboard == "managed":
                from .hid_ime import selected_decoder
                with selected_decoder(self.phone,self.link) as changed:
                    if changed:
                        self.require_editor(editor_app,search=search,verified_field=verified_field,
                                            expected_prefix=expected_prefix)
                    return self.run(ops)
            return self.run(ops)
        return write

    def _unconfirmed_sequence(self):
        guard(self.phone)
        with ble.bound_link(self.link) as wire:
            state=ble.status(wire)
            if (not self._session or ble.session(state,self.link["board_sha256"])!=self._session
                    or state["count"]!=self._count+1):
                raise HidUncertain
        return state["count"]

    def reconcile_open_tap(self,loss,activity):
        """Only called after the public adapter matched the original post."""
        p=self.phone
        if (type(loss) is not OpenTapLost or loss is not self._open_loss
                or self._uncertain is not getattr(p.control,"device_step",p.control)
                or getattr(p,"cast_only",False) is not True or not p.public_read
                or self.package not in (human_priority.APPS["xhs"],human_priority.APPS["douyin"])):
            raise HidUncertain
        count=self._unconfirmed_sequence()
        p.guard_call(force=True)
        now=p.state()
        if (not now["primary"] or now["locked"] or not now["awake"] or now["ime_top"]
                or now.get("app_layer") or now.get("viewer_layer") or now["package"]!=self.package
                or now["activity"]!=activity or self._tap_origin(now)!=loss.origin):
            raise HidUncertain
        self._count=count
        self._open_loss=self._uncertain=None
        p.control.metrics["hid_open_reconciled"]+=1

    def _tap_origin(self,state):
        return (self.phone.owner_stamp,state["package"],state["touch"],state["width"],
                state["height"],state["rotation"])

    def reconcile_search_frame(self,loss,word,field):
        """The adapter proved the value including any spoken label. Bind its field to the lost edit."""
        p=self.phone
        step=getattr(p.control,"device_step",p.control)
        if (type(loss) is not SearchFrameLost or self._search_loss is not loss.token
                or self._uncertain is not step or not self._session
                or getattr(p,"cast_only",False) is not True or not p.public_read
                or self.package not in (human_priority.APPS["xhs"],human_priority.APPS["douyin"])
                or not word or not field.get("text") or field.get("package")!=self.package
                or field.get("resource-id","")!=loss.resource or field.get("focused")!="true"
                or field.get("showing-hint-text")!="false" or field.get("password")=="true"):
            raise HidUncertain
        count=self._unconfirmed_sequence()
        p.guard_call(force=True)
        now=p.state()
        if (not now["decoder"] or not now["primary"] or now["locked"] or not now["awake"]
                or now.get("app_layer") or now.get("viewer_layer") or now["ime_top"]
                or now["package"]!=self.package or search_origin(p,now,word)!=loss.origin):
            raise HidUncertain
        self._count=count
        self._search_loss=None
        self._uncertain=None
        p.control.metrics["hid_search_reconciled"]+=1

    def require_editor(self, package, *, search=False, verified_field=None, expected_prefix=None,
                       _tree=None):
        from .text_input import EditorUnavailable, DraftInUse
        tree = self.phone.layout() if _tree is None else _tree
        fields = [node for node in tree.iter("node")
                  if node.get("package") == package and node.get("class", "").endswith(("EditText","AutoCompleteTextView"))
                  and node.get("enabled") == "true" and node.get("focused") == "true"
                  and node.get("visible-to-user") != "false" and node.get("password") != "true"]
        if len(fields) != 1:
            raise EditorUnavailable
        field = fields[0]
        text = field.get("text", "")
        if expected_prefix is not None:
            if (not expected_prefix or text != expected_prefix
                    or field.get("showing-hint-text") == "true" or verified_field is not None or search):
                raise DraftInUse
            return
        if verified_field is not None:
            # Only an adapter that already proved the empty composer may
            # supply its actual field. Never treat a hint string globally as empty.
            attrs = ("package","class","resource-id","bounds","text","focused","password","enabled","hint")
            if any(verified_field.get(k) != field.get(k) for k in attrs):
                raise DraftInUse
        if search:
            from .views import label, bounds as rect
            hint = " ".join(field.get(k, "") for k in ("resource-id", "hint", "content-desc"))
            bounds = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", field.get("bounds", ""))
            if not bounds or int(bounds[4]) > self.display().height * .35:
                raise EditorUnavailable
            if not re.search(r"搜索|search", hint, re.I):
                # Obfuscated IDs are common. A single enabled Search control
                # on the same row is field evidence, never a click instruction.
                peers = [n for n in tree.iter("node") if n.get("package")==package
                         and n.get("enabled")=="true" and n.get("clickable")=="true"
                         and n.get("visible-to-user")!="false" and label(n) in ("搜索","Search")
                         and len(pos:=rect(n))==4 and pos[0]>=int(bounds[3])
                         and int(bounds[2])<=(pos[1]+pos[3])//2<=int(bounds[4])]
                if len(peers)!=1:
                    raise EditorUnavailable
            if (text and field.get("showing-hint-text") is None and _tree is None
                    and package in (human_priority.APPS["xhs"],human_priority.APPS["douyin"])):
                # Standard UIAutomator may report the suggestion as entered
                # text. The optional snapshot supplies Android's actual hint bit.
                try:
                    native = self.phone.social_layout(package)
                except LayoutUnavailable as exc:
                    raise DraftInUse from exc
                return self.require_editor(package,search=True,_tree=native)
        if text and field.get("showing-hint-text") != "true":
            if verified_field is not None and field.get("showing-hint-text") != "false":
                return
            raise DraftInUse
        if search:
            return tree,field

    def _connect(self, wire, info):
        state = ble.status(wire)
        board = self.link["board_sha256"]
        ble.check_board(state, board)
        if state["v"] != 3:
            raise ble.LinkError("m53_firmware_required")
        if (self._session is not None and state["window"] and
                (state["cached"] or state["paired"] and state["mouse"] and state["keys"])
                and ble.session(state,board)==self._session):
            if state["count"] != self._count:
                raise ble.LinkError("sequence_changed")
            return state
        check_phone(self.phone, self.link)
        state, self._session, self._nodes = bind(self.phone, wire, state, board, info)
        self._count = state["count"]
        if (state.get("guided")==1 and self.link["pointer"].get("step")==GUIDED
                and getattr(self.phone,"cast_only",False) is not True):
            hid_cursor.prepare(self.phone)
        return state

    def run(self, operations, *, evidence=None, diagnose=False, _origin=None):
        p = self.phone
        package = self.package or p.owner_package
        if not package or package not in APPS or p.owner_package and package != p.owner_package:
            raise HidUnavailable("no_app_scope")
        def verify():
            if _origin is None:
                observe.require_target(p, package)
                if (self.browsing or getattr(p,"public_read",False) is True) and getattr(p,"_hid_modal_hint",False) is True:
                    raise DialogInterrupted
            elif observe.foreground(p) != _origin:
                raise ble.LinkError("foreground_changed")
        return self._send_batch(operations,verify,evidence=evidence,diagnose=diagnose)

    def dismiss_request(self,proof,*,method="escape"):
        """No screen coordinates from the model. Never click a system control."""
        p=self.phone
        if getattr(p,"cast_only",False) is not True or not proof:
            raise HidUnavailable("wrong_app")
        if method=="escape":operation=Operation("key","ESCAPE")
        elif method=="back" and len(proof)==11:
            operation=Operation("key","BACK")
        elif method=="edge_back" and len(proof)==11 and proof[-1]=="request":
            d=self.display().precision()
            y=int(.47*d.height)
            operation=d.gesture("drag",0,y,end=(int(.65*d.width),y),ms=310)
        else:raise HidUnavailable("wrong_app")
        def verify():
            guard(p)
            if p.permission_window(self.package,fresh=True)!=proof:
                raise LayoutUnavailable
        return self._send_batch((operation,),verify)

    def leave_request_notice(self,verify):
        if getattr(self.phone,"cast_only",False) is not True:raise HidUnavailable("wrong_app")
        d=self.display().precision()
        y=int(.47*d.height)
        return self._send_batch((d.gesture("drag",0,y,end=(int(.65*d.width),y),ms=310),),verify)

    def decline_camera(self,proof,rect,permitted):
        p=self.phone
        if getattr(p,"cast_only",False) is not True or not proof or not rect or not permitted():
            raise HidUnavailable("wrong_app")
        def verify():
            guard(p)
            if (not permitted() or p.permission_window(self.package,fresh=True)!=proof or
                    p.plain_negative(proof)!=rect):raise LayoutUnavailable
        verify()
        l,t,r,b=rect
        op=self.display().gesture("tap",(l+r)//2,(t+b)//2)
        if not op.guided:raise HidUnavailable("pointer_unavailable")
        return self._send_batch((op,),verify,negative=rect)

    def _send_batch(self, operations, verify, *, evidence=None, diagnose=False, on_start=None,timing=None,
                    navigation=None,negative=None):
        """One physical transport for app, keyguard and calibration. Never registered as an AI tool."""
        zero=last=time.monotonic() if timing is not None else 0
        def lap(name):
            nonlocal last
            if timing is not None:
                now=time.monotonic()
                timing[name]=timing.get(name,0)+round((now-last)*1000)
                last=now
        p = self.phone
        step = getattr(p.control, "device_step", p.control)
        if self._uncertain is not None:
            if self._uncertain is step:
                raise HidUncertain
            # Only another independent workflow item may obtain a fresh session.
            self._session = self._uncertain = self._search_loss = self._open_loss = None
        if not operations or not all(type(op) is Operation for op in operations):
            raise HidUnavailable("invalid_hid_operations")
        sent = []
        info = evidence if evidence is not None else {}
        measuring=None
        def locate(moved):
            if getattr(p,"cast_only",False) is True:
                if not moved and verify() is False:raise ble.LinkError("foreground_changed")
                sample=p.pointer_sample(moved,request=True) if negative else p.pointer_sample(moved)
                if moved and verify() is False:raise ble.LinkError("foreground_changed")
                return sample
            raw,position=hid_cursor.observe(p,moved=moved)
            try:
                p._hid_current_focus=raw
                if verify() is False:raise ble.LinkError("foreground_changed")
            finally:p._hid_current_focus=None
            return position
        def wait_ticket(state):
            if not state["ticket"]:
                elapsed=max(0,600000-state["ttl"])
                p.pause(max(.005,(458-elapsed)/1000))
                state=ble.status(wire)
            return state
        try:
            guard(p)
            if navigation is not None:
                # The finite browse loop already owns COM and has checked
                # the expected sequence, even across mixed named actions.
                port,state,identity,nodes=navigation
                if (len(operations)!=1 or operations[0].name!="drag" or state.get("v")!=3
                        or ble.session(state,self.link["board_sha256"])!=identity):
                    raise ble.LinkError("connection_changed")
                self._session,self._count,self._nodes=identity,state["count"],nodes
            if p.owner_first and not operations[0].guided:
                human_priority.initial_touch_guard(p, p.owner_state)
                p.owner_first = False
            combined=(operations[0].rapid and self._session is not None
                      and getattr(p,"guard_calls",None) is not False
                      and getattr(p.transport,"supports_android_call_query",False) is True)
            guided=operations[0].guided
            if not combined and (not guided or self._session is None):p.guard_call(force=True)
            lap("call_owner")
            channel=ble.bound_link(self.link) if navigation is None else nullcontext(port)
            with channel as wire, ExitStack() as stack:
                started=time.monotonic()
                lap("port")
                if navigation is None:state = self._connect(wire, info)
                lap("session")
                if not guided:
                    try:
                        if combined:p._hid_current_focus=observe.call_and_focus(p)
                        if verify() is False:return []
                    finally:
                        if combined:p._hid_current_focus=None
                    lap("call_focus" if combined else "focus")
                if diagnose:
                    stack.enter_context(observe.monitor(p, self._nodes, tuple(op.name for op in operations), info))
                for index, op in enumerate(operations):
                    kwargs={}
                    if index:
                        guard(p)
                        if not op.guided:p.guard_call(force=True)
                    # Reuse the call/owner snapshot just obtained for this
                    # frame. The editor may predate an input method switch.
                    if (op.name=="frame" and getattr(p,"cast_only",False) is True
                            and not p.state()["decoder"]):
                        raise HidUnavailable("physical_ime_not_selected")
                    if op.guided:
                        if state.get("guided")!=1:raise ble.LinkError("guided_firmware_required")
                        measuring=0
                        prior=locate(False)
                        measuring=None
                        lap("call_focus_position")
                    if op.consumer and state["consumer"] == 2:
                        if not observe.composite_hid(p, self._nodes, extra=(MEDIA[op.payload],)):
                            raise ble.LinkError("consumer_unavailable")
                    # The board expires a ticket at 2 s. Slow Android metadata
                    # calls can consume it before the first physical action.
                    if op.guided or op.rapid and state.get("rapid")==1:
                        if index or time.monotonic()-started>=1.25:state=ble.status(wire)
                        if not (op.guided and state.get("aim")):
                            if op.guided and not state["ticket"]:state=ble.status(wire)
                            state=wait_ticket(state)
                    elif index or not state["ticket"] or op.consumer or time.monotonic()-started>=1.25:
                        if index or not state["ticket"]:
                            p.pause(.46)
                        state = ble.status(wire)
                    if state["count"] != self._count:
                        raise ble.LinkError("sequence_changed")
                    lap("ticket")
                    approach=op.approach()
                    if approach is not None:
                        # A positioning report cannot click and does not consume
                        # the high-level navigation journal's single tap slot.
                        from .hid_progress import ACTIVE
                        token=ACTIVE.set(None)
                        try:
                            ble.gesture(wire,state,approach,self.link["board_sha256"],self._session,lambda:guard(p))
                        finally:ACTIVE.reset(token)
                        lap("move")
                        self._count+=1
                        p.control.metrics["hid_actions"]+=1
                        if op.guided:
                            def correct(point):
                                nonlocal op,measuring
                                # Both radio versions require the press to
                                # name the *last* accepted unpressed position.
                                # Keep the pixel goal and drag vector unchanged.
                                adjusted=op.after_point(point)
                                fresh=ble.status(wire)
                                if fresh["count"]!=self._count:raise ble.LinkError("sequence_changed")
                                if not fresh.get("aim"):fresh=wait_ticket(fresh)
                                if fresh["count"]!=self._count:raise ble.LinkError("sequence_changed")
                                if getattr(p,"cast_only",False) is True:locate(False)
                                token=ACTIVE.set(None)
                                try:
                                    ble.gesture(wire,fresh,point,self.link["board_sha256"],self._session,lambda:guard(p))
                                finally:ACTIVE.reset(token)
                                op=adjusted
                                measuring=2
                                self._count+=1
                                p.control.metrics["hid_actions"]+=1
                                info["repositioned"]=True
                            measuring=1
                            kwargs["trim"]=hid_cursor.feedback(p,locate,prior,op,correct,
                                                              **({"inside":negative} if negative else {}))
                            if measuring==2:p.control.metrics["hid_repositioned"]+=1
                            measuring=None
                            lap("position_feedback")
                            state=wait_ticket(ble.status(wire))
                        else:
                            p.guard_call(force=True)
                            if verify() is False:raise ble.LinkError("foreground_changed")
                            state=ble.status(wire)
                            if not state["ticket"]:
                                p.pause(.46)
                                state=ble.status(wire)
                        if state["count"]!=self._count:raise ble.LinkError("sequence_changed")
                        lap("split_guard")
                    origin=None
                    checked_negative=False
                    def before_send():
                        nonlocal on_start,origin,checked_negative
                        guard(p)
                        if negative and not checked_negative:
                            verify()
                            checked_negative=True
                        if (op.name=="tap" and len(operations)==1 and getattr(p,"cast_only",False) is True
                                and getattr(p,"public_read",False) is True and getattr(p,"_last",None)
                                and p._last.get("package")==self.package):
                            origin=self._tap_origin(p._last)
                        if on_start is not None:
                            mark,on_start=on_start,None
                            mark()
                    try:
                        r = ble.gesture(wire, state, op, self.link["board_sha256"], self._session,
                                        before_send,**kwargs)
                    except ble.Uncertain as exc:
                        if origin and str(exc) in ("no_reply","serial_error","serial_unavailable"):
                            self._uncertain=step
                            p.control.metrics["hid_unknown"]+=1
                            self._open_loss=OpenTapLost()
                            self._open_loss.origin=origin
                            raise self._open_loss from exc
                        raise
                    lap("trim_press" if op.guided else "combined" if op.rapid else "dispatch")
                    sent.append(r)
                    if getattr(p,"cast_only",False) is True:
                        if getattr(type(p),"note_hid",None):p.note_hid(op,self.package)
                        p._last=None
                        if op.name=="wheel":p._scroll_owner=self.package
                    self._count += 1
                    p.control.metrics["hid_actions"] += 1
                if info.get("auto_resumed"):
                    p.control.metrics["hid_reconnects"] += 1
            if timing is not None:
                timing["total"]=round((time.monotonic()-zero)*1000)
            return sent
        except Exception as exc:
            # Neither a missing receipt nor an interrupted text prefix can be replayed.
            if isinstance(exc, ble.Uncertain) or sent:
                self._uncertain = step
                p.control.metrics["hid_unknown"] += 1
                if (isinstance(exc,ble.Uncertain) and str(exc) in ("no_reply","serial_error","serial_unavailable")
                        and len(sent)==len(operations)-1 and operations[-1].payload[:1] in ("2","3")
                        and all(item.name=="frame" for item in operations)):
                    raise _LastFrameLost from exc
                raise HidUncertain from exc
            if isinstance(exc, ble.LinkError):
                if str(exc) in ble.RECOVERABLE:
                    raise DeviceOffline from exc
                if measuring is not None and not negative and str(exc) in PointerMiss.reasons:
                    p.control.metrics["hid_"+str(exc)]+=1
                    raise PointerMiss(str(exc),measuring) from exc
                raise HidUnavailable(str(exc)) from exc
            if isinstance(exc, OSError):
                raise DeviceOffline from exc
            raise
