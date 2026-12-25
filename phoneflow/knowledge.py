"""Import private business documents or query approved facts without phone operations."""
import argparse
import json
import sys
from pathlib import Path
from .assistant import knowledge

def main():
    p=argparse.ArgumentParser(description="本机业务资料：导入、确认、停用、查询")
    p.add_argument("action",choices=("list","get","import","confirm","withdraw","lookup"))
    p.add_argument("--work-dir",type=Path,default=Path.cwd())
    p.add_argument("--scope",required=True)
    p.add_argument("--audience",choices=("private","public"),default="private")
    p.add_argument("--public-allowed",action="store_true",help="导入明确能公开的整份资料，默认否")
    p.add_argument("--id")
    p.add_argument("--file",type=Path)
    p.add_argument("--name")
    p.add_argument("--valid-from")
    p.add_argument("--valid-until")
    p.add_argument("--replace")
    p.add_argument("--question")
    p.add_argument("--at")
    a=p.parse_args()
    if a.action=="import":
        if not a.file:p.error("导入必须指定本机文件")
        result=knowledge.stage(a.work_dir,a.scope,a.name or a.file.stem,str(a.file.resolve()),
                              **knowledge.read_file(a.file),valid_from=a.valid_from,valid_until=a.valid_until,public_allowed=a.public_allowed)
    else:
        result=knowledge.operation(a.work_dir,a.action,vars(a))
    print(json.dumps(result,ensure_ascii=False))

if __name__=="__main__":main()
