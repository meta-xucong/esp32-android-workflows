"""Local, exact links for displaying saved PhoneFlow output in Codex."""
import re,sqlite3
from contextlib import closing
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE="http://127.0.0.1:8765/"
ID=re.compile(r"[a-f0-9]{32}")

def link_output(result, command, work, *, root=ROOT):
    if not isinstance(result,dict) or Path(work).resolve()!=Path(root).resolve():return result
    def decorate(item,assistant=False):
        if not isinstance(item,dict):return
        key=item.get("id" if assistant else "run_id")
        if not isinstance(key,str) or not ID.fullmatch(key):return
        if assistant:
            if item.get("mode")=="adb" and item.get("kind") in {"post","comment","message"}:
                item["console_url"]=BASE+"?view=assistant&task="+key
            return
        # Lookup the actual stored workflow and mode rather than guess a task's
        # platform from caller text or a summary without its modality.
        path=Path(work).resolve()/".local"/"runs.sqlite3"
        if not path.is_file():return
        try:
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
                row=db.execute("SELECT workflow,status,json_extract(snapshot,'$.mode') FROM runs WHERE run_id=?",(key,)).fetchone()
            if not row or row[2]!="adb":return
            workflow,status,_=row
            view="tasks" if status in {"running","stop_requested"} else "results"
            scope=next((p for p in ("xhs","douyin") if workflow.startswith(p+"_")),None)
            item["console_url"]=BASE+"?view="+view+("&platform="+scope if scope else "")+"&run="+key
        except (OSError,sqlite3.Error):pass
    if command=="assistant":
        decorate(result,True)
        decorate(result.get("current"),True)
        for row in result.get("jobs",[]):decorate(row,True)
    else:
        decorate(result)
        for field in ("runs","active"):
            for row in result.get(field,[]) if isinstance(result.get(field),list) else []:decorate(row)
    return result
