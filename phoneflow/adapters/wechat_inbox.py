"""Bounded, opt-in WeChat unread discovery. No conversation taps or body collection."""
import re
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from datetime import UTC, datetime

from ..device.android import LayoutUnavailable
from ..device.views import bounds, centre, label, size
from ..runner import Action, RecoverableLayout
from ..ownership import digest
from .wechat_views import editor, visible

# Explicit semantic cues only. A number in a message preview is not a badge.
COUNT = re.compile(r"([1-9][0-9]{0,3})(\+)?\s*条未读消息")
TITLE = {"conversation_title", "conversation_name", "chat_name"}
BADGE = {"unread_count", "unread_badge", "unread_dot"}
LIST = {"conversation_list", "chat_list"}
TABS = {"微信", "通讯录", "发现", "我"}
MAX_SCREENS = 3


def identity(binding, settings):
    parts={k:settings[k] for k in ("component","chooser","chooser_tap","profile") if k in settings}
    # Preserve existing primary-user scope IDs; changing to another Android
    # instance must force a new scope and cannot inherit its prior permit.
    if settings.get("share_chooser_index",0)!=0:parts["share_chooser_index"]=settings["share_chooser_index"]
    if settings.get("android_user_id",0)!=0:parts["android_user_id"]=settings["android_user_id"]
    return digest(binding,parts)


def rid(node):
    return node.get("resource-id", "").rsplit("/", 1)[-1]


def scan_page(tree, names):
    nodes = list(visible(tree))
    if not nodes or any(editor(n) for n in nodes):
        raise LayoutUnavailable
    _, height = size(tree)
    tabs = {label(n) for n in nodes if centre(n)[1] > height * .78}
    if not TABS <= tabs:
        raise LayoutUnavailable
    containers = [n for n in nodes if n.get("class", "").endswith(("ListView", "RecyclerView"))]
    named = [n for n in containers if rid(n) in LIST]
    candidates = named or containers
    if len(candidates) != 1:
        raise LayoutUnavailable
    region = candidates[0]
    found = {}
    identifiable = 0
    for row in region.findall("node"):
        fields = list(visible(row))
        titles = [label(n) for n in fields if rid(n) in TITLE and label(n)]
        if len(titles) != 1:
            continue
        identifiable += 1
        name = titles[0]
        if name not in names:
            continue
        # Collect identity even for read rows, to detect same-name ambiguity.
        markers = []
        for n in fields:
            desc = n.get("content-desc", "").strip()
            val = label(n)
            if rid(n) not in BADGE and (n is not row or n.get("text", "").strip()):
                continue
            match = COUNT.fullmatch(desc)
            if match:
                markers.append(int(match[1]) if not match[2] else None)
            elif desc in {"有未读消息", "未读消息"}:
                markers.append(None)
            elif rid(n) in BADGE:
                match = COUNT.fullmatch(val)
                if match and not match[2]:
                    markers.append(int(match[1]))
                elif re.fullmatch(r"[1-9][0-9]{0,3}", val):
                    markers.append(int(val))
                elif rid(n) == "unread_dot" or val in {"99+", "有未读消息", "未读消息"}:
                    markers.append(None)
        kind = row.get("content-desc", "").strip()
        # A name alone does not prove that the row is a private chat.
        found.setdefault(name, []).append((bool(markers), markers[0] if len(set(markers)) == 1 else None,
                                           kind in {"单聊", "私聊", "联系人"}))
    if not identifiable and (region.findall("node") or not named):
        raise LayoutUnavailable
    return found, bounds(region)


