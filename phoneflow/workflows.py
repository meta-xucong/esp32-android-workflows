"""Load child definitions once into the parent snapshot, including nested calls."""

from pathlib import Path

import yaml


def load(path: Path, ancestors=()):
    path = path.resolve()
    if path in ancestors:
        raise ValueError("Recursive workflow reference")
    flow = yaml.safe_load(path.read_text(encoding="utf-8"))
    for step in flow["steps"]:
        if "workflow" in step:
            child = path.parent / step["workflow"]
            step["workflow"] = load(child, (*ancestors, path))
    return flow
