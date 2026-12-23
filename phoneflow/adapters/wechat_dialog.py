"""Shared, bounded search and recent-message actions for one configured account."""
import json
from functools import partial

from ..device.android import LayoutUnavailable
from ..device.text_input import prepare_text
from ..device.views import centre, label, reference, size
from ..publishing import TargetUnavailable, unique
from ..runner import Action
from .wechat_views import PACKAGE, Candidate, editor, message_page, search_results, visible


class ProfileUnavailable(Exception):
    pass


def select(candidates, hidden, target, kind):
    options = [c for c in candidates if kind in ("any", c.kind) and target in c.name]
    exact = [c for c in options if c.name == target]
    truncated = bool(hidden) if kind == "any" else kind in hidden
    if truncated or len(exact) > 1:
        return options, None, "truncated" if truncated else "ambiguous"
    if not exact:
        return options, None, "not_found"
    return options, exact[0], "unique"


def prepend(older, newer):
    """Deduplicate the overlap at a screen boundary, never repeated messages within a page."""
    for overlap in range(min(len(older), len(newer)), 0, -1):
        if older[-overlap:] == newer[:overlap]:
            return older[:-overlap] + newer
    return older + newer


def prepend_observed(older,newer):
    """Real pages require a unique, readable overlap; never invent continuity."""
    if not newer:return list(older)
    if not older:return None
    matches=[n for n in range(2,min(len(older),len(newer))+1) if older[-n:]==newer[:n]]
    if len(matches)!=1:return None
    n=matches[0]
    overlap=newer[:n]
    if any(not m.get("sender") or m.get("type")!="text" or not isinstance(m.get("text"),str)
           or not m["text"].strip() for m in overlap):return None
    if len({(m["sender"],m["text"]) for m in overlap})<2:return None
    return older[:-n]+newer


class Fixture:
    device = False

    def __init__(self, data):
        self.data = data

    def search(self, ctx, account, target, kind="any"):
        if account != self.data.get("profile", "main"):
            raise ProfileUnavailable
        choices = [Candidate(row["kind"], row["name"], members=row.get("members"), index=i)
                   for i, row in enumerate(self.data.get("chats", []))]
        return choices, set(self.data.get("hidden", []))

    def open(self, candidate):
        pass

    def recent(self, candidate, limit, screens):
        pages = self.data["chats"][candidate.index].get("pages", [])
        rows = []
        for page in pages[:screens]:
            rows = prepend(page, rows)
            if len(rows) >= limit:
                break
        return rows[-limit:]


class Handset:
    device = True

    def __init__(self, phone, launch, settings=None):
        self.phone = phone
        self.launch = launch
        self.settings = settings or {}

    def search(self, ctx, account, target, kind="any"):
        phone = self.phone
        if self.settings.get("search_mode") == "windows_ocr":
            from .wechat_ocr import search
            self.launch(ctx, account=account)
            phone.pause(.85)
            return search(phone, target, kind, self.settings)
        write = prepare_text(phone, PACKAGE, target, focused=True)
        self.launch(ctx, account=account)
        phone.pause(.85)
        # One control lookup. A prior chat can be on top of the launcher.
        for attempt in range(2):
            tree = phone.layout()
            _, height = size(tree)
            nodes = list(visible(tree))
            fields = [n for n in nodes if editor(n) and centre(n)[1] < height * .22]
            buttons = [n for n in nodes if label(n) in {"搜索", "搜索按钮"} and not editor(n)
                       and centre(n)[1] < height * .22]
            if fields:
                field = unique(fields)
                hints = {"搜索", "搜索联系人、群聊、聊天记录"}
                if (label(field) not in hints and field.get("hint") not in hints
                        and not any(label(n) == "取消" and centre(n)[1] < height * .22 for n in nodes)):
                    raise LayoutUnavailable
                if label(field) not in hints | {""}:
                    clear = unique(n for n in nodes if label(n) in {"清空", "清除", "清除文本"}
                                   and centre(n)[1] < height * .22)
                    phone.tap(*centre(clear))
                phone.tap(*centre(field))
                break
            if buttons:
                phone.tap(*centre(unique(buttons)))
                break
            if attempt or not any(label(n) in {"返回", "返回按钮"} for n in nodes):
                raise LayoutUnavailable
            phone.key("BACK")
            phone.pause(.45)
        phone.pause(.55)
        write()
        phone.pause(.85)
        return search_results(phone.layout())

    def open(self, candidate):
        self.phone.tap(*candidate.point)

    def recent(self, candidate, limit, screens):
        self.phone.pause(.65)
        rows = []
        for i in range(screens):
            try:
                page, (left, top, right, bottom) = message_page(self.phone.layout(), candidate)
            except LayoutUnavailable:
                if rows:
                    break
                raise
            merged = prepend_observed(page, rows)
            if merged is None or len(merged) == len(rows):
                break
            rows = merged
            if len(rows) >= limit or i + 1 == screens:
                break
            x = (left + right) // 2
            margin = (bottom - top) // 5
            self.phone.swipe(x, top + margin, x, bottom - margin, 480)
            self.phone.pause(.65)
        return rows[-limit:]


def locate(source, ctx, account, target, kind):
    if not isinstance(target, str) or not target.strip() or kind not in {"any", "contact", "group"}:
        raise TargetUnavailable
    candidates, hidden = source.search(ctx, account, target, kind)
    return select(candidates, hidden, target, kind)


def report(ctx, data, **summary):
    # Distinct steps and loop items can share a run. No names in filenames or step outputs.
    key = reference(ctx.step_id, ctx.item_key)
    path = ctx.output_dir / key / "wechat.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({**data, **summary}, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
    fields = {"path": str(path), **summary}
    return {**fields, "reports": [{"ref": key, **fields}]}


def observe(source, operation, ctx, *, account, target, kind="any", limit=10, screens=3,
            sender="", keyword=""):
    if not (1 <= limit <= 100 and 1 <= screens <= 12):
        raise ValueError
    choices, chosen, state = locate(source, ctx, account, target, kind)
    info = {"state": state, "candidates": [c.public() for c in choices]}
    stats = {"candidate_count": len(choices), "exact_count": sum(c.name == target for c in choices),
             "truncated": int(state == "truncated"), "opened": 0}
    if operation == "search":
        return report(ctx, info, count=len(choices), **stats)
    if chosen is None:
        if operation == "recent":
            return report(ctx, info, count=0, messages_requested=limit, messages_read=0,
                          messages_matched=0, unread=limit, **stats)
        return report(ctx, info, count=0, unread=1, **stats)
    source.open(chosen)
    stats["opened"] = 1
    info = {"state": "opened", "conversation": chosen.public()}
    if operation == "open_chat":
        return report(ctx, info, count=1, **stats)
    recent = source.recent(chosen, limit, screens)
    hits = [{"position": i, **{k: row.get(k) for k in ("time", "sender", "type", "text")}}
            for i, row in enumerate(recent, start=1)
            if (not sender or row.get("sender") == sender)
            and (not keyword or keyword in (row.get("text") or ""))]
    return report(ctx, {**info, "state": "read", "messages": hits}, count=len(hits),
                  messages_requested=limit, messages_read=len(recent), messages_matched=len(hits),
                  unread=limit - len(recent), **stats)


def registry(source):
    return {"wechat." + op: Action(partial(observe, source, op), collect="reports", device=source.device)
            for op in ("search", "open_chat", "recent")}
