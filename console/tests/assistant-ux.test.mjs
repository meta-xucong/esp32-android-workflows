import test,{after} from "node:test";
import assert from "node:assert/strict";
import {fileURLToPath} from "node:url";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {createServer} from "vite";
import {readRoute,routeLink} from "../src/navigation.js";

const server=await createServer({root:fileURLToPath(new URL("../",import.meta.url)),configFile:false,
    server:{middlewareMode:true,hmr:false,watch:null},optimizeDeps:{noDiscovery:true}});
after(async()=>server.close());
const {Introduction,Assistant,ReviewItem,TaskSummary,ResultFilters,AllCaughtUp}=await server.ssrLoadModule("/src/Assistant.jsx");
const render=(c,p)=>renderToStaticMarkup(createElement(c,p));
const {AISettingsPage,DeviceAISettings}=await server.ssrLoadModule("/src/DeviceAISettings.jsx");
test("唯一 AI 设置页与待处理页面分开，手机与三个平台共用配置",()=>{
    const html=render(AISettingsPage,{device:"A",devices:[{alias:"A",label:"甲手机",status:"ready"}]});
    assert.match(html,/AI 设置/);assert.match(html,/人设与偏好/);assert.match(html,/业务资料/);assert.match(html,/模型与计划/);
    assert.match(html,/甲手机/);assert.doesNotMatch(html,/待我处理|已保存草稿/);
    assert.doesNotMatch(render(Assistant),/AI 设置|人设与偏好|独立 AI 计划/);
});
test("已保留的草稿可复制，原因和原话分开，未知账号绝不按人数展示",()=>{
    const html=render(ReviewItem,{editable:true,item:{state:"kept",platform:"xhs",content:{text:"提问"},
        reason:"问了具体时间",draft:"草稿",can_restore:true}});
    assert.match(html,/为什么选这条/);
    assert.match(html,/复制草稿/);
    assert.match(html,/换回上一版/);
    assert.doesNotMatch(html,/发送|发布|priority|revision/);
    assert.match(render(TaskSummary,{task:{...task,authors:{known:1,unknown:2}}}),/2 条看不到账号，无法确定人数/);
    assert.equal(render(ResultFilters,{task,state:"kept",tab:"kept"}),"");
});
test("待我处理不展示不用处理的其他分类",()=>{
    const html=render(ResultFilters,{task:{...task,counts:{drafted:2,skip:30,seen:1}},state:"drafted",tab:"attention"});
    assert.match(html,/待看草稿 2 份/);
    assert.doesNotMatch(html,/没选|以前已处理|其他结果/);
    const focus=render(TaskSummary,{task,focus:true});
    assert.match(focus,/共 9 条评论/);
    assert.doesNotMatch(focus,/暂停处理|停止并保留结果|继续这个任务/);
});
const task={goal:"整理评价",device:"A",kind:"comment",policy:"draft",max_targets:3,phase:"draft",total:9,
    platforms:{xhs:5,douyin:4},counts:{selected:3,skip:5,protected:1}};
