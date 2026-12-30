"""Recover one selected public card after a search grid moved under the pointer."""
from . import public_decisions as ai, public_obstacles as obstacles, visual_interruptions as vision
from ..device import ble_observation as obs
from ..device.ble_navigation import LinkError
from ..device.cast import EmptyCastFrame
from ..device.hid_clearance import safe_point
from ..device.hid_progress import digest


def remember(job,tree):
    """Reuse the normal list read. Only the selection is retained, never a tap point."""
    job.state.pop("pick_sort",None)
    if tree is not None and getattr(job.phone,"cast_only",False) is True and hasattr(job.app,"result_sort"):
        sort=job.app.result_sort(tree)
        if sort:job.state["pick_sort"]=sort[0]


def anchor(s,post,scope):
    return digest([s["id"],s["round"],s["keyword"],post,scope,s.get("pick_sort")])


def belongs(job,scope):
    s=job.state
    post=s.get("post")
    return (post and not s.get("flight") and not s.get("sent") and post.get("platform")==job.platform
            and s.get("stage") in ("open","detail") and not s.get("detail_scope")
            and not s.get("comments") and not s.get("permission_pending")
            and post.get("keyword")==s["keyword"] and post.get("ref") not in s.get("seen",())
            and [c for c in s["candidates"] if c["ref"]==post["ref"]]==[post]
            and s.get("result_origin")==anchor(s,post,scope))


def inspect(job,tree,scope):
    """Recompute the offer from this screen, including any previously clipped result."""
    s,p,app=job.state,job.phone,job.app
    if (not belongs(job,scope) or s.get("relocated") or not job.matches_query(tree)
            or p.keyboard_visible() is not False or p._hid_modal_hint
            or job.surface(tree)[1]!="content" or p.hid.interrupted_view(tree,job.package)
            or next(obs.covering_sheets(tree,job.package,p.hid.display()),None)):
        raise LinkError("scene_changed")
    post=s["post"]
    cards=list(app.cards(tree))
    matches=[(row,pt) for row,pt in cards if app.same_public_card(row,post)]
    if (len(matches)>1 or any(row["ref"]==post["ref"] and not app.same_public_card(row,post)
                              for row,_ in cards)
            or matches and sum(app.same_public_card(matches[0][0],c) for c in s["candidates"])!=1):
        raise LinkError("ambiguous_post")
    options={}
    detail={}
    if matches:
        row,pt=matches[0]
        point=app.cover_point(tree,row,pt,alternate=True) or app.cover_point(tree,row,pt)
        if point:
            options[ai.RELOCATE]=(safe_point(p,tree,job.package,point),row)
            detail["target"]="原卡片可见且唯一"
            return options,detail
        detail.update(target="原卡片仅部分可见或封面不可点",
                      title_y_percent=round(100*pt[1]/p.hid.display().height))
    else:
        detail["target"]="当前没有可确认的原卡片"
    sort=app.result_sort(tree)
    previous=s.get("pick_sort")
    if sort and previous in sort[1] and sort[0]!=previous:
        detail.update(previous_sort=previous,current_sort=sort[0])
        if not s.get("sort_restored"):
            options[ai.RESTORE_SORT]=sort[1][previous]
        return options,detail
    # A swipe needs an actual result grid, not an empty page or suggestion list.
    if not cards:return options,detail
    page=s["result_page"]
    limit=s["result_pages"]
    moves=s.get("list_moves",[])
    view=digest([[row["ref"],list(point)] for row,point in cards])
    if len(moves)<limit and view not in moves:
        if page<limit:options[ai.LOOK_NEXT]=view
        if page>1 or not moves and limit>1:
            # An asynchronous insert/removal can shift even the first viewport.
            options[ai.LOOK_PREV]=view
    return options,detail


