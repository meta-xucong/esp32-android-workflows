"""Android's read surface via local projection. The only actuators are HID."""
import re
import struct
import time
from types import SimpleNamespace
from xml.etree import ElementTree

from . import ble_navigation as ble, human_priority, hid_control, screen
from .android import Android, LayoutUnavailable
from .cast_transport import Client, validate, scope
from .commands import DeviceOffline, PhoneOwnerActive, PhoneCallActive
from .hid_profile import Display, GUIDED

APPS=("com.xingin.xhs","com.ss.android.ugc.aweme","com.tencent.mm")
CALIBRATION="org.phoneflow.hidcal"


class EmptyCastFrame(LayoutUnavailable):
    """The viewer withheld a PNG. This says nothing about eligibility for input."""


class CastSceneMoved(LayoutUnavailable):
    """Discard the complete observation, including any old target geometry."""


def _frame_failure(previous, current):
    """Only the failure of this read can explain an empty reply on a shared viewer."""
    a,b=previous.get("frame_health"),current.get("frame_health")
    if not isinstance(a,dict) or not isinstance(b,dict):raise LayoutUnavailable
    for record in (a,b):
        if (any(type(record.get(k)) is not int or record[k]<0
                for k in ("version","requests","delivered","retries","recovered","at"))
                or record["version"]!=1 or record["delivered"]>record["requests"]
                or record["at"]>record["requests"] or record["recovered"]>record["retries"]
                or record["retries"]>record["requests"]):raise LayoutUnavailable
    if (b["requests"]!=a["requests"]+1 or b["at"]!=b["requests"]
            or b["delivered"]!=a["delivered"] or type(b.get("failure")) is not str):
        raise LayoutUnavailable
    return b["failure"]


class MeasuredDisplay(Display):
    def gesture(self,op,x,y,*,end=None,ms=0):
        # The OS owns the outside edge of a navigation swipe. Its starting
        # axis is deliberately saturated, outside the viewer's content area.
        if op=="drag" and (x in (0,self.width-1) or y in (0,self.height-1)):
            if y==self.height-1 and end and end[0]==x and end[1]<y:
                # Start HOME from above the physical bottom by travelling
                # towards it in a single stroke. A split corner reset can
                # lose the navigation strip before button-down.
                return Display(self.width,self.height,self.coarse_x,self.coarse_y,26).gesture(
                    op,x,y,end=end,ms=ms)
            return self.precision().gesture(op,x,y,end=end,ms=ms)
        return super().gesture(op,x,y,end=end,ms=ms)


def configured(settings, control):
    return CastPhone(settings,control,Client.configured(settings))


def _component(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-zA-Z][\w.]+/[A-Za-z_.][\w.$]*",value,re.ASCII):
        return None
    return tuple(value.split("/"))


