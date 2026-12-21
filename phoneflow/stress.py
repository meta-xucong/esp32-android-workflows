"""Bounded research workload and content-free telemetry for the real batch runner."""

import json
import sys
from collections import Counter
from math import ceil
from pathlib import Path

from . import batch, entry, live, local, offline, quality, tasks

STRESS_SOURCES = ("douyin", "xhs")
ACTIONS = {"douyin.search", "douyin.review", "xhs.search", "xhs.review", "data.research", "report.xlsx"}


def synthetic(plan, comments):
    """Adjacent topics share one result. An extra screen is reserved for recollection."""
    words, count = plan["keywords"], plan["posts"]
    screens = plan["comment_screens"]
    data = {platform: [] for platform in STRESS_SOURCES}
    for platform, posts in data.items():
        for i, word in enumerate(words):
            for rank in range(count):
                if rank == 0 and i % 2:
                    continue
                title = word if rank else " ".join(words[i:i+2])
                rows = [{"id": str(j), "screen": 1 + j * screens // comments,
                         "text": f"第{j}条模拟文字讨论。", "likes": j % 9} for j in range(comments)]
                if screens > 1:
                    rows.append({**rows[0], "screen": 2})
                rows.append({"id": "extra", "screen": screens + 1, "text": "下一屏的补采样本"})
                posts.append({"ref": f"t{i}-{rank}", "title": f"{title} 作品{rank}",
                              "screen": 1 + rank % plan["screens"], "likes": count - rank,
                              "kind": "video" if platform == "douyin" or rank % 2 else "note",
                              "author_name": "模拟作者", "author_ref": f"a{i}-{rank}",
                              "comments": rows})
            for kind in ("ad", "live"):
                posts.append({"ref": f"{kind}-{i}", "title": word, "likes": count + 1,
                              "kind": kind, "ad": kind == "ad", "comments": []})
    return data


def start(work_dir, *, posts=2, screens=2, comment_screens=2, seconds=180, keywords=None,
          topics=None, comments=None, faults=False, device=None, config=Path("config/local.toml")):
    if device:
        if not keywords or topics is not None or comments is not None or faults:
            raise ValueError("Use explicit keywords and no synthetic options on ADB")
    else:
        topics = 8 if topics is None else topics
        comments = 50 if comments is None else comments
        if keywords is not None or min(topics, comments) < 1:
            raise ValueError("Use positive synthetic counts offline")
        keywords = [f"主题{i:05}集" for i in range(topics)]
    plan = dict(keywords=keywords, platforms=list(STRESS_SOURCES), posts=posts, screens=screens, comment_screens=comment_screens,
                seconds=seconds)
    snapshot = batch.prepare(plan, entry.EXAMPLES)
    if device:
        return live.execute(work_dir, snapshot={**snapshot, "stress": "live"}, alias=device, config=config)
    snapshot.update(stress="faults" if faults else "clean", fixture=synthetic(plan, comments))
    if faults:
        snapshot["failures"] = {"p01/douyin.search/-": 1, f"p02/xhs.review/t0-{posts-1}": 2}
    return offline.execute(work_dir, snapshot=snapshot)


def peak_rss_kib():
    """Process high-water mark, including imports. Unsupported systems return null."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class MemoryCounters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                            ("peak", ctypes.c_size_t), ("rest", ctypes.c_size_t * 7)]

            info = MemoryCounters()
            info.cb = ctypes.sizeof(info)
            handle = wintypes.HANDLE(-1)  # Current process pseudo-handle.
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(info), info.cb):
                return info.peak // 1024
        elif sys.platform in ("linux", "darwin"):
            import resource
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            return peak // 1024 if sys.platform == "darwin" else peak
    except (OSError, ImportError, AttributeError):
        pass
    return None


def save(runner, snapshot, result, elapsed_ms, counters):
    """Use in-memory checkpoints only, even if cancellation prevented the final export."""
    parts = result["parts"]
    previous, resumes, totals = tasks.totals(runner.store.db, runner.run_id)
    totals.update(counters)
    groups = batch.groups(snapshot["batch"], parts, runner.results)
    combined = runner.results.get(("combined", "-"))
    data = combined.output if combined and combined.output else local.research(None, groups=groups)
    metrics = quality.metrics(quality.notes(data), data["platforms"])
    details, durations = [], []
    hits = samples = overlap = 0
    for part, group, topic in zip(parts, groups, data["topics"], strict=True):
        duration = totals.pop(part["id"] + "_us", 0) / 1000
        if part["status"] in ("completed", "partial"):
            durations.append(duration)
        posts = len(topic["matches"])
        comments = sum(item["comments"] for item in topic["matches"])
        hits += posts
        samples += comments
        overlap += sum(len(n["comments"]) for n in group["notes"]) - comments
        details.append({**part, "elapsed_ms": duration, "posts": posts, "comments": comments,
                        "gaps": sum(bool(h["gaps"]) for h in topic["matches"])})
    details_path = runner.output_dir / "stress.json"
    summary = {"scenario": snapshot["stress"], "elapsed_ms": previous + elapsed_ms, "resumes": resumes,
               "process_peak_kib": peak_rss_kib(), "cpu_ms": totals["cpu_ms"],
               "p95_part_ms": sorted(durations)[ceil(len(durations) * .95)-1] if durations else None,
               "post_hits": hits, "repeat_posts": hits - metrics["posts"],
               "repeat_comments": samples - metrics["comments"],
               "screen_overlap": overlap + totals["comment_overlap"],
               "part_states": dict(Counter(p["status"] for p in parts))}
    output = {**summary, **metrics, "run_id": runner.run_id, "status": result["status"],
              "errors": result.get("errors", {}), "counters": dict(totals), "parts": details}
    runner.output_dir.mkdir(parents=True, exist_ok=True)
    temp = details_path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    temp.replace(details_path)
    return {**summary, "path": str(details_path)}
