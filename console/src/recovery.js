import { goals, collectsComments } from "./intent.js";

const interruptions = {
    XhsVerificationRequired: "请在手机上完成小红书安全验证，再接着完成任务",
    DeviceOffline: "手机断开了，重新连接后再继续",
    PhoneCallActive: "手机正在通话；后台计划会等待结束，手动任务可在电话结束后继续",
    PhoneCallStateUnknown: "暂时无法确认通话状态，稍后继续",
    DeviceLocked: "请先解锁原来的手机",
    DeviceMismatch: "原来使用的手机已更换，请先选回原来的手机",
    StopRequested: "已停止",
    BudgetExpired: "这次查看的时间用完了",
    TimeoutError: "等待时间太长，这一步没有完成",
    creator_not_found: "没找到这个昵称，请核对完整昵称",
    ambiguous_creator: "找到了同名博主，请填写公开抖音号",
    account_mismatch: "公开抖音号和昵称对不上",
    account_unavailable: "没读到公开抖音号",
    insufficient_works: "找到的作品比预期少",
};
export function recovery(data, devices = []) {
    const { status, reason, items = [], events = [] } = data;
    const video = data.workflow?.startsWith("douyin_");
    const unit = video ? " 个视频" : " 篇作品";
    const comments = items.reduce((sum,item)=>sum + (item.comments?.length || 0), 0);
    const saved = items.length ? "已保留 " + items.length + unit +
        (collectsComments(data) ? comments ? "，共采到 " + comments + " 条评论" : "，还没采到评论" : "") :
        data.visited ? "已看过 " + data.visited + " 个视频" : "";
    const available = data.mode === "adb" && devices.some(d => d.alias === data.device);
    if (status === "stop_requested") return { title: "正在停止，稍后可以在这里查看进度" };
    if (status === "running") {
        const active = events.find(e => e.status === "reading" || e.status === "running")?.action || "";
        const source = active.startsWith("xhs.") ? "小红书" : active.startsWith("douyin.") ? "抖音" : "";
        const title = (active.endsWith(".comments") || active.endsWith(".review")) ? "正在读" + source + "评论" :
            active.endsWith(".search") ? "正在" + source + "查找作品" : "正在处理这次任务";
        const requested = items.filter(r=>r.sample_requested !== false);
        const done = requested.filter(r=>r.read && r.comment_stop !== "reading").length;
        const progress = requested.length && collectsComments(data)
            ? "已选 " + requested.length + unit + "，已处理 " + done + unit + "，共采到 " + comments + " 条评论" : "";
        return {title, hint:[progress, "可以离开这个页面，稍后回来查看"].filter(Boolean).join("。")};
    }
    if (status === "interrupted") {
        const historicalReady=data.history_resume_ready===true;
        return {title: interruptions[reason] || "任务已停止", resume: available&&historicalReady,
            hint:(saved || (data.form ? "已保留任务设置，还没有采集结果" : "暂时没有采集结果")) + (!historicalReady ? "。原任务配置无法核对，请新建读取任务。" : available ? "。接着完成时会沿用原来的设置。" : "。请先连接原来的手机。")};
    }
    if (status === "failed" || (reason && interruptions[reason])) {
        return {title: interruptions[reason] || "这次任务没做完", hint: saved || (data.form ? "还没采到内容，可以修改设置再试。" : "可以查看下方记录了解进度。")};
    }
    return {};
}

export function canFill(data, devices) {
    return ["completed", "partial"].includes(data.status) &&
        (data.mode === "adb" && devices.some(d => d.alias === data.device));
}

export function describeGap(row) {
    const reasons = {
        not_read: "还没读到这篇作品", no_visible_text: "没读到可见评论",
        author_id_unavailable: "没有显示作者的公开账号",
        thread_layout_unverified: "楼中楼完整范围未验证，尚未采全",
    };
    return row.gaps.map(key => reasons[key] || "这部分没读完").join("、");
}

export function buttonChoices(choices) {
    return Object.fromEntries(Object.entries(choices).map(([k, title]) =>
        [k, k.startsWith("template:") ? "常用 · " + title : goals[k] || title]));
}
export function moveChoice(slots, i, offset) {
    const result = slots.slice();
    const [value] = result.splice(i, 1);
    result.splice(i + offset, 0, value);
    return result;
}
