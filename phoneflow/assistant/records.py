"""Short transactions for local tasks. No lock survives a turn of the decision provider."""

import json
import sqlite3
import unicodedata
import re
from contextlib import closing, contextmanager
from uuid import uuid4

from ..storage import timestamp
from . import history, sources

SCHEMA = sources.ROOT / "contracts/assistant-v1.sql"
PROFILE_FIELDS = {"persona", "style", "rules", "memory", "avoid"}
BATCH_SIZE = 40
# A writing preference shared by all personas, separate from the user's profile.
SHARED_REPLY_STYLE = (
    "能短就短，省去套话。普通聊天尽量一句，通常 5-30 个汉字，用一个半角空格表示停顿，句子标点和中英文双引号用空格代替，合并连续空格，首尾不留空格。"
    "不管什么人设，能吐槽就吐槽，依据对方原话或帖子细节轻松调侃，别端着，不说教、不灌鸡汤。"
    "对方真难受时别硬逗，不乱猜人际关系或编造事实。确认的事实、数值和本次明确的写法优先。"
)


def format_casual_reply(value):
    """Remove sentence punctuation from AI-written casual private replies.

    Keep a decimal separator or an ASCII word's internal connector, where
    removing it would change the literal fact (e.g. 3.14, GPT-4).
    Never truncate or paraphrase the model's content in a mechanical formatter.
    """
    out=[]
    protected=set()
    for match in re.finditer(r"(?:https?://|www\.)[^\s，。！？、；]+|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",value):
        protected.update(range(match.start(),match.end()))
    for index,ch in enumerate(value):
        if index in protected:
            out.append(ch);continue
        left=value[index-1] if index else ''
        right=value[index+1] if index+1<len(value) else ''
        internal=(ch in ".-_'/" and left.isascii() and right.isascii() and left.isalnum() and right.isalnum())
        out.append(' ' if (unicodedata.category(ch).startswith('P') or ch in '~～') and not internal else ch)
    return ' '.join(''.join(out).split())


class StaleRevision(Exception):
    """Another tab, job owner or earlier retry already changed the task."""


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def fields(obj, required, optional=()):
    if not isinstance(obj, dict) or not set(required) <= obj.keys() <= set(required) | set(optional):
        raise ValueError


