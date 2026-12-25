"""Read-only diagnostic of an explicitly opened social message view.

No navigation, no input, no send, no model call. This is an opt-in diagnostic,
not a supported private-message workflow until its actual UI evidence is verified.
"""
import argparse,json
from pathlib import Path
from .adapters import douyin_private,xhs_private
from .console.service import Console
from .publishing import TargetUnavailable
from .console.access import AccessError
from .device.android import LayoutUnavailable
from .device.commands import CommandError
from .adapters.forward import valid_recipient

ADAPTERS={"douyin":douyin_private,"xhs":xhs_private}


def inspect(app,platform,alias,operation,names):
    if (platform not in ADAPTERS or operation not in ("inbox","conversation","rows") or not isinstance(names,(list,tuple))
        or not names or len(names)>50 or not all(valid_recipient(name) for name in names) or (operation!="inbox" and len(names)!=1)):
        raise TargetUnavailable
    adapter=ADAPTERS[platform]
    # A lease only prevents simultaneous actions; the diagnostic never operates
    # the phone or opens another recipient. The target must already be visible.
    with app.access.target(alias,writing=True) as (phone,binding):
        if not binding.get('stable'):raise TargetUnavailable
        from .device import screen
        if screen.read_screen(phone).status!='ready':raise TargetUnavailable
        phone.require_focus(adapter.PACKAGE)
        tree=phone.layout()
        if operation=='inbox':
            rows=adapter.inbox_rows(tree,names)
            return {"stage":"candidate","platform":platform,"device":alias,"scope":"visible_only",
                    "items":[{"name":r.name,"unread":r.unread} for r in rows],"not_verified_unread_total":True}
        if operation=='rows' and len(names)==1:
            from .adapters.social_private_native import observed_rows,editor_busy
            from .social_media_reply import SPECS
            rows,editor=observed_rows(tree,names[0],SPECS[platform])
            return {'stage':'candidate','platform':platform,'device':alias,'editor_busy':editor_busy(editor,SPECS[platform]),
                    'rows':[{k:v for k,v in row.items() if k!='point'} for row in rows[-20:]]}
        if operation=='conversation' and len(names)==1:
            return {"stage":"candidate","platform":platform,"device":alias,**adapter.conversation(tree,names[0])}
        raise TargetUnavailable


def main():
    p=argparse.ArgumentParser(description='只读诊断当前已打开的指定平台消息界面，不导航或发送。')
    p.add_argument('operation',choices=('inbox','conversation','rows'));p.add_argument('--platform',choices=tuple(ADAPTERS),required=True)
    p.add_argument('--device',required=True);p.add_argument('--name',action='append',required=True)
    p.add_argument('--work-dir',type=Path,default=Path.cwd());p.add_argument('--config',type=Path,default=Path('config/local.toml'))
    args=p.parse_args();app=Console(args.work_dir,[args.config])
    try:print(json.dumps(inspect(app,args.platform,args.device,args.operation,args.name),ensure_ascii=False))
    except AccessError as exc:
        print(json.dumps({"status":"device_wait","stage":"candidate","reason":str(exc)},ensure_ascii=False));return 2
    except (TargetUnavailable,LayoutUnavailable,CommandError):
        print(json.dumps({'status':'unrecognized','stage':'candidate','reason':'当前界面不符合已知候选结构；不执行任何手机动作。'},ensure_ascii=False));return 2
    return 0

if __name__=='__main__':raise SystemExit(main())
