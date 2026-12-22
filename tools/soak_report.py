"""Summarize an M10.7 measurement snapshot without opening any live task store."""

import argparse
import json
import math
from datetime import UTC, datetime
from pathlib import Path
from statistics import median


STATES = {"running": "进行中", "passed": "已通过", "failed": "失败",
          "stopped": "已停止", "unknown": "状态待确认"}
METRICS = {"rss_mib": "内存 MiB", "threads": "线程", "handles": "句柄", "size_mib": "磁盘 MiB"}


LIMITS = {"handles": 32, "threads": 4, "rss_mib": 64}
# Frozen M10.7 measurement contract. Do not import or execute the measurement runner.
PHASES = {"quick": (0, 0, 300), "8h": (28800, 30, 960), "24h": (86400, 120, 720)}
EVENTS = {"crash_unknown", "disconnect_resume", "locked_export", "process_contention"}


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def read_samples(path, count, finished, warnings):
    rows = []
    try:
        with path.open("rb") as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    warnings.add("末行未写完")
                    break
                try:
                    row = json.loads(line)
                    n = row["batch"]
                    if type(n) is not int or n < 1:
                        raise ValueError
                except (ValueError, KeyError, TypeError):
                    warnings.add("采样行损坏")
                    continue
                if n > count:
                    if finished:
                        warnings.add("末次采样超出阶段记录")
                    break
                rows.append(row)
    except OSError:
        if count:
            warnings.add("采样文件不可读")
    if count and (not rows or rows[-1]["batch"] != count):
        warnings.add("缺少末次采样")
    return rows


