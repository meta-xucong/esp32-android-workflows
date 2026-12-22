// User choices are deliberately separate from the fields accepted by the runner.
export const goals = {
    weekly_feedback: "看看大家怎么评价",
    xhs_feedback: "找小红书评价线索",
    douyin_feedback: "找抖音评价线索",
    cross_platform_feedback: "对比两个平台的评价",
    cross_platform_review: "整理两个平台的评论",
    xhs_note_review: "搜小红书帖子和评论",
    douyin_review: "搜抖音视频和评论",
    xhs_visible_posts: "找小红书热门作品",
    douyin_feed: "浏览抖音",
    douyin_creator: "查看抖音博主的作品",
    douyin_interests: "按兴趣浏览抖音",
    bounded_review: "整理评论并补看遗漏",
    open_primary_wechat: "打开主微信",
    batch_review: "按多个关键词整理评论",
    repair_gaps: "补看没读完的作品",
    recollect_post: "补看这一篇",
};
export const opinionPresets = ["weekly_feedback", "xhs_feedback", "douyin_feedback"];
export const basics = ["keyword", "creator", "count"];
export const rangeKeys = ["posts", "sort", "account", "match"];
export const tuning = ["include", "exclude", "min_likes", "seconds", "collect_limit", "budget_s",
    "screens", "comment_screens", "threads", "first_screens", "extra_screens", "repair_limit",
    "reserve_s", "dwell_ms", "hit_ms", "miss_ms", "draft"];

export function fieldsFor(preset, params) {
    const groups = [basics, rangeKeys, tuning].map(group => group.filter(k => Object.hasOwn(params, k)));
    if ("comment_limit" in params) {
        groups[2] = groups[2].filter(k => !["threads","comment_screens","first_screens","extra_screens","reserve_s"].includes(k));
    }
    if (preset === "douyin_interests") {
        groups[0].push("include");
        groups[2] = groups[2].filter(k => k !== "include");
    }
    return groups;
}

export function switchScope(form, preset, defaults, saved = {}) {
    const params = { ...defaults[preset], ...saved[preset] };
    for (const key of ["keyword", "posts", "comment_limit"]) {
        if (key in form.params && key in params) params[key] = form.params[key];
    }
    return { ...form, preset, params };
}

export function scopeText(preset, p) {
    if (preset === "open_primary_wechat") return "只打开主微信，不读聊天记录，不发消息。";
    if (preset === "douyin_creator") return "查看公开主页上最多 " + p.posts + " 篇作品，不读评论。";
    if (preset === "douyin_feed" || preset === "douyin_interests") {
        const limits = [p.count && p.count + " 条", p.seconds && (p.seconds % 60 === 0 ? p.seconds / 60 + " 分钟" : p.seconds + " 秒")].filter(Boolean);
        return (limits.length ? "最多看 " + limits.join(" 或 ") + (limits.length === 2 ? "，先到就停。" : "。") : "请设置浏览条数或时长。") +
            (p.collect_limit ? "整理前 " + p.collect_limit + " 个感兴趣的视频下的评论。" :
            p.match ? "留意标题含“" + p.match + "”的视频。" : "只浏览，不点赞、不留言。");
    }
    if (preset === "bounded_review") return "小红书、抖音各看最多 5 篇，有时间再补看没读完的作品。";
    const scope = preset.startsWith("xhs_") ? "小红书" : preset.startsWith("douyin_") ? "抖音" : "小红书、抖音各";
    const goal = preset.endsWith("feedback") ? "整理评论，标出可能的不满。" :
        preset === "xhs_visible_posts" ? "按点赞数挑选，不读评论。" : "整理公开评论。";
    return scope + "看最多 " + (p.posts || "…") + " 篇，" + goal;
}

export const clue = r => ["疑似负面", "褒贬并存"].includes(r.opinion);
export const formatFor = data => data.feedback ? "feedback" : "xlsx";

export function findings(posts, comments) {
    const count = comments.filter(clue).length;
    const summary = !posts ? "这次没找到相关作品" : !comments.length ? "这次没读到评论，暂时无法判断" :
        count ? comments.length + " 条评论里，" + count + " 条可能提到不满" :
            "读了 " + comments.length + " 条评论，暂时没发现明显的不满";
    return { count, summary };
}
export function suggestedTitle(preset, params = {}) {
    return [params.keyword || params.creator || params.include || params.match, goals[preset]]
        .filter(Boolean).join(" · ").slice(0,40);
}

// A typed history search can be copied into a brand new task, never auto-run.
export function taskParams(defaults, item) {
    const params = { ...defaults, ...item.params };
    if (!item.params && Object.hasOwn(defaults, "comment_limit")) params.comment_limit = 10;
    if (!item.params && item.topic && Object.hasOwn(defaults, "keyword")) params.keyword = item.topic.trim();
    return params;
}

export function commentChoice(limit, video = false) {
    const per = video ? "每个视频" : "每篇";
    return limit === -1 ? per + "尽量采全" : limit > 0 ? per + "最多 " + limit + " 条" :
        limit === 0 ? "按原来的翻页范围收集" : "";
}

export function hasComments(preset, params) {
    return Object.hasOwn(params, "comment_limit") && (preset !== "douyin_interests" || params.collect_limit > 0);
}

export function collectsComments(row) {
    return !["xhs_visible_posts","douyin_creator","douyin_feed","open_primary_wechat"].includes(row.workflow)
        && !(row.workflow === "douyin_interests" && (row.form?.params.collect_limit === 0 || row.collect_limit === 0));
}

export function historyCounts(r) {
    if (!Number.isInteger(r.posts) || !r.posts) {
        if (r.state === "empty") return "没找到符合条件的作品";
        if (r.status === "interrupted" && r.saved_posts) return "已保留部分结果";
        return "";
    }
    const video = r.workflow?.startsWith("douyin_");
    const selected = "选中 " + r.posts + (video ? " 个视频" : " 篇");
    const mode = commentChoice(r.comment_limit, video);
    if (!collectsComments(r)) return selected;
    return [selected, mode, r.comments != null && "共采到 " + r.comments + " 条评论"].filter(Boolean).join(" · ");
}

export function planText(preset, p) {
    if (!hasComments(preset, p)) return scopeText(preset, p);
    const dual = preset.startsWith("cross_") || ["weekly_feedback","bounded_review"].includes(preset);
    const parts = p.budget_s != null ? new Set(p.keyword.split(/[，,\n]/).map(x=>x.trim()).filter(Boolean)).size || 1 : 1;
    const video = preset.startsWith("douyin_");
    const interests = preset === "douyin_interests";
    const each = interests ? Math.min(p.collect_limit, p.count || p.collect_limit) : preset === "bounded_review" ? 5 : p.posts;
    if (!Number.isInteger(each) || each <= 0) return "请填好作品数量。";
    if (!Number.isInteger(p.comment_limit) || p.comment_limit < -1 || p.comment_limit > 10000)
        return (video ? "每个视频" : "每篇") + "评论条数请填 1 到 10000 之间的整数。";
    const count = each * (dual ? 2 : 1) * parts;
    const scope = (parts > 1 ? parts + " 个关键词，每个" : "") +
        (dual ? "小红书和抖音各选 " : interests ? "抖音最多选 " : video ? "抖音选 " : "小红书选 ") +
        each + (interests ? " 个感兴趣的视频" : video ? " 个视频" : " 篇");
    const per = commentChoice(p.comment_limit, video);
    return scope + "，" + per + (p.comment_limit > 0
        ? "，合计最多 " + (count * p.comment_limit).toLocaleString("zh-CN") + " 条评论。" : "。");
}
