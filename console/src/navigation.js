import { goals } from "./intent.js";

export const routes = ["home","tasks","results","templates","boards","catalog","assistant"];
export function readRoute(query) {
    const params = new URLSearchParams(query);
    const run = params.get("run") || null;
    const name = params.get("view");
    const view = routes.includes(name) ? name : run ? "tasks" : "home";
    return {view, id:view === "tasks" || view === "results" ? run : null};
}
export function routeLink(search, view, run) {
    const params = new URLSearchParams(search);
    params.delete("demo");
    if (view !== "home") params.set("view",view);
    else params.delete("view");
    if (run && ["tasks","results"].includes(view)) params.set("run",run);
    else params.delete("run");
    return "/" + (params.size ? "?" + params : "");
}
export function taskTitle(row) {
    return row.title === row.label ? goals[row.workflow] || row.label : row.title;
}
export function matches(row, filters) {
    return (!filters.device || row.device === filters.device) &&
        [row.title, row.run_id, row.label, goals[row.workflow]].join(" ").toLowerCase()
            .includes(filters.query.toLowerCase().trim());
}
export const groups = [
    ["看评价", [
        ["weekly_feedback", "看两个平台的口碑，整理成一份报告"],
        ["xhs_feedback","只看小红书，能按点赞、评论或时间选作品"],
        ["douyin_feedback","只看抖音，找出值得留意的原话"],
        ["cross_platform_feedback","把两个平台的评论放在一起筛选"],
    ]],
    ["整理评论", [
        ["cross_platform_review","合并小红书和抖音的评论原文"],
        ["xhs_note_review","按关键词找笔记，整理评论和作者"],
        ["douyin_review","按关键词找视频，整理评论和作者"],
        ["bounded_review","限制查看时间，有空再补看遗漏"],
    ]],
    ["找作品", [
        ["xhs_visible_posts","按点赞数找热门笔记，不读取评论"],
        ["douyin_creator","按博主昵称查看公开作品"],
    ]],
    ["浏览和打开", [
        ["douyin_feed","只看视频，不点赞、不留言"],
        ["douyin_interests","喜欢的多看一会儿，也可以整理评论"],
        ["open_primary_wechat","只打开应用，不读取或发送消息"],
    ]],
];
