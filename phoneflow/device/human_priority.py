"""M51 physical activity arbitration; never retain coordinates, keys or screen content."""
import os
import re
import sqlite3
import subprocess
import time
from contextlib import contextmanager, closing
from threading import Event, Thread
from pathlib import Path

from .queue import Foreground
from .commands import CommandError, PhoneOwnerActive, PhoneOwnerObserve, Process
from . import screen

SHORT=4.0
WINDOW=8.0
LONG=30.0
TOUCH_QUERY="getevent -lp 2>/dev/null | grep -E 'add device|BTN_TOUCH|ABS_MT_POSITION_X|ABS_MT_POSITION_Y'"
FOCUS_QUERY="dumpsys window | grep -m2 'mCurrentFocus='"
LAUNCHERS={"com.android.launcher","com.android.launcher2","com.android.launcher3","cn.nubia.launcher","com.zte.launcher","com.huawei.android.launcher","com.miui.home","com.google.android.apps.nexuslauncher"}
# Verified default HOME component on the physical ZTE NX736J (Android 15).
# Keep the exception component-exact: an OEM launcher settings/editor is not
# evidence that the user has given the foreground back to the agent.
OEM_HOME_COMPONENTS={("com.zte.mifavor.launcher","com.android.launcher3.uioverrides.QuickstepLauncher")}
APPS={"wechat":"com.tencent.mm","douyin":"com.ss.android.ugc.aweme","xhs":"com.xingin.xhs"}
# Only the known native chooser launched by our own WeChat operation is allowed
# by the adapter; it is not an idle-screen admission signal.
CHOOSERS={"com.zte.cn.doubleapp"}


class State:
    """One per physical lock key. SQLite only stores times and a reason code."""
    def __init__(self,key,directory=None,clock=time.time):
        self.path=Foreground("human-priority/"+key,directory).path
        self.clock=clock
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS activity (id INTEGER PRIMARY KEY, down REAL NOT NULL, last REAL NOT NULL, until REAL NOT NULL, mode TEXT NOT NULL, generation INTEGER NOT NULL DEFAULT 0)")
            if "generation" not in {r[1] for r in db.execute("PRAGMA table_info(activity)")}:
                db.execute("ALTER TABLE activity ADD COLUMN generation INTEGER NOT NULL DEFAULT 0")
            db.execute("INSERT OR IGNORE INTO activity(id,down,last,until,mode) VALUES(1,0,0,0,'clear')")

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path,timeout=2)) as db,db:
            yield db

    def event(self,kind):
        now=self.clock()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            down,last,until,mode=db.execute("SELECT down,last,until,mode FROM activity").fetchone()
            if kind=="down":
                if down:return
                repeated=0<=now-last<=WINDOW and last>0
                mode="human" if repeated or (mode=="human" and now<until) else "observe"
                down=last=now
                until=max(until,now+(LONG if mode=="human" else SHORT))
            elif kind=="up":
                if not down:return
                if now-down>=2 or mode=="human":
                    mode="human";until=max(until,now+LONG)
                else:until=max(until,now+SHORT)
                last=now;down=0
            elif kind=="lost":
                # Loss of a live contact stream must never be mistaken for UP.
                if not down:return
                down=0;last=now;until=max(until,now+LONG);mode="human"
            else:raise ValueError("Unknown activity event")
            db.execute("UPDATE activity SET down=?,last=?,until=?,mode=?,generation=generation+1 WHERE id=1",(down,last,until,mode))

    def pause_foreground(self):
        # Keep the state visible between polls. It can clear after the user
        # returns to a safe screen, not merely because another scan is due.
        now=self.clock()
        with self.db() as db:
            db.execute("UPDATE activity SET last=?,until=max(until,?),mode='human',generation=generation+1 WHERE id=1",(now,now+LONG))

    def observe_foreground(self):
        now=self.clock()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            down,last,until,mode=db.execute("SELECT down,last,until,mode FROM activity").fetchone()
            repeated=mode=="observe" and 0<=now-last<=WINDOW and last>0
            mode="human" if repeated or mode=="human" and until>now else "observe"
            db.execute("UPDATE activity SET last=?,until=max(until,?),mode=?,generation=generation+1 WHERE id=1",
                       (now,now+(LONG if mode=="human" else SHORT),mode))

    def view(self):
        now=self.clock()
        with self.db() as db:
            down,last,until,mode=db.execute("SELECT down,last,until,mode FROM activity").fetchone()
        if down:return "human" if mode=="human" or now-down>=2 else "observe"
        if until>now:return mode
        return "clear"

    def was_human(self):
        with self.db() as db:return db.execute("SELECT mode FROM activity").fetchone()[0]=="human"

    def confirm_handoff(self):
        # The observation interval is only a minimum. Clear a historical human
        # state only after the caller has independently confirmed a safe scene.
        with self.db() as db:
            db.execute("UPDATE activity SET mode='clear' WHERE down=0 AND until<=?",(self.clock(),))
        self.guard()

    def stamp(self):
        with self.db() as db:return db.execute("SELECT generation FROM activity").fetchone()[0]

    def guard(self,since=None):
        try:
            now=self.clock()
            with self.db() as db:
                down,last,until,mode,generation=db.execute("SELECT down,last,until,mode,generation FROM activity").fetchone()
        except (sqlite3.Error,OSError):raise PhoneOwnerObserve from None
        if down or until>now:
            if mode=="human" or down and now-down>=2:raise PhoneOwnerActive
            raise PhoneOwnerObserve
        # A paused model may outlive the cooldown. The original task lease
        # never regains authority merely because the timer expired.
        if since is not None and generation!=since:
            raise PhoneOwnerObserve if mode=="observe" else PhoneOwnerActive