def scan_phone(phone, launch, ctx, account, names):
    launch(ctx, account=account)
    phone.pause(.85)
    seen = defaultdict(list)
    pages = 0
    limited = False
    for i in range(MAX_SCREENS):
        ctx.control.remaining()
        try:
            rows, (left, top, right, bottom) = scan_page(phone.layout(), names)
        except LayoutUnavailable:
            if not pages:
                raise
            limited = True
            break
        pages += 1
        # Beyond the first page a repeated name has no verifiable stable identity;
        # treat repeats as ambiguous rather than merging into the wrong customer.
        for name, hits in rows.items():
            seen[name].extend(hits)
        if i + 1 < MAX_SCREENS:
            x = (left + right) // 2
            phone.swipe(x, bottom - (bottom - top) // 7, x, top + (bottom - top) // 7, 430)
            phone.pause(.55)
    flags = {}
    for name, hits in seen.items():
        marked = [count for unread, count, _ in hits if unread]
        if marked:
            flags[name] = (marked[0] if len(hits) == 1 else None,
                           "pending" if len(hits) == 1 and hits[0][2] else "needs_review")
    return flags, pages, limited


@contextmanager
def ledger(work):
    directory = work / ".local"
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "wechat-inbox.sqlite3", timeout=3)
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS unread (
                device TEXT NOT NULL, account TEXT NOT NULL, name TEXT NOT NULL,
                count INTEGER, state TEXT NOT NULL, seen TEXT NOT NULL,
                PRIMARY KEY(device,account,name))""")
            db.execute("""CREATE TABLE IF NOT EXISTS scope (device TEXT NOT NULL, account TEXT NOT NULL,
                name TEXT NOT NULL, PRIMARY KEY(device,account,name))""")
            db.execute("""CREATE TABLE IF NOT EXISTS customer_context (
                device TEXT NOT NULL, account TEXT NOT NULL, name TEXT NOT NULL,
                revision TEXT NOT NULL, data TEXT NOT NULL, draft TEXT NOT NULL DEFAULT '',
                draft_revision TEXT DEFAULT NULL, refresh_required INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(device,account,name))""")
            if "refresh_required" not in {r[1] for r in db.execute("PRAGMA table_info(customer_context)")}:
                db.execute("ALTER TABLE customer_context ADD COLUMN refresh_required INTEGER NOT NULL DEFAULT 0")
            if "review_reason" not in {r[1] for r in db.execute("PRAGMA table_info(customer_context)")}:
                db.execute("ALTER TABLE customer_context ADD COLUMN review_reason TEXT NOT NULL DEFAULT ''")
            if "knowledge_refs" not in {r[1] for r in db.execute("PRAGMA table_info(customer_context)")}:
                db.execute("ALTER TABLE customer_context ADD COLUMN knowledge_refs TEXT NOT NULL DEFAULT '[]'")
            if "ai_binding" not in {r[1] for r in db.execute("PRAGMA table_info(customer_context)")}:db.execute("ALTER TABLE customer_context ADD COLUMN ai_binding TEXT DEFAULT NULL")
            if "auto_intent" not in {r[1] for r in db.execute("PRAGMA table_info(customer_context)")}:
                db.execute("ALTER TABLE customer_context ADD COLUMN auto_intent TEXT NOT NULL DEFAULT 'null'")
            yield db
    finally:
        db.close()


def mark(work, device, account, flags):
    if not flags:
        return
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with ledger(work) as db:
        for name in flags:
            # A new visible badge after a handled reply is independent evidence
            # even when the new message text is identical to the previous one.
            db.execute("""UPDATE customer_context SET refresh_required=1
                WHERE device=? AND account=? AND name=? AND EXISTS(
                SELECT 1 FROM unread WHERE device=? AND account=? AND name=? AND state IN ('handled','no_reply','handoff','reopened'))""",
                (device,account,name,device,account,name))
        db.executemany("""INSERT INTO unread VALUES (?,?,?,?,?,?)
            ON CONFLICT(device,account,name) DO UPDATE SET count=excluded.count,
            state=CASE WHEN unread.state IN ('needs_review','send_unknown','handoff','reopened') THEN unread.state ELSE excluded.state END,
            seen=excluded.seen""",
            [(device, account, name, count, state, now) for name, (count, state) in flags.items()])


def pending(work, device, account, names, *, handled=False):
    if not names:
        return []
    with ledger(work) as db:
        rows = db.execute("SELECT name,count,state,seen FROM unread WHERE device=? AND account=? ORDER BY seen DESC,name",
                          (device, account))
        return [{"name": name, "count": count, "state": state, "seen": seen}
                for name, count, state, seen in rows if name in names and (state in {"handled","no_reply"})==handled]


def manual_state(state):
    return state in {"handoff","no_reply","send_unknown","handled"}


def disposition(work,device,account,name,revision,expected_state,operation,expected_seen=None):
    """A local-only decision. Rotate the revision so in-flight drafts cannot win."""
    from uuid import uuid4
    transitions={"handoff":({"manual","pending","unread","needs_review","reopened"},"handoff"),
                 "no_reply":({"manual","pending","unread","needs_review","reopened","handoff"},"no_reply"),
                 "reopen":({"handoff","no_reply"},"reopened")}
    if not isinstance(operation,str) or operation not in transitions:raise ValueError("Unknown customer disposition")
    sources,destination=transitions[operation]
    with ledger(work) as db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("""SELECT u.state,c.revision,c.refresh_required,u.seen FROM unread u
            JOIN scope USING(device,account,name) LEFT JOIN customer_context c USING(device,account,name)
            WHERE u.device=? AND u.account=? AND u.name=?""",(device,account,name)).fetchone()
        if not row or row[0]!=expected_state or row[0] not in sources or row[1]!=revision:
            raise LookupError("会话状态已变化")
        if revision is None:
            # A failed/unread chat can be handed off without ever opening it.
            # Closing as no-reply still requires a reviewed context revision.
            if operation=="no_reply" or expected_seen!=row[3]:raise LookupError("请先核对待办")
            fresh=None
        else:
            if operation!="reopen" and row[2]:raise LookupError("请先重新读取新消息")
            fresh=uuid4().hex
            db.execute("UPDATE customer_context SET revision=?,refresh_required=? WHERE device=? AND account=? AND name=?",
                       (fresh,int(operation=="reopen"),device,account,name))
        db.execute("UPDATE unread SET state=? WHERE device=? AND account=? AND name=?",
                   (destination,device,account,name))
        return fresh


def finish(work,device,account,name,revision,state):
    if state not in {"submitted","unknown"}:
        return
    with ledger(work) as db:
        db.execute("""UPDATE unread SET state=? WHERE device=? AND account=? AND name=?
            AND EXISTS(SELECT 1 FROM customer_context WHERE device=? AND account=? AND name=? AND revision=?)""",
            ("handled" if state=="submitted" else "send_unknown",device,account,name,device,account,name,revision))


def scope(work, device, account):
    with ledger(work) as db:
        return tuple(n for (n,) in db.execute("SELECT name FROM scope WHERE device=? AND account=? ORDER BY name",
                                              (device, account)))


def save_scope(work, device, account, names):
    with ledger(work) as db:
        db.execute("DELETE FROM scope WHERE device=? AND account=?", (device, account))
        db.executemany("INSERT INTO scope VALUES (?,?,?)", [(device, account, n) for n in names])


def valid_service_name(name):
    return isinstance(name,str) and name.strip()==name and 0<len(name)<=80 and not any(ord(c)<32 or ord(c)==127 for c in name)


def service_scope(work,device,account,settings):
    """Explicit local auto-reply authorization, distinct from legacy read scope."""
    import json
    with ledger(work) as db:
        db.execute("CREATE TABLE IF NOT EXISTS service_authorization(device TEXT,account TEXT,names TEXT NOT NULL,PRIMARY KEY(device,account))")
        row=db.execute("SELECT names FROM service_authorization WHERE device=? AND account=?",(device,account)).fetchone()
        allowed=json.loads(row[0]) if row else settings.get("allowed_recipients",[])
        current=[n for (n,) in db.execute("SELECT name FROM scope WHERE device=? AND account=? ORDER BY name",(device,account))]
        return tuple(n for n in current if n in allowed and valid_service_name(n))


def save_service_scope(work,device,account,names):
    import json
    if not isinstance(names,list) or len(names)>10 or any(not valid_service_name(n) for n in names):
        raise ValueError("请输入最多10个准确的微信姓名")
    names=sorted(set(names))
    with ledger(work) as db:
        db.execute("CREATE TABLE IF NOT EXISTS service_authorization(device TEXT,account TEXT,names TEXT NOT NULL,PRIMARY KEY(device,account))")
        db.execute("INSERT INTO service_authorization VALUES(?,?,?) ON CONFLICT(device,account) DO UPDATE SET names=excluded.names",(device,account,json.dumps(names,ensure_ascii=False)))
        db.execute("DELETE FROM scope WHERE device=? AND account=?",(device,account))
        db.executemany("INSERT INTO scope VALUES(?,?,?)",[(device,account,n) for n in names])


def known_messages(data):
    """Keep positions across explicit media; media never supplies an anchor."""
    from .wechat_context_visual import text_anchor,message_shape
    if data.get("unclassified_lines",0):return None
    rows=data.get("messages",[])
    if not rows or any(message_shape(row) is None for row in rows):return None
    return [text_anchor(row) for row in rows]


def new_after_handled(old,current):
    """Unique readable suffix of prior handled snapshot, not native unread."""
    before,after=known_messages(old),known_messages(current)
    if not before or not after:return None
    for length in range(min(4,len(before),len(after)),1,-1):
        anchor=before[-length:]
        if None in anchor or len(set(anchor))<2:continue
        matches=[i for i in range(len(after)-length+1) if after[i:i+length]==anchor]
        if len(matches)>1:return None
        if len(matches)==1:
            end=matches[0]+length
            return end if end<len(after) and any(
                row.get("speaker")=="customer" for row in current["messages"][end:]) else None
    return None


def visible_customer_turn(data):
    """Identify only the trailing customer turn after a visible operator message."""
    if data.get("unclassified_lines",0):return None
    rows=data.get("messages",[])
    if not rows or any(not isinstance(r,dict) or r.get("speaker") not in {"customer","operator"} for r in rows):return None
    for i in range(len(rows)-1,-1,-1):
        if rows[i]["speaker"]=="operator":return i+1 if i+1<len(rows) else None
    return None


def store_context(work,device,account,name,data):
    import json
    from uuid import uuid4
    data={k:v for k,v in data.items() if k!="new_visible_start"}
    with ledger(work) as db:
        if not db.execute("SELECT 1 FROM scope WHERE device=? AND account=? AND name=?",
                          (device,account,name)).fetchone():
            raise ValueError("Customer scope changed")
        old=db.execute("SELECT revision,data,refresh_required,auto_intent FROM customer_context WHERE device=? AND account=? AND name=?",
                       (device,account,name)).fetchone()
        if old:
            prior=json.loads(old[1]);raw={k:v for k,v in prior.items() if k!="new_visible_start"}
            if raw==data and not old[2]:return old[0]
            if not old[2] and old[3]!="null":
                from ..assistant.wechat_reply import same_latest_turn
                if same_latest_turn(prior,data):return old[0]
            if old[2]:
                index=new_after_handled(prior,data)
                if index is not None:data["new_visible_start"]=index
        payload=json.dumps(data,ensure_ascii=False,separators=(",",":"))
        revision=uuid4().hex
        db.execute("""INSERT INTO customer_context(device,account,name,revision,data) VALUES(?,?,?,?,?)
            ON CONFLICT(device,account,name) DO UPDATE SET revision=excluded.revision,data=excluded.data,refresh_required=0,review_reason='',auto_intent='null'""",
            (device,account,name,revision,payload))
        return revision


def get_context(work,device,account,name):
    import json
    with ledger(work) as db:
        row=db.execute("""SELECT revision,data,draft,draft_revision,refresh_required,knowledge_refs,review_reason,unread.state,ai_binding FROM customer_context
            JOIN scope USING(device,account,name) LEFT JOIN unread USING(device,account,name) WHERE device=? AND account=? AND name=?""",
                       (device,account,name)).fetchone()
    if row is None:
        return None
    revision,data,draft,draft_revision,refresh_required,raw_refs,review_reason,handling_state,raw_ai=row
    ai_binding=json.loads(raw_ai) if raw_ai else None
    from ..assistant.reply_context import token_valid
    refs=json.loads(raw_refs)
    from ..assistant.knowledge import references_valid
    knowledge_stale=bool(refs and not references_valid(work,refs))
    content=json.loads(data)
    return {**content,"current_turn_start":visible_customer_turn(content),"revision":revision,"draft":draft,"refresh_required":bool(refresh_required),
            "knowledge_refs":refs,"ai_binding":ai_binding,"knowledge_stale":knowledge_stale,"review_reason":review_reason,"handling_state":handling_state,
            "draft_stale": bool(draft and (revision!=draft_revision or refresh_required or knowledge_stale or not token_valid(work,ai_binding)))}


def save_draft(work,device,account,name,revision,text,knowledge_refs=None,expected_draft=None,*,auto_intent=None,ai_binding=None):
    import json
    from ..assistant.knowledge import references_valid
    from ..assistant.reply_context import token_valid
    if not token_valid(work,ai_binding):raise LookupError("手机 AI 设置已变化")
    if ai_binding is not None and knowledge_refs and (ai_binding["knowledge_scope"] is None or not references_valid(work,knowledge_refs,audience="private",scope=ai_binding["knowledge_scope"])):raise LookupError("业务资料范围已变化")
    if knowledge_refs is not None and not references_valid(work,knowledge_refs):raise LookupError("知识资料已变化")
    with ledger(work) as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM scope WHERE device=? AND account=? AND name=?",(device,account,name)).fetchone():
            raise ValueError("Customer scope changed")
        state=db.execute("SELECT state FROM unread WHERE device=? AND account=? AND name=?",(device,account,name)).fetchone()
        if state and manual_state(state[0]):raise LookupError("已转人工或已处理")
        if expected_draft is not None:
            prior=db.execute("SELECT draft FROM customer_context WHERE device=? AND account=? AND name=?",(device,account,name)).fetchone()
            if not prior or prior[0]!=expected_draft:raise LookupError("草稿已由另一轮修改")
        if knowledge_refs is None:
            old=db.execute("SELECT draft_revision,knowledge_refs FROM customer_context WHERE device=? AND account=? AND name=?",
                           (device,account,name)).fetchone()
            knowledge_refs=json.loads(old[1]) if old and old[0]==revision else []
        cur=db.execute("""UPDATE customer_context SET draft=?,draft_revision=?,knowledge_refs=?,review_reason='',auto_intent=?,ai_binding=?
            WHERE device=? AND account=? AND name=? AND revision=? AND refresh_required=0""",
            (text,revision,json.dumps(knowledge_refs,ensure_ascii=False),json.dumps(auto_intent,ensure_ascii=False),json.dumps(ai_binding,ensure_ascii=False) if ai_binding else None,device,account,name,revision))
        if cur.rowcount!=1:
            raise LookupError("Context changed")


def automatic_intent(work,device,account,name,revision,plan,epoch):
    """Only this active plan's own unmodified draft is eligible to resume."""
    import json
    with ledger(work) as db:
        row=db.execute("""SELECT c.auto_intent FROM customer_context c JOIN unread u USING(device,account,name)
            WHERE c.device=? AND c.account=? AND c.name=? AND c.revision=? AND c.draft_revision=c.revision
            AND c.refresh_required=0 AND c.review_reason='' AND u.state IN ('pending','unread','needs_review')""",
            (device,account,name,revision)).fetchone()
    if not row:return None
    intent=json.loads(row[0])
    if not isinstance(intent,dict) or intent.get("plan")!=plan or intent.get("epoch")!=epoch:return None
    return intent


