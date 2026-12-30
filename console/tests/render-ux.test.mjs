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
const {ConnectionGate,DeviceOverview,Keepalive,Unlock,initialDevice} = await server.ssrLoadModule("/src/Phone.jsx");
const {Form,Templates,deviceParams} = await server.ssrLoadModule("/src/Templates.jsx");
const {Detail} = await server.ssrLoadModule("/src/Detail.jsx");
const {Sidebar,initialTaskForm} = await server.ssrLoadModule("/src/App.jsx");
const {Home} = await server.ssrLoadModule("/src/Home.jsx");
const {BoardForm} = await server.ssrLoadModule("/src/BoardForm.jsx");
const {BoardInfo} = await server.ssrLoadModule("/src/Boards.jsx");
const {SessionUnlockOption,RecentPlanRuns,ModelProbeResult} = await server.ssrLoadModule("/src/Plans.jsx");
const {ConversationMessages,MediaDraftChoice,DispositionButtons,WechatInbox} = await server.ssrLoadModule("/src/WechatInbox.jsx");
const {requestTimeout}=await server.ssrLoadModule("/src/common.jsx");
const {PublicInteraction,interactionLocked}=await server.ssrLoadModule("/src/PublicInteraction.jsx");
const render = (component,props)=>renderToStaticMarkup(createElement(component,props));
const {ReviewForm,ReviewProgress}=await server.ssrLoadModule("/src/PublicPlan.jsx");
test("local Codex public plans are bound to one phone, model choice and permission",()=>{
 const phone={alias:"unit-a",label:"甲机",status:"ready"};
 const model={provider:"harness",allow_private:true,ready:true};
 const plan={local_codex:true,device:"unit-a",platforms:["douyin"],state:"paused",
             review:{rounds:1,posts:1,pages:1,comments:4,limit:1}};
 assert.match(render(ReviewForm,{phone,model,app:"douyin"}),/本机 Codex.*不发送/s);
 const ready=render(ReviewProgress,{phone,model,plan});
 assert.match(ready,/本机 Codex.*确认启用找帖计划/s);
 assert.doesNotMatch(ready,/disabled/);
 for(const changed of [{phone:{...phone,alias:"unit-b"}},{model:{...model,allow_private:false}},
     {model:{provider:"openai",ready:true,allow_social_private:true}}]){
   assert.match(render(ReviewProgress,{phone,model,plan,...changed}),/disabled/);
 }
});
test("public plans use one real phone and one platform, label quotas and never submit",()=>{
 const phone={alias:"unit-a",label:"实验机",status:"ready"};
 const html=render(ReviewForm,{phone,app:"douyin"});
 assert.match(html,/实验机.*抖音.*最多 3 轮.*6 篇.*60 条.*12 条.*不发送/s);
 assert.doesNotMatch(html,/小红书|微信/);
 const plan={review:{rounds:1,posts:2,limit:1,comments:4,pages:1},platforms:["xhs"],device:"unit-a",state:"paused",
  progress:{selected:2,with_comments:1,observed:1,drafted:1,items:[
   {title:"晴天",total:null,observed:1,replies:[{source:"甲&lt;",text:"<script>"}]},
   {title:"下雨",total:0,observed:0,replies:[]}]}};
 const model={provider:"openai",allow_social_private:true,ready:true};
 const detail=render(ReviewProgress,{phone,model,plan});
 assert.match(detail,/已选 2 篇.*1 篇采到评论.*未读到平台总数.*草稿.*&lt;script&gt;.*没有评论.*平台显示共 0 条.*确认启用找帖计划/s);
 assert.doesNotMatch(detail,/disabled|<script>|抖音|微信/);
 for(const settings of [{phone:null},{phone:{...phone,alias:"unit-b"}},{phone:{...phone,status:"offline"}},{model:{...model,provider:"harness"}}])
  assert.match(render(ReviewProgress,{phone,model,plan,...settings}),/disabled/);
});
const cfg = {devices:[{alias:"A",status:"ready",profiles:{}}],templates:[],ranges:Object.fromEntries(["posts","screens","threads","seconds","comment_screens","extra_screens","repair_limit","reserve_s"].map(k=>[k,[0,7200]])),
    names:{weekly_feedback:"反馈周报"},defaults:{weekly_feedback:{keyword:"城市骑行",posts:2,threads:2,seconds:180,screens:2,comment_screens:1,extra_screens:3,repair_limit:1,reserve_s:15,draft:0}}};