def touch_node(raw):
    """Select one touch screen, not a keyboard, fingerprint or other input."""
    parts=re.split(rb"(?m)^add device \d+: (/dev/input/event\d+)\s*$",raw)
    candidates=[parts[i].decode("ascii") for i in range(1,len(parts),2)
                if all(x in parts[i+1] for x in (b"BTN_TOUCH",b"ABS_MT_POSITION_X",b"ABS_MT_POSITION_Y"))]
    return candidates[0] if len(candidates)==1 else None


def focus(raw):
    rows=[line for line in raw.splitlines() if b"mCurrentFocus=" in line]
    if len(rows)!=1:return None
    m=re.search(rb"\bu\d+\s+([A-Za-z0-9_.]+)/([A-Za-z0-9_.$]+)(?:\s|\})",rows[0])
    return tuple(x.decode("ascii") for x in m.groups()) if m else None


def classify(component,package,*,during=False):
    if not component:return "unknown"
    app,activity=component
    lowered=activity.lower()
    if any(x in lowered for x in ("camera","recordvideo","videorecord","cameracapture")):return "human"
    if app==package:
        if not during and app==APPS["wechat"] and not activity.endswith(("LauncherUI","ChattingUI","FTSMainUI")):
            return "human"
        return "target"
    if app in LAUNCHERS or component in OEM_HOME_COMPONENTS:return "launcher"
    if during and app in CHOOSERS:return "chooser"
    return "human"


def launcher_surface(phone,component):
    """An OEM HOME is admitted only on its exact resolved activity."""
    if not component:return False
    if component in OEM_HOME_COMPONENTS:return True
    if component[0] in APPS.values() or component[0] in CHOOSERS:return False
    if getattr(phone,"_hid_modal_hint",False) or re.search(
            r"camera|payment|wallet|login|password|settings|editor|permission",component[1],re.I):
        return False
    from .hid_launcher import canonical,home
    return canonical(component)==home(phone)


def foreground_guard(phone,state,package,*,admit=False):
    state.guard()
    # Only read the foreground component, not the contents of an unrelated app.
    from .hid_control import controller
    if controller(phone) is not None:
        from .ble_observation import foreground
        component=foreground(phone)
    else:
        raw=phone.shell("sh","-c",FOCUS_QUERY)
        component=focus(raw)
        if component is None:
            from .foreground_focus import ambiguous_virtual_focus
            verified=ambiguous_virtual_focus(phone,raw)
            if verified is not None:component=tuple(x.decode("ascii") for x in verified[1:])
    result=classify(component,package,during=not admit)
    if (result=="human" and controller(phone) and component and component[0]!=package
            and launcher_surface(phone,component)):
        result="launcher"
    if result=="unknown":
        state.observe_foreground();state.guard()
    if result not in ("target","launcher","chooser"):
        state.pause_foreground()
        raise PhoneOwnerActive
    # Existing keyboards are strong evidence at initial admission only.
    # During our own task an editor can be deliberately opened by the adapter.
    if admit:
        if result=="target" and (phone.keyboard_visible() is not False or
                state.was_human() and not component[1].endswith("LauncherUI")):
            # A person may be reading a static chat with no recent touch.
            # After human use, require return to the list/home or normal lock.
            state.pause_foreground()
            raise PhoneOwnerActive
        state.confirm_handoff()


