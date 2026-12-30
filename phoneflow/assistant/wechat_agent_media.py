"""Host-owned WeChat attachment evidence, no arbitrary navigation or publication."""
import base64
import hashlib
import json
import time
from types import SimpleNamespace

from . import wechat_media,wechat_voice,wechat_document,wechat_video,model
from ..device.android import LayoutUnavailable
from ..device.commands import BudgetExpired,CommandTimeout,PhoneOwnerObserve,StopRequested
from . import records

MAX_READS=3
READERS={"image":wechat_media,"voice":wechat_voice,"file":wechat_document,"video":wechat_video}
COVERAGE={"image":{"viewer","thumbnail"},"voice":{"native_voice_transcript"},
          "file":{"all_numbered_pages","partial_visible_pages","partial_visible_excerpt"},"video":{"verified_timed_samples"}}


def options(current):
    return wechat_media.media_choices(current,include_video=True)


def digest(data):
    # Native attachments do not expose a reliable immutable message ID. Compare
    # observed original bytes/text only when a media-based reply may be sent.
    if not isinstance(data,bytes):data=json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def capture_on_phone(phone,ctx,launch,account,name,settings,current,index):
    choice=next((x for x in options(current) if x["index"]==index),None)
    if choice is None:raise LayoutUnavailable
    kind=choice["kind"]
    captured=READERS[kind].capture(phone,ctx,launch,account,name,settings,current,selected=index,list_only=True)
    if captured[0]!=index:raise LayoutUnavailable
    if kind=="image":
        _,image,detail=captured
        if detail not in COVERAGE[kind] or not isinstance(image,str) or not image.startswith("data:image/jpeg;base64,"):raise LayoutUnavailable
        raw=base64.b64decode(image.split(",",1)[1],validate=True)
        if not raw.startswith(b"\xff\xd8") or len(raw)>74000:raise LayoutUnavailable
        content={"kind":"image","coverage":detail,"image":image}
        signature=digest(raw)
        complete=detail=="viewer"
    elif kind=="video":
        _,data=captured
        duration=data.get("duration_seconds")
        positions=data.get("frame_positions")
        frames=data.get("frames")
        signature=data.get("poster_digest")
        if (data.get("coverage")!="verified_timed_samples" or data.get("visual_complete") is not False
                or data.get("audio_coverage")!="unavailable" or type(duration) is not int or not 0<duration<=21600
                or choice.get("duration_seconds") is not None and duration!=choice["duration_seconds"]
                or not isinstance(positions,list) or not isinstance(frames,list) or not 2<=len(frames)<=wechat_video.MAX_SAMPLES
                or len(positions)!=len(frames) or any(type(p) is not int or not 0<=p<=duration for p in positions)
                or positions!=sorted(set(positions)) or not isinstance(signature,str) or len(signature)!=64
                or any(c not in "0123456789abcdef" for c in signature)):
            raise LayoutUnavailable
        for image in frames:
            if not isinstance(image,str) or not image.startswith("data:image/jpeg;base64,"):raise LayoutUnavailable
            raw=base64.b64decode(image.split(",",1)[1],validate=True)
            if not raw.startswith(b"\xff\xd8") or len(raw)>wechat_video.MAX_JPEG:raise LayoutUnavailable
        content={k:data[k] for k in ("coverage","duration_seconds","frame_positions","frames","visual_complete","audio_coverage")}
        content["kind"]="video"
        # A video is ALWAYS partial visual evidence. The digest is of its
        # exact original selected thumbnail, not arbitrary replay frames.
        complete=False
    elif kind=="voice":
        _,data=captured
        if data.get("kind")!="native_voice_transcript" or not isinstance(data.get("text"),str) or not data["text"].strip():
            raise LayoutUnavailable
        content={"kind":"voice","coverage":"native_voice_transcript","text":data["text"],"new_conversion":bool(data.get("new_conversion"))}
        signature=digest(data["text"])
        complete=True
    else:
        _,data=captured
        coverage=data.get("coverage")
        if data.get("kind")!="file_preview" or coverage not in COVERAGE[kind] or data.get("filename")!=choice.get("filename"):
            raise LayoutUnavailable
        # Keep bounded native evidence; no download or execution.
        content={**data,"kind":"file"}
        signature=digest(data)
        total=data.get("total_pages")
        complete=(coverage=="all_numbered_pages" and type(total) is int and total>0
                  and [page.get("number") for page in data.get("pages",[])]==list(range(1,total+1))
                  and not data.get("missing_pages") and not data.get("truncated_text_pages"))
    receipt={"revision":current["revision"],"index":index,"kind":kind,"coverage":content["coverage"],
             "digest":signature,"complete":bool(complete)}
    return content,receipt