def draft_media_receipts(work,device,account,name,revision):
    """Internal source receipts only; never expose raw attachment evidence."""
    import json
    with ledger(work) as db:
        row=db.execute("SELECT auto_intent FROM customer_context WHERE device=? AND account=? AND name=? "
            "AND revision=? AND draft_revision=? AND refresh_required=0",(device,account,name,revision,revision)).fetchone()
    if not row:return None
    value=json.loads(row[0])
    return value.get("media_receipts") if isinstance(value,dict) else None


def invalidate_media_receipts(work,device,account,name,revision,receipts):
    import json
    with ledger(work) as db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT auto_intent FROM customer_context WHERE device=? AND account=? AND name=? "
            "AND revision=? AND draft_revision=?",(device,account,name,revision,revision)).fetchone()
        value=json.loads(row[0]) if row else None
        if isinstance(value,dict) and value.get("media_receipts")==receipts:
            db.execute("UPDATE customer_context SET refresh_required=1,auto_intent='null',review_reason='' "
                "WHERE device=? AND account=? AND name=? AND revision=? AND auto_intent=?",
                (device,account,name,revision,row[0]))


def review_reason(work,device,account,name,revision,reason):
    with ledger(work) as db:
        result=db.execute("UPDATE customer_context SET review_reason=? WHERE device=? AND account=? AND name=? AND revision=?",
                          (str(reason)[:600],device,account,name,revision))
        if result.rowcount!=1:raise LookupError("会话内容已变化")