test("助手可直达，空白页解释去哪里开始",()=>{
    assert.deepEqual(readRoute("?view=assistant"),{view:"assistant",id:null});
    assert.equal(routeLink("?run=private","assistant","private"),"/?view=assistant");
    assert.match(render(Introduction),/先告诉 Codex/);
    assert.match(render(Introduction),/用上次搜的/);
    assert.doesNotMatch(render(Introduction),/编号|报告路径|参数|模式/);
    assert.match(render(DeviceAISettings,{devices:[]}),/尚未添加手机/);
});
test("最后一条待办处理完，能直接找回自己的草稿",()=>{
    const saved=render(AllCaughtUp,{saved:23});
    assert.match(saved,/没有发送/);
    assert.match(saved,/查看刚保留的草稿/);
    assert.doesNotMatch(saved.replace(/<[^>]*>/g,""),/23/);
    assert.match(render(AllCaughtUp,{}),/查看最近任务/);
});
test("区分两平台总数和已判断数，不误报正在后台执行",()=>{
    const html=render(TaskSummary,{task});
    assert.match(html,/小红书 5 条评论，抖音 4 条评论，合计 9 条评论。已看过 8 条/);
    assert.match(html,/另有 1 条/);
    assert.match(html,/草稿还没写完/);
    assert.match(html,/暂停处理/);
    assert.match(render(TaskSummary,{task:{...task,paused:true}}),/恢复任务/);
    assert.match(render(TaskSummary,{task:{...task,kind:"message"}}),/保护聊天内容/);
});
test("按上次搜的词识别任务，不把一份报告的评论说成全平台总数",()=>{
    const a={...task,keyword:"AI 培训",searched_at:"2026-12-10T08:00:00Z",source_status:"partial",
        run_id:"private-id",platforms:{xhs:9}};
    const html=render(TaskSummary,{task:a});
    assert.match(html,/搜的「AI 培训」/);
    assert.match(html,/上次只保存了一部分/);
    assert.doesNotMatch(html,/private-id|合计 9|partial|候选|候补|拟稿/);
    assert.doesNotMatch(render(TaskSummary,{task:{...a,kind:"message"}}),/AI 培训/);
    assert.match(render(TaskSummary,{task:{...a,total:0,phase:"empty",platforms:{},counts:{}}}),/没保存可用的评论/);
});
test("最先看到需要补充的问题和草稿，其他结果可以展开，微信没有点不动的按钮",()=>{
    const a={...task,counts:{hold:1,drafted:2,skip:3,reserve:2,seen:1}};
    const html=render(ResultFilters,{task:a,state:"hold"});
    assert.match(html,/需要你补充 1 条.*待看草稿 2 份.*<details>.*其他结果/);
    assert.doesNotMatch(html,/候选|候补|拟稿|reserve/);
    assert.match(render(ResultFilters,{task:a,state:"skip"}),/aria-pressed="true">这次没选 3 条/);
    assert.equal(render(ResultFilters,{task:{...a,kind:"message"},state:"hold"}),"");
});
test("草稿只有本机处理，带原文且转义外部内容",()=>{
    const item={content:{text:"<img src=x>",parent:{text:"父评论"}},platform:"xhs",state:"drafted",draft:"回复草稿"};
    const html=render(ReviewItem,{item,editable:true});
    assert.match(html,/保留草稿/);
    assert.match(html,/父评论/);
    assert.doesNotMatch(html,/发送|发布|<img/);
    assert.doesNotMatch(render(ReviewItem,{item,editable:false}),/<button/);
    assert.match(render(ReviewItem,{item:{...item,state:"hold",draft:null},editable:true}),/补充信息/);
});
test("找不到原评论时说明缺了什么，不把回复当成独立留言",()=>{
    const row = content => render(ReviewItem,{item:{platform:"xhs",state:"skip",
        content:{text:"刚试过",...content}},editable:false});
    for (const parent of [undefined,{}, {text:"  "}]) {
        const html=row({depth:1,parent});
        assert.match(html,/没读到原评论/);
        assert.match(html,/刚试过/);
        assert.doesNotMatch(html,/回复的是|<button/);
    }
    assert.doesNotMatch(row({depth:0}),/没读到原评论|回复的是/);
    assert.doesNotMatch(row({}),/没读到原评论|回复的是/);
    const linked=row({depth:1,parent:{text:"你骑过吗？"}});
    assert.match(linked,/回复的是.*你骑过吗/);
    assert.doesNotMatch(linked,/没读到原评论/);
});
test("更早的讨论默认收起，缺口、直接上文和原话分开",()=>{
    const content={text:"我的评论",parent:{text:"刚才的话"},post_excerpt:"帖子摘要",context_issue:"missing",
        earlier:[{commenter_name:"<b>路人",text:"最初的问题",truncated:true},{text:"中间的回复"}]};
    const html=render(ReviewItem,{item:{platform:"douyin",state:"chosen",content}});
    assert.match(html,/<details class="helper-why"><summary>看看前面聊了什么/);
    assert.match(html,/帖子摘要.*&lt;b&gt;路人.*最初的问题….*中间的回复.*更早的对话不完整.*刚才的话.*我的评论/);
    assert.doesNotMatch(html,/missing|context_issue|<details open|<button/);
});
test("以前写过的草稿和提交后没收到结果分开说明",()=>{
    const renderPast=previous_reply=>render(ReviewItem,{item:{state:"seen",platform:"xhs",
        previous:"drafted",content:{text:"提问",previous_reply}}});
    assert.match(renderPast(),/写过草稿/);
    assert.doesNotMatch(renderPast(),/送达|提交/);
    assert.match(renderPast("unknown"),/不会自动重发/);
    assert.match(renderPast("submitted"),/是否送达还不确定/);
    const post=render(ReviewItem,{item:{state:"seen",platform:"xhs",previous:"chosen",content:{ref:"p"}}});
    assert.match(post,/之前选过这篇作品/);
    assert.doesNotMatch(post,/这条评论/);
});
