"""Transparent, editable local rules for finding public feedback worth reviewing."""
from collections import Counter, defaultdict
from pathlib import Path
import re
import tomllib

DEFAULT = Path(__file__).resolve().parents[1] / "config" / "feedback.toml"
NEGATIVE, POSITIVE, MIXED, PENDING = "疑似负面", "正面", "褒贬并存", "待判断"


def load(path=None):
    rules = tomllib.loads(Path(path or DEFAULT).read_text(encoding="utf-8-sig"))
    if not isinstance(rules.get("topics"), dict):
        raise ValueError("Missing topics")
    lists = [rules.get(k) for k in ("positive", "negative", "negators", "uncertain")]
    for terms in [*lists, *rules["topics"].values()]:
        if not isinstance(terms, list) or not all(isinstance(t, str) and t.strip() for t in terms):
            raise ValueError("Expected non-empty word list entries")
    return rules


def classify(kinds):
    neg, pos = NEGATIVE in kinds, POSITIVE in kinds
    if MIXED in kinds or neg and pos:
        return MIXED
    return NEGATIVE if neg else POSITIVE if pos else PENDING


def analyse(text, rules):
    """A comment counts once overall. Contrast clauses can have different topics and polarity."""
    text = re.sub(r"^回复\s*@?[^：:]{1,48}[：:]\s*", "", text)
    parts = [s.strip() for s in re.split(r"[，,。！!；;\n]|但是|不过|然而|可是|但", text) if s.strip()]
    uncertain = next((w for w in [*rules["uncertain"], '"', "请问"] if w in text), None)
    negatives = sorted(rules["negators"], key=len, reverse=True)
    results = defaultdict(list)
    previous = []
    for part in parts or [text]:
        topics = [name for name, terms in rules["topics"].items() if any(w in part for w in terms)]
        previous = topics or previous
        hits, negations, kinds = [], [], set()
        for kind, terms in ((NEGATIVE, rules["negative"]), (POSITIVE, rules["positive"])):
            for term in terms:
                for match in re.finditer(re.escape(term), part):
                    prefix = part[:match.start()].rstrip()
                    negation = next((w for w in negatives if prefix.endswith(w)), None)
                    if not negation and kind == POSITIVE:
                        comparison = re.search(r"(没有|不如|没).{0,15}(这么|那么|那样|这样)$", prefix)
                        if comparison:
                            negation = comparison[1]
                    hits.append(term)
                    if negation:
                        negations.append(negation)
                        if kind == POSITIVE:
                            kinds.add(NEGATIVE)
                    else:
                        kinds.add(kind)
        if uncertain:
            reason = "疑问或转述（" + uncertain + "）"
            state = PENDING
        elif not kinds:
            reason = "负面词已被否定" if negations else "未识别明确倾向"
            state = PENDING
        else:
            reason = "命中词及前置否定" if negations else "命中词表"
            state = classify(kinds)
        for topic in topics or previous or ["其他"]:
            results[topic].append((state, part, hits, negations, reason))
    topics = []
    for name, fragments in results.items():
        topics.append(dict(topic=name, state=classify({f[0] for f in fragments}),
                           context=" / ".join(f[1] for f in fragments),
                           hits="、".join(dict.fromkeys(w for f in fragments for w in f[2])),
                           negators="、".join(dict.fromkeys(w for f in fragments for w in f[3])),
                           reason=" / ".join(dict.fromkeys(f[4] for f in fragments))))
    return classify({t["state"] for t in topics}), topics


def identifier(value):
    return str(value) if value is not None else None


def evaluate(rows, path=None, checkpoint=None):
    rules = load(path)
    results, counts = [], Counter()
    for i, row in enumerate(rows):
        if checkpoint and i % 128 == 0:
            checkpoint()
        state, topics = analyse(row.get("text") or "", rules)
        counts[state] += 1
        results.append((state, topics))
    stats = {"negative_comments": counts[NEGATIVE], "mixed_comments": counts[MIXED],
             "positive_comments": counts[POSITIVE], "pending_comments": counts[PENDING]}
    return results, stats


