"""Read-only keyword batches with independently stoppable workflow namespaces."""
import time

from . import quality, tasks, workflows
from .device.commands import StopRequested
from .platforms import SOURCES


def prepare(plan, examples, *, cache=None):
    words = plan["keywords"]
    sources = plan.get("platforms", list(SOURCES))
    if (not isinstance(words, list) or not words or not isinstance(sources, list) or not sources
            or not all(isinstance(w, str) and w.strip() for w in words)):
        raise ValueError("Expected keywords and sources")
    words = list(dict.fromkeys(w.strip() for w in words))
    sources = list(dict.fromkeys(sources))
    templates, limits, parts = {}, {}, []
    for source in sources:
        if cache is not None and source in cache:
            templates[source] = cache[source]
        else:
            templates[source] = workflows.load(examples / "flows" / SOURCES[source].workflow)
            if cache is not None:
                cache[source] = templates[source]
        values = {**plan, **plan.get("overrides", {}).get(source, {})}
        limits[source] = {name: int(values.get(name, default))
                          for name, default in (("posts", 2), ("screens", 3), ("comment_screens", 2))}
        if min(limits[source].values()) <= 0:
            raise ValueError("Positive batch limits required")
        limits[source]["comment_limit"] = int(values.get("comment_limit", 0))
    for i, keyword in enumerate(words, 1):
        for source in sources:
            options = limits[source]
            parts.append({"id": f"p{len(parts)+1:02}", "topic": i, "platform": source,
                          "params": {"keyword": keyword, "limit": options["posts"],
                                     "comment_limit": options["comment_limit"],
                                     "screens": options["screens"], "comment_screens": options["comment_screens"]}})
    seconds = int(plan.get("seconds", 180))
    if seconds <= 0:
        raise ValueError("Positive batch budget required")
    report = {"name": "batch_review", "version": 1,
              "params": {"keyword": " / ".join(words), "posts": {
                  p: limits[p]["posts"] * len(words) for p in sources}},
              "steps": [
                  {"id": "combined", "action": "data.research", "args": {"groups": "$params.groups"}},
                  {"id": "report", "action": "report.xlsx", "args": {
                      "keyword": "$params.keyword", "limit": "$params.posts", "rows": "$combined.rows",
                      "items": "$combined.items", "platforms": "$combined.platforms", "topics": "$combined.topics"}}
              ]}
    return {"flow": report, "batch": {"parts": parts, "templates": templates, "seconds": seconds}}


def initialize(store, run_id, spec, selected):
    if selected is not None and selected not in {p["id"] for p in spec["parts"]}:
        raise LookupError("Unknown batch part")
    with store.db as db:
        db.executemany(
            """INSERT OR IGNORE INTO batch_parts(run_id,part,platform,topic,status)
               VALUES (?,?,?,?,'queued')""",
            [(run_id, p["id"], p["platform"], p["topic"]) for p in spec["parts"]])
        db.execute("""UPDATE batch_parts SET status='queued',stop=0 WHERE run_id=?
                      AND status NOT IN ('completed','partial') AND (? IS NULL OR part=?)""",
                   (run_id, selected, selected))
        db.execute("UPDATE batch_parts SET status='interrupted' WHERE run_id=? AND status='running'", (run_id,))


def groups(spec, states, saved):
    """Shared projection for the final report and the independent archive reader."""
    statuses = {p["id"]: p["status"] for p in states}
    result = []
    for part in spec["parts"]:
        key = part["id"]
        search = saved.get((key + "/selected", "-"))
        items = (search.output or {}).get("items", []) if search else []
        notes = []
        for ref, _ in quality.referenced(items):
            read = saved.get((key + "/collected", ref))
            if read and read.status in {"completed", "reading", "deferred"} and read.output:
                notes.extend(read.output["notes"])
        result.append({"platform": part["platform"], "keyword": part["params"]["keyword"],
                       "limit": part["params"]["limit"], "part": key, "status": statuses.get(key, "queued"),
                       "items": items, "notes": notes})
    return result


class PartStop:
    def __init__(self, parent, db, run_id, part):
        self.parent, self.db = parent, db
        self.key, self.next_read, self.stopped = (run_id, part), 0, False

    def is_set(self):
        now = time.monotonic()
        if now >= self.next_read:
            self.next_read = now + .08
            self.stopped = bool(self.db.execute(
                "SELECT stop FROM batch_parts WHERE run_id=? AND part=?", self.key).fetchone()[0])
        return self.stopped or self.parent.is_set()

    def set(self):
        self.parent.set()

    def wait(self, delay):
        self.parent.wait(min(delay, .08))
        return self.is_set()


def run(runner, snapshot, selected):
    spec, db, rid = snapshot["batch"], runner.store.db, runner.run_id
    control = runner.control
    control.deadline = min(control.deadline, time.monotonic() + spec["seconds"])
    parent = control.stop
    states = {p["id"]: p["status"] for p in tasks.parts(db, rid)}
    # A stopped resume must not report the previous invocation's totals as current.
    for name in ("combined", "report"):
        runner.results.pop((name, "-"), None)
    try:
        for part in spec["parts"]:
            key = part["id"]
            if runner.paused:
                break
            if (selected and key != selected) or states[key] != "queued":
                continue
            with db:
                db.execute("UPDATE batch_parts SET status='running' WHERE run_id=? AND part=?", (rid, key))
            control.stop = PartStop(parent, db, rid, key)
            state = "interrupted"
            started = time.perf_counter_ns()
            try:
                runner.run_steps(spec["templates"][part["platform"]], key + "/", part["params"])
                if not runner.paused:
                    # Include earlier attempts on resume without scanning all prior groups.
                    errors = db.execute("""SELECT 1 FROM steps WHERE run_id=? AND step_id GLOB ?
                                           AND error_code IS NOT NULL LIMIT 1""", (rid, key + "/*")).fetchone()
                    state = "partial" if errors else "completed"
            except StopRequested:
                if parent.is_set() or not control.stop.stopped:
                    raise
            finally:
                control.stop = parent
                runner.foreground.release()
                if "stress" in snapshot:
                    control.metrics[key + "_us"] += (time.perf_counter_ns() - started) // 1000
                with db:
                    db.execute("UPDATE batch_parts SET status=? WHERE run_id=? AND part=?", (state, rid, key))
        # Only the pure aggregation and output steps are rebuilt on resume.
        values = groups(spec, tasks.parts(db, rid), runner.results)
        runner.run_steps(snapshot["flow"], params={"groups": values})
    finally:
        runner.foreground.release()
