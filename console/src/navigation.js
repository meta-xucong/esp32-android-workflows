import { goals } from "./intent.js";

export const platformNames = { xhs: "小红书", douyin: "抖音" };
export const platformSearch = { xhs: "xhs_note_review", douyin: "douyin_review" };
const internalRuns=new Set(["wechat_inbox_scan","wechat_inbox_context","wechat_inbox_send","public_interaction"]);
export function visibleRun(row){return ["running","stop_requested"].includes(row.status)||!internalRuns.has(row.workflow);}
export const legacyPresets = new Set(["weekly_feedback", "cross_platform_feedback", "cross_platform_review", "bounded_review"]);
const validPlatform = key => Object.hasOwn(platformNames, key);
const keepsScope = view => view === "tasks" || view === "results";
export function platformOf(preset = "") {
    if (preset.startsWith("xhs_")) return "xhs";
    if (preset.startsWith("douyin_")) return "douyin";
    return "";
}
export function belongsToPlatform(row, scope) {
    return !scope || (platformOf(row?.workflow) === scope &&
        (!row?.items || row.items.every(item => item.platform === scope)));
}

export const routes = ["home","tasks","results","templates","boards","catalog","assistant","wechat","wechat-setup","wechat-manual","settings","ai","douyin","xhs"];
export function readRoute(query) {
    const params = new URLSearchParams(query);
    const run = params.get("run") || null;
    const assistant = params.get("task");
    const name = params.get("view");
    const view = routes.includes(name) ? name : run ? "tasks" : "home";
    const scope = params.get("platform");
    return {view, id:keepsScope(view) ? run : null,
        ...(keepsScope(view) && validPlatform(scope) ? {scope} : {}),
        ...(view==="assistant"&&/^[a-f0-9]{32}$/.test(assistant||"")?{assistantId:assistant}:{})};
}
export function routeLink(search, view, run, scope = "") {
    const params = new URLSearchParams(search);
    params.delete("demo");
    params.delete("task");
    if (view !== "home") params.set("view",view);
    else params.delete("view");
    if (keepsScope(view) && validPlatform(scope)) params.set("platform", scope);
    else params.delete("platform");
    if (run && keepsScope(view)) params.set("run",run);
    else params.delete("run");
    return "/" + (params.size ? "?" + params : "");
}
export function taskTitle(row) {
    return row.title === row.label ? goals[row.workflow] || row.label : row.title;
}
export function matches(row, filters) {
    return belongsToPlatform(row, filters.scope) && (!filters.device || row.device === filters.device) &&
        [row.title, row.run_id, row.label, goals[row.workflow]].join(" ").toLowerCase()
            .includes(filters.query.toLowerCase().trim());
}
export function firstRecord(records, view, filters, scope = "") {
    const candidates = records.filter(r => (view !== "results" || scope || r.has_data) &&
        matches(r, {...filters,scope}));
    // An empty or interrupted search shouldn't hide the useful saved report.
    return (scope && candidates.find(row => row.has_data)) || candidates[0];
}
export const groups = [
    ["小红书", [
        ["xhs_note_review", "按话题找帖子，按篇看原评论"],
        ["xhs_visible_posts", "只找热门帖子，不读评论"],
        ["xhs_feedback", "在小红书评论中找评价和反馈"],
    ]],
    ["抖音", [
        ["douyin_review", "按话题找视频，按篇看原评论"],
        ["douyin_creator", "按博主昵称查看公开作品"],
        ["douyin_feed", "只看视频，不点赞、不留言"],
        ["douyin_interests", "按兴趣浏览，也可以整理评论"],
        ["douyin_feedback", "在抖音评论中找评价和反馈"],
    ]],
    ["微信", [
        ["open_primary_wechat", "只打开应用，不读取或发送消息"],
    ]],
];
