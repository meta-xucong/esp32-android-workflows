// Exercise the actual React views without a browser, phone, port or live service.
import test, {after} from "node:test";
import assert from "node:assert/strict";
import {fileURLToPath} from "node:url";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {createServer} from "vite";

const server = await createServer({
    root:fileURLToPath(new URL("../",import.meta.url)), configFile:false,
    server:{middlewareMode:true, hmr:false, watch:null}, optimizeDeps:{noDiscovery:true},
});
globalThis.location = {search:"?demo=1"};
after(async () => { delete globalThis.location; await server.close(); });
const {ConnectionGate,Unlock} = await server.ssrLoadModule("/src/Phone.jsx");
const {Form,Templates} = await server.ssrLoadModule("/src/Templates.jsx");
const {Detail} = await server.ssrLoadModule("/src/Detail.jsx");
const {Sidebar} = await server.ssrLoadModule("/src/App.jsx");
const {Home} = await server.ssrLoadModule("/src/Home.jsx");
const {BoardForm} = await server.ssrLoadModule("/src/BoardForm.jsx");
const render = (component,props)=>renderToStaticMarkup(createElement(component,props));
const cfg = {devices:[{alias:"A",status:"ready",profiles:{}}],templates:[],ranges:Object.fromEntries(["posts","screens","threads","seconds","comment_screens","extra_screens","repair_limit","reserve_s"].map(k=>[k,[0,7200]])),
    names:{weekly_feedback:"反馈周报"},defaults:{weekly_feedback:{keyword:"城市骑行",posts:2,threads:2,seconds:180,screens:2,comment_screens:1,extra_screens:3,repair_limit:1,reserve_s:15,draft:0}}};
const initial = {preset:"weekly_feedback",params:cfg.defaults.weekly_feedback};
const data = {run_id:"task",workflow:"weekly_feedback",title:"城市骑行",mode:"adb",device:"A",state:"completed",
    status:"completed",events:[],available:true,feedback:true,items:[]};

test("单机直达，多台要选择，离线不能开始",()=>{
    const html = render(Form,{cfg,initial});
    const first = html.split("<details")[0];
    assert.match(first,/手机 · A · 已连接/);
    assert.equal(first.match(/<input/g).length,1);
    assert.equal(html.match(/type="number"/g).length,8);
    assert.doesNotMatch(html,/示例|试用|模拟|用哪台手机/);
    assert.match(html,/开始任务/);
    assert.match(html,/更多设置/);
    const offline = {alias:"B",status:"offline"};
    const locked = {alias:"C",status:"locked"};
    assert.match(render(Form,{initial,cfg:{...cfg,devices:[offline]}}),/disabled=""[^>]*>.*手机未连接/s);
    assert.match(render(Form,{initial,cfg:{...cfg,devices:[locked]}}),/解锁手机/);
    const multi = render(Form,{initial,cfg:{...cfg,devices:[offline,locked]}});
    assert.match(multi,/用哪台手机/);
    assert.match(multi,/disabled=""[^>]*>B · 未连接/);
    assert.match(multi,/请选择手机/);
});
test("断连提示不可关闭，密码仅在有解锁请求时出现",()=>{
    const html = render(ConnectionGate,{connection:{phones:cfg.devices},active:[]});
    assert.match(html,/手机未连接/);
    assert.match(html,/无线调试/);
    assert.doesNotMatch(html,/关闭|开始试用|type="password"/);
    const request={body:{device:"A"},challenge:"one-shot"};
    const prompt=render(Unlock,{request});
    assert.match(prompt,/type="password"/);
    assert.match(prompt,/autoComplete="off"/i);
    assert.doesNotMatch(prompt,/one-shot/);
    assert.match(prompt,/我已解锁，继续/);
    assert.doesNotMatch(render(Unlock,{request,ready:true}),/type="password"/);
});
test("没有评论不误报好评，原话和补看都能找到",()=>{
    const empty = render(Detail,{data:{...data,form:initial}});
    assert.match(empty,/再试一次/);
    assert.doesNotMatch(empty,/保存全部结果为表格|没发现明显的不满/);
    const one={platform:"xhs",title:"作品",ref:"a",gaps:["no_visible_text"],comments:[],eligible:true};
    const partial=render(Detail,{devices:cfg.devices,data:{...data,items:[one]}});
    assert.match(partial,/暂时无法判断/);
    assert.match(partial,/用 A 补看这篇/);
    assert.match(partial,/保存全部结果为表格/);
    assert.doesNotMatch(render(Detail,{devices:cfg.devices,data:{...data,items:[{...one,eligible:false}]}}),/用 A 补看这篇/);
});
test("仅缺博主账号时先展示已有评论数量和作品，仍可直接存表",()=>{
    const item={platform:"xhs",title:"视频",ref:"v",gaps:["author_id_unavailable"],
        comments:[{text:"样本"}],eligible:true};
    const html=render(Detail,{devices:cfg.devices,data:{...data,workflow:"xhs_feedback",
        state:"partial",items:[item]}});
    assert.match(html,/共采到 1 条评论/);
    assert.match(html,/未读到博主账号/);
    assert.match(html,/保存全部结果为表格/);
    assert.match(html,/缺少账号/);
    assert.doesNotMatch(html,/没读完|补看这篇/);
    const mixed=render(Detail,{devices:cfg.devices,data:{...data,items:[item,
        {...item,ref:"b",comments:[],gaps:["not_read"]}]}});
    assert.match(mixed,/没读完/);
});
test("中断可以接着完成，原手机不在时不提供错误的继续按钮",()=>{
    const props={data:{...data,state:"interrupted",status:"interrupted"},devices:[]};
    assert.match(render(Detail,{...props,devices:cfg.devices}),/接着完成/);
    assert.doesNotMatch(render(Detail,{...props,data:{...props.data,mode:"adb",device:"A"}}),/接着完成/);
});
test("首页空状态和运行状态均有清楚的下一步",()=>{
    assert.match(render(Home,{cfg,list:[]}),/第一次查看评论/);
    assert.match(render(Home,{cfg,list:[{...data,status:"running",state:"running"}]}),/停止本次任务/);
    assert.match(render(Templates,{cfg,view:"templates"}),/还没有常用任务/);
});
test("按键编辑的设备标识只在更多设置内",()=>{
    const html=render(BoardForm,{initial:{exists:true,profile:{id:"example-id",title:"练习",slots:["douyin_feed"],enabled:true,double_ms:350}},
        data:{choices:{douyin_feed:"刷视频"},wires:{}}});
    assert.doesNotMatch(html.split("<details")[0],/example-id|毫秒|board_id/);
    assert.match(html,/按一下要做什么/);
    assert.match(html,/保存设置/);
});

