"""One bounded goal over existing private-inbox adapters; no sending tools."""
from uuid import uuid4
from . import orchestrator, model, agent_cycle


def validate(spec):
    goal=spec.get("goal")
    if not isinstance(goal,str) or not goal.strip() or len(goal)>1200:
        raise ValueError("请填写1至1200字的任务目标")
    if spec.get("auto") is not None or spec.get("service_plan"):
        raise ValueError("目标任务只允许读取及拟稿")
    if "goal_decider" in spec:
        if (spec["goal_decider"]!="codex_session" or not isinstance(spec.get("bound"),dict)
                or not spec["bound"].get("hid_profile")
                or not spec.get("platforms") or any(p not in ("xhs","douyin") for p in spec["platforms"])):
            raise ValueError("独立 Codex 目标需要已绑定 ESP32 的小红书或抖音任务")
    if "max_runs" in spec and spec["max_runs"]!=1:
        raise ValueError("目标任务只允许执行一次")
    if spec.get("model") is not None and (not isinstance(spec["model"],dict) or spec["model"].get("provider")!="harness"):
        raise ValueError("目标任务仅支持本机助手")
    return goal.strip()


class GoalOrder:
    def __init__(self,occurrence):
        self.o=occurrence;self.run=occurrence.run
        self.goal=validate(self.run["spec"])
        self.remaining=list(self.run["spec"]["platforms"])
        self.receipts=[];self.selected=None;self.ended=False;self.stop_reason=None

    def next(self):
        o=self.o;o.check()
        if self.ended or not self.remaining:return None
        if self.selected is not None:raise orchestrator.Invalid("previous platform has no receipt")
        anchor=self.run["spec"]["platforms"][0]
        request={"phase":"agent","protocol":orchestrator.PROTOCOL,"manifest_version":orchestrator.MANIFEST,
            "task_id":self.run["id"],"task_epoch":self.run["epoch"],"decision_id":uuid4().hex,
            "goal":self.goal,"private":True,"private_scope":"wechat" if anchor=="wechat" else "social",
            "platform":anchor,"context":{"mode":"one_off_device_goal","allowed_platforms":list(self.remaining),"no_send":True,
                "instruction":"Choose at most one remaining platform, inspect authorized inbox and prepare drafts. Use verified aggregate results to decide subsequent platform. Never claim delivery."},
            "available_tools":[orchestrator.Tool("inspect."+p,"Inspect authorized inbox and prepare drafts","read",(),None).descriptor() for p in self.remaining],
            "last_result":self.receipts[-1:] or None,"prior_results":self.receipts[:-1],
            "budget":{"remaining_decisions":len(self.remaining),"remaining_seconds":max(0,int(o.deadline-o.monotonic()))}}
        orchestrator.encoded(request)
        try:o.scheduler.reserve_call(self.run,0)
        except ValueError as exc:raise agent_cycle.BudgetExhausted("goal planning budget") from exc
        o.reserved_calls+=1;o.check();o.model_calls+=1
        result=o.provider.complete(request,o.deadline);o.check()
        try:result=orchestrator.validate_decision(result,request)
        except orchestrator.Invalid as exc:raise model.ModelInvalid("invalid goal decision") from exc
        if result["kind"]!="call":
            self.ended=True;self.stop_reason={"complete":"AI选择结束目标","report":"AI选择结束并汇报","wait":"AI选择暂停","request_user":"AI认为需要人工补充"}[result["kind"]];return None
        if len(result["actions"])!=1:raise model.ModelInvalid("choose one goal platform per decision")
        platform=result["actions"][0]["tool"].split(".",1)[1]
        if platform not in self.remaining:raise model.ModelInvalid("goal platform not authorized")
        o.scheduler.goal_step(self.run,platform)
        self.selected=platform;self.remaining.remove(platform)
        return platform

    def receipt(self,platform,*,processed,drafted,holds,parked,coverage):
        if platform!=self.selected or type(parked) is not bool or any(type(n) is not int or n<0 for n in (processed,drafted,holds)):
            raise orchestrator.Invalid("invalid native goal receipt")
        receipt={"platform":platform,"coverage":coverage,"processed":processed,"drafted":drafted,"review":holds,"parked":parked}
        self.o.scheduler.goal_step(self.run,platform,receipt)
        self.receipts.append(receipt)
        self.selected=None
        if not parked:self.ended=True;self.stop_reason="当前平台安全退出未确认"

    def summary(self):
        labels={"wechat":"微信","douyin":"抖音","xhs":"小红书"}
        coverage={"verified":"已核实","limited":"有限范围","unavailable":"读取未确认"}
        done="、".join(labels[r["platform"]]+"（"+coverage[r["coverage"]]+"）" for r in self.receipts) or "无"
        remaining="、".join(labels[p] for p in self.remaining) or "无"
        reason=self.stop_reason or ("当前平台尚无原生回执" if self.selected is not None else "选定平台均已尝试" if not self.remaining else "本轮预算或处理上限")
        # Selection is persisted before adapter work. If the budget expires
        # inside the adapter, the selected platform is neither a verified
        # result nor an unselected platform; explicitly retain that distinction.
        selected=f"；已选但未获回执：{labels[self.selected]}" if self.selected is not None else ""
        return f"{reason}；平台回执：{done}{selected}；未检查：{remaining}。"
