"""Single entry point for CLI, installed skill, local shortcuts and button events."""

import json
import tomllib
from pathlib import Path

from . import live, offline, workflows
from .device.commands import Control

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PRESETS = {
    "open_primary_wechat": "wechat.yaml",
    "douyin_feed": "douyin-browse.yaml",
    "douyin_review": "douyin-review.yaml",
    "xhs_visible_posts": "xhs-search.yaml",
    "xhs_note_review": "xhs-review.yaml",
    "cross_platform_review": "joint-review.yaml",
}


def launch(work_dir, *, preset=None, workflow=None, run_id=None, params=None, fixture=None, batch_plan=None, part=None,
           faults=None, config=Path("config/local.toml"), device=None, permit=None, stop=None):
    if sum(v is not None for v in (preset, workflow, run_id, batch_plan)) != 1:
        raise ValueError("Choose one workflow, preset or saved run")
    if part is not None and not run_id:
        raise ValueError("Select a batch part on resume")
    if device and (fixture or faults):
        raise ValueError("Fixtures only apply to offline runs")
    snapshot = None
    if run_id is None:
        defaults = {}
        if preset:
            if permit:
                raise PermissionError
            workflow = EXAMPLES / PRESETS[preset]
            if device:
                local = tomllib.loads(config.read_text(encoding="utf-8"))
                defaults = local.get("presets", {}).get(preset, {})
        if batch_plan is not None:
            if permit:
                raise PermissionError
            from .batch import prepare
            snapshot = prepare(batch_plan, EXAMPLES)
        else:
            snapshot = {"flow": workflows.load(workflow)}
        flow = snapshot["flow"]
        fields = flow.get("params", {})
        for name, value in {**defaults, **(params or {})}.items():
            fields[name] = int(value) if type(fields[name]) is int else str(value)
        if not device:
            sample = fixture or EXAMPLES / "fixtures" / "review.json"
            snapshot["fixture"] = json.loads(sample.read_text(encoding="utf-8"))
            if faults:
                snapshot["failures"] = json.loads(faults.read_text(encoding="utf-8"))["failures"]
    if device:
        return live.execute(work_dir, snapshot=snapshot, run_id=run_id, alias=device,
                            config=config, permit=permit, stop=stop, part=part)
    return offline.execute(work_dir, snapshot=snapshot, run_id=run_id, permit=permit,
                           control=Control(stop=stop), part=part)
