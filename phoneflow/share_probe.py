"""Open/cancel a verified original work's native share panel. Never send or copy."""
from pathlib import Path
from types import SimpleNamespace
import argparse
import json
import re

from .adapters import douyin_live,xhs_live
from .adapters.composer import title_matches
from .device import screen
from .device.android import LayoutUnavailable
from .device.queue import Foreground
from .device.views import label,centre,bounds,size
from .publishing import TargetUnavailable,unique
from . import live,archive,runtime
from .storage import open_store

APPS={"douyin":(douyin_live.Douyin,douyin_live.PACKAGE),
      "xhs":(xhs_live.DraftNotes,xhs_live.PACKAGE)}


def point(tree,package,platform):
    w,h=size(tree)
    options=[]
    for n in tree.iter("node"):
        if n.get("package")!=package or n.get("clickable")!="true" or n.get("enabled")=="false" or len(bounds(n))!=4:
            continue
        x,y=centre(n)
        desc=n.get("content-desc","").strip()
        identifier=n.get("resource-id","").split("/")[-1].lower()
        explicit=(desc in {"分享","转发","分享按钮","转发按钮","分享该作品","分享笔记"} or
                  bool(re.fullmatch(r"(?:分享|转发)[，, ]*(?:\d+(?:\.\d+)?[万千]?)?[，, ]*(?:按钮)?",desc)))
        known=identifier in {"share","share_button","share_btn","btn_share","iv_share"}
        xhs_icon=(platform=="xhs" and identifier=="moreoperateiv" and x>w*.85 and h*.045<y<h*.15
                  and n.get("class","").endswith("ImageView"))
        if explicit or xhs_icon or known and label(n) in {"分享","转发"}:
            if x>w*.63 and h*.07<y<h*.96:
                options.append((x,y))
    return unique(set(options))


def panel(tree,package):
    words={label(n) for n in tree.iter("node") if n.get("package")==package and len(bounds(n))==4 and label(n)}
    # Verifies the panel's identity, not whether any destination received a message.
    if package==douyin_live.PACKAGE and {"分享给","分享链接","取消"}<=words and words & {"私信","转发到日常"}:
        return True
    return bool(words & {"复制链接","复制口令","复制作品链接"}) and bool(
        words & {"微信好友","微信","朋友圈","分享到","分享给","取消","保存图片","保存视频","私信好友"})


def verify(app,platform,target,tree):
    if platform=="douyin":
        from .adapters.douyin_interactions import verify_detail
        tree,_=verify_detail(app.phone,douyin_live.PACKAGE,target,tree)
    else:
        nodes=[n for n in tree.iter("node") if n.get("package")==xhs_live.PACKAGE and label(n)]
        if not any(label(n)==target["author_name"] for n in nodes):
            raise TargetUnavailable
        if not any(title_matches(target["title"],label(n)) for n in nodes):
            raise TargetUnavailable
        profile,comment,_,video=xhs_live.ui.detail(tree,target["author_name"])
        if not profile or not comment:
            raise TargetUnavailable
    return tree


def open_panel(app,platform,target):
    phone=app.phone
    if platform=="douyin":
        if target.get("origin")=="creator":
            from .adapters.douyin_interactions import Interactions
            tree,_=Interactions(app,douyin_live.PACKAGE).detail(target)
        else:
            app.address_post(target)
            app.pause_video()
            tree=phone.layout()
            tree=verify(app,platform,target,tree)
    else:
        caption=re.split(r"[。！？!?\n]",target["title"],1)[0][:20].strip()
        app.address_post(target,recovery_keyword=caption if len(caption)>=6 else None)
        tree,_=app.verified_detail(target)
    return reveal_panel(phone,platform,tree)


def reveal_panel(phone,platform,tree):
    """Open the native share sheet on the caller's verified detail screen."""
    package=APPS[platform][1]
    click=point(tree,package,platform)
    phone.tap(*click)
    phone.pause(.6)
    try:
        share_tree=phone.layout()
        if panel(share_tree,package):return share_tree
    except LayoutUnavailable:
        if platform!="douyin" or not getattr(phone,"hid",None):raise
    if platform=="douyin" and getattr(phone,"hid",None):
        # The native share animation can expose only the underlying detail.
        # Retry the failed observation once, never the share tap.
        phone.pause(.85)
        share_tree=phone.layout()
        if panel(share_tree,package):return share_tree
    raise LayoutUnavailable


def exercise(app,platform,target):
    phone=app.phone
    open_panel(app,platform,target)
    phone.key("BACK")
    phone.pause(.5)
    if platform=="douyin":
        verify(app,platform,target,phone.layout())
    else:
        app.comment_detail(target)
    return {"opened":True,"cancelled":True,"same_work":True,"sent":False,"copied":False}


def run(work,config,alias,platform,run_id,ref):
    if platform not in APPS:
        raise ValueError
    settings,serial,service=live.binding(config,alias)
    with open_store(work) as store:
        source=store.snapshot(run_id)
    if source.get("mode")!="adb" or source.get("device")!=alias:
        raise TargetUnavailable
    runtime.check_binding(source,settings["_binding"])
    data=archive.snapshot(work,run_id)["data"]
    post=unique(p for p in data["items"] if p["platform"]==platform and p["ref"]==ref)
    fields=("platform","ref","author_name","author_ref","title","detail_title","keyword","search_screens","origin")
    target={k:post[k] for k in fields if k in post}
    from .adapters.cards import addressable
    if not addressable(target):
        raise TargetUnavailable
    lock=Foreground(settings["_lock_key"])
    if not lock.try_acquire():
        raise RuntimeError("DeviceBusy")
    try:
        phone=screen.connected_phone(settings,serial,service,timeout=65)
        from contextlib import nullcontext
        from .device.human_priority import observe
        with (observe(phone,settings["_lock_key"]) if "ble_navigation" in settings else nullcontext()):
            if screen.prepare(phone).status!="ready":
                raise RuntimeError("DeviceNotReady")
            app=APPS[platform][0](phone,settings.get("apps",{}).get(platform,{}))
            return exercise(app,platform,target)
    finally:
        lock.release()


def main():
    p=argparse.ArgumentParser(description="打开并取消指定原作品分享面板，不发送、不复制")
    p.add_argument("--work-dir",type=Path,default=Path.cwd())
    p.add_argument("--config",type=Path,default=Path("config/local.toml"))
    p.add_argument("--device",required=True)
    p.add_argument("--platform",choices=APPS,required=True)
    p.add_argument("--run",required=True)
    p.add_argument("--ref",required=True)
    a=p.parse_args()
    try:
        print(json.dumps(run(a.work_dir,a.config,a.device,a.platform,a.run,a.ref),ensure_ascii=False))
    except Exception as e:
        print(json.dumps({"status":"failed","error":type(e).__name__,"sent":False,"copied":False}))
        raise SystemExit(2)

if __name__=="__main__":
    main()
