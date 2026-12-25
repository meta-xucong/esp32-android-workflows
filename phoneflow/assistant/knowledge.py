"""Local, explicitly approved business references. No phone or network dependency."""
from dataclasses import asdict, dataclass
from typing import Literal, Protocol
from datetime import date
from pathlib import Path
from contextlib import contextmanager, closing
from uuid import uuid4
import csv
import base64
import math
import io
import json
import sqlite3
import zipfile
from xml.etree import ElementTree as ET


@dataclass(frozen=True)
class Query:
    question: str
    scope: str
    at: str
    audience: str="private"


@dataclass(frozen=True)
class Fact:
    value: str
    source: str
    version: str
    conditions: str
    valid_until: str | None = None
    unit: str = ""
    locator: str = ""
    key: str = ""
    valid_from: str | None = None
    excerpt: bool = False


@dataclass(frozen=True)
class Answer:
    status: Literal["unavailable", "missing", "conflict", "expired", "confirmed", "unconfirmed", "not_yet_effective"]
    facts: tuple[Fact, ...] = ()


class Provider(Protocol):
    def lookup(self, query: Query) -> Answer: ...


class Disconnected:
    def lookup(self, query: Query) -> Answer:
        return Answer("unavailable")


SCHEMA = """
CREATE TABLE IF NOT EXISTS documents(
 id TEXT PRIMARY KEY, scope TEXT NOT NULL, name TEXT NOT NULL,
 version INTEGER NOT NULL, source TEXT NOT NULL, body TEXT NOT NULL,
 facts TEXT NOT NULL, valid_from TEXT, valid_until TEXT,
 state TEXT NOT NULL CHECK(state IN ('pending','confirmed','withdrawn')),
 public_allowed INTEGER NOT NULL DEFAULT 0 CHECK(public_allowed IN (0,1)),
 UNIQUE(scope,name,version));
CREATE INDEX IF NOT EXISTS documents_scope ON documents(scope,name,state);
"""


def short(v,limit=240):
    if not isinstance(v,str) or not v.strip() or len(v)>limit:
        raise ValueError("请填写完整资料字段")
    return v.strip()


def day(v):
    if not isinstance(v,str) or len(v)!=10:
        raise ValueError("日期应为 YYYY-MM-DD")
    return date.fromisoformat(v).isoformat()


def exact(v):
    return " ".join(v.split()).casefold()


@contextmanager
def database(work,write=False):
    folder=Path(work)/".local";folder.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(folder/"knowledge.sqlite3",timeout=3)) as db:
        db.row_factory=sqlite3.Row
        db.executescript(SCHEMA)
        if "public_allowed" not in {r[1] for r in db.execute("PRAGMA table_info(documents)")}:
            with db:
                db.execute("BEGIN IMMEDIATE")
                if "public_allowed" not in {r[1] for r in db.execute("PRAGMA table_info(documents)")}:
                    db.execute("ALTER TABLE documents ADD COLUMN public_allowed INTEGER NOT NULL DEFAULT 0 CHECK(public_allowed IN (0,1))")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db


def public(row, detail=True):
    out={k:row[k] for k in ("id","scope","name","version","source","valid_from","valid_until","state")}
    out["public_allowed"]=bool(row["public_allowed"])
    if detail:
        out.update(body=row["body"],facts=json.loads(row["facts"]))
    return out


def list_documents(work,scope):
    scope=short(scope,80)
    with database(work) as db:
        return {"scope":scope,"documents":[public(r,False) for r in db.execute(
            "SELECT * FROM documents WHERE scope=? ORDER BY name,version DESC",(scope,))]}


def get_document(work,scope,ident):
    with database(work) as db:
        row=db.execute("SELECT * FROM documents WHERE scope=? AND id=?",(short(scope,80),short(ident,40))).fetchone()
        if not row: raise LookupError("没有找到该业务范围内的资料")
        return public(row)


def sanitize_facts(items):
    if not isinstance(items,list) or len(items)>2000:raise ValueError("事实条目格式错误")
    result=[]
    for row in items:
        if not isinstance(row,dict) or not {"key","value"}<=row.keys()<={"key","value","unit","conditions","locator"}:
            raise ValueError("事实必须有名称和数值或明确内容")
        if not isinstance(row["value"],(str,int,float)) or isinstance(row["value"],bool):
            raise ValueError("不支持的事实值")
        if isinstance(row["value"],float) and not math.isfinite(row["value"]):raise ValueError("事实数值不合法")
        value=short(str(row["value"]),4000)
        item={"key":short(row["key"]),"value":value}
        for k in ("unit","conditions","locator"):
            raw=row.get(k,"")
            if not isinstance(raw,str) or len(raw)>1000:raise ValueError("事实附属字段无效")
            item[k]=raw.strip()
        if not item["locator"]:item["locator"]=f"第{len(result)+1}条"
        result.append(item)
    return result


