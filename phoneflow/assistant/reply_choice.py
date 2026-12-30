"""A private reply can propose a search. Only the host can authorize a send."""
from unicodedata import normalize

from . import orchestrator


GUIDANCE = (
    "先联合阅读同一会话本轮连续消息和相关前文，判断对方此刻要什么，再选一种回复形式。"
    "解释、回答、关心或需要澄清时用文字。纯情绪、接梗可用符合语气的表情包。"
    "当具体作品、教程或示范比文字更有帮助时，才考虑找视频。不能碰到某个词就转发，"
    "也不要机械模仿对方发来的格式。话题改变时重新确定需求，保留仍有关的偏好。"
    "只用公开主题词搜索，不带身份、账号和私聊原文。比较实际内容、主题、难度和可信度，"
    "不按热度或标题直接转发。选不到合适的可用文字、澄清或不回。"
    "明确要求或拒绝某种形式时尊重这个选择。选一种就够了，不要附加另一种回复。"
    "只使用本轮提供的能力和用户授权的范围。搜索建议不是搜索结果，不要声称已经搜索或发送。"
)


XHS_GUIDANCE=GUIDANCE+(
    "在小红书需要搜作品时，用 note 表示实际图文笔记，用 video 表示视频笔记。"
    "适合随手查阅的清单、图解、攻略可选图文，动态演示可选视频。"
    "根据要求与上下文自行决定，不要求每轮都发素材。sticker 表示原生表情包，query 概括情绪。")


def search_plan(kind, query, criteria, *,platform="douyin"):
    """No recipient, executable step, coordinates or authority from the model."""
    if kind not in (('sticker','video','note') if platform=="xhs" else ('sticker','video')):
        return {'status':'blocked','reason':'Choose an available response type for this platform.'}
    if any(not isinstance(v,str) or not v.strip() or not v.isprintable() or len(v)>limit
           for v,limit in ((query,64),(criteria,400))):
        return {'status':'blocked','reason':'Use a short public search topic and a concrete selection criterion.'}
    folded=normalize("NFKC",query).casefold()
    if any(x in folded for x in ('@','://','www.')):
        return {'status':'blocked','reason':'Use only a public topic. Do not supply a URL or an account.'}
    if platform=="xhs":
        import re
        if re.search(r"(?:\d[ -]*){7}|(?:微信号|手机号|小红书号|身份证|密码|验证码)",folded):
            return {'status':'blocked','reason':'Remove private identifiers and credentials.'}
    return {'status':'ok','media_plan':dict(version=1,kind=kind,query=query.strip(),criteria=criteria.strip())}


def proposal_tool(platform="douyin"):
    kinds="sticker, note or video" if platform=="xhs" else "sticker or video"
    return orchestrator.Tool(
        'conversation.media_plan',
        f'Propose a {kinds} search using exactly one of these kind values if better than text. '
        'Supply public search terms and selection criteria, never a person or a destination. '
        'The host separately reviews candidates and authorization. This does not send.',
        'draft',(('kind','string'),('query','string'),('criteria','string')),
        lambda kind,query,criteria:search_plan(kind,query,criteria,platform=platform),
        platforms=('douyin','xhs'),terminal=True)
