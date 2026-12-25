"""Single device-scoped source of persona and knowledge settings."""
from pathlib import Path
import json
import sqlite3
from . import records, knowledge
from ..storage import timestamp

class ConfigurationError(LookupError):
    pass

def identity(settings):
    binding=settings.get("_binding",{})
    value=binding.get("device_id")
    if binding.get("stable") is not True or not isinstance(value,str) or not value:
        raise ConfigurationError("请先配置已识别的实体手机")
    return value

def scopes(work):
    with knowledge.database(work) as db:
        return [r[0] for r in db.execute("SELECT DISTINCT scope FROM documents ORDER BY scope")]

def _old_scope(work,settings):
    # Read only existing explicit persisted plans; never infer from alias/IP.
    path=Path(work)/".local"/"assistant-plans.sqlite3"
    if not path.is_file():return None
    ids=set()
    try:
        from ..adapters import wechat_inbox as wx
        source=settings.get("apps",{}).get("wechat",{})
        device=wx.identity(settings["_binding"],source)
        from contextlib import closing
        with closing(sqlite3.connect(path,timeout=3)) as db:
            for row in db.execute("SELECT spec FROM plans"):
                spec=json.loads(row[0])
                if spec.get("kind")=="wechat" and spec.get("identity")==device and spec.get("knowledge_scope"):
                    ids.add(spec["knowledge_scope"])
    except (sqlite3.Error,ValueError,TypeError,KeyError):return None
    return next(iter(ids)) if len(ids)==1 and next(iter(ids)) in scopes(work) else None

def profile_by_name(work,name=None):
    """Legacy offline/non-device profile lookup; physical tasks use resolve."""
    values=records.preferences(work,"profiles",{})["profiles"]
    selected=next((p for p in values if p["name"]==name),None) if name is not None else next((p for p in values if p["default"]),None)
    if name is not None and selected is None:raise ConfigurationError("所选手机的人设已不存在，请重新配置。")
    if name is None and selected is None and len(values)==1:selected=values[0]
    if name is None and selected is None and len(values)>1:raise ConfigurationError("有多个人设且未选择默认人设，请在手机设置中选择。")
    return {k:v for k,v in (selected or {}).items() if k not in {"memory","revision"}}

def _view(db,row):
    name=row["profile_name"]
    p=records.profile(db,name) if name is not None else {}
    return {"device_id":row["device_id"],"profile_name":name,"knowledge_scope":row["knowledge_scope"],"revision":row["revision"],
            "profile_revision":p.get("revision",0),"profile":{k:v for k,v in p.items() if k not in {"memory","revision"}}}

def _legacy_name(db,settings):
    name=settings.get("device",{}).get("reply_profile")
    if name is not None:
        try:records.profile(db,name)
        except LookupError:raise ConfigurationError("所选手机的人设已不存在，请重新配置。") from None
        return name
    name=records.default_name(db)
    if name is not None:return name
    names=[r[0] for r in db.execute("SELECT name FROM profiles")]
    if len(names)>1:raise ConfigurationError("有多个可用人设，请为这台手机选择一个。")
    return names[0] if names else None

def resolve(work,settings):
    device=identity(settings)
    with records.database(work) as db:
        row=db.execute("SELECT * FROM device_ai_bindings WHERE device_id=?",(device,)).fetchone()
        if row:return _view(db,row)
    scope=_old_scope(work,settings)
    with records.database(work,write=True) as db:
        row=db.execute("SELECT * FROM device_ai_bindings WHERE device_id=?",(device,)).fetchone()
        if not row:
            name=_legacy_name(db,settings)
            db.execute("INSERT INTO device_ai_bindings VALUES(?,?,?,?,?)",(device,name,scope,1,timestamp()))
            row=db.execute("SELECT * FROM device_ai_bindings WHERE device_id=?",(device,)).fetchone()
        return _view(db,row)