test("首页分成三个独立应用，评论数注明合计",()=>{
    const html=render(Home,{cfg,list:[{...data,posts:5,comments:53}]});
    assert.equal((html.match(/class="app-choice /g)||[]).length,3);
    assert.match(html,/搜帖子和评论/);
    assert.match(html,/搜视频和评论/);
    assert.match(html,/选中 5 篇 · 共采到 53 条评论/);
    assert.doesNotMatch(html,/→|->/);
});
test("评论模式直接给出每篇与总数，旧翻页术语不会出现",()=>{
    const params={keyword:"话题",posts:5,screens:4,comment_screens:2,threads:3,comment_limit:50};
    const view = p=>render(Form,{cfg,initial:{preset:"xhs_feedback",params:{...params,...p}}});
    assert.match(view({}),/每篇最多 50 条，合计最多 250 条/);
    assert.match(view({comment_limit:7}),/每篇评论条数/);
    assert.match(view({comment_limit:-1}),/直到没有新评论或时间用完/);
    assert.doesNotMatch(view({}),/屏数|讨论串|毫秒|补采|命中/);
    assert.match(view({comment_limit:0}),/快速看看/);
    assert.match(view({}),/<\/details><\/div><p class="scope-summary"[^>]*>[^<]*合计最多 250 条/);
    for (const value of ["", "-1", "0", 2.5, 10001]) {
        const invalid=view({comment_limit:value});
        assert.match(invalid,/每篇评论条数请填/);
        assert.match(invalid,/aria-label="每篇评论条数"/);
        assert.doesNotMatch(invalid,/每篇尽量采全。/);
    }
});
test("结果把帖子显示总数与实际采到的条数分开，演示合计怎么算",()=>{
    const items=[3,5].map((n,i)=>({title:"示例帖子",platform:"xhs",ref:String(i),
        comments_total:168,comments:Array.from({length:n},()=>({text:"示例评论"})),gaps:[],read:true}));
    const html=render(Detail,{devices:cfg.devices,data:{...data,items}});
    assert.match(html,/3 \+ 5 = 8 条/);
    assert.match(html,/本次共采到评论/);
    assert.match(html,/平台显示共 168 条/);
    assert.match(html,/这篇采到 3 条/);
});

test("只有输入历史搜索词才提供新建入口，不会直接执行",()=>{
    const history=query=>render(Sidebar,{rows:[],filters:{device:"",query},cfg,view:"tasks"});
    assert.doesNotMatch(history("  "), /搜小红书|搜抖音/);
    assert.match(history("新话题"), /搜小红书.*搜抖音/s);
    assert.doesNotMatch(history("新话题"), /开始任务|请选择设备/);
});
test("未知评论数、还没读取、确认零评论和只浏览分开",()=>{
    const posts=[{comments_total:0},{comments_total:103},{read:false},{sample_requested:false}].map((p,i)=>({
        ...p,title:"作品"+i,platform:"xhs",ref:String(i),comments:[],gaps:[]}));
    const html=render(Detail,{devices:cfg.devices,data:{...data,items:posts,workflow:"xhs_feedback"}});
    assert.match(html,/没有评论/);
    assert.match(html,/未采到评论/);
    assert.match(html,/还没读到/);
    assert.match(html,/仅浏览/);
    assert.doesNotMatch(html,/这篇采到 0 条|没发现明显的不满|全部平台/);
    const only=render(Detail,{devices:cfg.devices,data:{...data,items:posts,workflow:"douyin_interests",
        form:{params:{collect_limit:0,comment_limit:7}}}});
    assert.doesNotMatch(only,/每篇最多|没读到评论|采到评论的|评论原文/);
});