def valid_receipts(current,receipts):
    if not isinstance(receipts,list) or not 1<=len(receipts)<=MAX_READS:return False
    actual={x["index"]:x["kind"] for x in options(current)}
    seen=set()
    for r in receipts:
        if (not isinstance(r,dict) or set(r)!={"revision","index","kind","coverage","digest","complete"}
                or r["revision"]!=current.get("revision") or type(r["index"]) is not int or r["index"] in seen
                or not isinstance(r["kind"],str) or not isinstance(r["coverage"],str)
                or actual.get(r["index"])!=r["kind"] or r["kind"] not in COVERAGE
                or r["coverage"] not in COVERAGE[r["kind"]] or type(r["complete"]) is not bool
                or not isinstance(r["digest"],str) or len(r["digest"])!=64
                or any(c not in "0123456789abcdef" for c in r["digest"])):
            return False
        if r["complete"] and r["coverage"] not in {"viewer","native_voice_transcript","all_numbered_pages"}:return False
        seen.add(r["index"])
    return True


def latest_verified(current,receipts):
    # A confirmed sequence of actual timed samples can support a reply
    # limited to those visible scenes; never upgrade it to complete media.
    return valid_receipts(current,receipts) and any(r["index"]==len(current["messages"])-1 and
        (r["complete"] or r["kind"]=="video" and r["coverage"]=="verified_timed_samples") for r in receipts)


def capture(sch,run,stop,name,current,index):
    """Read the exact current authorized attachment on the original handset."""
    from . import wechat_watch
    from ..adapters import wechat,wechat_inbox as wx
    from ..device import screen
    from ..device.queue import Foreground
    from ..device.human_priority import observe,admission
    from .scheduler import Cancelled,ScopeChanged
    spec=run["spec"]
    def unchanged():
        if stop.is_set():raise Cancelled()
        settings,serial,service=wechat_watch.unchanged(sch.work,spec)
        latest=wx.get_context(sch.work,spec["identity"],spec["account"],name)
        if (name not in spec["names"] or not latest or latest["revision"]!=current["revision"]
                or latest.get("refresh_required") or wx.manual_state(latest.get("handling_state"))):
            raise records.StaleRevision("attachment source changed")
        return settings,serial,service
    settings,_,_=unchanged()
    if "ble_navigation" not in settings and settings.get("apps",{}).get("wechat",{}).get("search_mode")!="windows_ocr":raise LayoutUnavailable
    if not wechat_watch.action_ready_for_plan(sch,run,stop):raise LayoutUnavailable
    settings,serial,service=unchanged()
    lease=Foreground(settings["_lock_key"])
    if not lease.try_acquire():raise LayoutUnavailable
    try:
        remaining=stop.deadline-time.monotonic()
        if remaining<=4:raise BudgetExpired
        phone=screen.connected_phone(settings,serial,service,timeout=min(90,remaining),stop=stop)
        with observe(phone,settings["_lock_key"],package="com.tencent.mm",background=True) as owner:
            if owner is None:raise PhoneOwnerObserve
            if admission(phone,owner,"com.tencent.mm").status!="ready":raise LayoutUnavailable
            wx_settings=settings["apps"]["wechat"]
            launch=wechat.registry(phone,wx_settings)["wechat.open"].execute
            result=capture_on_phone(phone,SimpleNamespace(control=phone.control),launch,spec["account"],name,wx_settings,current,index)
            unchanged()
            return result
    finally:lease.release()