def stage(work,scope,name,source,*,body="",facts=None,valid_from=None,valid_until=None,public_allowed=False):
    if type(public_allowed) is not bool:raise ValueError("公开使用状态无效")
    scope,name,source=short(scope,80),short(name),short(source,1000)
    if not isinstance(body,str) or len(body)>400000:
        raise ValueError("资料正文超过单份上限")
    facts=sanitize_facts([] if facts is None else facts)
    if not body.strip() and not facts:raise ValueError("资料为空")
    begin=day(valid_from) if valid_from else None
    end=day(valid_until) if valid_until else None
    if begin and end and begin>end:raise ValueError("生效日晚于截止日")
    ident=uuid4().hex
    with database(work,True) as db:
        version=1+db.execute("SELECT COALESCE(MAX(version),0) FROM documents WHERE scope=? AND name=?",(scope,name)).fetchone()[0]
        db.execute("INSERT INTO documents(id,scope,name,version,source,body,facts,valid_from,valid_until,state,public_allowed) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(ident,scope,name,version,source,body,
                   json.dumps(facts,ensure_ascii=False),begin,end,"pending",int(public_allowed)))
    return get_document(work,scope,ident)


def change(work,scope,ident,operation,*,replace=None):
    scope,ident=short(scope,80),short(ident,40)
    if operation not in {"confirm","withdraw"}:raise ValueError("未识别的资料操作")
    with database(work,True) as db:
        row=db.execute("SELECT * FROM documents WHERE scope=? AND id=?",(scope,ident)).fetchone()
        if not row:raise LookupError("资料不在本业务范围内")
        if operation=="withdraw":
            if replace:raise ValueError("停用不能替换资料")
            db.execute("UPDATE documents SET state='withdrawn' WHERE id=?",(ident,))
        else:
            prior=db.execute("SELECT id FROM documents WHERE scope=? AND name=? AND state='confirmed' AND id<>?",
                             (scope,row["name"],ident)).fetchall()
            if prior and (len(prior)!=1 or prior[0]["id"]!=replace):
                raise ValueError("同名资料已有生效版本，请明确选择替换版本")
            if replace and (not prior or prior[0]["id"]!=replace):
                raise ValueError("要替换的旧版本已变化")
            if prior:db.execute("UPDATE documents SET state='withdrawn' WHERE id=?",(replace,))
            db.execute("UPDATE documents SET state='confirmed' WHERE id=?",(ident,))
    return get_document(work,scope,ident)


def read_file(path):
    path=Path(path)
    if not path.is_file() or path.stat().st_size>6*1024*1024:
        raise ValueError("资料文件不存在或过大")
    return read_blob(path.name,path.read_bytes())


def read_blob(name,raw):
    if not isinstance(raw,bytes) or len(raw)>6*1024*1024:
        raise ValueError("资料文件超过上限")
    suffix=Path(name).suffix.lower()
    if suffix==".docx":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            info=z.getinfo("word/document.xml")
            if info.file_size>4*1024*1024:raise ValueError("文档正文过大")
            root=ET.fromstring(z.read(info))
        namespace="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        body="\n".join("".join(t.text or "" for t in p.iter(namespace+"t")) for p in root.iter(namespace+"p"))
        return {"body":body}
    raw=raw.decode("utf-8-sig")
    if suffix==".csv":
        rows=list(csv.DictReader(io.StringIO(raw)))
        if not rows or not {"key","value"}<=set(rows[0]):raise ValueError("CSV 表头需要 key,value；单位、条件和定位可选")
        if any(None in r for r in rows):raise ValueError("CSV 列数不一致")
        return {"facts":[{k:v or "" for k,v in row.items() if k in {"key","value","unit","conditions","locator"}} for row in rows]}
    if suffix==".json":
        obj=json.loads(raw)
        if isinstance(obj,list):return {"facts":obj}
        if not isinstance(obj,dict) or not obj.keys()<={"body","facts"}:raise ValueError("JSON 资料格式错误")
        return obj
    if suffix in {".txt",".md"}:return {"body":raw}
    raise ValueError("支持 CSV、JSON、TXT、Markdown、DOCX")


def source_fact(row,item,excerpt=False):
    return Fact(value=item["value"],source=row["source"],version=f'{row["name"]} v{row["version"]}',
                conditions=item.get("conditions",""),valid_until=row["valid_until"],unit=item.get("unit",""),
                locator=item.get("locator",""),key=item.get("key",""),valid_from=row["valid_from"],excerpt=excerpt)


