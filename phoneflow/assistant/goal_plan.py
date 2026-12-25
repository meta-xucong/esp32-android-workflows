"""One bounded goal over existing private-inbox adapters; no sending tools."""
from uuid import uuid4
from . import orchestrator, model, agent_cycle


def validate(spec):
    goal=spec.get("goal")
    if not isinstance(goal,str) or not goal.strip() or len(goal)>1200:
        raise ValueError("请填写1至1200字的任务目标")
    if spec.get("auto") is not None or spec.get("service_plan"):
        raise ValueError("目标任务只允许读取及拟稿")
    if "max_runs" in spec and spec["max_runs"]!=1:
        raise ValueError("目标任务只允许执行一次")
    if spec.get("model") is not None and spec["model"].get("provider")!="harness":
        raise ValueError("目标任务仅支持本机助手")
    return goal.strip()


class GoalOrder:
    def __init__(self,occurrence):
        self.o=occurrence;self.run=occurrence.run
        self.goal=validate(self.run["spec"])
        self.remaining=list(self.run["spec"]["platforms"])
        self.receipts=[];self.selected=None;self.ended=False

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
        if result["kind"]!="call":self.ended=True;return None
        if len(result["actions"])!=1:raise model.ModelInvalid("choose one goal platform per decision")
        platform=result["actions"][0]["tool"].split(".",1)[1]
        if platform not in self.remaining:raise model.ModelInvalid("goal platform not authorized")
        self.selected=platform;self.remaining.remove(platform)
        return platform

    def receipt(self,platform,*,processed,drafted,holds,parked):
        if platform!=self.selected or type(parked) is not bool or any(type(n) is not int or n<0 for n in (processed,drafted,holds)):
            raise orchestrator.Invalid("invalid native goal receipt")
        self.receipts.append({"platform":platform,"processed":processed,"drafted":drafted,"review":holds,"parked":parked})
        self.selected=None
        if not parked:self.ended=True
