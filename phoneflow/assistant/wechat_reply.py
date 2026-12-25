"""WeChat semantic input and bounded evidence lookup; no phone actions or send permissions."""
import time
from . import model,records,knowledge

REPLY_KINDS={"general","clarification","grounded"}


from .reply_context import profile_by_name as select_profile
from .reply_engine import build_request,decide

def customer_text_ready(current):
    """Auto-submit only if the latest turn contains readable, classified text."""
    if current.get("history_gap"):return False
    messages=current.get("messages",[])
    if not messages or not isinstance(messages[-1],dict) or messages[-1].get("speaker")!="customer":return False
    turn=next((i+1 for i in range(len(messages)-1,-1,-1) if isinstance(messages[i],dict) and messages[i].get("speaker")=="operator"),0)
    missed=current.get("unclassified_lines",0)
    # Each unreadable bubble contributes exactly one to the extractor's count.
    # If every missed item is an explicitly positioned older bubble before a
    # readable operator reply, the new customer turn remains fully known.
    # Any extra unlocated OCR line or unreadable current bubble still blocks.
    if missed:
        older=sum(isinstance(m,dict) and m.get("type")=="unreadable" for m in messages[:max(0,turn-1)])
        operator=messages[turn-1] if turn else {}
        if type(missed) is not int or missed!=older or operator.get("type","text")!="text" or not isinstance(operator.get("text"),str) or not operator["text"].strip():return False
    if len(messages)-turn>20:return False
    for m in reversed(messages):
        if not isinstance(m,dict):return False
        if m.get("speaker")=="operator":break
        if m.get("speaker")!="customer" or m.get("type","text")!="text" or m.get("quote_text") or not isinstance(m.get("text"),str) or not m["text"].strip() or len(m["text"])>2000:return False
    return True


def customer_auto_ready(current,*,managed=False,reply_kind=None,media_receipts=None):
    """Separate verified latest evidence from optional historical coherence.

    The model determines whether the latest intent stands alone. The program
    still verifies the actual newest speaker/content and the original recipient.
    """
    if media_receipts is not None:
        from . import wechat_agent_media
        if not managed or not wechat_agent_media.valid_receipts(current,media_receipts):return False
    if customer_text_ready(current):return True
    if not managed:return False
    messages=current.get("messages",[])
    if not messages or not isinstance(messages[-1],dict):return False
    last=messages[-1]
    if last.get("speaker")!="customer":return False
    # Unclassified lines are not assumed to be old unless represented before
    # the final verified message by the extractor itself.
    missed=current.get("unclassified_lines",0)
    if missed and (type(missed) is not int or missed!=sum(isinstance(m,dict) and m.get("type")=="unreadable" for m in messages[:-1])):return False
    text=last.get("text")
    if last.get("type","text")=="text" and isinstance(text,str) and text.strip() and len(text)<=2000:
        return True
    if media_receipts and wechat_agent_media.latest_verified(current,media_receipts):return True
    # If the newest message itself is an unavailable attachment, a natural
    # clarification can still be sent without claiming knowledge of it.
    return reply_kind=="clarification" and last.get("type") in {"image","voice","file","video","sticker","unreadable"}


def prepare_managed_request(request,current):
    item=request["items"][0]
    if item.get("messages"):
        item["latest_visible_index"]=len(item["messages"])-1
    item["history_coherent"]=customer_text_ready(current)
    request["reply_rules"].append(
        "当前为自动微信客服。以最新确认的客户发言为主，历史仅作为可用上下文；如果前文、图片或语音与最新消息无法连贯，不要强行拼接。"
        "能独立回答最新内容就直接自然回复；需要更多信息时输出一条可发送给对方的自然澄清 text，reply_kind=clarification，不要把普通澄清只写进内部 question。"
        "不声称已经读到未知附件，不猜未确认事实；由你判断哪些上下文相关，并对合适的普通回复或安全澄清标 auto_eligible=true。")
    # Clarification is not a promise about an unavailable attachment.
    request["automatic_reply_policy"]=request.get("automatic_reply_policy","")+" 对最新明确发言可独立回复；缺少内容时可发送安全、自然的澄清，不作未经确认的事实承诺。"
    return request


def same_latest_turn(previous,latest,*,managed=False):
    """A stable latest customer turn with a readable preceding operator anchor.
    Old viewport noise does not invalidate an otherwise complete current turn.
    No fuzzy text, no guess across an unreadable bubble or new incoming text.
    """
    if not customer_text_ready(previous) or not customer_text_ready(latest):
        # For managed customer service, compare the exact contiguous readable
        # text suffix. Older attachments are not evidence for this decision.
        if not managed or not customer_auto_ready(previous,managed=True) or not customer_auto_ready(latest,managed=True):return False
        def suffix(data):
            values=[]
            for row in reversed(data["messages"]):
                if row.get("speaker")!="customer" or row.get("type","text")!="text" or not isinstance(row.get("text"),str) or not row["text"].strip():break
                values.append((row["text"].replace("\r","").replace("\n",""),row.get("quote_text")))
            return tuple(reversed(values))
        old,new=suffix(previous),suffix(latest)
        return bool(old and old==new)
    def signature(data):
        messages=data["messages"]
        for i in range(len(messages)-1,-1,-1):
            m=messages[i]
            if m.get("speaker")=="operator":
                if m.get("type","text")!="text" or m.get("quote_text") or not isinstance(m.get("text"),str) or not m["text"].strip():return None
                # Only line wraps introduced by OCR are normalized, not words or punctuation.
                return tuple((row["speaker"],row["text"].replace("\r","").replace("\n","")) for row in messages[i:])
        return None
    old,new=signature(previous),signature(latest)
    return old is not None and old==new
