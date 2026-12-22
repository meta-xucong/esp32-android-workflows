"""Read/respond to an exact pending request from the current Dot or Codex session."""
import argparse,json,sys
from pathlib import Path
from .assistant import harness

def main():
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=("pending","read","respond"))
    p.add_argument("--id")
    p.add_argument("--work-dir",type=Path,default=Path.cwd())
    args=p.parse_args()
    if args.action=="pending":result=harness.pending(args.work_dir)
    elif args.action=="read":result=harness.read(args.work_dir,args.id)
    else:result=harness.respond(args.work_dir,args.id,json.loads(sys.stdin.buffer.read(262145).decode("utf-8-sig")))
    print(json.dumps(result,ensure_ascii=False))
if __name__=="__main__":main()