def initial_touch_guard(phone,state,*,native=None):
    state.guard()
    if getattr(phone,"cast_only",False) is True:
        return phone.guard_call()
    # No workflow gesture should be in flight when acquiring the phone.
    # The aggregate bit catches a held finger if evdev started mid-contact.
    try:
        if native is None:
            native=phone.shell("sh","-c","dumpsys input | grep -m1 'TouchStates:'")
        if b"TouchStates:" in native and b"<no displays touched>" not in native:
            state.pause_foreground();raise PhoneOwnerActive
    except CommandError:
        pass
    state.guard()


def admission(phone,state,package):
    state.guard()
    power=screen.read_screen(phone)
    initial_touch_guard(phone,state)
    if power.status=="ready":foreground_guard(phone,state,package,admit=True)
    elif power.obstructed:
        state.observe_foreground();state.guard()
    else:state.confirm_handoff()
    if hasattr(phone,"owner_first"):phone.owner_first=False
    # Normal keyguard/sleep is eligible for the existing ordinary unlock flow.
    return power


def transport_prefix(phone):
    from .adb_observation import bound
    if os.environ.get("PHONEFLOW_CAST_ONLY")=="1":
        return None
    tr=phone.transport
    if not isinstance(tr,Process):tr=getattr(tr,"transport",None)
    # Only the native process transport can open a parallel evdev stream;
    # fixture/intercepted transports deliberately have no OS side effects.
    run=getattr(tr,"run",None)
    if (isinstance(tr,Process) and bound(tr.prefix)
            and getattr(getattr(run,"__func__",None),"__module__",None)==Process.__module__):
        return tr.prefix
    return None