def context_action(phone,launch,settings,device):
    def run(ctx,*,account,target,list_only=False):
        if getattr(phone,"keyboard_visible",lambda:None)() is True:
            from .wechat_context_visual import ime_preflight
            ime_preflight(phone,settings,target)
        work=ctx.output_dir.parent.parent
        if target not in (service_scope(work,device,account,settings) if list_only else scope(work,device,account)) or account!=settings.get("profile","main"):
            raise ValueError("Missing WeChat scope")
        candidates=pending(work,device,account,{target})
        if not candidates or manual_state(candidates[0]["state"]):
            raise ValueError("No active unread item")
        try:
            from ..device.hid_control import controller
            if settings.get("search_mode")=="windows_ocr" or list_only and controller(phone) is not None:
                from .wechat_context_visual import read
                data=read(phone,ctx,launch,account,target,settings,**({"list_only":True} if list_only else {}))
            elif list_only:
                raise LayoutUnavailable
            else:
                from .wechat_dialog import Handset, locate
                source=Handset(phone,launch,settings)
                _,candidate,_=locate(source,ctx,account,target,"contact")
                if candidate is None:
                    raise LayoutUnavailable
                source.open(candidate)
                messages=source.recent(candidate,20,3)
                data={"messages":[{"speaker":"operator" if r["sender"]=="我" else
                    "customer" if r["sender"]==target else "unknown","text":r.get("text"),"type":r["type"],
                    **{k:r[k] for k in ("quote_text","filename","duration_seconds") if k in r}}
                    for r in messages],"coverage":"bounded_recent","unread_boundary":"unknown","unclassified_lines":0}
        except LayoutUnavailable:
            return RecoverableLayout(count=0,unsupported=1)
        except ImportError:
            return {"count":0,"unsupported":1}
        store_context(work,device,account,target,data)
        return {"count":len(data["messages"]),"partial":1}
    return Action(run,device=True,retry_safe=False)


