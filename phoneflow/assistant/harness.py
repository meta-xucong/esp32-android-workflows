"""Local decision mailbox for the current AI harness. No remote HTTP or keys."""
from contextlib import contextmanager,closing
from pathlib import Path
from uuid import uuid4
import json,sqlite3,time
from .model import ModelUnavailable,ModelInvalid,ModelTimeout,ModelCancelled,MAX_INPUT,MAX_REPLY,validate,authorize_request

SCHEMA="""
CREATE TABLE IF NOT EXISTS requests(
 id TEXT PRIMARY KEY,created REAL NOT NULL,expires REAL NOT NULL,
 state TEXT NOT NULL,payload TEXT NOT NULL,response TEXT);
CREATE TABLE IF NOT EXISTS agent_wake_receipts(
 request_id TEXT PRIMARY KEY,adapter TEXT NOT NULL,claimed REAL NOT NULL);
"""

@contextmanager
def database(work,write=False):
    path=Path(work)/".local"/"assistant-harness.sqlite3"
    path.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(path,timeout=3)) as db:
        db.row_factory=sqlite3.Row;db.executescript(SCHEMA)
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

def expire(db,now):
    db.execute("UPDATE requests SET state='expired',payload='{}',response=NULL WHERE state='pending' AND expires<=?",(now,))
    # The mailbox remains authoritative. No duplicate queue or retained private payload.
    db.execute("DELETE FROM agent_wake_receipts WHERE request_id IN (SELECT id FROM requests WHERE state NOT IN ('pending','answered'))")

def abandon_worker_requests(work):
    """The exclusive prior worker is gone; its unfinished local model requests are invalid."""
    with database(work,True) as db:
        return db.execute("UPDATE requests SET state='expired',payload='{}',response=NULL WHERE state IN ('pending','answered')").rowcount


def pending(work):
    with database(work,True) as db:
        expire(db,time.time())
        return [{"id":r["id"],"created":r["created"],"expires":r["expires"],
                 "phase":json.loads(r["payload"])["phase"],"private":bool(json.loads(r["payload"]).get("private"))}
                for r in db.execute("SELECT * FROM requests WHERE state='pending' ORDER BY created")]

def read(work,ident):
    with database(work,True) as db:
        expire(db,time.time())
        r=db.execute("SELECT * FROM requests WHERE id=? AND state='pending'",(ident,)).fetchone()
        if not r:raise LookupError("请求已结束或不存在")
        return {"id":ident,"expires":r["expires"],"request":json.loads(r["payload"])}

def respond(work,ident,response):
    raw=json.dumps(response,ensure_ascii=False)
    if len(raw.encode())>MAX_REPLY:raise ModelInvalid("决策超过上限")
    with database(work,True) as db:
        expire(db,time.time())
        row=db.execute("SELECT payload FROM requests WHERE id=? AND state='pending'",(ident,)).fetchone()
        if not row:raise LookupError("请求已结束或不存在")
        request=json.loads(row["payload"])
        if request.get("phase")=="agent":
            from .orchestrator import validate_decision,Invalid
            try:validate_decision(response,request)
            except Invalid as exc:raise ModelInvalid(str(exc)) from exc
        else:
            validate(response,"reply" if request.get("reply_contract")=="unified" else request["phase"],{r["number"] for r in request["items"]})
        changed=db.execute("UPDATE requests SET response=?,state='answered' WHERE id=? AND state='pending'",(raw,ident)).rowcount
        if changed!=1:raise LookupError("请求已结束")
    return {"accepted":True}

def claim_agent_wake(work,ident,adapter):
    """Claim one exact live agent request for an explicitly selected host adapter.

    The receipt is reserved BEFORE a wake can be attempted; an uncertain or
    interrupted wake is never automatically submitted again. The caller must
    independently establish authorization and the selected destination.
    This grants no phone access, publishes nothing, and is not a wake adapter.
    """
    if not isinstance(adapter,str) or not adapter.strip() or len(adapter)>80:
        raise ValueError("invalid wake adapter")
    with database(work,True) as db:
        expire(db,time.time())
        row=db.execute("SELECT payload FROM requests WHERE id=? AND state='pending'",(ident,)).fetchone()
        if row is None or json.loads(row["payload"]).get("phase")!="agent":
            return False
        return db.execute("INSERT OR IGNORE INTO agent_wake_receipts VALUES(?,?,?)",(ident,adapter,time.time())).rowcount==1


class HarnessModel:
    def __init__(self,work,config,active=lambda:True):
        self.work=Path(work);self.config=config;self.active=active

    def complete(self,request,deadline):
        authorize_request(self.config,request)
        if not self.active():raise ModelCancelled()
        raw=json.dumps(request,ensure_ascii=False)
        if len(raw.encode())>MAX_INPUT:raise ModelInvalid("请求超过本机交接上限")
        left=deadline-time.monotonic()
        if left<=0:raise ModelTimeout()
        ident=uuid4().hex
        with database(self.work,True) as db:
            expire(db,time.time())
            db.execute("INSERT INTO requests VALUES(?,?,?,'pending',?,NULL)",(ident,time.time(),time.time()+left,raw))
        try:
            while time.monotonic()<deadline:
                if not self.active():raise ModelCancelled()
                with database(self.work) as db:
                    row=db.execute("SELECT state,response FROM requests WHERE id=?",(ident,)).fetchone()
                if row["state"]=="answered":
                    if not self.active() or time.monotonic()>=deadline:raise ModelCancelled()
                    with database(self.work,True) as db:
                        db.execute("UPDATE requests SET state='consumed',payload='{}',response=NULL WHERE id=? AND state='answered'",(ident,))
                    return json.loads(row["response"])
                if row["state"]!="pending":raise ModelTimeout()
                time.sleep(.2)
            raise ModelTimeout()
        finally:
            with database(self.work,True) as db:
                db.execute("UPDATE requests SET state='expired',payload='{}',response=NULL WHERE id=? AND state IN ('pending','answered')",(ident,))
