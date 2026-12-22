"""Private local bridge for the active Codex/model to draft from one exact public observation."""
import argparse
import json
import sys
from pathlib import Path
from .console.service import Console
from .console import public_interaction as interaction


def main():
    parser=argparse.ArgumentParser(description="读取指定公开作品/评论与人设，或保存草稿。不调用手机，不发送。")
    parser.add_argument("action",choices=("context","save-draft"))
    parser.add_argument("--work-dir",type=Path,default=Path.cwd())
    parser.add_argument("--config",type=Path,default=Path("config/local.toml"))
    parser.add_argument("--device",required=True)
    parser.add_argument("--run",required=True)
    parser.add_argument("--platform",choices=("xhs","douyin"),required=True)
    parser.add_argument("--ref",required=True)
    parser.add_argument("--comment-id")
    parser.add_argument("--revision")
    parser.add_argument("--knowledge-refs",type=Path,help="先前知识查询返回的 reference 对象列表 JSON")
    ns=parser.parse_args()
    app=Console(ns.work_dir,[ns.config])
    body={"device":ns.device,"source_run":ns.run,"platform":ns.platform,"ref":ns.ref,
          "kind":"reply" if ns.comment_id else "comment",**({"comment_id":ns.comment_id} if ns.comment_id else {})}
    if ns.action=="context":
        result=interaction.get(app,body)
    else:
        result=interaction.save(app,{**body,"revision":ns.revision,"text":sys.stdin.read(1001).strip(),**({"knowledge_refs":json.loads(ns.knowledge_refs.read_text(encoding="utf-8-sig"))} if ns.knowledge_refs else {})})
    print(json.dumps(result,ensure_ascii=False))

if __name__=="__main__":
    main()