const initial = {preset:"weekly_feedback",params:cfg.defaults.weekly_feedback};
const data = {run_id:"task",workflow:"weekly_feedback",title:"城市骑行",mode:"adb",device:"A",state:"completed",
    status:"completed",events:[],available:true,feedback:true,items:[]};

test("唯一在线手机直达，多台在线需选择，离线不能开始",()=>{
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
    assert.match(multi,/value="C" selected=""/);
    assert.equal(initialDevice([offline,locked]),"C");
    assert.equal(initialDevice([offline,locked],"B"),"B");
    assert.equal(initialDevice([{alias:"D",status:"ready"},locked]),"");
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
    const props={data:{...data,state:"interrupted",status:"interrupted",history_resume_ready:true},devices:[]};
    assert.match(render(Detail,{...props,devices:cfg.devices}),/接着完成/);
    const legacy=render(Detail,{...props,data:{...props.data,history_resume_ready:false},devices:cfg.devices});
    assert.doesNotMatch(legacy,/接着完成/);assert.match(legacy,/原任务配置无法核对，请新建读取任务/);
    assert.doesNotMatch(render(Detail,{...props,data:{...props.data,mode:"adb",device:"A"}}),/接着完成/);
});
test("首页空状态和运行状态均有清楚的下一步",()=>{
    assert.match(render(Home,{cfg,list:[]}),/完成第一个任务后/);
    assert.match(render(Home,{cfg,list:[{...data,status:"running",state:"running"}]}),/看进度.*停止/s);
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
    assert.equal((html.match(/class="simple-app /g)||[]).length,3);
    assert.match(html,/搜索帖子，采集评论、点赞转发及回复私信/);
    assert.match(html,/搜索视频，采集评论、点赞转发及回复私信/);assert.match(html,/AI 客服/);
    assert.match(html,/选中 5 篇 · 共采到 53 条评论/);
    assert.doesNotMatch(html,/→|->/);
});
test("新入口独立，旧组合可以查看但不会占首页和新任务目录",()=>{
    const legacy={id:"kept",title:"旧周报模板",preset:"weekly_feedback",pinned:true,params:{keyword:"旧检索"}};
    const named={...cfg,templates:[legacy],names:{...cfg.names,xhs_note_review:"笔记",douyin_review:"视频"}};
    const home=render(Home,{cfg:named,list:[{...data,title:"旧周报记录"}]});
    assert.match(home,/最近结果/);
    assert.doesNotMatch(home,/看小红书记录|看抖音记录/);
    assert.match(home,/旧周报记录/);
    assert.doesNotMatch(home,/小红书和抖音一起查|旧周报模板/);
    const catalog=render(Templates,{cfg:named,view:"catalog"});
    assert.match(catalog,/搜小红书帖子和评论/);
    assert.match(catalog,/搜抖音视频和评论/);
    assert.doesNotMatch(catalog,/两个平台|看看大家怎么评价/);
    assert.match(render(Templates,{cfg:named,view:"templates"}),/旧周报模板/);
});

test("小红书历史不混入抖音和组合报告，表单不能切换平台",()=>{
    const rows=[{...data,run_id:"x",workflow:"xhs_note_review",title:"原笔记",has_data:true},
        {...data,run_id:"d",workflow:"douyin_review",title:"原视频",has_data:true},
        {...data,run_id:"b",title:"旧组合",has_data:true}];
    const sidebar=render(Sidebar,{rows,cfg,scope:"xhs",view:"results",filters:{query:"原",device:""}});
    assert.match(sidebar,/小红书记录|搜小红书新内容/);
    assert.match(sidebar,/原笔记/);
    assert.doesNotMatch(sidebar,/原视频|旧组合|搜抖音/);
    const xhs=render(Form,{cfg,initial:{preset:"xhs_note_review",params:{keyword:"山",posts:1,comment_limit:10}}});
    assert.match(xhs,/搜小红书帖子和评论/);
    assert.doesNotMatch(xhs,/抖音|两个都找/);
});

test("简单搜索默认只填关键词，仍可展开数量和高级设置",()=>{
    const params={keyword:"",posts:5,screens:2,comment_screens:2,comment_limit:10,budget_s:120};
    for(const preset of ["xhs_note_review", "douyin_review"]){
        const html=render(Form,{cfg,initial:{preset,params}});
        const above=html.split("<details")[0];
        assert.equal((above.match(/<input/g) || []).length,1);
        assert.doesNotMatch(above,/尽量采全|查多个关键词|最多选/);
        assert.match(html,/<details class="fold"><summary>.*调整搜索范围/);
        assert.match(html,/尽量采全/);
        assert.match(html,/开始搜索/);
        assert.doesNotMatch(html.split("<footer")[1],/存为常用任务/);
    }
});
test("独立记录只保留一条新搜索入口，汇总让位给原文",()=>{
    const sidebar=render(Sidebar,{rows:[],cfg,scope:"douyin",view:"tasks",filters:{query:"",device:""}});
    assert.match(sidebar,/抖音结果/);
    assert.equal((sidebar.match(/搜抖音新内容/g)||[]).length,1);
    assert.doesNotMatch(sidebar,/全部任务|历史结果|所有应用记录/);
    const item={platform:"douyin",title:"一段视频",ref:"d",gaps:[],comments:[{text:"原话"}],eligible:true};
    const html=render(Detail,{compact:true,devices:cfg.devices,
        data:{...data,feedback:false,workflow:"douyin_review",items:[item]}});
    assert.match(html,/本次：1 个视频，共采到 1 条评论/);
    assert.match(html,/评论原文/);
    assert.doesNotMatch(html,/选中的视频|改数量再查一次/);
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

test("历史搜索只筛选已有数据，不从搜索框触发手机任务",()=>{
    const history=query=>render(Sidebar,{rows:[],filters:{device:"",query},cfg,view:"tasks"});
    assert.doesNotMatch(history("  "), /搜小红书|搜抖音/);
    assert.doesNotMatch(history("新话题"), /搜小红书|搜抖音/);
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


test("无线保活在离线提示仍能关闭，不把等待重连显示成在运行",()=>{
    const phone = {alias:"测试手机",status:"offline",keepalive:{supported:true,enabled:true,state:"running",last_ok:0}};
    const html = render(ConnectionGate,{connection:{phones:[phone]},active:[]});
    assert.match(html,/无线调试保活/);
    assert.match(html,/等待手机重连/);
    assert.match(html,/role="switch"[^>]*aria-checked="true"/);
    assert.doesNotMatch(html,/后台运行中/);
    const off = render(Keepalive,{phones:[{...phone, keepalive:{...phone.keepalive,enabled:false,state:"off"}}]});
    assert.match(off,/已关闭/);
    assert.match(off,/aria-checked="false"/);
});

test("保活开关有文字标签，运行状态不用通用 running 类",()=>{
    const phone = {alias:"A",status:"ready",keepalive:{supported:true,enabled:true,state:"running",last_ok:100}};
    const html = render(Keepalive,{phones:[phone]});
    assert.match(html,/keepalive-control"><span aria-hidden="true">保活<\/span><button/);
    assert.match(html,/class="keepalive-state" data-state="running"/);
    assert.match(html,/class="keepalive-last">最近成功/);
    assert.doesNotMatch(html,/class="keepalive-state running"/);
});


test("后台解锁默认不授权，选择后才显示本次密码输入及失效条件",()=>{
    const html=render(SessionUnlockOption,{});
    assert.match(html,/本次值守授权后台自动解锁（可选）/);
    assert.doesNotMatch(html,/checked=""|type="password"/);
    const authorized=render(SessionUnlockOption,{selected:true});
    assert.match(authorized,/checked=""/);
    assert.match(authorized,/type="password"/);
    assert.match(authorized,/autoComplete="off"/i);
    assert.match(authorized,/计划暂停、过期、一次解锁失败或控制台重启后失效/);
    assert.match(authorized,/来电期间不会解锁/);
    assert.doesNotMatch(render(SessionUnlockOption,{selected:false,busy:true}),/type="password"/);
    assert.match(render(SessionUnlockOption,{busy:true}),/disabled=""/);
});


test("微信本轮消息标注与未知边界明确区分",()=>{
    const messages=[{speaker:"operator",text:"旧答复"},{speaker:"customer",text:"新问题"},{speaker:"customer",text:"追加问题"}];
    const known=render(ConversationMessages,{context:{messages,new_visible_start:1,current_turn_start:1}});
    assert.match(known,/旧答复.*上次已处理记录之后.*本轮客户发言.*新问题.*追加问题/s);
    assert.match(known,/尚不能精确确定微信原生未读边界/);
    const unknown=render(ConversationMessages,{context:{messages,unclassified_lines:1,history_gap:true}});
    assert.doesNotMatch(unknown,/本轮客户发言|上次已处理记录之后/);
    assert.match(unknown,/部分内容或发言方无法识别/);
    assert.match(unknown,/前文可能不完整/);
});


test("后台近期运行记录区分等待、失败与已扫描",()=>{
 const recent=[{due:2,status:"device_wait",reason:"手机锁屏等待",used_calls:0},{due:1,status:"partial",reason:"已完成有限范围扫描",used_calls:0}];
 const html=render(RecentPlanRuns,{recent});assert.match(html,/最近运行记录（2 条）/);
 assert.match(html,/等待手机恢复.*手机锁屏等待/s);assert.match(html,/已完成有限范围扫描/);
 assert.doesNotMatch(render(RecentPlanRuns,{recent:[]}),/最近运行记录/);
});


test("模型连接诊断显示安全结果及耗时，不将协议自检当生产就绪",()=>{
 const ok=render(ModelProbeResult,{result:{ok:true,message:"合成请求成功；不是长期可用性验收。",elapsed_ms:140}});
 assert.match(ok,/连接自检通过.*不是长期可用性验收.*140 毫秒/s);
 const bad=render(ModelProbeResult,{result:{ok:false,message:"模型服务拒绝认证，请检查密钥或访问权限。",elapsed_ms:3}});
 assert.match(bad,/未通过.*检查密钥/s);assert.doesNotMatch(bad,/连接自检通过/);
});

 test("微信媒体占位显示已知类型与未读取，不冒充内容",()=>{
 const html=render(ConversationMessages,{context:{messages:[{speaker:"customer",type:"voice",text:null},{speaker:"customer",type:"unreadable",text:null}],unclassified_lines:1}});
 assert.match(html,/语音（正文未读取）/);assert.match(html,/无法读取的气泡（正文未读取）/);assert.match(html,/部分内容或发言方无法识别/);
 });


test("微信附件明确选择、默认仅文字，独立请求时限",()=>{
 const model={ready:true,allow_private:true};
 const choices=[{index:1,kind:"image"},{index:3,kind:"image"},{index:4,kind:"file",filename:"a.docx"}];
 const off=render(MediaDraftChoice,{choices,model});
 assert.match(off,/参考附件/);assert.match(off,/仅参考聊天文字/);
 assert.match(off,/第 2 条 · 图片/);assert.match(off,/第 4 条 · 图片/);assert.match(off,/a.docx/);
 assert.match(off,/不会自动发送/);assert.match(off,/value="" selected=""/);
 assert.match(render(MediaDraftChoice,{choices,model,value:"3"}),/value="3" selected=""/);
 assert.equal(render(MediaDraftChoice,{choices:[],model}),"");
 assert.equal(render(MediaDraftChoice,{choices,model:{ready:true,allow_private:false}}),"");
 assert.equal(requestTimeout("wechat-ai-draft",{inspect_image:true}),180000);
 assert.equal(requestTimeout("wechat-ai-draft",{}),110000);
 assert.equal(requestTimeout("public-ai-draft",{}),110000);
 assert.equal(requestTimeout("social-notification-draft",{}),110000);
});

 test("微信转写与引用是可核对的独立资料",()=>{
 const html=render(ConversationMessages,{context:{messages:[{speaker:"customer",type:"voice",transcript:"总结文件"},{speaker:"customer",type:"file",filename:"材料.pdf"},{speaker:"customer",type:"text",text:"这是什么",quote_text:"旧内容"}]}});
 assert.match(html,/语音（已原生转写）.*总结文件/s);assert.match(html,/文件名：材料.pdf/);assert.match(html,/引用消息（不是本轮新正文）：旧内容/);
 assert.equal(requestTimeout("wechat-ai-draft",{inspect_voice:true}),180000);assert.equal(requestTimeout("wechat-ai-draft",{inspect_file:true}),220000);assert.equal(requestTimeout("wechat-read",{}),30000);
 });

 test("微信人工处置与恢复待办不混同发送",()=>{
 const fresh=render(DispositionButtons,{state:"pending"});assert.match(fresh,/转人工.*无需回复/s);assert.doesNotMatch(fresh,/发送/);
 const dirty=render(DispositionButtons,{state:"pending",dirty:true});assert.match(dirty,/disabled=""/);assert.match(dirty,/先保存已编辑的草稿/);
 const transferred=render(DispositionButtons,{state:"handoff",refreshRequired:true});assert.match(transferred,/恢复待办.*无需回复/s);
 assert.equal(render(DispositionButtons,{state:"send_unknown"}),"");
 });


test("仅小红书原生转发提供选填备注及适用范围",()=>{
    const props={data:{device:"A",run_id:"r"},selection:{row:{platform:"xhs",ref:"p",title:"笔记"},kind:"forward"},close:()=>{}};
    assert.match(render(PublicInteraction,props),/分享备注（选填）/);
    assert.match(render(PublicInteraction,props),/近期联系人/);
    const d={...props,selection:{...props.selection,row:{...props.selection.row,platform:"douyin"}}};
    assert.doesNotMatch(render(PublicInteraction,d),/分享备注（选填）/);
});

test("多手机状态、账号、人设与独立默认参数清晰展示",()=>{
 const devices=[{alias:"a",label:"中兴",status:"ready",transport:"wireless",profiles:{wechat:"甲账号"},reply_profile:"甲客服",defaults:{xhs_note_review:{posts:2}}},
   {alias:"b",label:"华为",status:"offline",transport:"legacy_tcp",profiles:{wechat:"乙账号"},reply_profile:"乙客服",defaults:{xhs_note_review:{posts:8}}}];
 const html=render(DeviceOverview,{devices,issues:[{profile:"local.bad.toml",message:"重复设备配置"}],runs:[{device:"a",status:"running"}]});
 assert.match(html,/中兴.*已连接.*正在执行任务/s);assert.match(html,/华为.*未连接.*乙账号.*乙客服/s);assert.match(html,/重复设备配置/);
 assert.match(html,/模型接口共用/);
 const initial={keyword:"测试",posts:4,comment_limit:10};
 const first=deviceParams(initial,initial,["keyword"],devices[0],"xhs_note_review");
 assert.equal(first.posts,2);
 const second=deviceParams(initial,{...first,comment_limit:6},["keyword","comment_limit"],devices[1],"xhs_note_review");
 assert.deepEqual(second,{keyword:"测试",posts:8,comment_limit:6});
 const saved=deviceParams(initial,initial,Object.keys(initial),devices[1],"xhs_note_review");
 assert.deepEqual(saved,initial);
});

test("新任务实际入口只锁定用户填写项，单设备正确加载专属默认值",()=>{
 const profile={alias:"A",label:"甲手机",status:"ready",defaults:{weekly_feedback:{posts:7}}};
 const local={...cfg,devices:[profile]};
 const fresh=initialTaskForm({preset:"weekly_feedback",topic:"新主题"},local);
 assert.deepEqual(fresh.explicitKeys,["keyword"]);
 assert.match(render(Form,{initial:fresh,cfg:local}),/value="7"/);
 const saved=initialTaskForm({preset:"weekly_feedback",params:cfg.defaults.weekly_feedback},local);
 assert.ok(saved.explicitKeys.includes("posts"));
 const multi=render(WechatInbox,{devices:[profile,{alias:"B",label:"乙手机",status:"offline"}]});
 assert.doesNotMatch(multi,/请选择手机|乙手机 · 未连接/);assert.match(multi,/微信客服收件箱/);assert.match(multi,/甲手机/);
});

test("实体按键双模式与选定设备组清晰显示",()=>{
 const profile={id:"one",title:"工作按键",enabled:true,double_ms:350,slots:["douyin_feed"],routing:{mode:"multi",targets:["A","B"]}};
 const phones=[{alias:"A",label:"中兴"},{alias:"B",label:"华为"}];
 const html=render(BoardForm,{initial:{exists:true,profile},data:{choices:{douyin_feed:"刷视频"},wires:{one:"douyin_feed"},board_anchors:{one:"A"},phones}});
 assert.match(html,/一芯一机/);assert.match(html,/一芯多机/);assert.match(html,/中兴/);assert.match(html,/华为/);assert.match(html,/已选 2 台/);assert.match(html,/长按停止本批任务/);
 const state={slots:["douyin_feed"],selected:"douyin_feed",state:"running",enabled:true,link:"connected",batch_active:true,batch_id:"9".repeat(32),children:[{device:"A",status:"completed",run_id:"first"},{device:"B",status:"running",run_id:"second"}]};
  const board=render(BoardInfo,{row:{profile,state,exists:true,phones},choices:{douyin_feed:"刷视频"},stopBatch:()=>{}});
 assert.match(board,/一芯多机 · 中兴、华为/);assert.match(board,/本批手机任务/);assert.match(board,/中兴 · 完成/);assert.match(board,/华为 · 执行中/);assert.match(board,/停止本批/);
  const legacy={...profile,requires_rebind:true};
  const oldBoard=render(BoardInfo,{row:{profile:legacy,state:null,exists:true,phones},choices:{douyin_feed:"刷视频"}});
  assert.match(oldBoard,/旧按键绑定，请重新保存/);assert.match(oldBoard,/待重新保存/);assert.doesNotMatch(oldBoard,/按一下开始/);
  const oldForm=render(BoardForm,{initial:{exists:true,profile:legacy},data:{choices:{douyin_feed:"刷视频"},wires:{one:"douyin_feed"},board_anchors:{one:"A"},phones}});
  assert.match(oldForm,/旧按键绑定，请重新保存/);
 const resumed=render(BoardInfo,{row:{profile,state:{...state,batch_active:false,state:"resumed"},exists:true,phones},choices:{douyin_feed:"刷视频"},stopBatch:()=>{}});
 assert.doesNotMatch(resumed,/<button[^>]*>停止本批/);
});

 test("两平台已提交或未知的原评论草稿不可改写重发",()=>{
   assert.equal(interactionLocked({state:"submitted"}),true);
   assert.equal(interactionLocked({state:"unknown"}),true);
   assert.equal(interactionLocked({state:null},"暂时不能确认提交状态，请勿重复操作。"),true);
   assert.equal(interactionLocked({state:null},"提交结果不确定，请到平台检查，不要再提交。"),true);
   assert.equal(interactionLocked({state:null},"已提交，是否显示请以平台为准。"),true);
   assert.equal(interactionLocked({state:null},"没有提交，原草稿已保留。"),false);
 });

 test("离线允许进入历史但不会展示新建手机任务的按钮",()=>{
  const gate=render(ConnectionGate,{connection:{phones:[{alias:"A",status:"offline"}]},active:[],browse:()=>{}});
  assert.match(gate,/只看已保存的结果/);
  const sidebar=render(Sidebar,{rows:[],selected:null,filters:{query:"原主题",device:""},cfg,view:"results",scope:"xhs",readOnly:true});
  assert.match(sidebar,/连接手机后可搜索新内容/);assert.doesNotMatch(sidebar,/搜小红书新内容/);
  const report=render(Detail,{data:{...data,form:initial},devices:[],readOnly:true,results:true});
  assert.doesNotMatch(report,/存为常用任务|再试一次|改数量再查一次/);
 });

 test("新手首页只有三个主要任务，不铺开设备配置与技术菜单",()=>{
   const html=render(Home,{cfg,list:[]});assert.equal((html.match(/class="simple-app /g)||[]).length,3);
   assert.doesNotMatch(html,/无线调试|按键设置|我的设备|独立 AI 计划|更多工具/);
   assert.match(html,/AI 手机遥控器/);assert.match(html,/最近结果/);
   const gate=render(ConnectionGate,{connection:{phones:[{alias:"A",status:"offline"}]},active:[],close:()=>{}});assert.match(gate,/返回，稍后连接/);
 });

 test("首页收起微信内部扫描日志，正在运行的任务仍可停止",()=>{
  const sample={...data,title:"真实作品结果",workflow:"xhs_feedback",status:"completed",state:"completed"};
  const hidden={...data,title:"微信内部扫描",workflow:"wechat_inbox_scan",status:"completed",state:"completed"};
  assert.doesNotMatch(render(Home,{cfg,list:[hidden,sample]}),/微信内部扫描/);
  assert.match(render(Home,{cfg,list:[hidden,sample]}),/真实作品结果/);
  assert.match(render(Home,{cfg,list:[{...hidden,status:"running",state:"running"}]}),/停止/);
 });


test("微信断线保留会话容器，明确连接提示且不换到其他设备",()=>{
    const offline={alias:"lab",label:"测试手机",status:"offline",profiles:{wechat:"main"}};
    const html=render(WechatInbox,{devices:[offline]});
    assert.match(html,/已打开的原话和草稿会留在本页/);
    assert.match(html,/微信客服收件箱/);
    assert.match(html,/测试手机/);
    assert.match(html,/连接手机后查看收件箱/);
    const changed=render(WechatInbox,{devices:[{...offline,status:"changed"}]});
    assert.doesNotMatch(changed,/微信客服收件箱/);
});


test("三平台使用官方 Beam 装饰，但仍保留三个原生按钮与独立入口",()=>{
    const html=render(Home,{cfg,list:[]});
    assert.equal((html.match(/class="beam-surface beam-tile"/g)||[]).length,3);
    assert.equal((html.match(/class="simple-app (?:xhs|douyin|wechat)"/g)||[]).length,3);
    assert.match(html,/class="simple-app xhs"[^>]*>.*打开小红书/s);
    assert.match(html,/class="simple-app wechat"[^>]*>.*AI 客服/s);
    assert.doesNotMatch(html,/tabindex="0"[^>]*data-beam/);
});


test("科技首屏为纯装饰，默认静态服务端渲染，不改变三个任务按钮",()=>{
    const html=render(Home,{cfg,list:[]});
    assert.match(html,/class="hero-atmosphere" aria-hidden="true" data-motion="off"/);
    assert.match(html,/focusable="false"/);
    assert.equal((html.match(/class="hero-signal"/g)||[]).length,3);
    assert.equal((html.match(/class="simple-app (?:xhs|douyin|wechat)"/g)||[]).length,3);
    assert.doesNotMatch(html,/<canvas|<iframe|<video/);
});

test("抖音工作页只展示已保存的抖音结果；不宣称未读或自动发送",async()=>{
    const {DouyinInbox,CommentRows,selectableReports}=await server.ssrLoadModule("/src/DouyinInbox.jsx");
    const own={run_id:"dy",workflow:"douyin_review",mode:"adb",status:"completed",has_data:true,comments:2,title:"骑行",device:"A"};
    assert.deepEqual(selectableReports([own,{...own,workflow:"xhs_feedback"},{...own,mode:"mock"},{...own,status:"interrupted"}]),[own]);
    const html=render(DouyinInbox,{cfg,list:[own]});
    assert.match(html,/抖音遥控器/);assert.match(html,/待处理评论/);assert.match(html,/不代表抖音实时未读/);assert.match(html,/骑行/);
    const rows=[{key:"a",title:"原作品",text:"原评论",status:"draft"},{key:"b",title:"原作品",text:"已送出",status:"submitted"},{key:"c",title:"原作品",text:"未知",status:"unknown"}];
    const visible=render(CommentRows,{entries:rows,filter:"pending",connected:true});
    assert.match(visible,/查看并回复/);assert.match(visible,/不要重发/);assert.doesNotMatch(visible,/已送出/);
    const offline=render(CommentRows,{entries:rows,filter:"all",connected:false});
    assert.match(offline,/原评论/);assert.match(offline,/已送出/);assert.doesNotMatch(offline,/查看并回复|交人工|无需回复/);
});

test("断连公开评论编辑器保留原目标并禁止提交",()=>{
    const html=render(PublicInteraction,{data:{device:"A",run_id:"r"},selection:{kind:"reply",row:{platform:"douyin",ref:"post",id:"comment",text:"原话",title:"原作品"}},readOnly:true});
    assert.match(html,/草稿保留/);assert.match(html,/原话/);assert.match(html,/disabled=""[^>]*>公开回复这条评论/);
});


test("遥控器首页与抖音默认折叠历史和人工明细",async()=>{
  const {DouyinInbox}=await server.ssrLoadModule("/src/DouyinInbox.jsx");
  const home=render(Home,{cfg,list:[]});assert.match(home,/AI 手机遥控器/);assert.match(home,/空闲 · 等待任务/);assert.match(home,/<details class="simple-fold recent-block"><summary>历史记录与导出/);
  const dy=render(DouyinInbox,{cfg,list:[]});assert.match(dy,/<details class="simple-fold"><summary>历史记录与导出/);assert.match(dy,/<details class="simple-fold"><summary>手动核对评论/);assert.match(dy,/开始搜索/);
});

test("遥控器状态源断开保留上次任务而非显示空闲，停止等待确认",()=>{
 const task={run_id:"now",workflow:"douyin_review",device:"A",title:"当前任务",state:"stop_requested",status:"stop_requested",steps_done:2,can_stop:true,detail_available:true};
 const html=render(Home,{cfg,list:[],active:[task],statusUnknown:true,lastUpdate:"2026-12-23T10:12:00Z"});
 assert.match(html,/当前任务/);assert.match(html,/状态暂不可确认 · 上次更新/);assert.match(html,/正在停止/);assert.doesNotMatch(html,/空闲 · 等待任务/);
});

test("小红书和抖音遥控器入口及记录独立，默认折叠",async()=>{
    const {XhsInbox,selectableReports,CommentRows}=await server.ssrLoadModule("/src/DouyinInbox.jsx");
    const dy={run_id:"dy",workflow:"douyin_review",mode:"adb",status:"completed",has_data:true,comments:2,title:"抖音记录",device:"A"};
    const xhs={...dy,run_id:"xhs",workflow:"xhs_feedback",title:"小红书记录"};
    assert.deepEqual(selectableReports([dy,xhs],"xhs"),[xhs]);
    const html=render(XhsInbox,{cfg,list:[dy,xhs]});assert.match(html,/小红书遥控器/);assert.match(html,/小红书记录/);assert.doesNotMatch(html,/抖音记录|抖音遥控器/);assert.match(html,/<details class="simple-fold"><summary>手动核对评论/);
    assert.match(render(CommentRows,{platform:"xhs",entries:[{key:"k",title:"原文",text:"原话",status:"unknown"}],filter:"all",connected:true}),/请在小红书核对/);
});


test("双平台私信入口只有一次任务与折叠授权设置，未绑定不可发送",async()=>{
 const {SocialPrivatePanel}=await server.ssrLoadModule("/src/SocialPrivatePanel.jsx");
 const html=render(SocialPrivatePanel,{platform:"xhs",devices:cfg.devices,active:[],runOnPhone:()=>{}});
 assert.match(html,/AI 私信回复/);assert.match(html,/disabled=""[^>]*>回复未读（一次）/);
 assert.match(html,/<details class="simple-fold"><summary>联系人设置/);assert.match(html,/最多 3 位已授权联系人/);assert.match(html,/人工接管及未读取附件不会自动回复/);assert.match(html,/原生评论通知（只读）/);assert.match(html,/不发布或回复/);
 assert.match(html,/ESP32芯片测试/);assert.doesNotMatch(html,/后台值守|CRM/);
 const off=render(SocialPrivatePanel,{platform:"douyin",devices:[{alias:"A",status:"offline"}],active:[],runOnPhone:()=>{}});
 assert.match(off,/请选择一台已连接手机|手机未连接/);assert.match(off,/disabled=""[^>]*>回复未读（一次）/);
});


test("分页未查到全部已授权联系人时不误报全量无未读",async()=>{
 const {privateSummaryText}=await server.ssrLoadModule("/src/SocialPrivatePanel.jsx");
 assert.match(privateSummaryText({status:"no_unread",coverage:"bounded_visible",unseen_contacts:5,results:[]}),/本次查看范围内没有新私信.*尚有 5 位联系人未查到/);
 assert.equal(privateSummaryText({status:"no_unread",coverage:"all_registered",unseen_contacts:0,results:[]}),"本次没有新的私信 · 已确认或提交 0 条");
 assert.match(privateSummaryText({status:"partial",results:[{status:"confirmed"}],remaining_count:2,remaining_review:1,unseen_contacts:3}),/已确认或提交 1 条.*下轮 2 人.*尚有 3 位联系人未查到.*待人工核对 1 项/);
 assert.match(privateSummaryText({status:"partial",continuation:true,unseen_contacts:45,results:[]}),/尚有 45 位联系人未查到.*下一轮将继续查看更深的名单/);
 assert.match(privateSummaryText({status:"partial",scan_limit_reached:true,unseen_contacts:10,results:[]}),/安全扫描上限/);
});
