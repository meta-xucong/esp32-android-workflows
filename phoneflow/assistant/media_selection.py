"""Bounded read-only choices. The model can return a candidate number, never a tap."""
import base64
import time
from uuid import uuid4

from . import model, orchestrator


def select(provider,task,epoch,deadline,stage,plan,candidates,*,images=(),context=(),platform="douyin"):
    """Return a zero-based index or None. A negative result is not permission to send."""
    stages=("notes","post","videos","frames","stickers") if platform=="xhs" else ("videos","frames","stickers")
    if platform not in ("douyin","xhs") or stage not in stages or not 1<=len(candidates)<=12:
        raise model.ModelInvalid("bad candidate set")
    if stage=="post" and (len(candidates)!=1 or not 1<=len(images)<=3):
        raise model.ModelInvalid("missing note preview")
    if stage=="frames" and (len(candidates)!=1 or not 2<=len(images)<=3):
        raise model.ModelInvalid("missing video samples")
    if stage=="stickers" and (len(images)!=len(candidates) or not 1<=len(images)<=3):
        raise model.ModelInvalid("missing sticker previews")
    if stage in ("videos","notes") and images:raise model.ModelInvalid("unexpected media")
    goals={
        "notes":"从公开图文笔记候选比较主题、具体帮助和难度，选最值得查看的一篇，排除营销和标题党。不合适选 0。",
        "post":"看笔记实际图片、标题与可见正文，按原会话需求和筛选标准判断。确实有帮助且无广告才选 1，信息不足、无关或有引流选 0。",
        "videos":"从这些公开搜索结果比较主题、难度和实际帮助。选择最值得打开查看的一条，排除广告、引流和纯标题党。不合适选 0。",
        "frames":"结合实际抽帧、字幕、作者和主题判断。符合需求，有具体可见证据且适合原对话才选 1。不符合、看不清、广告或无法确定都选 0。没有音频。",
        "stickers":"每张附图是一张表情，按图像顺序选最贴切的一张。语气、表情、文字或分寸不合适就选 0，避免误解对方。"}
    tool=orchestrator.Tool("conversation.choose","按本轮候选编号选择一项，0 表示不选。basis 写实际依据。仅选择，无发送权。",
                           "draft",(("number","integer"),("basis","string")),None,terminal=True)
    did=uuid4().hex
    visual=[dict(tool="ui.inspect",id=str(i),decision_id=did,
                 image="data:image/jpeg;base64,"+base64.b64encode(raw).decode("ascii")) for i,raw in enumerate(images,1)]
    req=dict(phase="agent",protocol=orchestrator.PROTOCOL,manifest_version=orchestrator.MANIFEST,
             task_id=task,task_epoch=epoch,decision_id=did,platform=platform,private=True,private_scope="social",
             goal=goals[stage],available_tools=[tool.descriptor()],last_result=visual or None,prior_results=[],
             context=dict(scope="private_media",stage=stage,plan=plan,conversation=list(context)[-6:],
                          candidates=[{"number":i,**{k:v for k,v in x.items() if k in ("title","author_name","caption","kind")}}
                                      for i,x in enumerate(candidates,1)]))
    orchestrator.encoded(req["context"])
    if deadline<=time.monotonic():raise model.ModelTimeout()
    raw=provider.complete(req,deadline)
    try:reply=orchestrator.validate_decision(raw,req)
    except orchestrator.Invalid as exc:raise model.ModelInvalid("invalid candidate decision") from exc
    if reply["kind"]!="call":return None
    args=reply["actions"][0]["args"]
    if type(args["number"]) is not int or not 0<=args["number"]<=len(candidates):raise model.ModelInvalid("candidate outside current screen")
    return args["number"]-1 if args["number"] else None