def bind(work,settings,*,profile_name,knowledge_scope,expected_revision):
    device=identity(settings)
    if profile_name is not None:profile_name=records.text(profile_name,80)
    if knowledge_scope is not None:
        knowledge_scope=records.text(knowledge_scope,80)
        if knowledge_scope not in scopes(work):raise ValueError("请选择已存在的业务资料范围")
    records.number(expected_revision,2**31,0)
    with records.database(work,write=True) as db:
        if profile_name is not None:records.profile(db,profile_name)
        row=db.execute("SELECT * FROM device_ai_bindings WHERE device_id=?",(device,)).fetchone()
        revision=row["revision"] if row else 0
        if revision!=expected_revision:raise records.StaleRevision("手机 AI 设置已变化")
        if not row or (row["profile_name"],row["knowledge_scope"])!=(profile_name,knowledge_scope):
            db.execute("INSERT INTO device_ai_bindings VALUES(?,?,?,?,?) ON CONFLICT(device_id) DO UPDATE SET profile_name=excluded.profile_name,knowledge_scope=excluded.knowledge_scope,revision=excluded.revision,updated=excluded.updated",(device,profile_name,knowledge_scope,revision+1,timestamp()))
        return _view(db,db.execute("SELECT * FROM device_ai_bindings WHERE device_id=?",(device,)).fetchone())

def resolve_source(work,source):
    """Only newly captured, stable source metadata can seed a device binding."""
    if source.get("mode")!="adb" or not source.get("device_identity") or "source_reply_profile" not in source:return
    device=source["device_identity"]
    with records.database(work,write=True) as db:
        if db.execute("SELECT 1 FROM device_ai_bindings WHERE device_id=?",(device,)).fetchone():return
        name=_legacy_name(db,{"device":{"reply_profile":source["source_reply_profile"]}})
        # The old report does not prove a current private business scope; leave it unset.
        db.execute("INSERT INTO device_ai_bindings VALUES(?,?,?,?,?)",(device,name,None,1,timestamp()))

def matches(work,settings,snapshot):
    return resolve(work,settings)==snapshot

def for_alias(app,alias):
    from .. import live
    opts=app.access.binding(alias)
    settings,_,_=live.binding(opts["config"],alias)
    return resolve(app.work,settings)

def request_profile(snapshot):
    return snapshot["profile"]

def scope_for(snapshot,legacy=None):
    if legacy is not None and legacy!=snapshot["knowledge_scope"]:
        raise ValueError("请在 AI 设置中统一配置本手机业务资料")
    return snapshot["knowledge_scope"]


def token(snapshot):
    return {k:snapshot[k] for k in ("device_id","profile_name","knowledge_scope","revision","profile_revision")}

def from_database(db,device):
    if not device:return None
    row=db.execute("SELECT * FROM device_ai_bindings WHERE device_id=?",(device,)).fetchone()
    return _view(db,row) if row else None

def token_valid(work,value):
    if value is None:return True
    if not isinstance(value,dict) or not isinstance(value.get("device_id"),str):return False
    try:
        with records.database(work) as db:
            current=from_database(db,value["device_id"])
            return current is not None and token(current)==value
    except (ValueError,LookupError):return False

def validate_for_alias(app,alias,value):
    return value is None or value==token(for_alias(app,alias))

def display(app,alias):
    """Only the selected phone's usable persona, not other devices' profiles."""
    try:
        b=for_alias(app,alias)
        return {"profile":b["profile"],"knowledge_scope":b["knowledge_scope"],
                "ai_binding":token(b),"profiles":{"profiles":[{**b["profile"],"default":True}] if b["profile"] else []}}
    except (LookupError,ValueError):
        return {"profile":{},"knowledge_scope":None,"ai_binding":None,"profiles":{"profiles":[]}}

def pause_legacy_plans(work):
    """Old automatically enabled plans never silently inherit a new persona."""
    path=Path(work)/".local"/"assistant-plans.sqlite3"
    if not path.is_file():return 0
    from .scheduler import database
    with database(work,True) as db:
        count=0
        for row in db.execute("SELECT id,spec FROM plans WHERE enabled=1").fetchall():
            spec=json.loads(row["spec"])
            if spec.get("kind")=="wechat" and not spec.get("reply_binding"):
                count+=db.execute("UPDATE plans SET enabled=0,epoch=epoch+1,due=NULL,state='paused' WHERE id=? AND enabled=1",(row["id"],)).rowcount
        return count