def evidence(phase, rows, warnings):
    duration, cadence, target = PHASES[phase["name"]]
    n, elapsed = phase["batches"], phase.get("elapsed_s")
    minimum = math.ceil(target * .99) if duration else target
    if not minimum <= n <= target or phase["cadence_s"] != cadence or phase.get("target_s") != duration:
        warnings.add("目标时长、周期或有效批次数不符")
    if not number(elapsed) or elapsed <= 0 or elapsed < duration:
        warnings.add("阶段实测时长不足")
    if phase.get("database") != "ok" or any(type(phase.get(k)) is not int or phase[k] != 0
                                             for k in ("calls", "submissions")):
        warnings.add("数据库或外部调用记录异常")
    if phase.get("comments") != n * 384 - 32 * (n // 5) or phase.get("gaps") != n // 5:
        warnings.add("评论或缺口总数矛盾")
    expected = list(range(1, min(n, target) + 1)) if duration else [1, *range(25, 301, 25)]
    if [r["batch"] for r in rows] != expected or not rows or phase.get("last") != rows[-1]:
        warnings.add("采样序号不连续或末次记录不一致")
    checks = 0
    previous = None
    for row in rows:
        i, t = row["batch"], row.get("elapsed_s")
        if (not number(t) or t < 0 or number(elapsed) and t > elapsed
                or previous is not None and t <= previous):
            warnings.add("采样时间线无效")
        elif duration and (t < (i - 1) * cadence - .01 or
                           t - (previous or 0) > cadence + max(90, cadence)):
            warnings.add("采样中断或提前")
        previous = t if number(t) else None
        if row.get("injected_timeouts") is not (i % 5 == 0):
            warnings.add("故障注入批号不符")
        required = bool(cadence and (i - 1) % (3600 // cadence) == 0)
        events = row.get("events")
        if not isinstance(events, list) or sorted(events) != (sorted(EVENTS) if required else []):
            warnings.add("故障演练记录不完整")
        elif required:
            checks += 1
        if (type(row.get("active")) is not int or row["active"] != 0 or
                any(not number(row.get(k)) or row[k] < 0 for k in METRICS) or row["size_mib"] > 512):
            warnings.add("任务残留或资源采样异常")
    if type(phase.get("fault_checks")) is not int or phase["fault_checks"] != checks or checks != duration // 3600:
        warnings.add("故障演练轮数不符")
    if duration:
        if previous is None or duration - previous > cadence + max(90, cadence):
            warnings.add("末次采样过早")
        drift = phase.get("median_drift", {})
        for key, limit in LIMITS.items():
            valid = [(r["elapsed_s"], r[key]) for r in rows if number(r.get("elapsed_s")) and number(r.get(key))]
            first = [v for t, v in valid if 300 <= t < 3900]
            last = [v for t, v in valid if t >= duration - 3600]
            if (not first or not last or not isinstance(drift, dict) or not number(drift.get(key))
                    or drift[key] != round(median(last) - median(first), 2) or drift[key] > limit):
                warnings.add("资源中位数变化异常或缺失")


def phase_summary(root, phase):
    name = phase["name"]
    if name not in PHASES:
        raise ValueError
    n, cadence = phase["batches"], phase["cadence_s"]
    done, partial = phase.get("completed", 0), phase.get("partial", 0)
    if any(type(x) is not int or x < 0 for x in (n, cadence, done, partial)):
        raise ValueError
    warnings = set()
    finished = phase["status"] == "passed"
    rows = read_samples(root / name / "samples.jsonl", n, finished, warnings)
    first, last = (rows[0], rows[-1]) if rows else ({}, {})
    expected = n // 5
    if done + partial != n or expected != partial:
        warnings.add("批次或预期故障数不符")
    if finished:
        evidence(phase, rows, warnings)
    current, change = {}, {}
    for key in METRICS:
        value, start = last.get(key), first.get(key)
        if number(value):
            current[key] = value
            if number(start):
                change[key] = round(value - start, 2)
    return {"name": name, "status": phase["status"], "batches": n, "completed": done,
            "partial": partial, "expected_partial": expected, "cadence_s": cadence,
            "fault_checks": phase.get("fault_checks"), "database": phase.get("database"),
            "calls": phase.get("calls"), "submissions": phase.get("submissions"), "samples": len(rows),
            "elapsed_s": phase.get("elapsed_s", last.get("elapsed_s")),
            "sample_elapsed_s": last.get("elapsed_s"), "resources": current,
            "change_since_first": change, "median_drift": phase.get("median_drift", {}),
            "warnings": sorted(warnings)}


def report(root, now=None, *, scope="long"):
    if scope not in ("long", "quick"):
        raise ValueError("Unsupported measurement scope")
    expected = list(PHASES) if scope == "long" else ["quick"]
    source = root / "status.json"
    result = {"source": str(source.resolve()), "status": "unknown", "phases": [], "warnings": [],
              "scope": scope, "evidence": "incomplete", "source_status": "unknown",
              "version": "unknown", "commit": "unknown"}
    try:
        data = json.loads(source.read_bytes())
        state = data["status"]
        result.update(source_status=state, version=data.get("version") or "unknown",
                      commit=data.get("commit") or "unknown")
        updated = datetime.fromisoformat(data["updated_utc"])
        age = ((now or datetime.now(UTC)) - updated).total_seconds()
        phases = [phase_summary(root, p) for p in data["phases"]]
        current = phases[-1]
        result.update(phases=phases, updated_utc=updated.astimezone(UTC).isoformat(),
                      current=current["name"], error=data.get("error"))
        if state in ("failed", "stopped"):
            result["status"] = state
        elif ([p["name"] for p in phases] not in (["quick"], ["quick", "8h"], ["quick", "8h", "24h"])
              or any(p["status"] != "passed" for p in phases[:-1])):
            result["warnings"].append("阶段顺序或状态异常")
        elif state == "passed":
            if [p["name"] for p in phases] != expected:
                result["warnings"].append("实际阶段未覆盖所选验收范围")
            elif data.get("error") or any(p["status"] != "passed" or p["warnings"] for p in phases):
                result["warnings"].append("阶段证据不足或记录矛盾")
            elif not data.get("started_utc"):
                result["warnings"].append("缺少开始时间")
            elif ((updated - datetime.fromisoformat(data["started_utc"])).total_seconds() + .05
                  >= sum(p["elapsed_s"] for p in phases)):
                result.update(status="passed", evidence="sufficient")
            else:
                result["warnings"].append("最终记录与阶段数据不一致")
        elif state == "running" and current["status"] in ("running", "passed"):
            # Same grace as run_phase, measured from the last status update.
            cadence = current["cadence_s"]
            if age < -5 or age > cadence + max(90, cadence):
                result["warnings"].append("快照已过期或时钟异常")
            else:
                result["status"] = "running"
        else:
            result["warnings"].append("未知运行状态")
    except (OSError, ValueError, IndexError, KeyError, TypeError, AttributeError, OverflowError):
        result["warnings"].append("状态文件缺失或格式不完整")
    return result


def render(result):
    scope = "仅快测" if result["scope"] == "quick" else "完整长测"
    lines = [f"离线测试（{scope}）  {STATES[result['status']]}  {result.get('current', '')}",
             f"版本 {result['version']}  提交 {result['commit']}  原始状态 {result['source_status']}  "
             f"证据{'充分' if result['evidence'] == 'sufficient' else '待补全'}",
             f"状态更新时间  {result.get('updated_utc', '暂无数据')}"]
    for phase in result["phases"]:
        view = {k: "未知" if v is None else v for k, v in phase.items()}
        lines.append("{name}  {batches} 批，完整 {completed}，部分 {partial}，"
                     "预期注入 {expected_partial}，故障演练 {fault_checks} 轮".format(**view))
        lines.append("  实测 {elapsed_s} 秒，采样 {samples} 次，数据库 {database}，"
                     "调用 {calls}，提交 {submissions}".format(**view))
        if phase["sample_elapsed_s"] is not None:
            lines.append(f"  末次采样在阶段开始后 {phase['sample_elapsed_s']} 秒")
        for field, title in (("resources", "末次采样"), ("change_since_first", "相对首样变化"),
                             ("median_drift", "首尾窗口中位数变化")):
            values = [f"{label} {phase[field][k]}" for k, label in METRICS.items()
                      if isinstance(phase[field], dict) and k in phase[field]]
            if values:
                lines.append(f"  {title}  " + "，".join(values))
        lines.extend("  " + item for item in phase["warnings"])
    if result.get("error"):
        lines.append(f"异常  {result['error']}")
    return "\n".join(lines + result["warnings"] + ["数据来源  " + result["source"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurement", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--scope", choices=("quick", "long"), default="long")
    args = parser.parse_args()
    result = report(args.measurement, scope=args.scope)
    print(json.dumps(result, ensure_ascii=False) if args.json else render(result))
    return {"passed": 0, "running": 0, "failed": 1}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
