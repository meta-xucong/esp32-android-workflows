"""Read a local evidence manifest. Never launch a test, device or external command."""
import argparse
import json
import math
import re
from pathlib import Path

if __package__:
    from . import soak_report
else:
    import soak_report


STATES = {"passed": "通过", "failed": "失败", "skipped": "有跳过", "untested": "未测",
          "stopped": "已中断", "running": "进行中", "unknown": "证据不足"}
RAN = re.compile(r"^Ran (\d+) tests? in ([0-9.]+)s$", re.M)
END = re.compile(r"(OK|FAILED)(?: \((.+)\))?")
COUNTS = ("passed", "failed", "skipped", "untested")


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def unit_log(text, planned):
    # Require exactly one final unittest summary. Never print tracebacks or case input.
    if "KeyboardInterrupt" in text:
        return {"status": "stopped"}
    matches = list(RAN.finditer(text))
    if len(matches) != 1:
        return {"status": "unknown"}
    match, = matches
    total, seconds = int(match[1]), float(match[2])
    if not number(seconds) or not total or (planned is not None and total > planned):
        return {"status": "unknown"}
    end = END.fullmatch(text[match.end():].strip())
    if not end:
        return {"status": "stopped", "seconds": seconds}
    counts = {}
    for field in end[2].split(", ") if end[2] else ():
        key, _, n = field.partition("=")
        if (key in counts or not n.isdecimal() or
                key not in {"skipped", "expected failures", "failures", "errors", "unexpected successes"}):
            return {"status": "unknown"}
        counts[key] = int(n)
    failed = sum(counts.get(k, 0) for k in ("failures", "errors", "unexpected successes"))
    skipped = counts.get("skipped", 0) + counts.get("expected failures", 0)
    if (end[1] == "FAILED") != bool(failed):
        return {"status": "unknown"}
    if failed + skipped > total:
        # A failing subTest can add several errors to a single discovered case.
        return {"status": "failed" if failed else "unknown", "seconds": seconds}
    missing = None if planned is None else planned - total
    status = "failed" if failed else "stopped" if missing else "skipped" if skipped else "passed"
    return dict(status=status, seconds=seconds, passed=total - failed - skipped,
                failed=failed, skipped=skipped, untested=missing)


def result_file(path, kind):
    if kind == "soak":
        data = soak_report.report(path, scope="long")
        status = data["status"]
        if status == "passed" and data["evidence"] != "sufficient":
            status = "unknown"
        times = [p["elapsed_s"] for p in data["phases"]]
        elapsed = round(sum(times), 3) if times and all(map(number, times)) else None
    else:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if data["kind"] != "release" or data["status"] not in {"passed", "failed"}:
            raise ValueError
        status, elapsed = data["status"], data["seconds"]
        if not number(elapsed):
            raise ValueError
    # Long tests and release checks count as one check each, never as test cases.
    row = dict(status=status, source_status=status, seconds=elapsed,
               version=data.get("version"), commit=data.get("commit"))
    if status in ("passed", "failed"):
        row.update(passed=int(status == "passed"), failed=int(status == "failed"), skipped=0, untested=0)
    return row


def clean(value, pattern):
    return value if isinstance(value, str) and re.fullmatch(pattern, value) else "unknown"


def compare(manifest):
    root = manifest.resolve().parent
    checks = json.loads(manifest.read_text(encoding="utf-8-sig"))["checks"]
    if not isinstance(checks, list) or not checks:
        raise ValueError("Empty acceptance plan")
    rows, seen = [], set()
    for check in checks:
        kind = check["kind"]
        planned = check.get("planned") if kind == "unittest" else 1
        if kind not in {"unittest", "soak", "release"} or (
                planned is not None and (type(planned) is not int or planned < 1)):
            raise ValueError("Invalid acceptance plan")
        row = dict(name=check["name"], kind=kind, environment=check["environment"],
                   version=check.get("version"), commit=check.get("commit"), status="unknown",
                   seconds=None, passed=None, failed=None, skipped=None, untested=None)
        relative = Path(check["file"])
        if relative.is_absolute() or relative.drive:
            raise ValueError("Use paths relative to the manifest")
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or path == root or path in seen:
            raise ValueError("Each check needs a distinct local evidence path")
        seen.add(path)
        try:
            if not path.exists():
                row.update(status="untested", untested=planned)
            elif kind == "unittest":
                row.update(unit_log(path.read_text(encoding="utf-8-sig"), planned))
            else:
                evidence = result_file(path, kind)
                row.update(evidence)
                for key in ("version", "commit"):
                    if (check.get(key) and check[key] != evidence[key]
                            and row["status"] == "passed"):
                        row["status"] = "unknown"
        except (OSError, KeyError, TypeError, ValueError, OverflowError):
            row["status"] = "unknown"
        row["version"] = clean(row["version"], r"[0-9][0-9a-zA-Z.+-]{0,39}")
        row["commit"] = clean(row["commit"], r"[0-9a-f]{7,64}")
        if row["status"] == "passed" and (not row["environment"] or
                                          "unknown" in (row["version"], row["commit"], row["environment"])):
            row["status"] = "unknown"
        if row["status"] == "unknown":
            row.update(dict.fromkeys(COUNTS))
        rows.append(row)
    return rows


def render(rows):
    lines = ["| 项目 | 版本 | 提交 | 环境 | 秒 | 通过 | 失败 | 跳过 | 未测 | 结论 |",
             "|---|---|---|---|---:|---:|---:|---:|---:|---|"]
    for row in rows:
        cells = [row["name"], row["version"], row["commit"][:12], row["environment"], row["seconds"],
                 *(row[k] for k in COUNTS), STATES[row["status"]]]
        lines.append("| " + " | ".join("—" if v is None else str(v).replace("|", "/").replace("\n", " ")
                                      for v in cells) + " |")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        rows = compare(args.manifest)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f"Cannot read acceptance plan ({type(exc).__name__})\n")
    print(json.dumps(rows, ensure_ascii=False) if args.json else render(rows))
    if any(row["status"] == "failed" for row in rows):
        return 1
    return 0 if all(row["status"] == "passed" for row in rows) else 2


if __name__ == "__main__":
    raise SystemExit(main())
