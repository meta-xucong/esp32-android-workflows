"""Offline, script-free companion view for a note report."""

from html import escape


STYLE = """
:root{color:#202d33;background:#f7f6f2;font:16px/1.75 system-ui,"Microsoft YaHei",sans-serif}
body{margin:0 auto;max-width:940px;padding:40px 5% 64px;overflow-wrap:anywhere}
header{border-top:5px solid #234c46;padding:20px 0}
h1,h2,p{margin:0 0 10px} h1{font-size:clamp(25px,4vw,39px);line-height:1.45}
small,p,aside{color:#516165} small{font-weight:600;letter-spacing:.06em}
section{padding:20px 0;border-top:1px solid #cbd3cf}
summary{cursor:pointer;font-weight:650;font-size:19px;color:#134c44}
summary::marker{color:#ba5939}
aside{font-size:14px;padding:6px 0}
em{font-style:normal;color:#934329}
ol{padding:4px 18px 4px 46px;background:white;border-radius:8px}
li{padding:13px 0;white-space:pre-line}
li+li{border-top:1px solid #e5eae7}
li::marker{font-variant-numeric:tabular-nums;color:#738883}
@media print{body{padding:0}li,summary,aside{break-inside:avoid}}
"""

GAPS = {
    "author_id_unavailable": "主页未读取到公开账号",
    "not_read": "本篇未完成读取",
    "no_visible_text": "本次未采到可见评论文字",
    "thread_layout_unverified": "楼中楼完整范围未验证，尚未采全",
}


def text(value):
    return escape(str(value)) if value is not None else "—"


def render(notes):
    topic = text(notes[0].get("keyword")) if notes else "无匹配结果"
    count = sum(len(n["comments"]) for n in notes)
    profiles = sum(bool(n.get("author_ref")) for n in notes)
    parts = [f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{topic} · 公开评论抽样</title><style>{STYLE}</style>
<body><header><small>公开评论抽样</small>
<h1>{topic}</h1>
<p>选取 {len(notes)} 篇作品　采集 {count} 条文字评论　获取 {profiles} 个公开账号</p>
<aside>按搜索样本中可见的点赞数排序。点击标题可折叠。下文为抽样原文，未经事实核实，不能代表全部用户的观点。</aside>
</header>"""]
    for rank, note in enumerate(notes, 1):
        rows = note["comments"]
        parts.append(f"""<section><details open><summary>{rank:02}　{text(note.get('title'))}</summary>
<aside>来源　{text(note.get('platform'))}　 · 　博主　{text(note.get('author_name'))}　 · 　公开账号　{text(note.get('author_ref'))}<br>
点赞 {text(note.get('likes'))}　 · 　页面评论数 {text(note.get('comments_total'))}　 · 　采集文字 {len(rows)} 条</aside>""")
        if note.get("comment_scope") in {"visible_top_level", "visible_compose_threads"}:
            from .comment_sampling import stop_label
            parts.append("<aside>" + text(stop_label(note, len(rows))) + "</aside>")
        if note.get("gaps"):
            parts.append("<em>" + "，".join(text(GAPS.get(g, g)) for g in note["gaps"]) + "</em>")
        if rows:
            parts.append("<ol>")
            for row in rows:
                source = "<small>补采　</small>" if row.get("sample_origin") == "supplement" else ""
                parts.append(f"<li>{source}{text(row['text'])}</li>")
            parts.append("</ol>")
        parts.append("</details></section>")
    return "".join(parts) + "</body></html>"