def send_action(phone,launch,settings,device,prepare):
    from ..publishing import TargetUnavailable
    def run(ctx,*,account,target,revision,text,list_only=False):
        work=ctx.output_dir.parent.parent
        if list_only and (account!=settings.get("profile","main") or target not in service_scope(work,device,account,settings)):raise TargetUnavailable
        current=get_context(work,device,account,target)
        if (current is None or manual_state(current.get("handling_state")) or current["revision"]!=revision or current["draft_stale"] or current["refresh_required"]
                or current["draft"]!=text or not text.strip()):
            raise TargetUnavailable
        from ..device.hid_control import controller
        physical = controller(phone) is not None
        if settings.get("search_mode")!="windows_ocr" and not physical:
            # The accessibility variant is not yet accepted for the customer-service send flow.
            raise LayoutUnavailable
        from .wechat_context_visual import read
        options = {"list_only":True} if list_only else {}
        if physical:
            options["stay"] = True
        latest=read(phone,ctx,launch,account,target,settings,max_screens=1,**options)
        start=current.get("current_view_start",0)
        if type(start) is not int or not 0<=start<len(current["messages"]):start=0
        from ..assistant.wechat_reply import same_latest_turn
        if ((latest["messages"]!=current["messages"][start:] or latest["unclassified_lines"]!=current["unclassified_lines"])
                and not same_latest_turn(current,latest,managed=list_only)):
            store_context(work,device,account,target,latest)
            raise TargetUnavailable
        receipts=draft_media_receipts(work,device,account,target,revision) if list_only else None
        if receipts is not None:
            from ..assistant import wechat_agent_media
            if not wechat_agent_media.verify_on_phone(phone,ctx,launch,account,target,settings,current,receipts):
                invalidate_media_receipts(work,device,account,target,revision,receipts)
                raise TargetUnavailable
            if physical:
                returned=read(phone,ctx,launch,account,target,settings,max_screens=1,**options)
                if (latest["messages"],latest["unclassified_lines"]) != (returned["messages"],returned["unclassified_lines"]):
                    raise TargetUnavailable
        dispatch=prepare(ctx,account=account,target=target,text=text,receipt_context=current,**({"customer_scope":True} if list_only else {}))
        def submit():
            from ..assistant.knowledge import references_valid
            if list_only and target not in service_scope(work,device,account,settings):raise TargetUnavailable
            latest=get_context(work,device,account,target)
            if (not latest or manual_state(latest.get("handling_state")) or latest["revision"]!=revision
                    or latest["draft"]!=text or latest["draft_stale"] or latest["refresh_required"]
                    or not references_valid(work,current["knowledge_refs"])):
                raise TargetUnavailable
            dispatch()
        return submit
    return Action(run,device=True,publish=True,retry_safe=False)


