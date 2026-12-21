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
const {Introduction,Profiles,ReviewItem,TaskSummary}=await server.ssrLoadModule("/src/Assistant.jsx");
const render=(c,p)=>renderToStaticMarkup(createElement(c,p));
const task={goal:"整理评价",device:"A",kind:"comment",policy:"draft",max_targets:3,phase:"draft",total:9,
    platforms:{xhs:5,douyin:4},counts:{selected:3,skip:5,protected:1}};
test("助手可直达，空白页解释去哪里开始",()=>{
    assert.deepEqual(readRoute("?view=assistant"),{view:"assistant",id:null});
    assert.equal(routeLink("?run=private","assistant","private"),"/?view=assistant");
    assert.match(render(Introduction),/先告诉 Codex/);
    assert.match(render(Profiles,{profiles:[]}),/还没有保存/);
});
test("区分两平台总数和已判断数，不误报正在后台执行",()=>{
    const html=render(TaskSummary,{task});
    assert.match(html,/小红书 5 条评论，抖音 4 条评论。共 9 条评论，已判断 8 条/);
    assert.match(html,/等待拟稿/);
    assert.match(html,/暂停处理/);
    assert.match(render(TaskSummary,{task:{...task,paused:true}}),/允许继续/);
    assert.match(render(TaskSummary,{task:{...task,kind:"message"}}),/保护聊天内容/);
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
