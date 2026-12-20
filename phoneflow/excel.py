"""Write a self-contained, filterable workbook. All scraped strings stay literal."""

from collections import Counter
from math import ceil
from unicodedata import east_asian_width

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import quality

NAMES = {"douyin": "抖音", "xhs": "小红书"}
TEAL, NAVY = "11695F", "19334A"


def put(cell, value, bg, fg="19334A", *, bold=False, size=11, center=False):
    if isinstance(value, str):
        cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)[:32767]
        cell.data_type = "s"
        cell.number_format = "@"
    else:
        cell.value = value
        cell.number_format = "#,##0"
    cell.fill = PatternFill("solid", fgColor=bg)
    cell.font = Font(name="Microsoft YaHei", color=fg, bold=bold, size=size)
    cell.alignment = Alignment(wrap_text=True, vertical="center",
                               horizontal="center" if center else "left", indent=0 if center else 1)


def lines(value, width):
    if not isinstance(value, str):
        return 1
    return sum(max(1, ceil(sum(2 if east_asian_width(c) in "WFA" else 1 for c in line)
                           / max(1, width - 5))) for line in value.split("\n"))


def sheet(book, name, title, hint, columns, records, *, freeze="B5"):
    ws = book.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.print_title_rows = "1:4"
    ws.sheet_properties.tabColor = TEAL
    for i, (heading, width) in enumerate(columns, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
        put(ws.cell(4, i), heading, TEAL, "FFFFFF", bold=True, center=True)
    for row, value in ((1, title), (2, hint)):
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=len(columns))
        put(ws.cell(row, 1), value, NAVY if row == 1 else "E3F3EF",
            "FFFFFF" if row == 1 else TEAL, bold=row == 1, size=16 if row == 1 else 10)
    for i, height in enumerate((39, 32, 7, 28), 1):
        ws.row_dimensions[i].height = height
    for index, record in enumerate(records, 5):
        height = 1
        for i, (value, (_, width)) in enumerate(zip(record, columns, strict=True), 1):
            height = max(height, lines(value, width))
            put(ws.cell(index, i), value, "F0F5F8" if index % 2 == 0 else "FFFFFF",
                bold=i == 1, center=width < 18)
        ws.row_dimensions[index].height = min(405, height * 19 + 13)
    ws.freeze_panes = freeze
    ws.auto_filter.ref = f"A4:{get_column_letter(len(columns))}{max(ws.max_row, 5)}"
    return ws


def export(ctx, *, rows, items=None, platforms=None, keyword="", limit=None, topics=None):
    rows = list(quality.unique_rows(rows or []))
    posts = {(p["platform"], p["ref"]): p for p in (items or [])}
    counts = Counter()
    for row in rows:
        key = row["platform"], row["post_ref"]
        posts.setdefault(key, {"platform": key[0], "ref": key[1],
                               "title": row.get("post_title"), "author_name": row.get("author_name"),
                               "author_ref": row.get("author_ref")})
        counts[key] += 1
    records = quality.notes({"items": posts.values(), "rows": rows})
    stats = quality.metrics(records, platforms or [], limit)
    totals, gaps = stats["by_platform"], stats["gaps"]
    notes, detail = [], []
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
            state = "已抽样"
        account = post.get("author_ref")
        if post.get("read") is not False and not account:
            state += " · 缺公开账号"
        if post.get("author_origin") == "supplement":
            state += " · 账号补采"
        notes.append((NAMES.get(source, source), post.get("title"), post.get("author_name"),
                      str(account) if account is not None else None, post.get("likes"),
                      total, sampled, state, str(ref)))
    for row in rows:
        source, ref = row["platform"], row["post_ref"]
        post = posts[source, ref]
        detail.append((NAMES.get(source, source), row.get("text"), row.get("likes"),
                       post.get("author_name"), post.get("title"), str(ref),
                       str(row["id"]) if row.get("id") is not None else None,
                       "补采" if row.get("sample_origin") == "supplement" else "首轮"))

    summary = []
    for platform, count in totals.items():
        selected = [ref for p, ref in posts if p == platform]
        sampled = sum(bool(counts[platform, ref]) for ref in selected)
        summary.append((NAMES.get(platform, platform), len(selected), sampled, count,
                        len(selected) - sampled, "已选取作品" if selected else "无可用作品",
                        stats.get("requested", {}).get(platform)))
    book = Workbook()
    book.remove(book.active)
    title = f"{keyword} · 公开评论抽样" if keyword else "公开评论抽样"
    overview = sheet(book, "采集概览", title,
                     f"选取 {len(posts)} 篇作品    /    采集 {len(rows)} 条可见文字    /    {gaps} 篇存在读取缺口",
                     [("来源", 16), ("选取作品", 16), ("有文字的作品", 19), ("采集评论", 16),
                      ("无文字的作品", 19), ("采集状态", 22), ("请求上限", 15)], summary)
    foot = len(summary) + 7
    for i, line in enumerate((
            "阅读说明    按来源、作品及评论引用去重。样本只覆盖指定屏数，不能代表平台整体观点。",
            "数据口径    页面评论数可能包含折叠回复和图片。空白表示页面未展示或未读取到该字段。",
            "溯源方式    通过作品引用关联明细与原文。本地生成的引用不一定是平台公开编号。",
    ), foot):
        overview.merge_cells(start_row=i, start_column=1, end_row=i, end_column=6)
        put(overview.cell(i, 1), line, "F0F5F8")
        overview.row_dimensions[i].height = 34

    sheet(book, "作品明细", f"作品明细 · {len(posts)} 篇", "作品点赞数与评论抽样量分别统计。作者账号按文本保留前导零。",
          [("来源", 13), ("作品标题", 54), ("博主", 24), ("公开账号", 24), ("点赞数", 13),
           ("页面评论数", 16), ("采集条数", 14), ("采集情况", 22), ("作品引用", 28)], notes)
    sheet(book, "评论原文", f"评论原文 · {len(rows)} 条", "按来源或作品筛选。评论内容是公开页面展示的原文，未经事实核实。",
          [("来源", 13), ("评论文字", 72), ("评论获赞", 14), ("作品博主", 24),
           ("作品标题", 42), ("作品引用", 27), ("评论引用", 27), ("采样轮次", 14)], detail)

    if topics:
        matches = []
        for topic in topics:
            platform = topic["platform"]
            for hit in topic["matches"] or [{}]:
                post = posts.get((platform, hit.get("ref")), {})
                matches.append((topic["part"], topic["keyword"], NAMES.get(platform, platform),
                                topic["status"], topic["limit"], post.get("title"), hit.get("ref"),
                                hit.get("comments", 0), " / ".join(hit.get("gaps", []))))
        sheet(book, "关键词命中", "按关键词查看命中来源",
              "每行表示子任务与作品的一次关联。空白作品表示本次没有可用结果。全局去重数量见采集概览。",
              [("子任务", 12), ("关键词", 24), ("来源", 14), ("执行状态", 18), ("请求上限", 14),
               ("作品标题", 48), ("作品引用", 28), ("评论抽样", 14), ("原始缺口", 26)], matches)
    ctx.output_dir.mkdir(parents=True, exist_ok=True)
    path = ctx.output_dir / "review.xlsx"
    temp = path.with_suffix(".tmp.xlsx")
    book.save(temp)
    temp.replace(path)
    return {"path": str(path), "count": len(rows), **stats}