def watch_observe(work,device,account,name,key,data):
    """Only verified new visible text after a unique prior tail can reopen a watch.

    Keep the observation separate from reply snapshots and persist the pending
    transition atomically. An unrelated badge, repeated screen or old draft
    cannot authorize a send. First observation is a baseline, not a new turn.
    """
    import json
    from .wechat_context_visual import text_anchor,message_shape
    badge=data.get("verified_unread_badge") is True
    data={k:v for k,v in data.items() if k!="verified_unread_badge"}
    rows=data.get("messages",[])
    if not rows or not all(isinstance(r,dict) for r in rows):return "uncertain",0
    if rows[-1].get("speaker") not in {"operator","customer"}:return "uncertain",0
    now=datetime.now(UTC).isoformat(timespec="seconds")
    with ledger(work) as db:
        db.execute("CREATE TABLE IF NOT EXISTS watch_observation (device TEXT,account TEXT,name TEXT,watch_key TEXT,data TEXT NOT NULL,PRIMARY KEY(device,account,name,watch_key))")
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM scope WHERE device=? AND account=? AND name=?",(device,account,name)).fetchone():raise ValueError("Customer scope changed")
        sk=(device,account,name,key)
        entry=db.execute("SELECT data FROM watch_observation WHERE device=? AND account=? AND name=? AND watch_key=?",sk).fetchone()
        old=json.loads(entry[0]) if entry else None
        def save():
            db.execute("INSERT OR REPLACE INTO watch_observation VALUES(?,?,?,?,?)",(*sk,json.dumps(data,ensure_ascii=False)))
        if old is None:
            save();return "baseline",0
        prior=old.get("messages",[])
        if prior==rows:return "unchanged",0
        # A verified latest outgoing text means the owner has already replied.
        # It can establish a fresh baseline even if older viewport overlap moved.
        if rows[-1].get("speaker")=="operator" and text_anchor(rows[-1]) is not None:
            # Only close an existing pending item when a *new* outgoing
            # bubble follows the exact prior customer turn. Never call it a
            # submitted automatic reply and never clear unknown or handoff.
            before_tail=[text_anchor(r) for r in prior]
            after_tail=[text_anchor(r) for r in rows]
            if before_tail and before_tail[-1] and before_tail[-1][0]=="customer":
                anchor=before_tail[-min(4,len(before_tail)):]
                if len(anchor)>=2 and None not in anchor and len(set(anchor))>=2:
                    matches=[i+len(anchor) for i in range(len(after_tail)-len(anchor)+1) if after_tail[i:i+len(anchor)]==anchor]
                    if len(matches)==1 and matches[0]<len(after_tail) and all(a and a[0]=="operator" for a in after_tail[matches[0]:]):
                        changed=db.execute("UPDATE unread SET state='no_reply' WHERE device=? AND account=? AND name=? AND state IN ('pending','needs_review')",sk[:3])
                        if changed.rowcount:
                            db.execute("UPDATE customer_context SET refresh_required=1,auto_intent='null',review_reason='已观察到人工回复，无需重复发送' WHERE device=? AND account=? AND name=?",sk[:3])
            save();return "operator_latest",0
        # Readable overlapping tail only. Older media/noise is irrelevant to
        # discovery, but original context validation still governs auto-send.
        before=[text_anchor(r) for r in prior];after=[text_anchor(r) for r in rows]
        boundary=None
        for length in range(min(4,len(before),len(after)),1,-1):
            anchor=before[-length:]
            if None in anchor or len(set(anchor))<2:continue
            matches=[i for i in range(len(after)-length+1) if after[i:i+length]==anchor]
            if len(matches)>1:return "uncertain",0
            if len(matches)==1:
                boundary=matches[0]+length;break
        if boundary is None:
            # A previous automatic/confirmed send can itself supply the second
            # independent anchor when another old bubble's OCR fluctuates.
            # Require the exact prior customer message, the complete actual
            # submitted reply (ignoring only visual line/space wrapping), and
            # a durable submitted receipt for this same conversation revision.
            from ..storage import open_store
            from ..console.wechat_inbox import request_id
            saved=db.execute("SELECT c.revision,c.draft,c.draft_revision,c.refresh_required,u.state FROM customer_context c JOIN unread u USING(device,account,name) WHERE c.device=? AND c.account=? AND c.name=?",sk[:3]).fetchone()
            prior_anchor=before[-1] if before else None
            if saved and saved[0]==saved[2] and saved[3]==0 and saved[4]=="handled" and prior_anchor and prior_anchor[0]=="customer" and saved[1]:
                def norm(value):return "".join(value.split())
                points=[i+2 for i in range(len(after)-1) if after[i]==prior_anchor and after[i+1] and after[i+1][0]=="operator" and norm(after[i+1][1])==norm(saved[1])]
                if len(points)==1:
                    with open_store(work) as st:
                        receipt=st.db.execute("SELECT s.status FROM dispatches d JOIN steps s ON d.run_id=s.run_id AND s.action='wechat.inbox_send' WHERE d.mode='adb' AND d.request_id=?",(request_id(device,account,name,saved[0]),)).fetchone()
                    if receipt and receipt[0]=="submitted":boundary=points[0]
        if boundary is None:
            if not badge:return "uncertain",0
            # Exact red badge was verified before entering this exact chat.
            # Do not infer which old messages are unread: use only the trailing
            # customer turn, with a readable operator boundary, as a candidate.
            turn=next((i+1 for i in range(len(rows)-1,-1,-1) if rows[i].get("speaker")=="operator" and text_anchor(rows[i]) is not None),None)
            if turn is None or turn>=len(rows) or any(r.get("speaker")!="customer" for r in rows[turn:]):return "uncertain",0
            boundary=turn
        tail=rows[boundary:]
        if not tail:return "unchanged",0
        if rows[-1].get("speaker")=="operator":
            save();return "operator_latest",0
        if not any(r.get("speaker")=="customer" and message_shape(r) is not None for r in tail):return "uncertain",0
        state=db.execute("SELECT state FROM unread WHERE device=? AND account=? AND name=?",sk[:3]).fetchone()
        if state and state[0] in {"handoff","send_unknown"}:
            save();return "manual",0
        # Fresh unique evidence after the explicit watch baseline supersedes
        # an old reopened/manual draft, but never an unknown or handed-off send.
        db.execute("UPDATE customer_context SET refresh_required=1 WHERE device=? AND account=? AND name=?",sk[:3])
        db.execute("INSERT INTO unread VALUES(?,?,?,?,?,?) ON CONFLICT(device,account,name) DO UPDATE SET count=NULL,state='needs_review',seen=excluded.seen",(*sk[:3],None,"needs_review",now))
        save();return "new",1