def sheets(book, sheet, rows, posts, results, stats):
    from .platforms import label
    from .quality import issues

    themes = defaultdict(Counter)
    gaps = []
    totals = Counter((row["platform"], row["post_ref"]) for row in rows)
    for source, requested in stats.get("requested", {}).items():
        sampled = stats["posts_by_platform"].get(source, 0)
        if isinstance(requested, int) and sampled < requested:
            gaps.append((label(source), None, f"目标 {requested} 篇，实际选取 {sampled} 篇", None, None))
    for key, post in posts.items():
        source, ref = key
        reasons = {"not_read": "未进入作品", "author_id_unavailable": "博主公开账号未见",
                   "no_visible_text": "未见文字评论", "thread_layout_unverified": "楼中楼完整范围未验证"}
        missing = [reasons[v] for v in issues(post, totals[key])]
        if post.get("rank_missing"):
            missing.append("排序字段缺失")
        for reason in missing:
            gaps.append((label(source), post.get("title"), reason, identifier(ref), None))
    for row, (_, topics) in zip(rows, results, strict=True):
        source, ref = row["platform"], row["post_ref"]
        for topic in topics:
            themes[topic["topic"]][topic["state"]] += 1
        missing = []
        if not row.get("commenter_name"):
            missing.append("评论者名未见")
        if not row.get("commenter_ref"):
            missing.append("评论者公开账号未见")
        if row.get("depth") and not row.get("parent_id"):
            missing.append("上级评论未定位")
        if missing:
            gaps.append((label(source), posts[source, ref].get("title"), " / ".join(missing),
                         identifier(ref), identifier(row.get("id"))))

    def clues():
        for row, (state, topics) in zip(rows, results, strict=True):
            source, ref = row["platform"], row["post_ref"]
            post = posts[source, ref]
            for t in topics:
                if t["state"] not in {NEGATIVE, MIXED}:
                    continue
                yield (t["topic"], row.get("text"), state, t["context"], t["hits"], t["negators"],
                       t["reason"], row.get("commenter_name"), identifier(row.get("commenter_ref")),
                       row.get("reply_to"), post.get("author_name"), identifier(post.get("author_ref")),
                       post.get("title"), label(source), identifier(ref), identifier(row.get("id")),
                       identifier(row.get("parent_id")))

    count = stats["negative_comments"] + stats["mixed_comments"]
    sheet(book, "负面线索", f"负面线索 · {count} 条不同评论",
          "同一评论涉及多个负面主题时分行展示。仅为文字线索，请结合原文复阅。",
          [("主题", 18), ("原文", 64), ("整条倾向", 16), ("相关片段", 46), ("命中词", 20),
           ("否定词", 16), ("理由", 25), ("评论者", 22), ("评论者公开账号", 24), ("回复对象", 22),
           ("作品博主", 22), ("博主公开账号", 24), ("作品标题", 42), ("来源", 13), ("作品引用", 28),
           ("评论引用", 28), ("上级评论引用", 28)], clues())
    sheet(book, "主题汇总", f"样本共 {len(rows)} 条评论 · 其中 {count} 条带有负面线索",
          "每条评论在每个主题只计一次，跨主题总数不能相加。褒贬并存单独统计。",
          [("主题", 24), ("涉及评论", 18), (NEGATIVE, 18), (POSITIVE, 18), (MIXED, 18), (PENDING, 18)],
          [(name, sum(c.values()), c[NEGATIVE], c[POSITIVE], c[MIXED], c[PENDING])
           for name, c in sorted(themes.items(), key=lambda pair: -sum(pair[1].values()))])
    sheet(book, "采集缺口", "字段与来源缺口", "账号未见时留空，未从名称推断账号。缺口行数与作品缺口数口径不同。",
          [("来源", 16), ("作品标题", 48), ("缺失内容", 54), ("作品引用", 28), ("评论引用", 28)], gaps)
