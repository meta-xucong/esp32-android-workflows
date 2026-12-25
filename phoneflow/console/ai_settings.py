"""One local settings route; no phone actions or model requests."""
from .. import live
from ..assistant import records,reply_context,model,knowledge
from .catalog import RequestError

def settings(app,alias):
    config=app.access.binding(alias)["config"]
    verified,_,_=live.binding(config,alias)
    return verified

def view(app,query):
    alias=query.get("device")
    verified=settings(app,alias)
    try:
        value=reply_context.resolve(app.work,verified)
        binding={k:v for k,v in value.items() if k not in {"profile","profile_revision","device_id"}}
        binding["state"]="ready"
    except LookupError:
        binding={"state":"unconfigured","revision":0,"profile_name":None,"knowledge_scope":None}
    return {"device":alias,"label":app.device_labels[alias],"binding":binding,
            "profiles":records.preferences(app.work,"profiles",{})["profiles"],
            "scopes":reply_context.scopes(app.work),"model":model.status(app.work)}

def change(app,body):
    op=body.get("op")
    alias=body.get("device")
    verified=settings(app,alias)
    # Existing console rule: changes require the real selected device connected.
    with app.access.target(alias):pass
    try:
        if op=="bind":
            records.fields(body,{"op","device","expected_revision","profile_name","knowledge_scope"})
            reply_context.bind(app.work,verified,profile_name=body["profile_name"],knowledge_scope=body["knowledge_scope"],expected_revision=body["expected_revision"])
        elif op in {"save-profile","delete-profile"}:
            records.preferences(app.work,op,{k:v for k,v in body.items() if k not in {"op","device"}})
        else:raise ValueError("未知 AI 设置操作")
        return view(app,{"device":alias})
    except (ValueError,LookupError,records.StaleRevision) as exc:raise RequestError(str(exc) or "设置已变化，请刷新") from None
