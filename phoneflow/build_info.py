"""Record runner provenance without spawning git or probing a device."""
import re
from functools import cache
from pathlib import Path

ARCHIVE_COMMIT = "$Format:%H$"
CAPABILITIES = ("workflow-v1", "when", "max_items", "budget", "batch", "repair", "frozen-fleet",
                "field-paths", "comparisons", "coverage")
REVISION = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def checkout_commit(root):
    git = root / ".git"
    if git.is_file():
        git = root / git.read_text(encoding="utf8").strip().removeprefix("gitdir: ")
    head = (git / "HEAD").read_text(encoding="utf8").strip()
    if head.startswith("ref: refs/"):
        ref = head.removeprefix("ref: ")
        if (git / "commondir").is_file():
            git = git / (git / "commondir").read_text(encoding="utf8").strip()
        if (git / ref).is_file():
            head = (git / ref).read_text(encoding="utf8").strip()
        else:
            for row in (git / "packed-refs").read_text(encoding="utf8").splitlines():
                if row.endswith(" " + ref):
                    head = row.split()[0]
                    break
    return head if REVISION.fullmatch(head) else "unknown"


@cache
def commit():
    if REVISION.fullmatch(ARCHIVE_COMMIT):
        return ARCHIVE_COMMIT
    try:
        return checkout_commit(Path(__file__).resolve().parents[1])
    except (OSError, UnicodeError):
        return "unknown"


def requirements(snapshot):
    needed = {"workflow-v1"}
    if "repair" in snapshot:
        needed.add("repair")
    flows = [snapshot["flow"]]
    if "batch" in snapshot:
        needed.add("batch")
        flows.extend(snapshot["batch"].get("templates", {}).values())
    while flows:
        flow = flows.pop()
        if "budget" in flow:
            needed.add("budget")
        for step in flow.get("steps", ()):
            if step.get("action") == "data.select" or "key_fields" in step:
                needed.add("field-paths")
            if {"all", "any"}.intersection(step.get("when", {})):
                needed.add("comparisons")
            if "coverage" in step.get("args", {}):
                needed.add("coverage")
            needed.update(k for k in ("when", "max_items") if k in step)
            if isinstance(step.get("workflow"), dict):
                flows.append(step["workflow"])
    return sorted(needed)