class Observer:
    """Read physical touchscreen contact boundaries only, filtered ON Android.

    ADB injected taps do not traverse Linux evdev. No arbitrary key codes, raw
    positions or text enter the host. On unsupported devices fall back to
    foreground and editor observations; timestamps are never proof of idleness.
    """
    def __init__(self,key,phone_factory,*,directory=None,stop=None,state=None):
        self.key=key;self.factory=phone_factory;self.directory=directory
        self.state=state or State(key,directory);self.stop=stop or Event()
        self.ready=Event();self.thread=None

    def start(self):
        self.thread=Thread(target=self.run,name="phone-owner-observer",daemon=True)
        self.thread.start()
        return self

    def close(self):
        self.stop.set()
        if self.thread:self.thread.join(timeout=2)

    def run(self):
        lease=Foreground("human-observer/"+self.key,self.directory)
        p=None
        try:
            if not lease.try_acquire():return  # existing observer shares State
            if self.stop.is_set():return
            self.state.event("lost")
            phone=self.factory()
            if isinstance(phone.transport,Process) and not transport_prefix(phone):return
            node=touch_node(phone.shell("sh","-c",TOUCH_QUERY))
            prefix=transport_prefix(phone)
            if not node or not prefix or self.stop.is_set():return
            # No coordinates or key values leave the phone. The command is
            # fixed apart from a strictly parsed device-node path.
            command=("timeout 120 getevent -l "+node+" 2>/dev/null | "
                     "while IFS= read -r line; do case \"$line\" in "
                     "*BTN_TOUCH*DOWN*) echo D;; *BTN_TOUCH*UP*) echo U;; esac; done")
            p=subprocess.Popen([*prefix,"shell","-T",command],stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            def consume():
                for line in p.stdout:
                    if self.stop.is_set():break
                    if line.strip() in (b"D",b"U"):
                        try:self.state.event("down" if line.strip()==b"D" else "up")
                        except (sqlite3.Error,OSError):break
            reader=Thread(target=consume,daemon=True);reader.start()
            self.ready.set()
            while not self.stop.wait(.15) and p.poll() is None and reader.is_alive():pass
        except Exception:
            # Discovery is optional. A failed or unsupported observer must
            # not crash the device worker or imply the handset is idle.
            pass
        finally:
            if p is not None:
                if p.poll() is None:p.terminate()
                try:p.wait(timeout=1)
                except subprocess.TimeoutExpired:p.kill();p.wait()
                try:reader.join(timeout=.5)
                except UnboundLocalError:pass
                try:self.state.event("lost")
                except (sqlite3.Error,OSError):pass
            self.ready.set()
            lease.release()


@contextmanager
def observe(phone,key,*,package=None,background=False):
    """Attach an owner guard to the shared Android path for this task."""
    # Synthetic transports and fixtures must never spawn OS observation.
    from .android import Android
    if isinstance(phone,Android) and getattr(phone,"cast_only",False) is True:
        if phone.owner_state is not None:
            yield phone.owner_state
            return
        try:state=State(key)
        except (sqlite3.Error,OSError):raise PhoneOwnerObserve from None
        phone.owner_state=state
        phone.owner_stamp=state.stamp()
        phone.owner_first=True
        phone.owner_package=package if background else None
        phone._touch=None
        try:yield state
        finally:
            phone.owner_state=phone.owner_package=phone.owner_stamp=phone._touch=None
            phone.owner_first=False
        return
    if not isinstance(phone,Android) or not isinstance(phone.transport,Process) and not hasattr(phone.transport,"usb_serial"):
        yield None;return
    if isinstance(phone.transport,Process) and not transport_prefix(phone):
        yield None;return
    if getattr(phone,"owner_state",None) is not None:
        yield phone.owner_state;return
    try:state=State(key)
    except (sqlite3.Error,OSError):raise PhoneOwnerObserve from None
    # Give discovery its own time budget; never race the task's transport,
    # including SerialBoundTcp's lazy binding.
    import copy
    probe=copy.copy(phone)
    if not isinstance(phone.transport,Process):
        probe.transport=copy.copy(phone.transport)
        probe.transport.transport=None
    from .commands import Control
    probe.control=Control(run_timeout=6,call_timeout=4)
    observer=Observer(key,lambda:probe,state=state).start()
    observer.ready.wait(.8)
    phone.owner_state=state
    phone.owner_stamp=state.stamp()
    phone.owner_first=True
    phone.owner_package=package if background else None
    try:yield state
    finally:
        if getattr(phone,"_hid_reader",None) is not None:
            phone._hid_reader.close()
            phone._hid_reader=None
        phone.owner_state=None;phone.owner_package=None;phone.owner_first=False;phone.owner_stamp=None
        observer.close()


class PlanObservers:
    """Observe only physical phones with an enabled finite WeChat plan."""
    def __init__(self):
        self.items={}
        self.attempted={}

    def sync(self,sch,plans):
        wanted={}
        for plan in plans:
            if not plan.get("enabled") or plan.get("kind") not in {"wechat","mobile_agent","public_review"}:continue
            try:
                spec=sch.spec(plan["id"])
                # A stale plan may not observe a replacement phone.
                if spec.get("kind")=="public_review":
                    from ..assistant.public_plan import unchanged
                    from .. import live
                    unchanged(sch.work,spec)
                    settings,serial,service=live.binding(Path(spec["config"]),spec["device"])
                    if settings["_binding"]!=spec["binding"] or settings["_lock_key"]!=spec["physical_key"]:continue
                elif spec.get("kind")=="mobile_agent":
                    from ..assistant import mobile_agent
                    from .. import live
                    frozen=mobile_agent.unchanged(sch.work,spec)
                    settings,serial,service=live.binding(Path(spec["config"]),spec["device"])
                    if settings["_binding"]!=frozen["binding"] or settings["_lock_key"]!=frozen["physical_key"]:continue
                else:
                    if not spec.get("customer_service"):continue
                    from ..assistant import wechat_watch
                    settings,serial,service=wechat_watch.unchanged(sch.work,spec)
                if settings.get("device",{}).get("driver")=="adb" and os.environ.get("PHONEFLOW_CAST_ONLY")!="1":
                    wanted[settings["_lock_key"]]=(settings,serial,service)
            except (OSError,KeyError,ValueError,RuntimeError):continue
            except Exception:continue
        for key in list(self.items):
            if key not in wanted:
                self.items.pop(key).close();self.attempted.pop(key,None)
        now=time.monotonic()
        for key,(settings,serial,service) in wanted.items():
            current=self.items.get(key)
            if current and current.thread.is_alive():continue
            if now-self.attempted.get(key,-100)<15:continue
            self.attempted[key]=now
            def factory(s=settings,r=serial,v=service):
                return screen.connected_phone(s,r,v,timeout=6)
            try:self.items[key]=Observer(key,factory).start()
            except (OSError,sqlite3.Error):continue  # only this phone is affected

    def close(self):
        for item in self.items.values():item.close()
        self.items.clear()


def current_state(key):
    path=Foreground("human-priority/"+key).path
    if not path.is_file():return "clear"
    try:
        with closing(sqlite3.connect(path,timeout=.2)) as db:
            down,last,until,mode=db.execute("SELECT down,last,until,mode FROM activity").fetchone()
        now=time.time()
        if down:return "human" if mode=="human" or now-down>=2 else "observe"
        return mode if until>now else "clear"
    except (sqlite3.Error,OSError,TypeError):return "human"
