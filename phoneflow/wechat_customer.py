"""Private, local-only bridge: let the user's selected Codex/model draft one inbox reply."""
import argparse
import json
import sys
from pathlib import Path

from .console.service import Console
from .console import wechat_inbox

def main():
    parser=argparse.ArgumentParser(description="读已采集的微信上下文或保存草稿，不操作手机")
    parser.add_argument("action",choices=("context","save-draft","send-draft"))
    parser.add_argument("--work-dir",type=Path,default=Path.cwd())
    parser.add_argument("--config",type=Path,default=Path("config/local.toml"))
    parser.add_argument("--device",required=True)
    parser.add_argument("--name",required=True)
    parser.add_argument("--revision")
    parser.add_argument("--ai-binding",type=Path,help="context 返回的 ai_binding JSON，用于 AI 草稿")
    parser.add_argument("--knowledge-refs",type=Path,help="先前知识查询返回的 reference 对象列表 JSON")
    parser.add_argument("--confirm-send",action="store_true")
    ns=parser.parse_args()
    app=Console(ns.work_dir,[ns.config])
    body={"device":ns.device,"name":ns.name}
    if ns.action=="context":
        result=wechat_inbox.context(app,body)
    elif ns.action=="send-draft":
        if not ns.confirm_send or not ns.revision:
            parser.error("发送必须明确确认并指定已读上下文 revision")
        from . import live,ownership
        from .publishing import Permit
        from uuid import NAMESPACE_URL,uuid5
        opts,binding,device,account=wechat_inbox.target(app,ns.device)
        current=wechat_inbox.context(app,body)["context"]
        if not current or current["revision"]!=ns.revision or current["draft_stale"] or not current["draft"].strip():
            parser.error("没有与该上下文对应的草稿")
        if current.get("knowledge_refs"):
            from .assistant import reply_context,knowledge
            b=reply_context.for_alias(app,ns.device)
            if not b["knowledge_scope"] or not knowledge.references_valid(app.work,current["knowledge_refs"],audience="private",scope=b["knowledge_scope"]):parser.error("业务资料范围或版本已变化，请重新拟稿")
        request=str(uuid5(NAMESPACE_URL,"phoneflow/wechat/"+device+"/"+account+"/"+ns.name+"/"+ns.revision))
        scope=ownership.enroll(app.work,binding)
        grant=Permit(request,"wechat.inbox_send",{"account":account,"target":ns.name,
                    "revision":ns.revision,"text":current["draft"]},scope=scope)
        frozen={"wechat_inbox_identity":device,"flow":{"name":"wechat_inbox_send","version":1,"steps":[
            {"id":"submit","action":"wechat.inbox_send","args":{k:"$permit."+k for k in grant.args}}]}}
        result=live.execute(app.work,alias=ns.device,config=opts["config"],snapshot=frozen,
                            expected_binding=binding,permit=grant)
    else:
        if not ns.revision:
            parser.error("保存前需要读取本次会话的 revision")
        text=sys.stdin.read(4001).strip()
        result=wechat_inbox.draft(app,{**body,"revision":ns.revision,"text":text,**({"knowledge_refs":json.loads(ns.knowledge_refs.read_text(encoding="utf-8-sig"))} if ns.knowledge_refs else {}),**({"ai_binding":json.loads(ns.ai_binding.read_text(encoding="utf-8-sig"))} if ns.ai_binding else {})})
    print(json.dumps(result,ensure_ascii=False))

if __name__=="__main__":
    main()