class CastPhone(Android):
    cast_only=True

    def __init__(self, settings, control, client):
        super().__init__(client,control,reconnect=self._resume)
        self._identity=validate(settings)
        if client.pin!=self._identity["cast_pin"]:
            raise DeviceOffline
        self._device=settings["device"].copy()
        self._last=None
        self._touch=None
        self._at=0
        self._board={}
        self._meter=None
        self._scroll_owner=None
        self._last_public=self._handoff_origin=self._handoff_expected=None
        self.public_read=False
        hid_control.attach(self,settings)

    def _send(self,*args,**kwargs):
        raise hid_control.HidUnavailable("cast_no_shell")

    def _read(self, command, *, meta=False):
        try:
            method=self.transport.metadata if meta else self.transport.read
            return method(command,self.control)
        except DeviceOffline:
            self.disconnected=True
            self._last=None
            raise

    def _resume(self,seconds=0):
        end=time.monotonic()+seconds
        while True:
            try:
                self.state(fresh=True)
                self.disconnected=False
                self.hid._session=None
                return
            except DeviceOffline:
                left=end-time.monotonic()
                if left<=0:raise
                self.pause(min(.75,left))

    def pause(self, seconds):
        self._last=None
        return super().pause(seconds)

    def state(self, *, fresh=False):
        self.control.remaining()
        if fresh or self._last is None or time.monotonic()-self._at>.15:
            s=self._read("STATE",meta=True)
            if (any(type(s.get(k)) is not bool for k in ("awake","locked","call","human","decoder","primary"))
                    or any(type(s.get(k)) is not int for k in ("width","height","mask","rotation","ime_top","touch"))
                    or any(type(s.get(k)) is not str for k in ("home","package","activity"))
                    or s["rotation"] not in range(4) or s["mask"] not in range(1,8)
                    or not 240<=s["width"]<=8192 or not 240<=s["height"]<=8192
                    or not -1<=s["ime_top"]<s["height"] or s["touch"]<0):
                raise DeviceOffline
            self._last=s
            self._at=time.monotonic()
            if s["package"]:
                self._last_public=None
                if (s["package"] in APPS[:2] and type(s.get("public_window")) is int and
                        s["public_window"]>=0 and not (s["human"] or s["locked"] or s["call"])):
                    self._last_public=(self._at,self._origin(s,s["package"],s["activity"],s["public_window"]))
        return self._last

    def _origin(self,s,package,activity,window):
        return (package,activity,window,s["touch"],s["width"],s["height"],s["rotation"],self.owner_stamp)

    def note_hid(self,operation,package):
        """Use the existing observation. Do not read the screen after an action."""
        self._handoff_origin=None
        self._handoff_action=operation.name
        seen=self._last_public
        if (seen and seen[1][0]==package and time.monotonic()-seen[0]<=3.5
                and operation.name in ("tap","key","drag") and self.owner_state is not None):
            self._handoff_origin=seen
        self._last_public=None

    def check_owner(self, s):
        if s["call"]:raise PhoneCallActive
        if self.owner_state is not None:
            self.owner_state.guard(self.owner_stamp)
            if s["human"] or self._touch is not None and self._touch!=s["touch"]:
                raise PhoneOwnerActive
            self._touch=s["touch"]
        elif s["human"]:raise PhoneOwnerActive

    def guard_call(self, *, force=False):
        self.check_owner(self.state(fresh=force))

    def power(self):
        s=self.state()
        return screen.Screen(s["awake"], s["locked"], s["call"])

    def size(self):
        s=self.state()
        return s["width"],s["height"]

    def display(self, profile):
        try:
            if profile.get("step")==GUIDED and self.state().get("pointer_meter") is True:
                return MeasuredDisplay.from_profile(profile,*self.size())
            return Display.from_profile(profile,*self.size()).precision()
        except ble.LinkError as exc:
            raise hid_control.HidUnavailable(str(exc)) from exc

    def pointer_sample(self,moved,*,request=False):
        from .hid_cursor import Sample
        if not moved:
            self.guard_call(force=True)
            c=("org.phoneflow.cast.RequestChoice",None) if request else self.foreground()
            if not c or self.state().get("pointer_meter") is not True or not self.power().status=="ready":
                raise ble.LinkError("pointer_unavailable")
            if c[0] in APPS and human_priority.classify(c,c[0],during=True)!="target":
                raise ble.LinkError("foreground_changed")
            meta=self._read("HOVER "+c[0]+" 0",meta=True)
            token=meta.get("id")
            if type(token) is not int or not 0<token<10**15:raise ble.LinkError("pointer_unavailable")
            self._meter=(c,token,self.size())
            return Sample(0,token*2)
        record,self._meter=self._meter,None
        if not record:raise ble.LinkError("pointer_stale")
        c,token,extent=record
        data=self._read(f"HOVER {c[0]} {token}",meta=True)
        self.guard_call(force=True)
        owner=("org.phoneflow.cast.RequestChoice",None) if request else self.foreground()
        if owner!=c or self.size()!=extent:raise ble.LinkError("foreground_changed")
        if type(data.get("id")) is not int or data["id"]!=token:raise ble.LinkError("pointer_stale")
        x,y=data.get("x"),data.get("y")
        if not all(type(v) is int and 0<=v<n for v,n in zip((x,y),extent)):
            raise ble.LinkError("pointer_outside_display")
        self.control.metrics["cast_hover_samples"]+=1
        return Sample(0,token*2+1,x,y)

    def home(self):
        return _component(self.state()["home"])

    def allow(self, package):
        s=self.state()
        if not s["primary"]:raise hid_control.HidUnavailable("cast_profile_ambiguous")
        if package not in APPS or not s["mask"] & (1<<APPS.index(package)):
            raise hid_control.HidUnavailable("cast_app_not_shared")

    def foreground(self):
        s=self.state()
        self.check_owner(s)
        if not s["awake"] or s["locked"]:return None
        if not s["package"] and not s["activity"]:
            # A transient zero-root result is not an instruction to switch
            # apps or reuse the last real foreground. One bounded new read.
            self.pause(.36)
            s=self.state(fresh=True)
            self.check_owner(s)
            if not s["awake"] or s["locked"]:return None
            if s["package"]:self.control.metrics["cast_focus_recovered"]+=1
        app=s["package"]
        c=_component(app+"/"+s["activity"])
        if not c:return None
        if app in APPS:
            self.allow(app)
            if self.owner_package and self.owner_package!=app:raise PhoneOwnerActive
        elif app!=CALIBRATION and c!=self.home():return None
        self._hid_modal_hint=(s.get("dialog_scope")==1 and app in APPS[:2] and
                              (s.get("app_layer") is True or s.get("viewer_layer") is True))
        return c

    def sheet_scope(self,package,base):
        """This proof permits a single image read only, never mouse or keyboard input."""
        s=self.state(fresh=True)
        self.check_owner(s)
        self.allow(package)
        proof=s.get("public_sheet")
        if (package not in APPS[:2] or self.owner_state is None or self.owner_state.was_human()
                or self.owner_package not in (None,package) or not s["awake"] or s["locked"]
                or s["ime_top"] or s["rotation"] or s["package"] or s["activity"]
                or s.get("focus_gap")!="missing_source" or s.get("permission_window")
                or s.get("system_handoff") or s.get("request_return") or s.get("viewer_layer")
                or s.get("app_layer") or not isinstance(proof,dict) or proof.get("app")!=package
                or any(type(proof.get(k)) is not int or proof[k]<0 for k in ("base","front","generation"))
                or type(base) is not int or proof["base"]!=base or proof["front"]==base
                or not isinstance(proof.get("activity"),str) or not proof["activity"]):
            raise ble.LinkError("observe")
        window=(base,proof["front"],proof["generation"])
        if "list_top" in proof or "list_bottom" in proof:
            t,b=proof.get("list_top"),proof.get("list_bottom")
            if (type(s.get("comment_list_scope")) is not int or s["comment_list_scope"]!=1
                    or type(t) is not int or type(b) is not int
                    or not s["height"]//10<=t<b<=s["height"] or b-t<s["height"]//7):
                raise ble.LinkError("observe")
            window+=(t,b)
        return ((package,proof["activity"]),s["touch"],self.owner_stamp,s["width"],s["height"],window)

    def permission_window(self,package,*,fresh=False):
        """Opaque ownership proof only. Never a foreground component or a screenshot grant."""
        s=self.state(fresh=fresh)
        self.check_owner(s)
        if (package not in APPS[:2] or self.owner_state is None or self.owner_package not in (None,package)
                or self.hid.package!=package or type(s.get("dialog_scope")) is not int or s["dialog_scope"]!=1
                or not s["primary"] or not s["mask"] & (1<<APPS.index(package))
                or not s["awake"] or s["locked"] or s["ime_top"] or s["package"] or s["activity"]
                or s.get("app_layer") or s.get("viewer_layer") or s.get("focus_gap")):return None
        w=s.get("permission_window")
        transition="system_handoff" in s
        keys={"app","activity","base","front","generation"}
        if transition:
            if w is not None or type(s.get("handoff_scope")) is not int or s["handoff_scope"]!=1:return None
            w=s["system_handoff"]
            keys.add("kind")
        if (not isinstance(w,dict) or set(w)!=keys
                or w["app"]!=package or not isinstance(w["activity"],str)
                or not _component(package+"/"+w["activity"]) or len(w["activity"])>400
                or any(type(w[k]) is not int or not 0<=w[k]<2**53 for k in ("base","front","generation"))
                or w["front"]==w["base"]):return None
        proof=(package,w["activity"],w["base"],w["front"],w["generation"],s["touch"],
               s["width"],s["height"],s["rotation"],self.owner_stamp)
        if not transition:return proof
        if w["kind"] not in ("request","settings"):return None
        from .hid_progress import digest
        proof=(*proof,w["kind"])
        if self._handoff_expected:
            return proof if digest(proof)==self._handoff_expected else None
        seen=self._handoff_origin
        if (not seen or time.monotonic()-seen[0]>90 or
                seen[1]!=self._origin(s,package,w["activity"],w["base"])):return None
        return proof

    def plain_negative(self,proof):
        """The phone classified the ordinary refusal locally. Never read system UI."""
        if not proof or proof[-1]=="settings":return None
        s=self.state()
        item=s.get("plain_negative")
        if (s.get("choice_status")!="plain" or type(item) is not dict
                or set(item)!={"front","generation","group","bounds"} or item["group"]!="camera"
                or any(type(item[k]) is not int or item[k]!=proof[i] for k,i in (("front",3),("generation",4)))
                or s.get("pointer_meter") is not True):return None
        rect=item["bounds"]
        if type(rect) is not list or len(rect)!=4 or any(type(x) is not int for x in rect):return None
        l,t,r,b=rect
        w,h=proof[6:8]
        if not (0<=l<r<=w and 0<=t<b<=h and r-l>=w//9 and max(48,h//35)<=b-t<=h//4):return None
        return tuple(rect)

    def request_notice(self,package,receipt,*,fresh=False):
        """One prior camera window, a different focused app window, no general read grant."""
        from .hid_progress import digest
        s=self.state(fresh=fresh)
        self.check_owner(s)
        item=s.get("request_return")
        if (type(s.get("request_return_scope")) is not int or s["request_return_scope"]!=1
                or type(item) is not dict or set(item)!={"source","current","change","notice"}
                or item["notice"]!="camera_disabled" or package not in APPS[:2]
                or self.owner_state is None or self.owner_package not in (None,package)
                or self.hid.package!=package or not s["primary"] or not s["mask"] & (1<<APPS.index(package))
                or not s["awake"] or s["locked"] or s["ime_top"] or s["rotation"]!=0
                or any(k in s for k in ("system_handoff","permission_window","plain_negative"))
                or s.get("app_layer") or s.get("viewer_layer")):return None
        if s["package"] or s["activity"]:
            c=_component(s["package"]+"/"+s["activity"])
            if (not c or c[0]!=package or s.get("focus_gap") or
                    human_priority.classify(c,package,during=True)!="target"):return None
        elif s.get("focus_gap")!="missing_source":return None
        w=item["source"]
        fields={"app","activity","base","front","generation"}
        if (type(w) is not dict or set(w) not in (fields,fields|{"kind"})
                or w.get("kind","request")!="request" or w["app"]!=package
                or not isinstance(w["activity"],str) or not _component(package+"/"+w["activity"])
                or any(type(n) is not int or not 0<=n<2**53 for n in
                       (w["front"],w["base"],w["generation"],item["current"],item["change"]))
                or w["front"] in (item["current"],w["base"])):return None
        source=(package,w["activity"],w["base"],w["front"],w["generation"],s["touch"],
                s["width"],s["height"],s["rotation"],self.owner_stamp)
        if "kind" in w:source+=("request",)
        if digest(source)!=receipt:return None
        return (receipt,item["current"],item["change"],s["activity"])

    def require_focus(self,package,*,activity=None):
        c=self.foreground()
        if not c or c[0]!=package or activity and activity not in c[1]:
            raise LayoutUnavailable
        if package in APPS:
            if human_priority.classify(c,package,during=True)!="target":raise PhoneOwnerActive
            self.hid.target(package)

    def focused_component(self,package):
        self.require_focus(package)
        s=self.state()
        if not s["primary"] or s["package"]!=package:raise LayoutUnavailable
        return b"0",s["activity"].encode("ascii")

    def keyboard_visible(self):
        return self.state()["ime_top"]!=0

    def ime_top(self):
        top=self.state()["ime_top"]
        return top if top>0 else None

    def renew_window(self,app):
        # Some OEMs keep the old AccessibilityNodeInfo descendants after
        # scrolling. A short window transition invalidates that cache before
        # the next content read. No extra TREE, screenshot or pointer input.
        if (app not in APPS[:2] or self.state().get("pointer_meter") is not True
                or self.keyboard_visible() or self._meter is not None):return
        self.require_focus(app)
        token=self._read("HOVER "+app+" 0",meta=True).get("id")
        if type(token) is not int or not 0<token<10**15:raise LayoutUnavailable
        try:self.pause(.18)
        finally:self._read(f"HOVER {app} {token}",meta=True)
        self.pause(.12)
        self.require_focus(app)
        self.control.metrics["cast_window_refreshes"]+=1

    def layout(self,*,timeout=None):
        if self.state()["locked"]:return self.lock_layout()
        c=self.foreground()
        if not c:raise LayoutUnavailable
        app=c[0]
        expected=getattr(self,"_social_snapshot_package",None)
        if expected and app!=expected:raise LayoutUnavailable
        if app in APPS and self.hid.package and self.hid.package!=app:
            raise LayoutUnavailable
        self.require_focus(app)
        if self._scroll_owner==app:
            self.renew_window(app)
            self._scroll_owner=None
        data=self._read("TREE "+app)
        self.control.metrics["layout_reads"]+=1
        if b"<!" in data:raise LayoutUnavailable
        tree=self._layout_tree(data)
        nodes=list(tree.iter("node"))
        if not nodes or len(nodes)>2400 or any(n.get("package")!=app or n.get("password")=="true" for n in nodes):
            raise LayoutUnavailable
        if app!=CALIBRATION:
            # Launchers, video pagers and comment lists can expose neighbouring
            # pages even with clipped or inverted bounds. Validate the whole
            # response first, then remove those hidden subtrees for all apps.
            hidden=False
            for parent in tree.iter():
                for child in list(parent):
                    if child.get("visible-to-user")=="false":
                        parent.remove(child)
                        hidden=True
            if hidden:self.control.metrics["cast_hidden_pruned"]+=1
            if tree.find("node") is None:raise LayoutUnavailable
        if self.public_read and app in APPS[:2]:
            # Consume only this business read. Never probe the phone for a
            # dialog between ordinary steps.
            from .ble_observation import dialog_boxes,covering_sheets
            d=SimpleNamespace(width=self._last["width"],height=self._last["height"])
            if (self._hid_modal_hint or next(dialog_boxes(tree,app,d),None)
                    or next(covering_sheets(tree,app,d),None)):
                raise hid_control.DialogInterrupted(tree)
        return tree

    def social_layout(self,package):
        if package not in APPS[:2]:raise LayoutUnavailable
        self.require_focus(package)
        return self.layout()

    def _recover_frame(self,package,before,owner):
        # Legacy viewers do not distinguish why they withheld a frame.
        if "frame_health" not in before:raise EmptyCastFrame
        current=self.state(fresh=True)
        self.check_owner(current)
        reason=_frame_failure(before,current)
        if reason in ("WAIT","NO_IMAGE"):raise EmptyCastFrame
        if (reason not in ("NO_ROOT","CHANGE","WINDOW_ID") or package not in APPS[:2]
                or self._meter is not None or self.owner_state is None
                or before["frame_health"]["retries"]!=current["frame_health"]["retries"]):
            raise LayoutUnavailable

        # Android may publish the Activity just before its public window ID.
        # A known ID cannot change. A missing one must resolve before retry.
        def same(s,window,*,initial=False):
            self.check_owner(s)
            actual=s.get("public_window")
            if (owner!=self.owner_stamp or self.owner_package not in (None,package)
                    or type(actual) is not int or actual<0
                    or window is not None and (type(window) is not int or window<0)
                    or not s["primary"] or s["package"]!=package or not s["activity"]
                    or not s["awake"] or s["locked"] or s["ime_top"]
                    or any(s.get(k) or before.get(k) for k in ("app_layer","viewer_layer",
                           "system_handoff","permission_window","public_sheet","request_return","focus_gap"))
                    or any(s[k]!=before[k] for k in ("package","mask","touch","primary",
                           "awake","locked","ime_top","rotation","width","height"))):
                raise LayoutUnavailable
            if (window is not None and window!=actual or s["activity"]!=before["activity"]
                    or reason=="WINDOW_ID"):
                if initial:raise CastSceneMoved
                raise LayoutUnavailable
            return actual

        window=same(current,before.get("public_window"),initial=True)
        self.control.metrics["cast_frame_"+reason.lower()]+=1
        if reason=="NO_ROOT":
            # A stale AccessibilityWindowInfo survives idle time on some
            # phones. The focusless meter invalidates it without HID input.
            if current.get("pointer_meter") is not True:raise LayoutUnavailable
            self.renew_window(package)
        else:
            self.pause(.12)
        fresh=self.state(fresh=True)
        same(fresh,window)
        if fresh.get("frame_health")!=current["frame_health"]:raise LayoutUnavailable
        data=self._read("PNG "+package)
        if not data:raise LayoutUnavailable
        same(self.state(fresh=True),window)
        return data

    def capture(self,package,*,activity=None):
        self.allow(package)
        self.require_focus(package,activity=activity)
        size=self.size()
        before,owner=self._last,self.owner_stamp
        data=self._read("PNG "+package)
        retry=data==b""
        if retry:data=self._recover_frame(package,before,owner)
        if (not data.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR") or len(data)<33 or
                struct.unpack(">II",data[16:24])!=size):
            raise LayoutUnavailable
        self.control.metrics["screenshots"]+=1
        if retry:self.control.metrics["cast_frame_recovered"]+=1
        return data

    def lock_layout(self):
        # Never receive lock-screen text, notification content or an image.
        self.guard_call(force=True)
        if not self.power().locked:raise LayoutUnavailable
        try:item=self.transport.metadata("LOCK",self.control)
        except DeviceOffline:
            # A protected/missing challenge is never permission to type.
            raise LayoutUnavailable from None
        tree=ElementTree.Element("hierarchy")
        known={"keyguard_root_view","keyguard_status_view","keyguard_bottom_area",
               "pinEntry","pin_entry","keyguard_pin_view","keyguard_pin_entry"}
        ids=item.get("ids")
        if type(ids) is not list or any(type(k) is not str or k not in known for k in ids):
            raise LayoutUnavailable
        for k in ids:
            n=ElementTree.SubElement(tree,"node",{"package":"com.android.systemui","resource-id":k})
            if k in {"pinEntry","pin_entry","keyguard_pin_entry"}:
                if item.get("entry") not in ("empty","filled"):raise LayoutUnavailable
                n.attrib.update(focused="true",enabled="true",password="true",
                                text="*" if item["entry"]=="filled" else "")
        return tree

    def verify_phone(self,link):
        if scope(self._device,link)!=self._identity or self.transport.pin!=self._identity["cast_pin"]:
            raise ble.LinkError("wrong_phone")
        self.guard_call()

    def board(self, address):
        info=self._read("BOARD "+address,meta=True)
        if any(type(info.get(k)) is not bool for k in ("bonded","keys","mouse")):
            raise ble.LinkError("input_identity_missing")
        self._board=info
        return info

    def composite(self,extra=()):
        return all(self._board.get(k) is True for k in ("bonded","mouse","keys",*extra))

    def bind_radio(self,wire,current,board,result):
        self.verify_phone(self.hid.link)
        if current["v"]!=3 or board!=self._identity["board_sha256"] or getattr(wire,"tag",None)!=self._identity["peer"]:
            raise ble.LinkError("wrong_board")
        def bonded(addr):
            return self.board(addr)["bonded"]
        def restored(addr):
            return bonded(addr) and self.composite()
        state,session=ble.connect(wire,current,board,bonded=bonded,pause=self.pause,restored=restored,
                                  guard=lambda:hid_control.guard(self),peer_tag=lambda:self._identity["peer"])
        if not restored(ble.address(state)):
            self.pause(.55)
            if not restored(ble.address(state)):raise ble.LinkError("input_identity_missing")
        if not current["window"]:result["auto_resumed"]=True
        if state.get("cached"):result["restored_hid"]=True
        return state,session,()