def text(value, maximum=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError
    return value.strip()


def number(value, maximum, minimum=1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError
    return value


@contextmanager
def database(work, *, write=False):
    folder = work / ".local"
    folder.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "assistant.sqlite3", timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA user_version").fetchone()[0] < 6:
            with db:
                db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA.read_text(encoding="utf-8"))
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db


def profile(db, name):
    row = db.execute("SELECT revision,body FROM profiles WHERE name=?", (text(name, 80),)).fetchone()
    if not row:
        raise LookupError
    return {"name": name, "revision": row["revision"], **json.loads(row["body"])}


def default_name(db):
    row = db.execute("SELECT name FROM default_profile WHERE slot=1").fetchone()
    return row[0] if row else None


def preferences(work, op, obj):
    if op == "profiles":
        fields(obj, ())
        with database(work) as db:
            selected = default_name(db)
            names = db.execute("SELECT name FROM profiles ORDER BY name IS ? DESC,name", (selected,))
            return {"profiles": [{**profile(db, name), "default": name == selected} for (name,) in names]}
    editable = PROFILE_FIELDS | {"use_by_default"}
    if op == "remember":
        fields(obj, (), editable | {"name"})
    else:
        fields(obj, {"name", "revision"}, editable if op == "save-profile" else ())
    with database(work, write=True) as db:
        name = text(obj.get("name", default_name(db) or "我的偏好"), 80)
        old = db.execute("SELECT revision,body FROM profiles WHERE name=?", (name,)).fetchone()
        revision = old["revision"] if old else 0
        if op != "remember" and number(obj["revision"], 2**31, 0) != revision:
            raise StaleRevision
        if op == "delete-profile":
            if not old:
                raise LookupError
            if db.execute("SELECT 1 FROM device_ai_bindings WHERE profile_name=? LIMIT 1",(name,)).fetchone():raise ValueError("该人设仍有手机绑定，请先重新绑定")
            db.execute("DELETE FROM profiles WHERE name=?", (name,))
            return {"removed": True}
        if not PROFILE_FIELDS.intersection(obj) and not (old and "use_by_default" in obj):
            raise ValueError
        default = obj.get("use_by_default", True if "name" not in obj else None)
        if "use_by_default" in obj and type(default) is not bool:
            raise ValueError
        body = json.loads(old["body"]) if old else {}
        for key in PROFILE_FIELDS.intersection(obj):
            if obj[key] in (None, ""):
                body.pop(key, None)
            else:
                body[key] = text(obj[key])
        db.execute("""INSERT INTO profiles VALUES (?,?,?) ON CONFLICT(name) DO UPDATE
                      SET revision=excluded.revision,body=excluded.body""", (name, revision + 1, pack(body)))
        if default is True:
            db.execute("INSERT OR REPLACE INTO default_profile VALUES(1,?)", (name,))
        elif default is False:
            db.execute("DELETE FROM default_profile WHERE name=?", (name,))
        return {"name": name, "revision": revision + 1, "default": default_name(db) == name}


def task_settings(db, obj, *, binding=None):
    # Explicit null means 'do not use my usual profile this time'.
    if binding is not None:
        from .reply_context import token
        if "profile" in obj and obj["profile"]!=binding["profile_name"]:raise ValueError("请在手机 AI 设置中更换人设")
        settings={**binding["profile"],"_ai_binding":token(binding)}
    else:
        name = obj["profile"] if "profile" in obj else default_name(db)
        settings = profile(db, text(name, 80)) if name is not None else {}
    temporary = obj.get("this_time", {})
    fields(temporary, (), PROFILE_FIELDS - {"memory"})
    for key, value in temporary.items():
        if binding is not None and key=="persona":raise ValueError("本次可调整写法，不能临时更换手机身份")
        value = text(value)
        if key in ("avoid", "rules") and settings.get(key):
            value = settings[key] + "\n" + value
        settings[key] = value
    for key in ("criteria", "instruction"):
        if key in obj:
            settings[key] = text(obj[key])
    rules = obj.get("targeting", {})
    fields(rules, (), {"per_post", "known_only", "direct_only"})
    if rules and obj.get("kind", "comment") != "comment":
        raise ValueError
    if "per_post" in rules:
        number(rules["per_post"], 1000)
    if any(type(rules[k]) is not bool for k in ("known_only", "direct_only") if k in rules):
        raise ValueError
    if rules:
        settings["targeting"] = rules
    if "recall" in obj:
        if type(obj["recall"]) is not bool or obj.get("kind", "comment") != "comment":
            raise ValueError
        if obj["recall"]:
            settings["recall"] = True
    if obj.get("by_author") or rules.get("known_only"):
        settings["by_author"] = True
    if obj.get("policy") == "draft":
        settings["shared_reply_style"] = SHARED_REPLY_STYLE
    return settings


def job(db, job_id):
    row = db.execute("SELECT * FROM jobs WHERE id=?", (text(job_id, 64),)).fetchone()
    if not row:
        raise LookupError
    return {**dict(row), "settings": json.loads(row["settings"]), "source": json.loads(row["source"])}


def summary(db, job_id):
    task = job(db, job_id)
    counts = dict(db.execute("SELECT state,count(*) FROM items WHERE job=? GROUP BY state", (job_id,)))
    platforms = dict(db.execute("SELECT platform,count(*) FROM items WHERE job=? GROUP BY platform", (job_id,)))
    source = task["source"]
    selection = {}
    if task["settings"].get("by_author"):
        known, unknown = db.execute(
            """SELECT count(DISTINCT json_extract(context,'$._author')),
                      count(*) - count(json_extract(context,'$._author')) FROM items WHERE job=?
               AND (state IN ('chosen','selected','drafted','kept') OR (state='hold' AND priority IS NOT NULL))""",
            (job_id,),
        ).fetchone()
        selection = {"authors": {"known": known, "unknown": unknown}}
    return {
        **selection,
        **{k: task[k] for k in ("id", "goal", "kind", "policy", "phase", "revision", "max_targets", "updated")},
        "paused": bool(task["paused"]),
        "device": source["device"],
        "mode": source["mode"],
        "run_id": source["run_id"],
        "source_status": source["source_status"],
        "searched_at": source.get("created_at") if task["kind"] != "message" else None,
        "keyword": source.get("keyword") if task["kind"] != "message" else None,
        "profile": task["settings"].get("name"),
        "counts": counts,
        "platforms": platforms,
        "total": sum(counts.values()),
        "can_publish": False,
    }


OPTIONS = {"kind", "policy", "limit", "platform", "private", "profile", "criteria", "instruction",
           "only_new", "by_author", "this_time", "targeting", "recall"}


def create(work, obj, *, part=None, frozen=None, upstream=None):
    fields(obj, {"run_id", "goal"}, OPTIONS)
    goal = text(obj["goal"], 600)
    kind, policy = obj.get("kind", "comment"), obj.get("policy", "discover")
    if kind not in ("post", "comment", "message") or policy not in ("discover", "draft"):
        raise ValueError
    cap = number(obj.get("limit", 10), 1000)
    src = upstream["source"] if upstream else sources.describe(work, text(obj["run_id"], 128))
    from .reply_context import resolve_source
    resolve_source(work,src)
    if kind != "message" and src["workflow"].startswith("wechat_"):
        raise PermissionError
    platform = text(obj["platform"], 48) if "platform" in obj else None
    items = upstream["items"] if upstream else list(
        sources.observations(work, src, kind, private=obj.get("private"), platform=platform)
    )
    only_new = obj.get("only_new", False)
    by_author = obj.get("by_author", False)
    if type(only_new) is not bool or type(by_author) is not bool or (by_author and kind != "comment"):
        raise ValueError
    protected = {}
    if kind == "comment" and items:
        protected = history.protected_replies(work, src, {str(row["post_ref"]) for _, row in items})

    def stored():
        for i, (key, row) in enumerate(items, 1):
            previous = protected.get((row["platform"], str(row.get("post_ref")), row.get("id"))) if protected else None
            if previous:
                row["previous_reply"] = previous
            state = "protected" if previous and (policy == "draft" or only_new) else "new"
            yield task_id, i, key, row["platform"], None if kind == "message" else pack(row), state

    task_id, now = uuid4().hex, timestamp()
    with database(work, write=True) as db:
        from .reply_context import from_database
        b=from_database(db,src.get("device_identity"))
        settings = task_settings(db,obj,binding=b) if b is not None or frozen is None else frozen
        db.execute(
            """INSERT INTO jobs(id,source,goal,kind,policy,settings,max_targets,phase,created,updated)
                      VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                task_id,
                pack(src),
                goal,
                kind,
                policy,
                pack(settings),
                cap,
                "discover" if items else "empty",
                now,
                now,
            ),
        )
        # Message bodies remain only in the original private report.
        db.executemany(
            "INSERT INTO items(job,number,origin_key,platform,context,state) VALUES(?,?,?,?,?,?)", stored()
        )
        history.reserve_previous(db, task_id, only_new, by_author=settings.get("by_author"),
                                 ignore=src.get("lineage", []))
        if upstream:
            from .handoff import adopt

            adopt(db, task_id, upstream)
        if items:
            db.execute(
                """UPDATE jobs SET phase=CASE
                    WHEN EXISTS(SELECT 1 FROM items WHERE job=? AND state='new') THEN 'discover'
                    WHEN EXISTS(SELECT 1 FROM items WHERE job=? AND state='selected') THEN 'draft'
                    ELSE 'done' END WHERE id=?""", (task_id, task_id, task_id)
            )
        db.execute("INSERT INTO events VALUES(?,1,'create',?,?)", (task_id, len(items), now))
        if part is not None:
            # Adoption and creation are one transaction, even if two windows continue together.
            linked = db.execute(
                """UPDATE sequence_parts SET job=?,request=NULL WHERE list_id=? AND position=?
                   AND job IS NULL AND issue IS NULL AND EXISTS
                   (SELECT 1 FROM sequences WHERE id=list_id AND state='active')""",
                (task_id, *part),
            )
            if not linked.rowcount:
                raise StaleRevision
        return summary(db, task_id)
