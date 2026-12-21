"""Short transactions for local tasks. No lock survives a turn of the decision provider."""

import json
import sqlite3
from contextlib import closing, contextmanager
from uuid import uuid4

from ..storage import timestamp
from . import history, sources

SCHEMA = sources.ROOT / "contracts/assistant-v1.sql"
PROFILE_FIELDS = {"persona", "style", "rules", "memory"}
BATCH_SIZE = 40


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
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():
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


def preferences(work, op, obj):
    if op == "profiles":
        fields(obj, ())
        with database(work) as db:
            return {
                "profiles": [profile(db, r[0]) for r in db.execute("SELECT name FROM profiles ORDER BY name")]
            }
    fields(obj, {"name", "revision"}, PROFILE_FIELDS if op == "save-profile" else ())
    name = text(obj["name"], 80)
    revision = number(obj["revision"], 2**31, 0)
    with database(work, write=True) as db:
        old = db.execute("SELECT revision,body FROM profiles WHERE name=?", (name,)).fetchone()
        if (old["revision"] if old else 0) != revision:
            raise StaleRevision
        if op == "delete-profile":
            if not old:
                raise LookupError
            db.execute("DELETE FROM profiles WHERE name=?", (name,))
            return {"removed": True}
        if not PROFILE_FIELDS.intersection(obj):
            raise ValueError
        body = json.loads(old["body"]) if old else {}
        for key in PROFILE_FIELDS.intersection(obj):
            if obj[key] in (None, ""):
                body.pop(key, None)
            else:
                body[key] = text(obj[key])
        db.execute("INSERT OR REPLACE INTO profiles VALUES (?,?,?)", (name, revision + 1, pack(body)))
        return {"name": name, "revision": revision + 1}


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
    return {
        **{k: task[k] for k in ("id", "goal", "kind", "policy", "phase", "revision", "max_targets", "updated")},
        "paused": bool(task["paused"]),
        "device": source["device"],
        "mode": source["mode"],
        "run_id": source["run_id"],
        "source_status": source["source_status"],
        "profile": task["settings"].get("name"),
        "counts": counts,
        "platforms": platforms,
        "total": sum(counts.values()),
        "can_publish": False,
    }


def create(work, obj):
    fields(
        obj,
        {"run_id", "goal"},
        {"kind", "policy", "limit", "platform", "private", "profile", "criteria", "instruction", "only_new"},
    )
    goal = text(obj["goal"], 600)
    kind, policy = obj.get("kind", "comment"), obj.get("policy", "discover")
    if kind not in ("post", "comment", "message") or policy not in ("discover", "draft"):
        raise ValueError
    cap = number(obj.get("limit", 10), 1000)
    src = sources.describe(work, text(obj["run_id"], 128))
    platform = text(obj["platform"], 48) if "platform" in obj else None
    items = list(sources.observations(work, src, kind, private=obj.get("private"), platform=platform))
    only_new = obj.get("only_new", False)
    if type(only_new) is not bool:
        raise ValueError
    protected = history.protected_replies(work, src) if kind == "comment" else {}

    def stored():
        for i, (key, row) in enumerate(items, 1):
            previous = protected.get((row["platform"], str(row.get("post_ref")), str(row.get("id"))))
            if previous:
                row["previous_reply"] = previous
            state = "protected" if previous and policy == "draft" else "new"
            yield task_id, i, key, row["platform"], None if kind == "message" else pack(row), state

    task_id, now = uuid4().hex, timestamp()
    with database(work, write=True) as db:
        settings = profile(db, text(obj["profile"], 80)) if "profile" in obj else {}
        for key in ("criteria", "instruction"):
            if key in obj:
                settings[key] = text(obj[key])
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
        history.reserve_previous(db, task_id, only_new)
        if (
            items
            and not db.execute("SELECT 1 FROM items WHERE job=? AND state='new' LIMIT 1", (task_id,)).fetchone()
        ):
            db.execute("UPDATE jobs SET phase='done' WHERE id=?", (task_id,))
        db.execute("INSERT INTO events VALUES(?,1,'create',?,?)", (task_id, len(items), now))
        return summary(db, task_id)
