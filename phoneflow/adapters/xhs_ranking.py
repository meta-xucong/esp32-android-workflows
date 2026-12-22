"""Rank just the sampled Xiaohongshu cards. Unknown public counters remain null."""
import re
from datetime import datetime, timedelta

SORTS = {"likes": "点赞数", "comments": "评论数", "published": "发布时间", "visible": "可见顺序"}


def date_number(value, now):
    if not value:
        return None
    value = str(value).strip()
    elapsed = re.fullmatch(r"(\d+)(分钟|小时|天)前", value)
    try:
        if elapsed:
            minutes = int(elapsed[1]) * {"分钟": 1, "小时": 60, "天": 1440}[elapsed[2]]
            date = now - timedelta(minutes=minutes)
        elif value in {"刚刚", "今天", "昨天", "前天"}:
            date = now - timedelta(days={"刚刚": 0, "今天": 0, "昨天": 1, "前天": 2}[value])
        elif re.fullmatch(r"\d{1,2}[-/.月]\d{1,2}日?", value):
            month, day = map(int, re.findall(r"\d+", value))
            date = datetime(now.year, month, day)
            if date > now:
                date = date.replace(year=now.year - 1)
        else:
            date = datetime.fromisoformat(value.replace("年", "-").replace("月", "-").replace("日", "")
                                          .replace("/", "-").replace(".", "-"))
        return date.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def words(value):
    return [w.strip().casefold() for w in re.split(r"[,，、]", value) if w.strip()]


def rank(posts, sort="likes", *, include="", exclude="", min_likes=0):
    if sort not in SORTS or min_likes < 0:
        raise ValueError
    include_words, exclude_words = words(include), words(exclude)
    selected = []
    now = datetime.now()
    for post in posts:
        title = post.get("title", "").casefold()
        if (include_words and not any(w in title for w in include_words)
                or any(w in title for w in exclude_words)
                or min_likes and (post.get("likes") is None or post["likes"] < min_likes)):
            continue
        score = {"likes": post.get("likes"), "comments": post.get("comments_total"),
                 "published": post.get("published"), "visible": len(selected) + 1}[sort]
        order = date_number(score, now) if sort == "published" else score
        selected.append((order, dict(post, ranked_by=sort, rank_value=score, rank_missing=order is None)))
    if sort != "visible":
        selected.sort(key=lambda pair: (pair[0] is not None, pair[0]), reverse=True)
    return [dict(post, rank=i) for i, (_, post) in enumerate(selected, 1)]
