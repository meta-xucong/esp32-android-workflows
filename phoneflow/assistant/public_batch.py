"""Bounded public research. Persist only one unfinished selection, plus committed works."""
from . import public_decisions as ai

FIELDS = ("post","selection","number","comments","drafts","total","duplicates",
          "completed_pages","end_observed","failure")
TRANSIENT = FIELDS + ("detail_scope","relocated","reentries","resolved_entry","return_scope","restored_ref",
                      "panel_anchor","sheet_attempt","sheet_wait","panel_window","result_origin",
                      "finding","list_moves","sort_restored","pick_sort","public_displayed")


def initialize(s, posts=1, rounds=1, result_pages=1):
    if any(type(n) is not int or not 1<=n<=10 for n in (posts,rounds,result_pages)):
        raise ValueError("每轮篇数、轮数和结果屏数应在 1 到 10 之间")
    s.update(posts=posts,rounds=rounds,result_pages=result_pages,round=1,result_page=1,
             fixed_keyword=s["keyword"],works=[],history=[],seen=[],offered=[],round_count=0,
             call_limit=rounds*(24*posts+2*(result_pages-1)))
    return s


def records(s):
    rows=list(s.get("works",[]))
    if s.get("post"):
        rows.append({**{k:s[k] for k in FIELDS if k in s},"round":s.get("round",1)})
    return rows


def matches_plan(state,spec,ident):
    """On worker handover do not accept counts, search constraints or targets from another plan."""
    try:
        options=spec["review"]
        if (state["plan"]!=ident or state["until"]!=spec["end"] or state["sent"]!=0
                or state["call_limit"]!=spec["max_calls"]*spec["max_runs"]
                or state["fixed_keyword"]!=options["keyword"] or state["comment_limit"]!=options["comments"]
                or any(state[k]!=options[k] for k in ("goal","pages","limit","posts","rounds","result_pages"))
                or not 1<=state["round"]<=options["rounds"] or not 0<=state["round_count"]<=options["posts"]
                or state["stage"]!="done" and state["round_count"]==options["posts"] and state["stage"]!="next"
                or not 1<=state["page"]<=options["pages"] or not 1<=state["result_page"]<=options["result_pages"]):
            return False
        if state["keyword"]:
            if options["keyword"] and state["keyword"]!=options["keyword"]:return False
            if ai.validate("review.search",{"keyword":state["keyword"]},state)!=state["keyword"]:return False
        elif state["stage"]!="plan":return False
        seen=[row["post"]["ref"] for row in state["works"]]
        if seen!=state["seen"] or len(set(seen))!=len(seen):return False
        if state["stage"] in {"open","detail","read","scroll","draft"}:
            post=state["post"]
            if (post["ref"] in seen or post["keyword"]!=state["keyword"]
                    or post.get("platform",state["platform"])!=state["platform"]
                    or state["candidates"][state["number"]-1]!=post
                    or any(row["post_ref"]!=post["ref"] for row in state["comments"])):return False
        return True
    except (ValueError,TypeError,IndexError,KeyError,AttributeError):
        return False


def totals(s):
    rows=records(s)
    return dict(selected=len(rows),with_comments=sum(bool(x["comments"]) for x in rows),
                observed=sum(len(x["comments"]) for x in rows),
                pages=sum(x["completed_pages"] for x in rows),
                duplicates=sum(x["duplicates"] for x in rows),
                drafted=sum(len(x["drafts"]) for x in rows),
                failed=sum(bool(x.get("failure")) for x in rows),
                rounds_completed=len(s.get("history",[])),round=s.get("round",1),
                items=[dict(round=x["round"],title=x["post"]["title"][:120],total=x.get("total"),
                            observed=len(x["comments"]),drafts=len(x["drafts"]),
                            failure=x.get("failure","")) for x in rows])


class Batch:
    def available(self,rows):
        s=self.state
        selected=set(s.get("seen",()))
        return [row for row in rows if row["ref"] not in selected]

    def offer(self,rows):
        s=self.state
        fresh=self.available(rows)
        offered=list(dict.fromkeys(s.get("offered",[])+[row["ref"] for row in rows]))
        if fresh:
            self.advance("choose",candidates=fresh,offered=offered)
        elif s.get("result_page",1)<s.get("result_pages",1):
            self.advance("more",candidates=[],offered=offered)
        else:
            s.update(offered=offered,candidates=[])
            self.end_round("本屏没有未处理的作品")

    def commit_work(self, drafts, failure=""):
        s=self.state
        if failure:s["failure"]=failure
        s["drafts"]=drafts
        # Preserve the M56 single-result format, including direct write_drafts calls.
        if s.get("posts",1)==s.get("rounds",1)==1:
            s["round_count"]=1
            self.end_round(failure or "已完成")
            return
        row=records(s)[-1]
        s["works"].append(row)
        s["seen"].append(row["post"]["ref"])
        s["round_count"]+=1
        source=s.get("detail_scope")
        for key in TRANSIENT:s.pop(key,None)
        s.update(comments=[],drafts=[],candidates=[],completed_pages=0,page=1,duplicates=0,retry_scroll=False,
                 return_scope=source,return_needed=bool(source))
        if s["round_count"]>=s["posts"]:
            self.end_round("已到本轮篇数上限")
        else:
            self.advance("return" if source else "results")

    def end_round(self,reason):
        s=self.state
        s.setdefault("history",[]).append(dict(round=s.get("round",1),keyword=s["keyword"],
            selected=s.get("round_count",0),screens=s.get("result_page",1),reason=reason[:240]))
        if s.get("round",1)<s.get("rounds",1):
            self.advance("next")
        else:self.finish_batch()

    def finish_batch(self):
        s=self.state
        info=totals(s)
        self.advance("done",status="partial" if info["failed"] else "done" if info["observed"] else "empty")

    def plan_next(self):
        s=self.state
        choices=[ai.AGAIN,ai.FINISH]
        if not s["fixed_keyword"]:choices.append(ai.NEXT)
        name,args,word=self.ask(choices,dict(history=s["history"],remaining=s["rounds"]-s["round"],
            fixed_keyword=s["fixed_keyword"],recent=totals(s)["items"][-10:]))
        s["history"][-1]["decision"]=name
        s["history"][-1]["basis"]=args["reason"][:240]
        if name==ai.FINISH.name:
            self.finish_batch()
            return
        word=word or s["keyword"]
        same=word==s["keyword"]
        # A new query starts from an empty field only. Never replace arbitrary input.
        s.update(round=s["round"]+1,round_count=0,previous_keyword=s["keyword"],keyword=word,result_page=1,candidates=[],
                 new_query=not same)
        self.advance("return" if s.get("return_needed") else ("restart" if not same else "results"))
