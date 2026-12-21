import test from "node:test";
import assert from "node:assert/strict";
import { fieldsFor, scopeText, switchScope, formatFor, findings, clue, suggestedTitle } from "../src/intent.js";

const defaults = {
    weekly_feedback:{keyword:"城市骑行",posts:2,seconds:180,threads:2,draft:0},
    xhs_feedback:{keyword:"城市通勤车",posts:5,sort:"likes"},
    douyin_feedback:{keyword:"城市骑行",posts:2},
};
const start = {preset:"weekly_feedback",params:defaults.weekly_feedback};

test("首次只问主题，未知字段不会进入表单", () => {
    assert.deepEqual(fieldsFor(start.preset,{...start.params, private_id:123}),
        [["keyword"],["posts"],["seconds","threads","draft"]]);
    assert.match(scopeText(start.preset,start.params),/各看最多 2 篇/);
});
test("切换平台保持用户的主题、数量和原任务设置", () => {
    const initial = {...start,params:{...start.params,keyword:"新主题",posts:7,draft:1,seconds:301}};
    const xhs = switchScope(initial,"xhs_feedback",defaults,{});
    assert.deepEqual(xhs.params,{keyword:"新主题",posts:7,sort:"likes"});
    assert.deepEqual(switchScope(xhs,start.preset,defaults,{weekly_feedback:initial.params}),initial);
});
test("切换时保留空白主题，不擅自改词", () => {
    assert.equal(switchScope({...start,params:{keyword:""}},"xhs_feedback",defaults).params.keyword,"");
    assert.equal(switchScope(start,"xhs_feedback",defaults).params.keyword,"城市骑行");
});
test("线索与没有样本分开，表格类型按任务选择", () => {
    const rows = ["疑似负面","褒贬并存","正面"].map(opinion => ({opinion}));
    assert.equal(findings(2,rows).count,2);
    assert.equal(rows.filter(clue).length,2);
    assert.match(findings(0,[]).summary,/没找到/);
    assert.match(findings(2,[]).summary,/无法判断/);
    assert.match(findings(2,rows.slice(2)).summary,/没发现/);
    assert.equal(formatFor({feedback:true}),"feedback");
    assert.equal(formatFor({feedback:false}),"xlsx");
});
test("常用任务用主题起名，浏览时长用容易理解的单位", () => {
    const p = {include:"城市骑行",count:8,seconds:300};
    assert.equal(suggestedTitle("douyin_interests",p),"城市骑行 · 按兴趣浏览抖音");
    assert.match(scopeText("douyin_interests",p),/8 条 或 5 分钟，先到就停/);
    assert.ok(suggestedTitle("weekly_feedback",{keyword:"上".repeat(72)}).length<=40);
});

test("跨平台切换保留每篇数量，上限按关键词和平台分别计算", async ()=>{
    const { planText,historyCounts }=await import("../src/intent.js");
    const params={keyword:"a，b",budget_s:0,comment_limit:30,posts:5};
    const next=switchScope({params},"xhs_feedback",{xhs_feedback:{...params,comment_limit:0}});
    assert.equal(next.params.comment_limit,30);
    assert.match(planText("cross_platform_review",params),/合计最多 600 条/);
    assert.match(planText("xhs_feedback",{...params,budget_s:undefined}),/合计最多 150 条/);
    assert.doesNotMatch(historyCounts({workflow:"xhs_visible_posts",comments:0,posts:3}),/评论/);
});

test("新话题自动带入搜索词，旧任务保留旧的翻页限制", async ()=>{
    const { taskParams, planText, historyCounts } = await import("../src/intent.js");
    const defaults={keyword:"",comment_limit:0,posts:5};
    assert.deepEqual(taskParams(defaults,{topic:"  城市骑行  "}),{keyword:"城市骑行",comment_limit:10,posts:5});
    assert.equal(taskParams(defaults,{params:{keyword:"原来的词"}}).comment_limit,0);
    assert.equal(taskParams(defaults,{params:{keyword:"原来的词",comment_limit:-1}}).comment_limit,-1);
    assert.equal(defaults.keyword,"");
    assert.match(planText("douyin_feedback",{posts:4,comment_limit:7}),/4 个视频，每个视频最多 7 条，合计最多 28 条评论/);
    assert.match(planText("douyin_interests",{count:2,collect_limit:5,comment_limit:7}),/2 个感兴趣的视频，每个视频最多 7 条，合计最多 14 条评论/);
    assert.doesNotMatch(historyCounts({workflow:"douyin_interests",posts:5,comments:0,collect_limit:0}),/评论/);
    assert.match(historyCounts({status:"interrupted",saved_posts:1}),/已保留部分结果/);
    assert.equal(historyCounts({workflow:"xhs_feedback",posts:5,comment_limit:7,comments:24}),
        "选中 5 篇 · 每篇最多 7 条 · 共采到 24 条评论");
    assert.match(historyCounts({workflow:"douyin_feedback",posts:5,comment_limit:-1,comments:37}),
        /选中 5 个视频 · 每个视频尽量采全 · 共采到 37 条评论/);
});
