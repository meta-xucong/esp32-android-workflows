"""Summarize a local observation. Draft files never address a recipient or invoke a device."""
from collections import Counter
from uuid import uuid4

from . import feedback, quality
from .device.commands import StopRequested
from .platforms import label

SOURCE_STATES = {
    "sampled": "已采到文字", "partial": "已采到部分文字", "empty": "未搜到作品",
    "zero": "页面显示零评论", "unread": "已选作品，未采到文字",
    "unavailable": "来源读取失败", "interrupted": "采集中断",
}
STATES = {"clues": "有负面线索", "coverage": "样本中未命中负面线索", "insufficient": "数据不足"}


def digest(records, coverage, analysis, *, interrupted=False):
    """Count comments once. A comment can still contribute to several named topics."""
    coverage = quality.coverage(records, coverage, interrupted=interrupted)
    total = sum(row["comments"] for row in coverage.values())
    clues, mixed, topics = 0, 0, Counter()
    for state, pieces in analysis:
        if state in (feedback.NEGATIVE, feedback.MIXED):
            clues += 1
            mixed += state == feedback.MIXED
            topics.update({t["topic"] for t in pieces if t["state"] in (feedback.NEGATIVE, feedback.MIXED)})
    state = "insufficient" if not total else "clues" if clues else "coverage"
    return {"state": state, "clues": clues, "mixed": mixed, "comments": total, "posts": len(records),
            "gaps": sum(row["gaps"] for row in coverage.values()), "sources": coverage,
            "topics": dict(sorted(topics.items(), key=lambda item: (-item[1], item[0]))[:5])}


def stats(summary):
    return {"weekly": summary, "weekly_state": summary["state"], "clue_count": summary["clues"],
            "source_states": {p: row["state"] for p, row in summary["sources"].items()}}


def topic_line(summary):
    topics = "、".join(f"{name} {count} 条" for name, count in summary["topics"].items())
    return "涉及主题包括" + topics + "。同一条评论可涉及多个主题。" if topics else ""


def conclusion(summary):
    if summary["state"] == "insufficient":
        return "数据不足。本次没有采到可分析的文字，无法判断评价倾向。"
    if summary["state"] == "coverage":
        return "本次样本未命中负面线索，覆盖范围见各平台统计。"
    mixed = summary.get("mixed", 0)
    detail = f"，其中 {mixed} 条褒贬并存" if mixed else ""
    return f"发现 {summary['clues']} 条负面线索{detail}。"


def sheet(book, render, keyword, summary, limit):
    rows = [(label(p), SOURCE_STATES[record["state"]], (limit or {}).get(p),
             record["selected"], record["read"], record["comments"], record["gaps"])
            for p, record in summary["sources"].items()]
    notes = [topic_line(summary), "统计范围为本次可见样本，未按自然周过滤发布时间。词表结果仅供复阅。"]
    if summary["gaps"]:
        notes.append("未补齐的作品见采集缺口和补采记录。")
    render(book, "反馈周报", f"{keyword} · 双平台反馈周报",
           f"选取 {summary['posts']} 篇作品，采到 {summary['comments']} 条文字。{conclusion(summary)}",
           [("来源", 15), ("本次状态", 31), ("请求上限", 15), ("选取作品", 15), ("已读作品", 15),
            ("文字条数", 15), ("作品缺口", 15)], rows, footnotes=[n for n in notes if n])


def draft(ctx, *, keyword, weekly):
    if getattr(ctx, "control", None) and ctx.control.stop.is_set():
        raise StopRequested
    lines = [f"【{keyword}】双平台反馈周报", "",
             f"本次选取 {weekly['posts']} 篇作品，采到 {weekly['comments']} 条公开评论及回复。"]
    for source, info in weekly["sources"].items():
        status = SOURCE_STATES[info["state"]]
        if info["state"] == "sampled":
            lines.append(f"{label(source)}覆盖 {info['selected']} 篇作品、{info['comments']} 条文字。")
        elif not info["selected"]:
            lines.append(f"{label(source)}{status}。")
        else:
            lines.append(f"{label(source)}选取 {info['selected']} 篇，采到 {info['comments']} 条文字（{status}）。")
    lines.extend(["", conclusion(weekly)])
    if line := topic_line(weekly):
        lines.append(line)
    if weekly["gaps"]:
        lines.append(f"仍有 {weekly['gaps']} 篇作品存在采集缺口，请结合工作簿复阅。")
    lines.extend(["", "仅反映本次可见样本，未按自然周筛选。评价倾向由本地词表初筛。"])
    ctx.output_dir.mkdir(parents=True, exist_ok=True)
    path = ctx.output_dir / "weekly.txt"
    temp = path.with_name(uuid4().hex[:16] + ".tmp")
    try:
        temp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return {"draft_path": str(path)}


def export_draft(ctx, data, keyword, rules=None):
    if "coverage" not in data:
        raise ValueError("A weekly observation is required")
    records = quality.notes(data)
    analysis, _ = feedback.evaluate(list(quality.unique_rows(data["rows"])), rules)
    summary = digest(records, data["coverage"], analysis,
                     interrupted=any(r["state"] == "interrupted" for r in data["coverage"].values()))
    output = draft(ctx, keyword=keyword, weekly=summary)
    return {**output, **stats(summary), "count": summary["comments"], "path": output["draft_path"]}
