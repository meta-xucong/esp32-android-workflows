"""Private local bridge for the active Codex/model to draft from one exact public observation."""
import argparse
import json
import sys
from pathlib import Path
from .console.service import Console
from .console import public_interaction as interaction


def main():
    parser=argparse.ArgumentParser(description="读取指定公开作品/评论与人设，或保存草稿。不调用手机，不发送。")
    parser.add_argument("action",choices=("context","save-draft","backlog","dispose"))
    parser.add_argument("--work-dir",type=Path,default=Path.cwd())
    parser.add_argument("--config",type=Path,default=Path("config/local.toml"))
    parser.add_argument("--device",required=True)
    parser.add_argument("--run",required=True)
    parser.add_argument("--platform",choices=("xhs","douyin"),required=True)
    parser.add_argument("--ref")
    parser.add_argument("--offset",type=int,default=0)
    parser.add_argument("--disposition",choices=("pending","human","ignored"))
    parser.add_argument("--expected-status",choices=("pending","draft","human","ignored"))
    parser.add_argument("--comment-id")
    parser.add_argument("--revision")
    parser.add_argument("--ai-binding",type=Path,help="context 返回的 ai_binding JSON，用于 AI 草稿")
    parser.add_argument("--knowledge-refs",type=Path,help="先前知识查询返回的 reference 对象列表 JSON")
    ns=parser.parse_args()
    app=Console(ns.work_dir,[ns.config])
    if ns.action!="backlog" and not ns.ref:parser.error("--ref is required")
    if ns.action=="dispose" and not (ns.comment_id and ns.disposition and ns.expected_status):parser.error("dispose requires --comment-id, --disposition and --expected-status")
    body={"device":ns.device,"source_run":ns.run,"platform":ns.platform,"ref":ns.ref,
          "kind":"reply" if ns.comment_id else "comment",**({"comment_id":ns.comment_id} if ns.comment_id else {})}
    if ns.action=="backlog":
        from .console.social_comments import listing
        result=listing(app,{**body,"offset":ns.offset},ns.platform)
    elif ns.action=="dispose":
        from .console.social_comments import disposition
        result=disposition(app,{**body,"disposition":ns.disposition,"expected_status":ns.expected_status,"revision":ns.revision},ns.platform)
    elif ns.action=="context":
        result=interaction.get(app,body)
    else:
        result=interaction.save(app,{**body,"revision":ns.revision,"text":sys.stdin.read(1001).strip(),**({"knowledge_refs":json.loads(ns.knowledge_refs.read_text(encoding="utf-8-sig"))} if ns.knowledge_refs else {}),**({"ai_binding":json.loads(ns.ai_binding.read_text(encoding="utf-8-sig"))} if ns.ai_binding else {})})
    from .presentation import link_output
    link=link_output({"run_id":ns.run},"history",ns.work_dir).get("console_url")
    if link:result["console_url"]=link
    print(json.dumps(result,ensure_ascii=False))

if __name__=="__main__":
    main()