def recover(job,tree,before,kind):
    s,p=job.state,job.phone
    if (s["stage"] not in ("open","detail") or not s.get("result_origin")
            or getattr(p,"cast_only",False) is not True or kind!="content" or tree is None):
        return False
    if not job.matches_query(tree):
        if s.get("finding") or b"search" in p.focused_component(job.package)[1].lower():
            raise LinkError("scene_changed")
        return False
    if s.get("relocated"):raise LinkError("recovery_limit")
    options,detail=inspect(job,tree,before)
    post=s["post"]
    trigger="selected_result"
    try:frame=vision.observe(p,job.platform)
    except EmptyCastFrame:
        # A projected native list can still be readable when the phone
        # withholds the image. No visual dismiss, sort, swipe or alias.
        if set(options)!={ai.RELOCATE} or options[ai.RELOCATE][1]["ref"]!=post["ref"]:
            raise LinkError("observe") from None
        if job.identity()!=before:raise LinkError("scene_changed") from None
        frame=None
        trigger="selected_result_no_image"
    context=dict(trigger=trigger,surface="content",keyword=s["keyword"],
                 selected=dict(title=post["title"][:300],author=post["author_name"]),
                 screen=s["result_page"],screens=s["result_pages"],**detail)
    tools=[*options,ai.WAIT]
    if frame is None:
        context["rule"]=("本次投屏没有返回图片。原生列表仍在原搜索页，搜索词、作者、完整标题和作品引用均一致，"
                         "仅一张原卡片有可用封面，未发现键盘或弹层。要继续原任务可选 review.relocate，"
                         "仅重新打开这篇作品一次。不确定时等待，不能改选。")
    else:
        tools.append(ai.OBSTACLE)
        context["obstacle"]=obstacles.options(s,frame)
        context["rule"]=("当前在原搜索结果页，仍需打开原作品。严禁改选。若存在遮挡先处理遮挡。"
                         "原卡片可操作选 review.relocate。若排序已变优先恢复原排序。"
                         "否则按画面和原卡片所在位置选择往下找或回看，避免重复等待。"
                         "不能点击广告、互动、改词或提交搜索。不确定时等待。")
    choice,args,_=job.ask(tools,context,frame=frame)
    if job.identity()!=before or not belongs(job,before):raise LinkError("scene_changed")
    if choice==ai.OBSTACLE.name:
        obstacles.handle(job,trigger,"content",frame,args)
        return True
    job.recovery_choice(trigger,"content",frame,choice,args)
    if choice==ai.WAIT.name:
        p.pause(1)
        return True
    # Re-read only after this exceptional AI decision. Do not use a coordinate
    # from the frame seen before the foreground lease was released.
    p.renew_window(job.package)
    fresh=p.layout()
    now,_=inspect(job,fresh,job.identity())
    tool=next((t for t in options if t.name==choice),None)
    if tool not in now or (tool!=ai.RELOCATE and now[tool]!=options[tool]):
        job.trace("grid_changed")
        return True
    if tool==ai.RELOCATE:
        point,row=now[tool]
        if frame is None and row["ref"]!=post["ref"]:raise LinkError("scene_changed")
        s["relocated"]=True
        if row["ref"]!=post["ref"]:s["public_displayed"]=row
        s.pop("finding",None)
        job.checkpoint()
        p.tap(*point)
        job.advance("detail")
        job.trace("original_card")
        p.pause(1.4)
        return True
    if tool==ai.RESTORE_SORT:
        l,t,r,b=now[tool]
        point=safe_point(p,fresh,job.package,((l+r)//2,(t+b)//2))
        s.update(finding=True,sort_restored=True)
        job.checkpoint()
        p.tap(*point)
        job.trace("restore_sort")
    else:
        direction=1 if tool==ai.LOOK_NEXT else -1
        s["finding"]=True
        s.setdefault("list_moves",[]).append(now[tool])
        job.checkpoint()
        p.hid.scroll_content(direction)
        s["result_page"]=max(1,s["result_page"]+direction)
        job.trace("find_original",direction=direction)
    p.pause(1)
    return True
