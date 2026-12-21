"""Write a self-contained, filterable workbook. All scraped strings stay literal."""

import time
from collections import Counter
from contextlib import suppress
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
from functools import lru_cache
from math import ceil
from unicodedata import east_asian_width

from openpyxl import Workbook
from openpyxl.writer.excel import ExcelWriter
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import quality
from .device.commands import BudgetExpired, StopRequested
from .platforms import label
from .tasks import StopSignal

TEAL, NAVY = "11695F", "19334A"


def put(cell, value):
    if isinstance(value, str):
        cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)[:32767]
        cell.data_type = "s"
    else:
        cell.value = value
    return cell


def lines(value, width):
    if not isinstance(value, str):
        return 1
    return sum(max(1, ceil(sum(2 if east_asian_width(c) in "WFA" else 1 for c in line)
                           / max(1, width - 5))) for line in value.split("\n"))


def sheet(book, name, title, hint, columns, records, *, freeze="B5", footnotes=()):
    ws = book.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.print_title_rows = "1:4"
    ws.sheet_properties.tabColor = TEAL
    ws.freeze_panes = freeze
    last = get_column_letter(len(columns))
    for i, (_, width) in enumerate(columns, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    for i, height in enumerate((39, 32, 7, 28), 1):
        ws.row_dimensions[i].height = height

    # append() serializes immediately. Reuse one styled cell per column, stripe
    # and value type within this worksheet, keeping text and IDs literal.
    @lru_cache(maxsize=96)
    def cell(column, bg, text=True, fg=NAVY, bold=False, size=11, center=False):
        item = WriteOnlyCell(ws)
        item.number_format = "@" if text else "#,##0"
        item.fill = PatternFill("solid", fgColor=bg)
        item.font = Font(name="Microsoft YaHei", color=fg, bold=bold, size=size)
        item.alignment = Alignment(wrap_text=True, vertical="center",
                                   horizontal="center" if center else "left", indent=0 if center else 1)
        return item

    ws.merged_cells.add(f"A1:{last}1")
    ws.merged_cells.add(f"A2:{last}2")
    ws.append([put(cell(1, NAVY, fg="FFFFFF", bold=True, size=16), title)])
    ws.append([put(cell(1, "E3F3EF", fg=TEAL, size=10), hint)])
    ws.append([])
    ws.append([put(cell(i, TEAL, fg="FFFFFF", bold=True, center=True), heading)
               for i, (heading, _) in enumerate(columns, 1)])
    index = 4
    for index, record in enumerate(records, 5):
        if index % 128 == 5:
            book.checkpoint()
        height = 1
        cells = []
        bg = "F0F5F8" if index % 2 == 0 else "FFFFFF"
        for i, (value, (_, width)) in enumerate(zip(record, columns, strict=True), 1):
            height = max(height, lines(value, width))
            item = cell(i, bg, isinstance(value, str), bold=i == 1, center=width < 18)
            cells.append(put(item, value))
        ws.row_dimensions[index].height = min(405, height * 19 + 13)
        ws.append(cells)
    ws.auto_filter.ref = f"A4:{last}{max(index, 5)}"
    if footnotes:
        ws.append([])
        ws.append([])
        for row, line in enumerate(footnotes, index + 3):
            ws.merged_cells.add(f"A{row}:{last}{row}")
            ws.row_dimensions[row].height = 34
            ws.append([put(cell(1, "F0F5F8"), line)])
    cell.cache_clear()


class SheetArchive(ZipFile):
    """Stream openpyxl worksheet XML to the archive with bounded stop latency."""

    def write(self, filename, arcname=None, compress_type=None, compresslevel=None):
        info = ZipInfo.from_file(filename, arcname)
        info.compress_type = ZIP_DEFLATED
        with open(filename, "rb") as source, self.open(info, "w") as target:
            while block := source.read(256 * 1024):
                self.checkpoint()
                target.write(block)


def export(ctx, **fields):
    control = getattr(ctx, "control", None)
    deadline = time.monotonic() + 120  # Separate from the device acquisition budget.

    def checkpoint(force=False):
        if control is not None:
            stop = control.stop
            cancelled = stop.is_set(force=force) if isinstance(stop, StopSignal) else stop.is_set()
            if cancelled:
                raise StopRequested
        if time.monotonic() >= deadline:
            raise BudgetExpired

    book = Workbook(write_only=True)
    book.checkpoint = checkpoint
    try:
        return write_book(ctx, book, **fields)
    finally:
        for ws in book.worksheets:
            # Aborted write-only sheets leave open XML files in the system temp directory.
            writer = getattr(ws, "_writer", None)
            if writer is not None and Path(writer.out).exists():
                with suppress(OSError, ValueError):
                    if not ws.closed:
                        ws.close()
                    writer.cleanup()
        book.close()


def write_book(ctx, book, *, rows, items=None, platforms=None, keyword="", limit=None, topics=None, repair=None,
               feedback=False, rules=None, overview=None, coverage=None):
    posts = {(p["platform"], p["ref"]): p for p in (items or [])}
    rows = list(quality.limited_rows(rows or [], posts.values()))
    counts = Counter()
    for row in rows:
        key = row["platform"], row["post_ref"]
        posts.setdefault(key, {"platform": key[0], "ref": key[1],
                               "title": row.get("post_title"), "author_name": row.get("author_name"),
                               "author_ref": row.get("author_ref")})
        counts[key] += 1
    records = quality.notes({"items": posts.values(), "rows": rows})
    stats = quality.metrics(records, platforms or [], limit)
    extras, analysis = [], []
    if feedback:
        from . import feedback as review
        from .adapters.xhs_ranking import SORTS
        analysis, counts_by_state = review.evaluate(rows, rules, book.checkpoint)
        stats.update(counts_by_state)
        if coverage is not None:
            from . import weekly
            summary = weekly.digest(records, coverage, analysis, interrupted=any(
                r["state"] == "interrupted" for r in coverage.values()))
            stats.update(weekly.stats(summary))
            weekly.sheet(book, sheet, keyword, summary, stats.get("requested"))
        extras = [("博主公开账号", 24), ("评论者", 22), ("评论者公开账号", 24), ("回复对象", 22),
                  ("上级评论引用", 28), ("根评论引用", 28), ("类型", 15), ("整条倾向", 17),
                  ("分主题判断", 39), ("命中词", 30), ("否定词", 22), ("判断理由", 34)]
    totals, gaps = stats["by_platform"], stats["gaps"]
    notes = []
    creator_grid = feedback and any(p.get("origin") == "creator" for p in posts.values())
    any_limits = any(p.get("comment_limit") for p in posts.values())
    interests = feedback and any("interest_hits" in p for p in posts.values())
    for (source, ref), post in posts.items():
        sampled = counts[source, ref]
        total = post.get("comments_total")
        if post.get("sample_requested") is False:
            state = "仅选取作品"
        elif post.get("read") is False:
            state = "未完成读取"
        elif not sampled:
            state = "未见文字" if total != 0 else "页面显示零评论"
        else:
            from .comment_sampling import stop_label
            state = stop_label(post, sampled) or "已抽样"
        account = post.get("author_ref")
        if post.get("read") is not False and post.get("sample_requested") is not False and not account:
            state += " · 缺公开账号"
        if post.get("author_origin") == "supplement":
            state += " · 账号补采"
        rank_fields = ()
        if feedback:
            rank_fields = (post.get("rank"), SORTS.get(post.get("ranked_by")), post.get("rank_value"),
                           post.get("published"), post.get("screen"), post.get("search_screens"))
            if creator_grid:
                rank_fields += ("是" if post.get("pinned") else "否",)
            if interests:
                rank_fields += ("、".join(post.get("interest_hits", [])) or "不限",)
        if any_limits:
            requested = post.get("comment_limit")
            rank_fields += ("仅浏览" if post.get("sample_requested") is False else
                            "尽量采全" if requested == -1 else f"最多 {requested} 条" if requested else "快速查看",)
        notes.append((label(source), post.get("title"), post.get("author_name"),
                      str(account) if account is not None else None, post.get("likes"),
                      total, sampled, state, str(ref), *rank_fields))

    def details():
        for index, row in enumerate(rows):
            source, ref = row["platform"], row["post_ref"]
            post = posts[source, ref]
            extra_values = ()
            if feedback:
                state, pieces = analysis[index]
                extra_values = (review.identifier(post.get("author_ref")), row.get("commenter_name"),
                                review.identifier(row.get("commenter_ref")), row.get("reply_to"),
                                review.identifier(row.get("parent_id")), review.identifier(row.get("thread_ref")),
                                ("回复" if row.get("depth") else "主评论") if "depth" in row else None, state,
                                " / ".join(t["topic"] + " · " + t["state"] for t in pieces),
                                *(" / ".join(dict.fromkeys(t[k] for t in pieces if t[k]))
                                  for k in ("hits", "negators", "reason")))
            yield (label(source), row.get("text"), row.get("likes"),
                   post.get("author_name"), post.get("title"), str(ref),
                   str(row["id"]) if row.get("id") is not None else None,
                   "补采" if row.get("sample_origin") == "supplement" else "首轮", *extra_values)

    summary = []
    for platform, count in totals.items():
        selected = [ref for p, ref in posts if p == platform]
        sampled = sum(bool(counts[platform, ref]) for ref in selected)
        summary.append((label(platform), len(selected), sampled, count,
                        len(selected) - sampled, "已选取作品" if selected else "无可用作品",
                        stats.get("requested", {}).get(platform)))
    overview = overview or {}
    title = f"{keyword} · 评论收集结果" if keyword else "评论收集结果"
    hint = f"选中 {len(posts)} 篇作品，其中 {sum(n > 0 for n in counts.values())} 篇采到评论，合计 {len(rows)} 条（含回复，已去重）。"
    if gaps:
        hint += f"有 {gaps} 篇信息不完整。"
    if posts and all(post.get("sample_requested") is False for post in posts.values()):
        title = f"{keyword} · 作品清单" if keyword else "作品清单"
        hint = f"选中 {len(posts)} 篇作品。本次只找作品，没有收集评论。"
    if "visited" in overview:
        title = "抖音兴趣浏览 · " + (keyword or "不限兴趣词")
        hint = "    /    ".join(f"{name} {overview[k]}" for k, name in (
            ("visited", "浏览"), ("matched", "命中"), ("passed", "略过"), ("excluded", "其中排除"),
            ("collected", "查看评论"), ("with_comments", "采到评论的视频")) if type(overview.get(k)) is int)
        hint += f"    /    共采到 {len(rows)} 条评论"
    elif "shortfall" in overview:
        title = "抖音博主作品 · " + keyword
        reason = {"creator_not_found": "未找到指定博主", "account_mismatch": "公开账号不一致",
                  "account_unavailable": "未读取到公开账号", "ambiguous_creator": "可见列表有同名博主",
                  "insufficient_works": "可读取作品不足"}.get(overview.get("gap"), "已完成选取")
        hint = f"选取 {len(posts)} 篇作品    /    缺少 {overview['shortfall']} 篇    /    {reason}"
    sheet(book, "采集概览", title, hint,
          [("来源", 16), ("选中作品（篇）", 18), ("采到评论的作品（篇）", 24), ("共采到评论（条）", 21),
           ("未采到评论的作品（篇）", 27), ("采集状态", 22), ("计划最多选几篇", 19)], summary, footnotes=(
              "阅读说明    评论总数是各篇实采条数之和，包含回复。同一篇里重复读到的评论只记一次。",
              "数量说明    未采到评论不一定是零评论，也可能没有读取、无法显示或只有图片。请看作品明细里的采集情况。",
              "溯源方式    通过作品引用关联明细与原文。本地生成的引用不一定是平台公开编号。"))

    rank_columns = ([("排名", 12), ("排序依据", 16), ("排序时可见值", 22), ("发布时间", 20),
                     ("所在屏", 12), ("搜索屏数", 14)] if feedback else [])
    if creator_grid:
        rank_columns.append(("置顶", 12))
    if interests:
        rank_columns.append(("命中兴趣词", 24))
    if any_limits:
        rank_columns.append(("每篇采集目标", 18))
    sheet(book, "作品明细", f"作品明细 · {len(posts)} 篇", "页面评论数是平台显示的总数。采集条数是本次实际保存的评论和回复。",
          [("来源", 13), ("作品标题", 54), ("博主", 24), ("公开账号", 24), ("点赞数", 13),
           ("页面评论数", 16), ("采集条数", 14), ("采集情况", 22), ("作品引用", 28), *rank_columns], notes)
    sheet(book, "评论原文", f"评论原文 · {len(rows)} 条", "按来源或作品筛选。评论内容是公开页面展示的原文，未经事实核实。",
          [("来源", 13), ("评论文字", 72), ("评论获赞", 14), ("作品博主", 24),
           ("作品标题", 42), ("作品引用", 27), ("评论引用", 27), ("采样轮次", 14), *extras], details())

    if feedback:
        review.sheets(book, sheet, rows, posts, analysis, stats)

    if repair is not None:
        from .repair import LABELS
        sheet(book, "补采记录", "按原作品引用补采", "首轮和本轮净增按评论条数计。处理轮次为空表示尚未处理。",
              [("来源", 14), ("作品引用", 28), ("首轮", 12), ("本轮净增", 12), ("处理结果", 18),
               ("仍缺失", 35), ("处理轮次", 12)],
              [(label(r["platform"]), r["ref"], r["initial"], r["added"],
               LABELS[r["decision"]], " / ".join(r["remaining"]), r.get("handled_round")) for r in repair])
    if topics:
        matches = []
        for topic in topics:
            platform = topic["platform"]
            for hit in topic["matches"] or [{}]:
                post = posts.get((platform, hit.get("ref")), {})
                matches.append((topic["part"], topic["keyword"], label(platform),
                                topic["status"], topic["limit"], post.get("title"), hit.get("ref"),
                                hit.get("comments", 0), " / ".join(hit.get("gaps", []))))
        sheet(book, "关键词命中", "按关键词查看命中来源",
              "每行表示子任务与作品的一次关联。空白作品表示本次没有可用结果。全局去重数量见采集概览。",
              [("子任务", 12), ("关键词", 24), ("来源", 14), ("执行状态", 18), ("请求上限", 14),
               ("作品标题", 48), ("作品引用", 28), ("评论抽样", 14), ("原始缺口", 26)], matches)
    ctx.output_dir.mkdir(parents=True, exist_ok=True)
    path = ctx.output_dir / "review.xlsx"
    # Nested private archives can leave little space for a temporary name on Windows.
    temp = path.with_name(uuid4().hex[:16] + ".tmp")
    try:
        book.checkpoint(force=True)
        with SheetArchive(temp, "x", ZIP_DEFLATED, allowZip64=True) as archive:
            archive.checkpoint = book.checkpoint
            ExcelWriter(book, archive).write_data()
        book.checkpoint(force=True)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return {"path": str(path), "count": len(rows), **stats}