class LocalKnowledge:
    def __init__(self,work):
        self.work=Path(work)

    def lookup(self,query):
        q=exact(short(query.question,240));scope=short(query.scope,80)
        if query.audience not in {"public","private"}:raise ValueError("资料使用范围无效")
        at=day(short(query.at,40)[:10]); active=[]; expired=[]; future=[]; pending=False; excerpts=[]; hidden=[]
        with database(self.work) as db:
            for doc in db.execute("SELECT * FROM documents WHERE scope=? AND state<>'withdrawn' ORDER BY name,version,id",(scope,)):
                items=[f for f in json.loads(doc["facts"]) if exact(f["key"])==q]
                hits=[]
                if not items and len(q)>=2:
                    for number,line in enumerate(doc["body"].splitlines(),1):
                        if q in exact(line):
                            text=line.strip()
                            if len(text)>1000:
                                pos=text.casefold().find(q)
                                if pos<0:continue
                                text=text[max(0,pos-200):max(0,pos-200)+1000]
                            hits.append({"key":query.question,"value":text,"locator":f"第{number}行"})
                            if len(hits)>=4:break
                if not items and not hits:continue
                if query.audience=="public" and not doc["public_allowed"]:
                    if doc["state"]=="confirmed" and items and (not doc["valid_from"] or at>=doc["valid_from"]) and (not doc["valid_until"] or at<=doc["valid_until"]):hidden.extend(source_fact(doc,x) for x in items)
                    continue
                if doc["state"]!="confirmed":pending=True;continue
                if doc["valid_from"] and at<doc["valid_from"]:
                    future.extend(source_fact(doc,x,not bool(items)) for x in items or hits)
                    continue
                if doc["valid_until"] and at>doc["valid_until"]:
                    expired.extend(source_fact(doc,x,not bool(items)) for x in items or hits)
                    continue
                if items:active.extend(source_fact(doc,x) for x in items)
                else:excerpts.extend(source_fact(doc,x,True) for x in hits)
        if query.audience=="public" and active and hidden and len({(f.value,f.unit,f.conditions) for f in active+hidden})>1:
            return Answer("conflict")
        if active:
            status="conflict" if len({(f.value,f.unit,f.conditions) for f in active})>1 else "confirmed"
            return Answer(status,tuple(active))
        if excerpts and query.audience=="private":return Answer("confirmed",tuple(excerpts))
        if expired:return Answer("expired",tuple(expired))
        if future:return Answer("not_yet_effective",tuple(future))
        return Answer("unconfirmed" if pending else "missing")


def operation(work,op,body):
    if not isinstance(body,dict):raise ValueError("资料操作格式错误")
    scope=body.get("scope")
    if op=="scopes":
        with database(work) as db:return {"scopes":[r[0] for r in db.execute("SELECT DISTINCT scope FROM documents ORDER BY scope")]}
    if op=="list":return list_documents(work,scope)
    if op=="get":return get_document(work,scope,body.get("id"))
    if op=="stage":
        content={"body":body.get("body",""),"facts":body.get("facts")}
        if "file" in body:
            if content["body"] or content["facts"]:raise ValueError("请选择文件或粘贴正文，不同时导入")
            file=body["file"]
            if not isinstance(file,dict) or set(file)!={"name","data"}:raise ValueError("资料文件格式错误")
            name=short(file["name"])
            if not isinstance(file["data"],str) or len(file["data"])>8*1024*1024:raise ValueError("资料文件过大")
            content=read_blob(name,base64.b64decode(file["data"],validate=True))
        return stage(work,scope,body.get("name"),body.get("source"),**content,
                     valid_from=body.get("valid_from"),valid_until=body.get("valid_until"),public_allowed=body.get("public_allowed",False))
    if op in {"confirm","withdraw"}:
        return change(work,scope,body.get("id"),op,replace=body.get("replace"))
    if op=="lookup":
        question=body.get("question")
        result=asdict(LocalKnowledge(work).lookup(Query(question,scope,body.get("at") or date.today().isoformat(),body.get("audience","private"))))
        if result["status"]=="confirmed":
            # References are persisted as JSON; canonicalize at their origin.
            # A tuple/list mismatch otherwise rejects an unchanged grounded reply.
            result["reference"]={"scope":scope,"question":question,"facts":json.loads(json.dumps(result["facts"],ensure_ascii=False))}
            if "audience" in body:result["reference"]["audience"]=body["audience"]
        elif body.get("audience")=="public":result["facts"]=[]
        return result
    raise ValueError("未识别的资料操作")


def references_valid(work,refs,*,audience=None,scope=None):
    """Compare the exact cited source/version/value at send time, not a guessed new fact."""
    if not isinstance(refs,list) or len(refs)>20:return False
    for ref in refs:
        if not isinstance(ref,dict) or set(ref) not in ({"scope","question","facts"},{"scope","question","facts","audience"}):return False
        if (audience is not None and ref.get("audience","private")!=audience) or (scope is not None and ref["scope"]!=scope):return False
        try:
            found=operation(work,"lookup",{"scope":ref["scope"],"question":ref["question"],**({"audience":ref["audience"]} if "audience" in ref else {})})
            if found["status"]!="confirmed":return False
            # JSON-compatible comparison preserves all citation fields including conditions.
            if json.dumps(found["facts"],sort_keys=True)!=json.dumps(ref["facts"],sort_keys=True):return False
        except (ValueError,TypeError,LookupError,sqlite3.Error):
            return False
    return True