def action(phone, launch, settings, device):
    def run(ctx, *, account, watch_target=None, watch_key=None,list_only=False):
        if getattr(phone,"keyboard_visible",lambda:None)() is True:
            from .wechat_context_visual import ime_preflight
            ime_preflight(phone,settings,watch_target)
        work = ctx.output_dir.parent.parent
        names = service_scope(work,device,account,settings) if list_only else scope(work, device, account)
        if not names or account != settings.get("profile", "main"):
            raise ValueError("Missing WeChat customer scope")
        from ..device.hid_control import controller
        visual = settings.get("search_mode") == "windows_ocr" or list_only and controller(phone) is not None
        if watch_target is not None:
            if list_only:raise ValueError("Managed customer service is list-only")
            if not visual or tuple(names)!=(watch_target,) or not isinstance(watch_key,str) or not watch_key:
                raise ValueError("Missing dedicated watch scope")
            try:
                from .wechat_context_visual import read
                data=read(phone,ctx,launch,account,watch_target,settings,max_screens=1,prefer_search=True,stay=True,verify_unread=True)
            except (LayoutUnavailable,ImportError):
                return RecoverableLayout(count=0,screens=0,partial=1,unsupported=1)
            state,count=watch_observe(work,device,account,watch_target,watch_key,data)
            return {"count":count,"screens":1,"partial":int(state in {"uncertain","baseline"}),"watch_state":state,"native_jump":0}
        jumped = False
        try:
            if visual:
                from .wechat_inbox_visual import scan
                flags, pages, limited, jumped = scan(phone, ctx, launch, account, names, **({"list_only":True} if list_only else {}))
            else:
                flags, pages, limited = scan_phone(phone, launch, ctx, account, names)
        except LayoutUnavailable:
            return RecoverableLayout(count=0,screens=0,partial=1,unsupported=1)
        except ImportError:
            return {"count": 0, "screens": 0, "partial": 1, "unsupported": 1}
        mark(work, device, account, flags)
        # Task/console history does not contain customer names or message metadata.
        return {"count": len(flags), "screens": pages, "partial": int(limited), "native_jump": int(jumped)}
    return Action(run, device=True, retry_safe=False)
