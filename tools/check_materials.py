"""Check versioned examples and local documentation in development and CI only."""

import json
import re
import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def load(name):
    return json.loads(read(name))


def check_links():
    files = [
        *ROOT.glob("*.md"),
        *(ROOT / "docs").rglob("*.md"),
        *(ROOT / "skills").rglob("SKILL.md"),
        *(ROOT / ".github").rglob("*.md"),
    ]
    for file in files:
        for link in re.findall(r"\[[^]]*]\(([^)]+)\)", read(file)):
            url = urlsplit(link)
            if url.scheme or not url.path:
                continue
            target = (file.parent / unquote(url.path)).resolve()
            if not target.is_relative_to(ROOT) or not target.exists():
                raise ValueError(f"{file.name}: missing local link {link}")
    return len(files)


def refs(value):
    if isinstance(value, dict):
        yield from refs(list(value.values()))
    elif isinstance(value, list):
        for child in value:
            yield from refs(child)
    elif isinstance(value, str) and value.startswith("$"):
        yield value[1:].split(".", 1)


def check_workflow(catalog, path):
    flow = yaml.safe_load(read(path))
    assert catalog["version"] == flow["version"] == 1
    actions = catalog["actions"]
    fields = {"params": set(flow.get("params", {}))}
    for step in flow["steps"]:
        name = step["id"]
        if "workflow" in step:
            child = yaml.safe_load(read(path.parent / step["workflow"]))
            action = {"kind": "read", "args": [], "optional": list(child.get("params", {})),
                      "outputs": list(child["outputs"])}
        else:
            action = actions[step["action"]]
        assert name not in fields and name != "item", name
        if action["kind"] == "publish":
            assert path.parent.name == "publish" and len(flow["steps"]) == 1, name
            fields["permit"] = set(action["args"])
            assert step["args"] == {k: "$permit." + k for k in action["args"]}
        else:
            assert action["kind"] in {"local", "read", "navigation"}, name
        args = step.get("args", {})
        assert set(action["args"]) <= args.keys(), name
        assert args.keys() <= set(action["args"] + action.get("optional", [])), name
        for src, key in refs(step.get("foreach")):
            assert key in fields[src], name
        scope = fields | ({"item": {"ref"}} if "foreach" in step else {})
        for src, key in refs(args):
            assert key in scope[src], name
        fields[name] = set(action["outputs"])

    for src, key in refs(flow.get("outputs", {})):
        assert key in fields[src], name
    return len(flow["steps"])


def check_examples():
    catalog = load("contracts/actions.json")
    actions = catalog["actions"]
    examples = list((ROOT / "examples").rglob("*.yaml"))
    steps = sum(check_workflow(catalog, path) for path in examples)
    data = load("examples/fixtures/review.json")
    for entry, attempts in load("examples/fixtures/faults.json")["failures"].items():
        action, target = entry.split("/")
        assert actions[action]["kind"] == "read" and attempts > 0
        assert target in {item["ref"] for item in data[action.split(".")[0]]}
    return len(actions), len(examples), steps


def check_interfaces():
    config = tomllib.loads(read("config/local.example.toml"))
    assert config["device"]["driver"] == "mock" and not config["device"]["serial"]
    assert config["execution"]["recovery_rounds"] == 1
    assert not config["reply"]["enabled"] and not config["trigger"]["enabled"]
    start, stop = load("examples/serial-events.json")
    assert start["boot"] == stop["boot"] and start["seq"] == stop["start_seq"]
    events = load("examples/reply-events.json")
    assert [e["event"] for e in events] == ["reply.requested", "reply.ready", "reply.result"]
    assert len({e["request_id"] for e in events}) == 1
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(read("contracts/store-v1.sql"))
        db.executescript(read("contracts/publish-v1.sql"))
        db.executescript(read("contracts/control-v1.sql"))
        db.executescript(read("contracts/replies-v1.sql"))
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        tables = db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        assert {"runs", "steps", "reply_events", "reply_routes", "dispatches", "run_control",
                "batch_parts", "button_events", "run_stats"} <= {
            row[0] for row in tables}


if __name__ == "__main__":
    documents = check_links()
    actions, examples, steps = check_examples()
    check_interfaces()
    print(f"OK: {documents} documents, {actions} actions, {examples} workflows, {steps} steps, "
          "fixtures, events, TOML and SQL")