def inspect(sch,run,stop,name,current,index,provider,deadline):
    """The commander selects the index. Images use the same scoped model for
    one actual vision observation; only text/metadata returns to the commander."""
    from .scheduler import ScopeChanged,Cancelled
    try:
        content,receipt=capture(sch,run,stop,name,current,index)
    except (ScopeChanged,Cancelled,records.StaleRevision):raise
    except StopRequested:raise Cancelled()
    except (LayoutUnavailable,CommandTimeout,BudgetExpired,ValueError,ImportError,TimeoutError,OSError,IndexError):
        return None
    if content["kind"]=="image":
        req={"phase":"wechat","private":True,"private_scope":"wechat","purpose":"image_observation",
             "goal":"Describe only clear visible content of this selected original image preview. No user reply, no actions.",
             "image":content["image"],"items":[{"number":1,"index":index,"coverage":content["coverage"]}]}
        try:
            response=provider.complete(req,deadline)
            observed=model.validate(response,"wechat",{1})[0]
        except model.ModelInvalid:return None
        if not isinstance(observed.get("text"),str) or not observed["text"].strip():return None
        content={"kind":"image","coverage":content["coverage"],"observation":observed["text"].encode("utf-8")[:5500].decode("utf-8","ignore")}
    if content["kind"]=="video":
        positions=content["frame_positions"]
        def request(batch):
            return {"phase":"wechat","private":True,"private_scope":"wechat","purpose":"video_observation",
                 "goal":"Describe each numbered sampled screenshot of the exact selected original video. Only visible scene or legible on-screen subtitles; never infer audio, off-screen events, complete coverage, or draft a reply.",
                 "images":[img for _,img in batch],"items":[{"number":n,"index":index,"sample_index":k,
                    "playback_position_seconds":positions[k],"video_duration_seconds":content["duration_seconds"]} for n,(k,_) in enumerate(batch,1)]}
        # Keep readable frames. Dense images may require a second provider
        # call instead of losing the scene/subtitle to aggressive compression.
        batches=[];batch=[]
        def size(items):return len(json.dumps(request(items),ensure_ascii=False).encode("utf-8"))
        for item in enumerate(content["frames"]):
            if size([item])>model.MAX_INPUT-4096:return None
            if batch and size([*batch,item])>model.MAX_INPUT-4096:batches.append(batch);batch=[]
            batch.append(item)
        if batch:batches.append(batch)
        observations={}
        try:
            for batch in batches:
                if stop.is_set():raise Cancelled()
                answers=model.validate(provider.complete(request(batch),deadline),"wechat",set(range(1,len(batch)+1)))
                if any(set(a)!={"number","text"} for a in answers):return None
                for a in answers:observations[batch[a["number"]-1][0]]=a["text"].encode("utf-8")[:1250].decode("utf-8","ignore")
        except model.ModelInvalid:return None
        content={k:v for k,v in content.items() if k!="frames"}
        content["observations"]=[{"position_seconds":p,"visible":observations[n]} for n,p in enumerate(positions)]
        content["evidence_boundary"]="Only sampled visible frames; audio unavailable; unsampled scenes unknown."
    if stop.is_set():
        from .scheduler import Cancelled
        raise Cancelled()
    # Native numbered file text can be lengthy. Preserve coverage flags and a
    # bounded excerpt for reasoning; the exact full observed evidence is hashed.
    if content["kind"]=="voice":
        text=content["text"].encode("utf-8")[:6000].decode("utf-8","ignore")
        if text!=content["text"]:
            content={**content,"text":text,"model_excerpt_limited":True};receipt={**receipt,"complete":False}
    if content["kind"]=="file":
        if isinstance(content.get("excerpt"),str):
            excerpt=content["excerpt"].encode("utf-8")[:5500].decode("utf-8","ignore")
            content={**content,"excerpt":excerpt,"excerpt_truncated":bool(content.get("excerpt_truncated") or excerpt!=content["excerpt"])}
        pages=content.get("pages") or []
        remaining=5500
        visible=[]
        for page in pages:
            text=page.get("text","")
            if not isinstance(text,str):continue
            take=text.encode('utf-8')[:remaining].decode('utf-8','ignore')
            visible.append({**page,"text":take})
            remaining-=len(take.encode('utf-8'))
            if remaining<=0:break
        content={**content,"pages":visible,"model_excerpt_limited":len(visible)!=len(pages) or any(v["text"]!=p.get("text") for v,p in zip(visible,pages))}
        if content["model_excerpt_limited"]:receipt={**receipt,"complete":False}
    return {"evidence":content,"receipt":receipt}


def verify_on_phone(phone,ctx,launch,account,name,settings,current,receipts):
    """Re-read exact media before native send, without any new model call."""
    if not valid_receipts(current,receipts):return False
    for expected in receipts:
        if expected["kind"]=="video":
            # Revalidate the exact current original poster + duration before
            # submit, rather than re-playing a moving video to compare hashes.
            if wechat_video.verify_poster(phone,ctx,launch,account,name,settings,current,expected["index"])!=expected["digest"]:return False
            continue
        _,actual=capture_on_phone(phone,ctx,launch,account,name,settings,current,expected["index"])
        # A large file can be excerpt-limited for the model, despite exact
        # native capture. Compare source identity/coverage, not presentation.
        if any(actual[k]!=expected[k] for k in ("revision","index","kind","coverage","digest")):return False
    return True
