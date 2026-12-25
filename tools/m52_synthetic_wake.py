"""Explicit isolated M52 acceptance probe: fresh synthetic mailbox -> local
Codex turn -> validated read-only intent -> one synthetic tool execution.
Never loads operator configuration, device, private data or a real task.
Run from repository: python -m tools.m52_synthetic_wake
"""
import json
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from phoneflow.assistant import harness, model, orchestrator

def object_schema(properties):
    return {"type":"object","properties":properties,"required":list(properties),"additionalProperties":False}

def main():
    executable=shutil.which("codex.cmd") or shutil.which("codex")
    if not executable:raise SystemExit("Codex CLI unavailable")
    with tempfile.TemporaryDirectory(prefix="phoneflow-m52-synthetic-") as raw:
        root=Path(raw);executions=[];results=[];errors=[]
        provider=harness.HarnessModel(root,model.Settings("local://harness","synthetic-test",provider="harness",allow_private=True))
        host=orchestrator.Commander(task_id="synthetic-event",epoch=1,goal="A fictional user asks why the cat jumps in an uninspected shared video. Choose the needed observation.",
            platform="xhs",tools=[orchestrator.Tool("media.inspect","Read only the synthetic original video evidence","read",(),
              lambda:executions.append("inspect") or {"status":"ok","evidence":"Synthetic test frame; a toy falls behind the cat."})],
            provider=provider,active=lambda:True,deadline=time.monotonic()+100,max_decisions=1,private=True,private_scope="social",
            context={"fictional_message":"你帮我看看刚分享的视频里 猫为什么突然跳起来","video_status":"not yet inspected"})
        def task():
            try:results.append(host.run())
            except Exception as exc:errors.append(type(exc).__name__)
        worker=threading.Thread(target=task,daemon=True);worker.start()
        expires=time.monotonic()+5
        while not (pending:=harness.pending(root)):
            if time.monotonic()>expires:raise RuntimeError("no synthetic pending request")
            time.sleep(.05)
        ident=pending[0]["id"];request=harness.read(root,ident)["request"]
        assert harness.claim_agent_wake(root,ident,"codex-ephemeral-synthetic")
        # A fresh connection to the same ledger cannot wake it a second time.
        assert not harness.claim_agent_wake(root,ident,"codex-ephemeral-synthetic")
        string={"type":"string"}
        schema=object_schema({"task_id":string,"task_epoch":{"type":"integer"},"decision_id":string,
            "kind":{"type":"string","enum":["call"]},"actions":{"type":"array","items":object_schema({
            "id":string,"tool":{"type":"string","enum":["media.inspect"]},"args":object_schema({})})}})
        schema_path=root/"schema.json";out=root/"decision.json"
        schema_path.write_text(json.dumps(schema),encoding="utf-8")
        prompt=("Synthetic test only. Do not read files, use tools, contact anyone or execute commands. "
                "Choose the next decision with exact identifiers from the JSON.\n"+orchestrator.SYSTEM_PROMPT+
                "\n"+json.dumps(request,ensure_ascii=False))
        started=time.monotonic()
        process=subprocess.run([executable,"exec","--ignore-user-config","--ephemeral","--no-subagents","--sandbox","read-only",
            "--skip-git-repo-check","-C",str(root),"--json","--output-schema",str(schema_path),"-o",str(out),"-"],
            input=prompt,text=True,encoding="utf-8",errors="replace",capture_output=True,timeout=75)
        if process.returncode or not out.exists():
            raise RuntimeError("isolated Codex structured decision failed; no external effect")
        decision=json.loads(out.read_text(encoding="utf-8-sig"))
        orchestrator.validate_decision(decision,request)
        harness.respond(root,ident,decision)
        worker.join(5)
        if errors or worker.is_alive() or executions!=["inspect"]:raise RuntimeError("synthetic result mismatch")
        assert not harness.claim_agent_wake(root,ident,"codex-ephemeral-synthetic")
        try:harness.respond(root,ident,decision)
        except LookupError:pass
        else:raise RuntimeError("late replay was accepted")
        usage={}
        for line in process.stdout.splitlines():
            try:event=json.loads(line)
            except ValueError:continue
            if event.get("type")=="turn.completed":usage=event.get("usage",{})
            if event.get("type")=="item.completed" and event.get("item",{}).get("type")=="command_execution":
                raise RuntimeError("unexpected command execution in synthetic model turn")
        print(json.dumps({"status":"passed","model":"local Codex configured default","decision":decision["actions"][0]["tool"],
                          "tool_executions":len(executions),"duplicate_wake":False,"duplicate_response":False,
                          "usage":usage,"elapsed_seconds":round(time.monotonic()-started,2),
                          "live_dot_wake":False,"real_phone_actions":0},ensure_ascii=False))
if __name__=="__main__":main()
