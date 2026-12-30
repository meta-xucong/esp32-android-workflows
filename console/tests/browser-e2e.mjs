// Chromium UI contract smoke test. Every API route is intercepted by a synthetic
// in-memory service. Never connects to an actual phone, console, model or account.
import {createServer,preview} from "vite";
import {spawn} from "node:child_process";
import fs from "node:fs/promises";
import {existsSync} from "node:fs";
import path from "node:path";
import {fileURLToPath} from "node:url";
import assert from "node:assert/strict";
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const root=fileURLToPath(new URL("../",import.meta.url));
const out=path.resolve(root,"../.local/m45-front-browser");
await fs.mkdir(out,{recursive:true});
const profile=await fs.mkdtemp(path.join(out,"chromium-"));
const browser=[process.env.PHONEFLOW_BROWSER,"C:/Program Files/Google/Chrome/Application/chrome.exe","C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe","/usr/bin/chromium","/usr/bin/google-chrome"].filter(Boolean).find(existsSync);
assert(browser,"Set PHONEFLOW_BROWSER to a Chromium executable");
const serviceState=new Map(),serviceNames=new Map(),serviceOwner=new Map(),mobilePlans=new Map();
const A={alias:"A",label:"模拟甲手机",status:"ready",reply_profile:"模拟人设",profiles:{},keepalive:{supported:true,enabled:false,state:"off"}};
const planDevices=[{alias:"A",label:"模拟甲手机",esp32_configured:false},{alias:"B",label:"模拟乙手机",esp32_configured:true}];
const B={alias:"B",label:"模拟乙手机",status:"ready",reply_profile:"乙人设",profiles:{}};
let phones=[A,B],active=[],templates=[],serial=0;
let holdStatus=null,holdBind=null;
function heldResponse(){let release;const gate={started:false,wait:new Promise(resolve=>release=resolve),release:()=>release()};return gate;}
async function waitHeld(gate){for(let n=0;n<100;n++){if(gate.started)return;await sleep(100)}throw Error("fixture response did not start");}
const aiProfiles=[{name:"模拟人设",revision:1,style:"简短"},{name:"乙人设",revision:1,style:"正式"}];
let aiFail=false,aiReadDelay=false;
const aiBindings={A:{state:"ready",revision:1,profile_name:"模拟人设",knowledge_scope:null},B:{state:"ready",revision:1,profile_name:"乙人设",knowledge_scope:null}};
const defaults={keyword:"",posts:2,screens:3,comment_limit:10,threads:2,seconds:180,comment_screens:2,extra_screens:2,repair_limit:1,reserve_s:15,draft:0};
const config={devices:phones,templates,assistant:true,names:{xhs_note_review:"小红书搜索",douyin_review:"抖音搜索",douyin_feed:"刷视频"},defaults:{xhs_note_review:defaults,douyin_review:defaults,douyin_feed:{...defaults,seconds:60}},ranges:Object.fromEntries(["posts","screens","threads","seconds","comment_screens","extra_screens","repair_limit","reserve_s","comment_limit"].map(k=>[k,[0,7200]]))};
const reports=[
  {run_id:"x1",device:"A",title:"模拟小红书纪录",workflow:"xhs_note_review",platform:"xhs",mode:"adb",status:"completed",state:"completed",created_at:"2026-12-23T13:00:00Z",has_data:true,comments:1,posts:1,label:"搜索评论"},
  {run_id:"d1",device:"B",title:"模拟抖音纪录",workflow:"douyin_review",platform:"douyin",mode:"adb",status:"completed",state:"completed",created_at:"2026-12-23T13:00:00Z",has_data:true,comments:1,posts:1,label:"搜索评论"},
];
const contacts = {
  "A:xhs":[{id:"p1",account:"a1",name:"模拟图片联系人",enabled:true,test:true,held:false,status:"media_review",review_types:["image","voice"],followup_receipt_state:"unknown",followup_resolution_request:"followup-req1",review_ref:"rev1",local_audio_enabled:true,local_audio_processor:{processor:"codex",model:"gpt-6.3-astra",ref:"native-ref",video:true},local_audio_ref:"audio-rev1",local_audio:{},review_choices:[{number:1,kind:"voice",source:"manual_transcript"}]},
    {id:"p2",account:"a1",name:"模拟未知回执",enabled:true,test:true,held:false,status:"unknown",resolution_request:"req2",review_types:[]},
    {id:"p3",account:"a1",name:"模拟普通联系人",enabled:true,test:false,held:false,status:"idle",review_types:[]}],
  "B:douyin":[{id:"b1",account:"b-account",name:"乙机独立联系人",enabled:true,test:true,held:false,status:"idle",review_types:[]}]
};
const privateJobs=new Map(),notices=new Map(),previews=new Map(),unlockDevices=new Set();
let audioExpired=false;
const wx={names:[],items:[],handled:[],account:"main"};
let context={revision:"wx-1",draft:"",messages:[{actor:"customer",text:"合成测试消息",speaker:"对方",kind:"text"}],media_choices:[],refresh_required:false};
let model={configured:true,ready:true,provider:"harness",endpoint:"local://harness",model:"模拟本机模型",max_output:1500,allow_private:true,allow_social_private:false,key_storage:false,key_source:""};
let docs=[],plans=[];
let board={id:"board1",title:"模拟芯片",slots:["douyin_feed"],enabled:true,double_ms:350,routing:{mode:"single",targets:["A"]},requires_rebind:true};
let comment={key:"comment-a",ref:"post-1",id:"comment-1",title:"模拟原作品",author_name:"模拟作者",commenter_name:"模拟评论者",text:"模拟原评论",status:"pending",revision:1};
let publicEntry={key:"pub-a",state:"draft",text:"",revision:1,target:{title:"模拟原作品",commenter:"模拟评论者",author:"模拟作者",comment:"模拟原评论"},draft_model:{ready:true,provider:"harness",model:"模拟模型"}};
let bindFailure=true,probeFailure=true,lockOnce=false,bindLock=false;
const requests=[],unexpected=[],passed=[];
const record=(label)=>{passed.push(label);console.log("PASS",label)};
const by=(b)=>contacts[b.device+":"+b.platform]||=([]);
const job=(operation,result)=>({run_id:"job"+(++serial),status:"completed",operation,result});
const mock={name:"phoneflow-frontend-fixture-only",configureServer(s){s.middlewares.use(async(req,res,next)=>{
  const u=new URL(req.url,"http://localhost");if(!u.pathname.startsWith("/api/"))return next();
  const action=u.pathname.slice(5),q=Object.fromEntries(u.searchParams),method=req.method;
  let body={};if(method==="POST"){let raw="";for await(const x of req)raw+=x;body=JSON.parse(raw||"{}");requests.push({action,body});}
  let value={},status=200;
  const fail=(message,code=400)=>{status=code;value={error:message}};
  if(action==="config")value={...config,devices:phones,templates};
  else if(action==="phones")value={phones};
  else if(action==="remote-status"){value={active};if(holdStatus){const gate=holdStatus;holdStatus=null;gate.started=true;await gate.wait;}}
  else if(action==="history")value={runs:reports,next:null};
  else if(action==="detail"){const base=reports.find(x=>x.run_id===q.id);value=base?{...base,items:[{ref:"post-1",platform:base.platform,title:"模拟原作品",author_name:"模拟作者",comments:[{id:"comment-1",text:"模拟原评论",commenter_name:"模拟评论者",depth:0}],eligible:base.history_resume_ready!==false,gaps:[]}],events:[],available:true}: {waiting:true};}
  else if(action==="social-private"&&method==="GET"){const k=q.device+":"+q.platform;value={platform:q.platform,device:q.device,contacts:contacts[k]||[],job:privateJobs.get(k)||null,notice_job:notices.get(k)||null,preview_job:previews.get(k)||null};}
  else if(action==="social-private-bind"){if(holdBind){const gate=holdBind;holdBind=null;gate.started=true;await gate.wait;status=409;value={error:"旧任务锁屏响应",phone:"locked",challenge:"stale-unlock"};}else if(bindLock){bindLock=false;phones=phones.map(p=>p.alias===body.device?{...p,status:"locked"}:p);status=409;value={error:"模拟锁屏",phone:"locked",challenge:"mock-one-use"};}else if(bindFailure){bindFailure=false;fail("合成绑定失败，可重试");}else{by(body).push({id:"new1",account:"a1",name:body.name,enabled:true,test:body.test,held:false,status:"idle",review_types:[]});const j=job("bind",{status:"bound",name:body.name});privateJobs.set(body.device+":"+body.platform,j);value={run_id:j.run_id};}}
  else if(action==="social-private-hold"){const item=by(body).find(c=>c.id===body.contact);assert(item);item.held=body.held;value={held:body.held};}
  else if(action==="social-private-revoke"){const item=by(body).find(c=>c.id===body.contact);assert(item);item.enabled=false;value={revoked:1};}
  else if(action==="social-private-resolve"){const item=by(body).find(c=>c.id===body.contact);assert(item);assert(body.reviewed===true);if(body.request_id===item.followup_resolution_request){item.followup_receipt_state="manual_closed";item.followup_resolution_request=null;}else{assert.equal(body.request_id,item.resolution_request);item.status="manual_closed";item.resolution_request=null;}value={status:"manual_closed"};}
  else if(action==="social-private-once"){await sleep(200);const j=job("once",{status:"partial",results:[{name:"模拟普通联系人",status:"confirmed"},{name:"模拟图片联系人",status:"drafted",text:"合成新文字拟稿",media_review_pending:true}],remaining_count:0,remaining_review:1});privateJobs.set(body.device+":"+body.platform,j);value={run_id:j.run_id};}
  else if(action==="social-local-audio-start"){assert.equal(body.review_ref,"audio-rev1");assert.equal(body.confirmed,true);assert.equal(body.contact,"p1");assert.equal(body.number,1);assert.equal(body.audio,"AQID");assert.equal(body.processor,"codex");assert.equal(body.route_ref,"native-ref");assert.equal(body.native_confirmed,true);const item=by(body).find(c=>c.id===body.contact);value={id:"audio1",number:1,kind:"voice",state:"queued",duration:1,result:null,processor:"codex",native_model:"gpt-6.3-astra"};item.local_audio[1]=value;}
  else if(action==="social-local-audio-status"){assert.equal(q.id,"audio1");const item=by(q).find(c=>c.id===q.contact);value={...item.local_audio[1],state:audioExpired?"expired":"completed",result:audioExpired?null:"合成机器转写"};item.local_audio[1]=value;}
  else if(action==="social-private-preview"){const j=job("preview",{status:"drafted",name:"模拟图片联系人",text:body.local_audio_id?"合成本地语音草稿":body.supplied?"合成人工材料草稿":"合成图片草稿",reason:"仅拟稿，未发送。"});previews.set(body.device+":"+body.platform,j);value={run_id:j.run_id};}
  else if(action==="social-private-notice"){const j=job("notice",{status:"needs_review",returned_to_inbox:true,requires_original_confirmation:true,visible_preview:["模拟评论通知"],reason:"需要核对原评论"});notices.set(body.device+":"+body.platform,j);value={run_id:j.run_id};}
  else if(action==="social-notification-associate")value={status:"linked_saved_original",can_draft:true,reason:"已找到模拟原评论，未公开发布。"};
  else if(action==="social-notification-draft")value={status:"linked_saved_original",can_draft:true,text:"模拟原评论回复草稿",reason:"已拟稿，未保存未发送。"};
  else if(action==="start"){if(lockOnce){lockOnce=false;status=409;value={error:"模拟锁屏",phone:"locked",challenge:"mock-one-use"};}else{const id="run"+(++serial);reports.unshift({run_id:id,device:body.device,title:body.params.keyword||"模拟任务",workflow:body.preset,mode:"adb",status:"completed",state:"completed",has_data:false,created_at:"2026-12-23T13:00:00Z",comments:0,posts:0});value={run_id:id};}}
  else if(action==="save"){const item={...body,id:body.id||"templ1"};templates=[...templates.filter(t=>t.id!==item.id),item];value=templates;}
  else if(action==="delete"){templates=templates.filter(t=>t.id!==body.id);value=templates;}
  else if(action==="device-unlock"){const device=q.device||body.device;
   if(method==="POST"){if(body.op==="save"){assert.match(body.pin,/^[0-9]{4,16}$/);unlockDevices.add(device)}else if(body.op==="clear")unlockDevices.delete(device);}
   value={device,configured:unlockDevices.has(device),available:true};}
  else if(action==="unlock")value={ready:true};
  else if(action==="remote-stop"||action==="stop"){active=active.map(r=>r.run_id===body.run_id?{...r,status:"stop_requested",state:"stop_requested"}:r);value={status:"stop_requested",run_id:body.run_id};}
  else if(action.endsWith("-comment-inbox"))value={source_run:q.source_run,platform:action.split("-")[0],total_candidates:1,entries:[comment],previous:null,next:null,unavailable_on_page:0};
  else if(action.endsWith("-comment-disposition")){comment={...comment,status:body.disposition,revision:comment.revision+1};value={success:true};}
  else if(action==="public-interaction"){if(publicEntry.state==="unknown")await sleep(650);value=publicEntry;}
  else if(action==="public-ai-draft")value={text:"模拟拟稿",knowledge_refs:[]};
  else if(action==="public-draft"){publicEntry={...publicEntry,text:body.text,revision:publicEntry.revision+1};value=publicEntry;}
  else if(action==="public-send"){await sleep(250);publicEntry={...publicEntry,state:"unknown"};value={run_id:"pub-run",key:publicEntry.key};}
  else if(action==="public-interaction-status")value={status:"completed",send_state:"unknown"};
  else if(action==="mobile-service"){
   const alias=q.device||body.device;
   if(method==="POST"){assert.equal(typeof body.enabled,"boolean");
    if(body.enabled){assert(Array.isArray(body.platforms));mobilePlans.set(alias,{enabled:true,selected:body.platforms})}
    else mobilePlans.set(alias,{...mobilePlans.get(alias),enabled:false});}
   const plan=mobilePlans.get(alias)||{enabled:false,selected:[]};
   value={device:alias,...plan,draining:false,owner_state:serviceOwner.get(alias)||"clear",can_start:!plan.enabled,issue:null,
    platforms:[["wechat","微信"],["douyin","抖音"],["xhs","小红书"]].map(([platform,label])=>({platform,label,count:1,available:true})),
    plan:plan.enabled?{state:"waiting",send_status:{submitted:1},last:{reason:"已完成本轮扫描与回复"}}:null};
  }
  else if(action==="wechat-service"){
   const alias=q.device||body.device;
   const checked=serviceState.get(alias)||false;
   if(method==="POST"){
      if(body.op==="enable"){assert.equal(typeof body.enabled,"boolean");serviceState.set(alias,body.enabled);}
      else if(body.op==="scope"){assert(Array.isArray(body.names));serviceNames.set(alias,body.names);}
      else if(body.op==="scope-add"||body.op==="scope-remove"){assert.equal(typeof body.name,"string");const names=serviceNames.get(alias)||["模拟微信好友"];serviceNames.set(alias,body.op==="scope-add"?[...new Set([...names,body.name])]:names.filter(n=>n!==body.name));}
   }
   const enabled=serviceState.get(alias)||false,unified=!!mobilePlans.get(alias)?.enabled&&mobilePlans.get(alias).selected.includes("wechat");
   value={device:alias,enabled,unified,foreign:unified,draining:false,owner_state:serviceOwner.get(alias)||"clear",can_start:!enabled,issue:null,contacts:serviceNames.get(alias)||["模拟微信好友"],allowed:serviceNames.get(alias)||["模拟微信好友"],model:{ready:true,provider:"harness",model:"Dot",allow_private:true},limit:{runs:100,sends:20,interval_minutes:1},plan:enabled?{state:"waiting",runs:1,send_status:{submitted:1},last:{reason:"已完成本轮扫描与回复"}}:null,events:(enabled||unified)?[{target:"模拟微信好友",revision:"m49",kind:"read",status:"read",time:Date.now()/1000,content:[{speaker:"customer",type:"text",text:"模拟新消息"}]},{target:"模拟微信好友",revision:"m49",kind:"send",status:"submitted",time:Date.now()/1000,content:"模拟 AI 回复"}]:[]};
 }
 else if(action==="wechat-inbox")value=wx;
  else if(action==="wechat-scope"){wx.names=body.names;value=wx;}
  else if(action==="wechat-manual"){wx.items=[{name:body.name,state:"manual",context_available:true,count:1,seen:"s1"}];value=wx;}
  else if(action==="wechat-scan"||action==="wechat-read") {wx.items=[{name:wx.names[0],state:"pending",context_available:true,count:1,seen:"s1"}];value={run_id:"wx-job"+(++serial)};}
  else if(action==="wechat-scan-status")value={status:"completed",phase:"已完成"};
  else if(action==="wechat-context")value={context,draft_model:{ready:true,allow_private:true,provider:"harness",model:"模拟模型"}};
  else if(action==="wechat-ai-draft")value={text:"模拟微信拟稿",knowledge_refs:[]};
  else if(action==="wechat-draft"){await sleep(250);context={...context,draft:body.text,revision:"wx-2"};value={context};}
  else if(action==="wechat-send"){context={...context,send_state:"submitted"};wx.handled=[{name:wx.items[0].name,state:"handled",revision:context.revision}];wx.items=[];value={run_id:"wx-send"};}
  else if(action==="wechat-disposition"){wx.items=wx.items.map(it=>({...it,state:body.operation==="reopen"?"reopened":body.operation}));value=wx;}
  else if(action==="keepalive"){const d=phones.find(x=>x.alias===body.device);d.keepalive={supported:true,enabled:body.enabled,state:body.enabled?"running":"off"};value=d.keepalive;}
  else if(action==="ai-settings"){
    const device=method==="POST"?body.device:q.device;
    if(method==="GET"&&aiReadDelay&&device==="A")await sleep(620);
    if(method==="POST"&&body.op==="bind"){
      await sleep(220);
      if(aiFail){aiFail=false;fail("模拟版本冲突，请重新读取");}
      else{assert.equal(body.expected_revision,aiBindings[device].revision);aiBindings[device]={state:"ready",revision:body.expected_revision+1,profile_name:body.profile_name,knowledge_scope:body.knowledge_scope};phones.find(p=>p.alias===device).reply_profile=body.profile_name;}
    }else if(method==="POST"&&body.op==="save-profile"){aiProfiles.push({name:body.name,revision:1,style:body.style});}
    else if(method==="POST"&&body.op==="delete-profile"){const i=aiProfiles.findIndex(p=>p.name===body.name);assert(i>=0);aiProfiles.splice(i,1);}
    if(status===200)value={device,binding:aiBindings[device],profiles:aiProfiles,scopes:["业务甲","业务乙"],model};
  }
  else if(action==="assistant"&&q.view==="profiles")value={profiles:[{name:"模拟人设",default:true,style:"简短"}],list:[]};
  else if(action==="assistant")value={list:[],more:false};
  else if(action==="plans"&&method==="GET")value={model,plans,tasks:[],devices:planDevices,wechat:[{alias:"A",label:"模拟甲手机",count:1}]};
  else if(action==="plans"&&body.op==="model"){model={...model,...body.configuration,configured:true,ready:true};value={model,plans,tasks:[],devices:planDevices,wechat:[{alias:"A",label:"模拟甲手机",count:1}]};}
  else if(action==="plans"&&body.op==="create-mobile-goal"){assert.deepEqual(Object.keys(body).sort(),["device","goal","op","platforms"]);plans.push({id:"goal1",name:"手机 AI 目标任务",goal:body.goal,kind:"mobile_agent",platforms:body.platforms,device:body.device,interval_seconds:900,max_runs:1,window_start:0,window_end:1440,state:"paused",enabled:false,runs:0,recent:[]});value={model,plans,tasks:[],devices:planDevices,wechat:[]};}
  else if(action==="plans"&&body.op==="create-wechat"){await sleep(200);plans.push({id:"plan1",name:"模拟微信计划",kind:"wechat",device:body.device,interval_seconds:body.interval_minutes*60,max_runs:body.max_runs,window_start:body.window_start,window_end:body.window_end,state:"paused",enabled:false,wake_on_due:body.wake_on_due,runs:0,recent:[]});value={model,plans,tasks:[],devices:planDevices,wechat:[{alias:"A",label:"模拟甲手机",count:1}]};}
  else if(action==="plans"&&body.op==="cancel"){plans=plans.map(p=>p.id===body.id?{...p,state:"cancelled"}:p);value={model,plans,tasks:[],devices:planDevices,wechat:[]};}
  else if(action==="plans"&&body.op==="create-review"){
    plans.push({id:"public1",name:"模拟公开找帖",kind:"public_review",device:body.device,platforms:[body.app],
      review:{...body,limit:body.drafts},interval_seconds:body.interval_minutes*60,max_runs:12,window_start:0,
      window_end:1440,state:"paused",enabled:false,runs:0,recent:[]});
    value={model,plans,tasks:[],wechat:[]};
  }
  else if(action==="plans"&&body.id==="public1"&&["enable","pause"].includes(body.op)){
    const enabled=body.op==="enable";
    plans=plans.map(p=>p.id===body.id?{...p,state:enabled?"waiting":"paused",enabled}:p);
    value={model,plans,tasks:[],wechat:[]};
  }
  else if(action==="model-probe"){await sleep(150);if(probeFailure){probeFailure=false;value={ok:false,code:"timeout",message:"模拟接口超时",elapsed_ms:100};}else value={ok:true,message:"模拟连接成功",elapsed_ms:80};}
  else if(action==="knowledge"&&method==="GET"){if(q.op==="scopes")value={scopes:["业务甲","业务乙",...new Set(docs.map(d=>d.scope))]};else if(q.op==="list")value={documents:docs.filter(d=>d.scope===q.scope)};else if(q.op==="get")value=docs.find(d=>d.id===q.id);else value={status:"missing",facts:[]};}
  else if(action==="knowledge"&&body.op==="stage"){const d={...body,id:"doc1",version:1,state:"staged",facts:[]};docs.push(d);value=d;}
  else if(action==="knowledge"){const d=docs.find(d=>d.id===body.id);d.state=body.op==="confirm"?"confirmed":"withdrawn";value=d;}
  else if(action==="boards")value={profiles:[board],wires:{board1:"douyin_feed"},states:[],double_ms:350,choices:{douyin_feed:"刷视频"},assignments:{},board_anchors:{board1:"A"},phones,defaults:["douyin_feed"]};
  else if(action==="board-save"){board={...body};value={id:"board1"};}
  else if(action==="plans-status")value={enabled:0};
  else if(action==="export")value={name:"模拟导出.xlsx",token:"mock-download",path:"C:/synthetic/模拟导出.xlsx"};
  else {unexpected.push(method+" "+u.pathname);fail("Fixture rejects unknown endpoint "+action);}
  res.writeHead(status,{"Content-Type":"application/json"});res.end(JSON.stringify(value));
})}};
// Test the exact production bundle on release CI. Dev fallback is useful for
// an intentionally unbuilt source checkout; no live backend is ever exposed.
const built=existsSync(path.join(root,"dist","client","index.html"));
const server=built
  ? await preview({root,plugins:[{...mock,configurePreviewServer:mock.configureServer}],preview:{host:"127.0.0.1",port:0},logLevel:"error"})
  : await createServer({root,plugins:[mock],server:{host:"127.0.0.1",port:0,hmr:false},logLevel:"error"});
if(!built)await server.listen();
const port=server.httpServer.address().port;
const child=spawn(browser,["--headless=new","--disable-gpu","--no-first-run","--no-default-browser-check","--disable-background-networking","--disable-component-update","--remote-debugging-port=0","--remote-debugging-address=127.0.0.1","--user-data-dir="+profile,"about:blank"],{windowsHide:true,stdio:"ignore"});
let ws;
try{
  let cdp;
  for(let n=0;n<150;n++){try{cdp=Number((await fs.readFile(path.join(profile,"DevToolsActivePort"),"utf8")).split("\n")[0]);if(cdp)break;}catch{} await sleep(100)}
  assert(cdp,"Chrome CDP not ready");
  const targets=await (await fetch("http://127.0.0.1:"+cdp+"/json")).json();
  const page=targets.find(t=>t.type==="page");
  ws=new WebSocket(page.webSocketDebuggerUrl);let seq=0;const pending=new Map(),runtimeErrors=[];
  await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject});
  ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id&&pending.has(m.id)){const {resolve,reject}=pending.get(m.id);pending.delete(m.id);m.error?reject(Error(m.error.message)):resolve(m.result)}if(m.method==="Runtime.exceptionThrown")runtimeErrors.push(m.params.exceptionDetails.text+" "+(m.params.exceptionDetails.exception?.description||""))};
  const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}))});
  const ev=async expression=>{const r=await call("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(r.result.description||r.exceptionDetails.text);return r.result.value};
  const visible="e=>e.getClientRects().length>0";
  const sel=(tag,t)=>`Array.from(document.querySelectorAll(${JSON.stringify(tag)})).find(e=>e.getClientRects().length&&e.innerText.trim()===${JSON.stringify(t)})`;
  const btn=t=>sel("button",t);
  const summary=t=>sel("summary",t);
  const label=(t,tag)=>`Array.from(document.querySelectorAll('label')).find(e=>e.getClientRects().length&&e.innerText.trim().startsWith(${JSON.stringify(t)}))?.querySelector(${JSON.stringify(tag)})`;
  const contains=t=>`document.body.innerText.includes(${JSON.stringify(t)})`;
  const available=e=>`!!(${e})&&!(${e}).disabled`;
  async function waitFor(expr,desc){for(let n=0;n<100;n++){if(await ev(expr))return;await sleep(120)}throw Error(desc+" timeout: "+(await ev("document.body.innerText")).slice(0,1800))}
  async function click(e,desc=e){await waitFor(available(e),desc);await ev(`(()=>{const el=${e};el.scrollIntoView({block:'center'});el.click()})()`);}
  async function fill(e,v){await waitFor(available(e),"field "+e);await ev(`(()=>{const el=${e};const p=el.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:el.tagName==='SELECT'?HTMLSelectElement.prototype:HTMLInputElement.prototype;Object.getOwnPropertyDescriptor(p,'value').set.call(el,${JSON.stringify(v)});el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}));})()`);}
  async function check(e){await waitFor(available(e),"checkbox");if(!await ev(`(${e}).checked`))await click(e);}
  async function open(t){await click(summary(t));}
  async function ensureOpen(t){const e=summary(t);await waitFor(available(e),t);if(!await ev(`(${e}).parentElement.open`))await click(e);}
  async function go(view=""){await call("Page.navigate",{url:`http://127.0.0.1:${port}/${view?"?view="+view:""}`});await waitFor("!!document.querySelector('.app')&&document.body.innerText.includes('遥控器')","app loads");}
  const last=a=>requests.findLast(r=>r.action===a)?.body;
  async function screenshot(name,width=1100,height=920){
    if(!process.env.PHONEFLOW_UI_AUDIT)return;
    await call("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:false});
    await ev("window.scrollTo(0,0);document.querySelectorAll('main,.library,.reader').forEach(e=>e.scrollTop=0)");await sleep(250);
    const r=await call("Page.captureScreenshot",{format:"png",captureBeyondViewport:false});
    const dest=path.resolve(out,process.env.PHONEFLOW_UI_AUDIT);
    await fs.mkdir(dest,{recursive:true});await fs.writeFile(path.join(dest,name+".png"),Buffer.from(r.data,"base64"));
    await call("Emulation.clearDeviceMetricsOverride");
  }
  await call("Runtime.enable");await call("Page.enable");
  await call("Page.bringToFront");
  await call("Emulation.setFocusEmulationEnabled",{enabled:true});
  await call("Emulation.setEmulatedMedia",{features:[{name:"prefers-reduced-motion",value:"no-preference"}]});
  await go();await waitFor("document.querySelectorAll('.remote-device-option').length===2","two phones");
  assert.equal(await ev("document.querySelectorAll('.simple-app:disabled').length"),3);
  await screenshot("01-home-no-device");
  await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");
  await screenshot("02-home-selected",390,844);
  await waitFor("document.documentElement.dataset.theme==='dark'","default Spectrum theme");
  await waitFor("Array.from(document.querySelectorAll('.app-glass')).every(i=>i.complete&&i.naturalWidth>0)","three original icons decode");
  assert.equal(await ev("document.querySelectorAll('.app-glass').length"),3);
  const art=await ev("getComputedStyle(document.querySelector('.chip-plate')).backgroundImage");
  assert.match(art,/circuit\/chip.webp/);
  await screenshot("02a-spectrum-desktop",1280,900);
  await click("document.querySelector('.motion-toggle')");
  await waitFor("document.documentElement.dataset.motion==='paused'&&document.querySelector('.hero-atmosphere').dataset.motion==='off'","motion pause");
  assert.equal(await ev("getComputedStyle(document.querySelector('.chip-flux')).animationName"),"none");
  await click("document.querySelector('.motion-toggle')");
  await waitFor("document.documentElement.dataset.motion==='auto'&&document.querySelector('.hero-atmosphere').dataset.motion===(document.hidden?'off':'on')","motion resumes only when the actual tab is visible");
  if(!await ev("document.hidden"))assert.match(await ev("getComputedStyle(document.querySelector('.chip-flux')).animationName"),/chip-radiate/);
  // CI headless tab visibility can differ. Exercise both visibility transitions
  // on the app's real event handler without assuming the runner exposes a foreground window.
  await ev("Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});document.dispatchEvent(new Event('visibilitychange'))");
  await waitFor("document.querySelector('.hero-atmosphere').dataset.motion==='off'","hidden tab pauses motion");
  await ev("Object.defineProperty(document,'hidden',{configurable:true,get:()=>false});document.dispatchEvent(new Event('visibilitychange'))");
  await waitFor("document.querySelector('.hero-atmosphere').dataset.motion==='on'","visible tab resumes motion");
  await call("Emulation.setEmulatedMedia",{features:[{name:"prefers-reduced-motion",value:"reduce"}]});
  await waitFor("document.querySelector('.hero-atmosphere').dataset.motion==='off'","reduced motion overrides user play");
  await call("Emulation.setEmulatedMedia",{features:[{name:"prefers-reduced-motion",value:"no-preference"}]});
  await waitFor("document.querySelector('.hero-atmosphere').dataset.motion==='on'","normal motion returns");
  await click("document.querySelector('.motion-toggle')");
  await waitFor("document.documentElement.dataset.motion==='paused'&&JSON.parse(localStorage.getItem('phoneflow.appearance')).paused===true","explicit paused preference stored");
  await click("document.querySelector('.motion-toggle')");
  await waitFor("document.documentElement.dataset.motion==='auto'&&JSON.parse(localStorage.getItem('phoneflow.appearance')).paused===false","explicit play preference stored");
  await ev("delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))");
  await waitFor("document.querySelector('.hero-atmosphere').dataset.motion===(document.hidden?'off':'on')","restore real tab visibility");
  await click("document.querySelector('.theme-toggle')");
  await waitFor("document.documentElement.dataset.theme==='light'","daylight theme");
  await screenshot("02b-spectrum-light",1280,900);
  await screenshot("02c-spectrum-light-mobile",390,844);
  await click("document.querySelector('.theme-toggle')");
  await waitFor("document.documentElement.dataset.theme==='dark'","back to Spectrum");
  for(const width of [320,390,768,1280]){
    await call("Emulation.setDeviceMetricsOverride",{width,height:880,deviceScaleFactor:1,mobile:false});
    await sleep(120);
    assert(await ev("document.documentElement.scrollWidth<=innerWidth+1"),"no viewport overflow "+width);
    assert(await ev(`Array.from(document.querySelectorAll('.remote-device-row')).every(row=>{
      const boxes=sel=>row.querySelector(sel).getBoundingClientRect();
      const i=boxes('input'),b=boxes('.device-unlock-save'),d=boxes('.remote-device-option'),r=row.getBoundingClientRect();
      return Math.abs(i.top-b.top)<2&&Math.abs(i.height-b.height)<2&&i.right<=b.left+1&&b.right<=r.right+1&&i.width>=75
        &&(${width}>600?i.left>=d.right-1:i.top>=d.bottom-1);
    })`),"credential layout and row containment "+width);
    assert.equal(await ev("document.querySelectorAll('.simple-app:not(:disabled)').length"),3);
  }
  await call("Emulation.clearDeviceMetricsOverride");
  record("原版芯片及玻璃图标、深浅主题、暂停恢复、四种宽度保留操作入口");

  // The shared PhoneFlow lease is not a local job; no stop/detail control
  // exists for it, and switching devices does not transfer the busy state.
  active=[{run_id:"shared-device/A",device:"A",device_label:A.label,title:"其他控制入口占用手机",workflow:"shared_device_lease",status:"running",state:"running",external_lease:"occupied",can_stop:false,detail_available:false}];
  await waitFor(contains("其他控制入口占用手机"),"shared device lock is visible");
  assert.equal(await ev("document.querySelectorAll('.simple-running .actions').length"),0);
  await waitFor("document.querySelector('[aria-label=\"AI 托管\"]').disabled","shared phone cannot enable new service");
  await click("document.querySelector('.simple-app.xhs')");
  await waitFor(contains("其他控制入口占用手机"),"platform remote also shows shared lock");
  assert(await ev(`(${btn("开始搜索")}).disabled`),"search disabled while other entrance owns phone");
  await go();
  await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟乙手机'))");
  await waitFor(contains("空闲 · 等待任务"),"other phone stays available");
  await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");
  await waitFor(contains("其他控制入口占用手机"),"switch back retains exact external lock");
  active=[{...active[0],title:"手机占用状态暂不可确认",external_lease:"unknown"}];
  await waitFor(contains("手机占用状态暂不可确认"),"uncertain lock never shown as idle");
  active=[];
  await waitFor(contains("空闲 · 等待任务"),"actual lease release clears shared lock");
  await waitFor("!document.querySelector('[aria-label=\"AI 托管\"]').disabled","service control available after actual release");
  record("共享物理租约占用、未知状态、独立手机及释放后恢复");

  await click("document.querySelector('.simple-app.xhs')");
  await click(btn("处理私信"));await waitFor(contains("本机已授权 3 人"),"A private list");await screenshot("03-xhs-private",390,844);
  await open("联系人设置");
  await fill(label("联系人昵称","input"),"新模拟联系人");
  await check(label("测试回复加","input"));
  await click(btn("绑定并授权回复"));
  await waitFor(contains("合成绑定失败，可重试"),"bind error visible");
  await click(btn("绑定并授权回复"));await waitFor(contains("新模拟联系人"),"bind success");
  assert.deepEqual(last("social-private-bind"),{device:"A",platform:"xhs",name:"新模拟联系人",test:true,authorized:true});
  record("联系人绑定、错误重试、设备与平台参数");
  bindLock=true;
  await fill(label("联系人昵称","input"),"锁屏模拟联系人");await click(btn("绑定并授权回复"));
  await waitFor("!!document.querySelector('dialog[open]')","bind lock challenge");
  assert.equal(await ev(`(${label("联系人昵称","input")}).value`),"锁屏模拟联系人");
  phones=phones.map(p=>p.alias==="A"?{...p,status:"ready"}:p);
  await click("Array.from(document.querySelectorAll('dialog button')).find(e=>['我已解锁，继续','继续任务'].includes(e.innerText.trim()))","unlock continues the same task");await waitFor(contains("锁屏模拟联系人"),"deferred bind returns");
  await waitFor(`(${label("联系人昵称","input")}).value===""`,"binding form clears after actual result");
  record("解锁后原请求继续、无遗漏快速任务状态");

  const row=(name,button)=>`Array.from(document.querySelectorAll('.social-private-panel .section-head')).find(e=>e.innerText.includes(${JSON.stringify(name)}))?.querySelector(${JSON.stringify("button")}) && Array.from(Array.from(document.querySelectorAll('.social-private-panel .section-head')).find(e=>e.innerText.includes(${JSON.stringify(name)})).querySelectorAll('button')).find(e=>e.innerText.trim()===${JSON.stringify(button)})`;
  await click(row("模拟普通联系人","人工接管"));await waitFor(contains("人工接管中"),"hold");
  assert.equal(last("social-private-hold").held,true);
  await click(row("模拟普通联系人","恢复处理"));await waitFor(available(row("模拟普通联系人","人工接管")),"resume");
  await click(row("新模拟联系人","撤销授权"));
  await waitFor("!document.body.innerText.includes('新模拟联系人')","revoked");
  record("人工接管、恢复、撤销授权");
  await click(row("模拟未知回执","人工核对本轮"));await click(btn("确认不补发"));
  await waitFor(contains("已人工核对 · 不补发"),"unknown closed");
  assert.equal(last("social-private-resolve").request_id,"req2");
  await click(row("模拟图片联系人","看图拟稿"));await waitFor(contains("合成图片草稿"),"image preview");
  await open("补充已核对附件内容（可选）");await fill(label("第 1 条","textarea"),"模拟转写文字");
  await check(label("我已核对填写","input"));await click(btn("根据已核对内容拟稿"));
  await waitFor(contains("合成人工材料草稿"),"manual attachment preview");
  assert.deepEqual(last("social-private-preview").supplied,[{number:1,kind:"voice",source:"manual_transcript",text:"模拟转写文字",confirmed:true}]);
  await ensureOpen("识别本地音轨");assert(!await ev(available(btn("AI 理解音轨"))));
  await ev(`(()=>{const f=document.querySelector('.social-private-panel input[type=file]');const transfer=new DataTransfer();transfer.items.add(new File([new Uint8Array([1,2,3])],'fixture.wav',{type:'audio/wav'}));f.files=transfer.files;f.dispatchEvent(new Event('change',{bubbles:true}));})()`);
  assert(!await ev(available(btn("AI 理解音轨"))));await check(label("我确认文件来自此消息附件","input"));await click(btn("AI 理解音轨"));
  await waitFor(contains("原生媒体理解 · 待核对：合成机器转写"),"local audio result");
  await click(btn("依据媒体理解 AI 拟稿（不发送）"));await waitFor(contains("合成本地语音草稿"),"machine draft");
  assert.equal(last("social-private-preview").local_audio_id,"audio1");assert(!('send' in last("social-private-preview")));assert(!('supplied' in last("social-private-preview")));
  audioExpired=true;await click(btn("填入待校对文字"));await waitFor(contains("未取得可用结果"),"expired transcript disappears");assert(!await ev(contains("原生媒体理解 · 待核对：合成机器转写")));
  record("授权本地音轨、原生模型能力与单次同意、独立拟稿不发送、过期结果不可复制");

  assert(await ev(contains("新文字回执待核对（不重发）")));
  await click(row("模拟图片联系人","人工核对新文字"));await click(btn("确认不补发"));
  await waitFor("!document.body.innerText.includes('新文字回执待核对（不重发）')","child receipt manual closure");
  assert.equal(last("social-private-resolve").request_id,"followup-req1");assert(await ev(contains("内容待人工核对")));assert(await ev(contains("新文字已人工核对（不补发）")));
  record("未知回执结案、图片/人工附件拟稿");
  await open("原生评论通知（只读）");await click(btn("查看原生通知"));
  await waitFor(contains("关联已核实的原评论"),"notice result");await open("关联已核实的原评论（可选）");
  for(const [l,v] of [["原作品标题","模拟作品"],["作品作者","模拟作者"],["评论者","模拟评论者"]])await fill(label(l,"input"),v);
  await fill(label("完整评论原文","textarea"),"模拟评论");await check(label("我已打开并核对","input"));
  await click(btn("查找原评论"));await waitFor(contains("已找到模拟原评论"),"link result");
  await click(btn("AI 拟稿（不发送）"));await waitFor(contains("模拟原评论回复草稿"),"linked draft");
  assert.equal(last("social-notification-draft").reviewed,true);
  record("原生通知、关联原评论、只拟稿不发送");
  const oldBatches=requests.filter(r=>r.action==="social-private-once").length;await ev(`(()=>{const el=${btn("回复未读（一次）")};el.click();el.click()})()`);await waitFor(contains("已确认或提交 1 条"),"reply batch");
  assert.equal(requests.filter(r=>r.action==="social-private-once").length,oldBatches+1);
  assert.deepEqual(last("social-private-once"),{device:"A",platform:"xhs",send:true});
  await waitFor(contains("新文字拟稿（未发送）：合成新文字拟稿"),"independent text draft retained with media review");
  assert(await ev(contains("待人工核对 1 项")));
  record("私信运行与完成状态");
  await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟乙手机'))");
  await click(btn("返回遥控器"));await click("document.querySelector('.simple-app.douyin')");await click(btn("处理私信"));
  await waitFor(contains("本机已授权 1 人"),"B private list");await open("联系人设置");
  assert(await ev(contains("乙机独立联系人")));assert(!await ev(contains("模拟图片联系人")));
  record("跨设备、跨平台切换私信");
  await click(btn("开始搜索"));await waitFor("!!document.querySelector('dialog[open]')","search form");
  await fill("document.querySelector('dialog input[type=text]')","模拟搜索");
  await open("调整搜索范围");
  await waitFor("document.querySelectorAll('dialog input[type=number]').length>0","advanced numeric fields");
  await click("Array.from(document.querySelectorAll('dialog button')).find(e=>e.innerText.trim()==='开始搜索')");
  await waitFor("!document.querySelector('dialog[open]')","search submission");
  assert.equal(last("start").device,"B");assert.equal(last("start").params.keyword,"模拟搜索");assert.equal(last("start").preset,"douyin_review");
  record("搜索表单、范围展开、继承乙手机及提交");
  await go("xhs");await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");
  await open("高级菜单");await open("手动核对评论（可选）");
  await waitFor("Array.from(document.querySelectorAll('select option')).some(e=>e.value==='x1')","stored source report");
  await fill(label("选择最近已保存的搜索","select"),"x1");await waitFor(contains("模拟原评论"),"public comment loaded");
  publicEntry={...publicEntry,submission_available:false};
  await click(btn("查看并回复"));await waitFor(contains("原回复位置尚未确认"),"read-only comment status");
  await click("Array.from(document.querySelectorAll('dialog button')).find(e=>e.innerText.trim()==='AI 拟稿')");
  await waitFor(contains("AI 已拟稿"),"read-only local draft");
  await click("Array.from(document.querySelectorAll('dialog button')).find(e=>e.innerText.trim()==='保存草稿')");
  await waitFor(contains("已存在此电脑"),"read-only draft stored");
  assert(await ev("Array.from(document.querySelectorAll('dialog button')).find(e=>e.innerText.trim()==='公开回复这条评论').disabled"));
  const readonlySends=requests.filter(r=>r.action==="public-send").length;
  await ev("Array.from(document.querySelectorAll('dialog button')).find(e=>e.innerText.trim()==='公开回复这条评论').click()");
  assert.equal(requests.filter(r=>r.action==="public-send").length,readonlySends);
  await click("document.querySelector('dialog button[aria-label=\"关闭\"]')");
  await waitFor("!document.querySelector('dialog[open]')","read-only close");
  publicEntry={...publicEntry,submission_available:true,text:"",state:"draft"};
  record("仅只读评论保留AI草稿而无公开提交");
  await ensureOpen("高级菜单");await ensureOpen("手动核对评论（可选）");
  await waitFor("Array.from(document.querySelectorAll('select option')).some(e=>e.value==='x1')","stored source report after closing draft");
  await fill(label("选择最近已保存的搜索","select"),"x1");await waitFor(contains("模拟原评论"),"public comment reloaded");
  await click(btn("查看并回复"));await waitFor("!!document.querySelector('dialog[open]')","public interaction modal");
  await click("Array.from(document.querySelectorAll('dialog button')).find(e=>e.innerText.trim()==='AI 拟稿')");
  await waitFor(contains("AI 已拟稿"),"public draft");
  await click("Array.from(document.querySelectorAll('dialog button')).find(e=>e.innerText.trim()==='保存草稿')");
  await waitFor(contains("已存在此电脑"),"public draft stored");
  const beforePublic=requests.filter(r=>r.action==="public-send").length;
  await ev("(()=>{const el=Array.from(document.querySelectorAll('dialog button')).find(e=>e.innerText.trim()==='公开回复这条评论');el.click();el.click()})()");
  await waitFor(contains("提交结果不确定"),"uncertain public receipt");
  assert.equal(requests.filter(r=>r.action==="public-send").length,beforePublic+1);
  assert.equal(last("public-send").device,"A");assert.equal(last("public-send").comment_id,"comment-1");
  assert(await ev("Array.from(document.querySelectorAll('dialog button')).find(e=>e.innerText.trim()==='公开回复这条评论').disabled"));
  record("公开评论拟稿、保存、提交结果未知禁止重发");
  await go("wechat");await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");
  const aPin=`document.querySelector('input[aria-label="模拟甲手机锁屏密码（可选）"]')`,bPin=`document.querySelector('input[aria-label="模拟乙手机锁屏密码（可选）"]')`;
  await fill(aPin,"912345");await click(`document.querySelector('button[aria-label="保存模拟甲手机锁屏密码"]')`);
  await waitFor(`!!document.querySelector('button[aria-label="清除模拟甲手机锁屏密码"]')`,"甲手机已保存");
  assert.equal(last("device-unlock").device,"A");assert.equal(await ev(aPin+".value"),"");
  assert(!await ev(contains("已设置自动解锁")));
  assert(await ev("Array.from(document.querySelectorAll('.remote-device-row')).every(row=>{const i=row.querySelector('input').getBoundingClientRect(),b=row.querySelector('.device-unlock-save').getBoundingClientRect();return Math.abs(i.top-b.top)<2&&Math.abs(i.height-b.height)<2})"));

  assert.equal(await ev(bPin+".value"),"");
  assert(!await ev(`!!document.querySelector('button[aria-label="清除模拟乙手机锁屏密码"]')`));
  await click(`document.querySelector('button[aria-label="清除模拟甲手机锁屏密码"]')`);
  await waitFor(`!document.querySelector('button[aria-label="清除模拟甲手机锁屏密码"]')`,"清除甲手机密码");
  record("锁屏密码紧邻手机选择、保存后清空输入、双机隔离与清除");

  await waitFor("!!document.querySelector('.wx-scope-add')","WeChat authorization");
  await click("document.querySelector('.wx-scope-add')");
  await fill("document.querySelector('input[aria-label=授权微信姓名]')","新增测试好友");
  await click(btn("添加"));await waitFor("document.querySelectorAll('.wx-scope-cards .wx-scope-contact').length===2","two independent authorization cards");
  assert.deepEqual(last("wechat-service"),{device:"A",op:"scope-add",name:"新增测试好友"});
  await click(`document.querySelector('button[aria-label="删除授权 新增测试好友"]')`);
  await waitFor("document.querySelectorAll('.wx-scope-contact').length===1","remove one authorization");
  assert.deepEqual(last("wechat-service"),{device:"A",op:"scope-remove",name:"新增测试好友"});
  assert(!await ev(contains("每分钟检查一次"))&&!await ev(contains("独立 API 模型可由程序直接调用")));
  record("客服主页新增、删除独立授权卡片与精简文案");
  assert(!await ev(contains("扫描未读"))&&!await ev(contains("保存草稿")));
  await click(btn("管理 AI 托管"));await waitFor("!!document.querySelector('.mobile-service-card .wx-service-switch')","single mobile service switch");
  const service="document.querySelector('.mobile-service-card .wx-service-switch')";
  await waitFor(available(service),"ready unified service");
  assert.equal(await ev("document.querySelectorAll('.wx-service-switch').length"),1);
  await click("Array.from(document.querySelectorAll('.mobile-service-option button')).find(e=>e.innerText.includes('小红书'))");
  await click(service);await waitFor(service+".getAttribute('aria-checked')==='true'","mobile service active");
  assert.deepEqual(last("mobile-service"),{device:"A",enabled:true,platforms:["wechat","douyin"]});
  serviceOwner.set("A","observe");await waitFor(contains("短暂停顿 · 正在观察"),"single unexpected touch");
  serviceOwner.set("A","human");await waitFor(contains("人工使用 · 已暂停"),"human priority");
  assert.equal(await ev(service+".getAttribute('aria-checked')"),"true");
  serviceOwner.set("A","clear");await waitFor(contains("等待新消息"),"automatic resume state");
  await go("wechat");await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");await waitFor(contains("模拟 AI 回复"),"WeChat native ledger visible from unified plan");
  assert(await ev(contains("由首页 AI 托管管理")));
  assert.equal(await ev("document.querySelectorAll('.wx-service-switch').length"),0);
  await screenshot("09-wechat-auto",390,844);
  record("统一三平台开关、人工让权、短暂观察、微信读发记录");
  await go("home");await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");await waitFor(service+".getAttribute('aria-checked')==='true'","same service plan");
  await click(service);await waitFor(service+".getAttribute('aria-checked')==='false'","one click stop");
  assert.deepEqual(last("mobile-service"),{device:"A",enabled:false});
  record("统一托管同一开关启停、平台选择和独立设备");
  await go("wechat-manual");await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");await waitFor(contains("填写要处理的联系人"),"wx scope");
  await fill(label("填写要处理的联系人","textarea"),"模拟微信好友");await click(btn("保存联系人"));
  await click(btn("扫描未读"));await waitFor(contains("模拟微信好友"),"wx scanned");
  await click(btn("查看"));await waitFor(contains("聊天原话"),"wx content");
  await click(btn("AI 拟稿"));await waitFor(contains("AI 已拟稿"),"wx draft");
  const oldSaves=requests.filter(r=>r.action==="wechat-draft").length;
  await ev(`(()=>{const el=${btn("保存草稿")};el.click();el.click()})()`);await waitFor(contains("已保存，未发送"),"wx saved");
  assert.equal(requests.filter(r=>r.action==="wechat-draft").length,oldSaves+1);
  await click(btn("发送给 模拟微信好友"));await waitFor("("+contains("已处理")+"||"+contains("已提交")+")","mock wx submitted");
  assert.equal(last("wechat-send").device,"A");assert.equal(last("wechat-send").text,"模拟微信拟稿");
  record("微信联系人、扫描、上下文、AI拟稿、保存和模拟提交");
  await go("settings");assert(!await ev("!!document.querySelector('.device-unlock-inline')"));await screenshot("04-settings",390,844);await open("设备详情与保活");await waitFor(contains("无线调试保活"),"keepalive web");
  const keep="document.querySelector('.keepalive-panel button[role=switch]')";
  await click(keep);await waitFor(contains("后台运行中"),"keepalive enabled");assert.deepEqual(last("keepalive"),{device:"A",enabled:true});
  await click(keep);await waitFor(contains("已关闭"),"keepalive disabled");
  record("独立设备保活开关、状态回读");
  await click("Array.from(document.querySelectorAll('button.setting-link')).find(e=>e.innerText.includes('AI 设置'))");
  await waitFor(contains("手机 AI 设置"),"unified settings");await screenshot("05-ai-settings",390,844);
  assert(await ev("document.querySelector('main h1')?.innerText==='AI 设置'"));
  assert(!await ev(contains("待我处理")));
  const fieldValue=t=>"("+label(t,"select")+")?.value";
  await fill(label("配置哪台手机","select"),"B");
  await waitFor(fieldValue("当前人设")+'==="乙人设"',"B persona");
  await screenshot("05b-device-b",390,844);
  await fill(label("共用业务资料","select"),"业务乙");
  await fill(label("配置哪台手机","select"),"A");
  await waitFor(contains("有未保存的修改"),"dirty switch confirmation");
  await click(btn("继续编辑"));
  assert.equal(await ev(fieldValue("配置哪台手机")),"B");
  assert.equal(await ev(fieldValue("共用业务资料")),"业务乙");
  await click(btn("业务资料"));await waitFor(contains("请先保存或放弃当前修改"),"dirty tab protected");
  await click("document.querySelector('nav[aria-label=主导航] button')");
  assert(await ev("document.querySelector('main h1')?.innerText==='AI 设置'"));
  const beforeBind=requests.filter(r=>r.action==="ai-settings"&&r.body.op==="bind").length;
  await ev("(()=>{const el="+btn("保存本机 AI 设置")+";el.click();el.click()})()");
  await waitFor(contains("已保存，三个平台共用本机设置"),"binding saved");await screenshot("06-ai-saved",390,844);
  assert.equal(requests.filter(r=>r.action==="ai-settings"&&r.body.op==="bind").length,beforeBind+1);
  assert.equal(last("ai-settings").device,"B");assert.equal(last("ai-settings").knowledge_scope,"业务乙");
  assert.equal(aiBindings.A.knowledge_scope,null);assert.equal(aiBindings.B.profile_name,"乙人设");
  record("统一人设与资料绑定：保护未保存修改、双击仅提交一次、双设备独立");
  aiReadDelay=true;await fill(label("配置哪台手机","select"),"A");await fill(label("配置哪台手机","select"),"B");
  await waitFor(fieldValue("当前人设")+'==="乙人设"',"B response");await sleep(750);
  assert.equal(await ev(fieldValue("当前人设")),"乙人设");aiReadDelay=false;
  aiFail=true;await fill(label("共用业务资料","select"),"业务甲");await click(btn("保存本机 AI 设置"));
  await waitFor(contains("模拟版本冲突"),"stale conflict visible");
  assert(await ev("("+btn("保存本机 AI 设置")+").disabled"));
  assert.equal(await ev(fieldValue("共用业务资料")),"业务甲");assert.equal(aiBindings.B.knowledge_scope,"业务乙");
  await screenshot("07-stale-conflict",390,844);
  await click(btn("放弃修改并重新读取"));await waitFor(fieldValue("共用业务资料")+'==="业务乙"',"restore saved truth");
  record("延迟读回不串机、版本冲突留存修改、重新读取原设置");
  await open("管理人设库");
  assert(await ev("Array.from(document.querySelectorAll('.ai-profile-row')).find(e=>e.innerText.includes('乙人设')).querySelector('.danger').disabled"));
  await click(btn("新建人设"));await fill(label("人设名称","input"),"审计新人设");
  await fill(label("说话风格","textarea"),"精简");await fill(label("不要说的内容","textarea"),"不主动推销");await click(btn("保存人设"));await waitFor(contains("人设已保存，可在上方选择并绑定"),"new profile staged");
  assert.equal(aiBindings.B.profile_name,"乙人设");await click(btn("放弃修改"));
  const deleteBtn="Array.from(document.querySelectorAll('.ai-profile-row')).find(e=>e.textContent.includes('审计新人设'))?.querySelector('.danger')";
  await click(deleteBtn);await waitFor(contains("确定删除「审计新人设」"),"delete confirm");
  await click(btn("取消"));assert(aiProfiles.some(p=>p.name==="审计新人设"));
  await click(deleteBtn);await click(btn("确认删除"));await waitFor(contains("人设已删除"),"delete success");
  assert(!aiProfiles.some(p=>p.name==="审计新人设"));
  record("人设新建只入库不自动生效、已绑定不能删除、撤销及确认删除");
  phones=phones.map(p=>p.alias==="B"?{...p,status:"offline"}:p);
  await waitFor(contains("当前手机未连接，只能查看已保存设置"),"offline selected B");
  assert(await ev("("+label("当前人设","select")+").disabled"));await screenshot("08-offline",390,844);
  phones=phones.map(p=>p.alias==="B"?{...p,status:"ready"}:p);
  await waitFor("!document.body.innerText.includes('当前手机未连接，只能查看已保存设置')","B reconnect UI");
  record("选中乙机掉线保留只读，不切换甲机，恢复后仍是乙机");
  plans.push({id:"unified-history",name:"手机 AI 托管",kind:"mobile_agent",service_plan:true,platforms:["wechat","douyin"],device:"A",interval_seconds:60,max_runs:100,window_start:0,window_end:1440,state:"cancelled",enabled:false,runs:1,recent:[],auto:{mode:"social_dynamic",targets:["synthetic target"],policy:"test",max_sends:20},send_status:{submitted:1}});
  await click(btn("模型与计划"));await waitFor(contains("模型连接"),"model settings");
  await waitFor(contains("托管平台：微信、抖音"),"unified plan history safely rendered");
  assert(!await ev(contains("synthetic target")));record("统一计划高级菜单兼容，不暴露内部目标编号");
  await click(btn("设置模型"));await fill(label("决策方式","select"),"openai");
  await fill(label("服务商 API 地址","input"),"http://127.0.0.1:12345/v1");await fill(label("模型名称","input"),"mock-external");
  const beforeProbe=requests.filter(r=>r.action==="model-probe").length;await ev(`(()=>{const el=${btn("测试连接（1次）")};el.click();el.click()})()`);await waitFor(contains("模拟接口超时"),"probe error");
  assert.equal(requests.filter(r=>r.action==="model-probe").length,beforeProbe+1);
  await click(btn("测试连接（1次）"));await waitFor(contains("模拟连接成功"),"probe success");
  await check(label("明确允许将已授权","input"));
  await click(btn("保存模型设置"));await waitFor(contains("已配置：mock-external"),"model saved");
  assert.equal(last("plans").configuration.allow_social_private,true);
  assert.equal(last("plans").configuration.allow_private,false);
  record("模型设置、模拟探针失败/重试、独立权限和保存");
  await click(btn("设置模型"));await fill(label("模型名称","input"),"mock-changed");
  assert.equal(await ev(`(${label("明确允许将已授权","input")}).checked`),false);await click(btn("关闭设置"));
  await click(btn("新建计划"));await fill(label("处理内容","select"),"wechat");await fill(label("选择已配置客服范围","select"),"A");
  const beforePlans=requests.filter(r=>r.action==="plans"&&r.body.op==="create-wechat").length;
  await ev(`(()=>{const el=${btn("创建暂停的计划")};el.click();el.click()})()`);
  await waitFor(contains("模拟微信计划"),"paused plan saved");assert.equal(requests.filter(r=>r.action==="plans"&&r.body.op==="create-wechat").length,beforePlans+1);
  assert.equal(last("plans").device,"A");assert.equal(last("plans").auto,undefined);assert(await ev(contains("已暂停")));
  await click(btn("取消计划（保留历史）"));await waitFor("Array.from(document.querySelectorAll('article.knowledge-detail')).some(e=>e.innerText.includes('模拟微信计划')&&e.innerText.includes('已取消'))","plan cancelled");
  record("修改模型撤销原许可、仅拟稿暂停计划、防止重复创建、取消保留历史");
  await click(btn("新建计划"));await fill(label("处理内容","select"),"xhs");
  await fill(label("让 AI 在小红书","textarea"),"风景");
  await click(btn("保存小红书找帖计划"));await waitFor(contains("模拟公开找帖"),"public plan");
  assert.equal(last("plans").device,"B");assert.equal(last("plans").app,"xhs");assert.equal(last("plans").auto,undefined);
  await click(btn("确认启用找帖计划"));await waitFor(contains("等待下一轮"),"plan waiting");
  assert.equal(last("plans").authorize_auto,false);
  await click(btn("暂停计划"));await waitFor(contains("确认启用找帖计划"),"plan paused");
  record("小红书公开计划独立保存、按所选手机启用和暂停，未开启发送");
  await click(btn("新建目标任务"));
  const goalForm="Array.from(document.querySelectorAll('.knowledge-form')).find(e=>e.innerText.includes('告诉 AI 要做什么')&&e.querySelector('textarea'))";
  await waitFor(`Array.from((${goalForm}).querySelector('select').options).some(o=>o.value==='B')`,"goal devices loaded");
  await fill(`(${goalForm}).querySelector('select')`,"B");
  assert.equal(await ev(`(${goalForm}).querySelector('select').value`),"B");
  const xhsGoal=`Array.from((${goalForm}).querySelectorAll('label')).find(e=>e.innerText.trim()==='小红书').querySelector('input')`;
  await check(xhsGoal);assert(await ev(`(${xhsGoal}).checked`));
  const codexGoal=`Array.from((${goalForm}).querySelectorAll('label')).find(e=>e.innerText.includes('让本机 Codex'))?.querySelector('input')`;
  const wxGoal=`Array.from((${goalForm}).querySelectorAll('label')).find(e=>e.innerText.trim()==='微信').querySelector('input')`;
  assert.equal(await ev(`(${codexGoal}).checked`),false);
  await check(codexGoal);await check(wxGoal);
  assert.equal(await ev(`!!(${codexGoal})`),false);
  await click(wxGoal);assert.equal(await ev(`(${codexGoal}).checked`),false);
  await check(codexGoal);await fill(`(${goalForm}).querySelector('select')`,"A");await check(xhsGoal);
  assert.equal(await ev(`!!(${codexGoal})`),false);
  await fill(`(${goalForm}).querySelector('select')`,"B");await check(xhsGoal);
  assert.equal(await ev(`(${codexGoal}).checked`),false);
  record("本机 Codex 仅对 ESP32 社交目标可选，切换手机或加入微信会撤销原选择");
  await fill(`(${goalForm}).querySelector('textarea')`,"查看小红书授权会话");assert.equal(await ev(`(${goalForm}).querySelector('textarea').value`),"查看小红书授权会话");
  await click(btn("保存待启用目标"));await waitFor(contains("查看小红书授权会话"),"goal persisted paused");
  assert.deepEqual(last("plans"),{op:"create-mobile-goal",device:"B",platforms:["xhs"],goal:"查看小红书授权会话"});
  assert(await ev("Array.from(document.querySelectorAll('article.knowledge-detail')).some(e=>e.innerText.includes('查看小红书授权会话')&&e.innerText.includes('已暂停'))"));
  assert(await ev("Array.from(document.querySelectorAll('article.knowledge-detail')).find(e=>e.innerText.includes('查看小红书授权会话')).querySelector('button.primary').disabled"));
  assert(await ev("Array.from(document.querySelectorAll('article.knowledge-detail')).find(e=>e.innerText.includes('查看小红书授权会话')).innerText.includes('小红书 · 未检查')"));
  plans=plans.map(p=>p.id==="goal1"?{...p,state:"expired",goal_steps:[{platform:"xhs",coverage:"limited",processed:1,drafted:1,review:0,parked:1}],last:{status:"partial",reason:"有限范围",used_calls:2,used_items:1}}:p);
  await waitFor("Array.from(document.querySelectorAll('article.knowledge-detail')).find(e=>e.innerText.includes('查看小红书授权会话')).innerText.includes('小红书 · 有限范围')","durable goal receipt reflected");

  await screenshot("m53-goal-card",390,844);
  record("一次性自然语言目标只在高级菜单创建，选机选平台并保存暂停无发送权限");

  await click(btn("业务资料"));await click(btn("导入资料"));
  await fill(label("资料名称","input"),"模拟资料");
  await fill(label("或粘贴已掌握的业务说明","textarea"),"合成文字");
  await click(btn("导入待确认"));await waitFor(contains("已导入，确认后才会用于 AI"),"knowledge staged");
  await click(btn("确认启用"));await waitFor(contains("该版本已启用"),"knowledge confirmed");
  await click(btn("停用该资料"));await waitFor(contains("该资料已停用"),"knowledge withdrawn");
  record("业务资料导入、确认、停用");
  await go("boards");await waitFor(contains("模拟芯片"),"boards load");await waitFor(contains("旧按键绑定，请重新保存"),"legacy binding not ready");
  await click(btn("改按键任务"));await fill(label("按键名称","input"),"模拟双机按键");
  await fill(label("控制模式","select"),"multi");await check(label("模拟乙手机","input"));
  await click(btn("保存设置"));await waitFor(contains("模拟双机按键"),"board saved");
  assert.deepEqual(last("board-save").routing,{mode:"multi",targets:["A","B"]});
  assert.equal(Object.hasOwn(last("board-save"),"requires_rebind"),false);await waitFor(`!document.body.innerText.includes('旧按键绑定，请重新保存')`,"saved current binding no obsolete warning");
  await click(btn("改按键任务"));await fill(label("按键名称","input"),"不会保存");await click(btn("取消"));assert.equal(board.title,"模拟双机按键");
  record("按键一芯多机设置、双手机范围、取消编辑");
  await go("douyin");await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟乙手机'))");
  await click(btn("开始搜索"));await fill("document.querySelector('dialog input[type=text]')","模拟模板搜索");
  await open("调整搜索范围");await click(btn("存为常用任务"));await fill(label("常用任务名称","input"),"模拟常用任务");
  await click(btn("保存常用任务"));await waitFor("!document.querySelector('dialog[open]')","template saved");
  assert.equal(last("save").params.keyword,"模拟模板搜索");
  await go("templates");await waitFor(contains("模拟常用任务"),"template list");
  await click(btn("已优先显示"));await waitFor(available(btn("首页优先")),"unpinned");assert.equal(last("save").pinned,false);
  await click(btn("首页优先"));await waitFor(contains("已优先显示"),"pinned");assert.equal(last("save").pinned,true);
  await click(btn("移除"));await click(btn("移除这项设置"));await waitFor(contains("还没有常用任务"),"template removed");assert.equal(last("delete").id,"templ1");
  record("常用任务创建、首页优先、移除及真实表单参数");
  await go("catalog");await waitFor(contains("只看视频"),"catalog load");
  await go("tasks");await waitFor(contains("模拟小红书纪录"),"history rows");
  await fill("document.querySelector('input[type=search]')","模拟抖音纪录");await waitFor("!document.body.innerText.includes('模拟小红书纪录')&&document.body.innerText.includes('模拟抖音纪录')","history filter");
  await click("Array.from(document.querySelectorAll('.simple-result-list button')).find(e=>e.innerText.includes('模拟抖音纪录'))");
  await click("Array.from(document.querySelectorAll('button')).find(e=>['导出 Excel','保存全部结果为表格'].includes(e.innerText.trim()))");
  await waitFor("document.body.innerText.includes('已保存')||document.body.innerText.includes('模拟导出.xlsx')","export result");
  assert.equal(last("export").run_id,"d1");
  record("任务目录、历史记录筛选、打开详情及模拟 Excel 导出");
  reports.push({...reports[0],run_id:"legacy1",title:"模拟旧历史任务",status:"interrupted",state:"interrupted",history_resume_ready:false,reason:"DeviceOffline"});
  await go("tasks");await fill("document.querySelector('input[type=search]')","模拟旧历史任务");await waitFor(contains("模拟旧历史任务"),"legacy record visible");
  await click("Array.from(document.querySelectorAll('.simple-result-list button')).find(e=>e.innerText.includes('模拟旧历史任务'))");
  await waitFor(contains("原任务配置无法核对，请新建读取任务"),"legacy history cannot claim current execution scope");
  assert.equal(await ev("Array.from(document.querySelectorAll('button')).some(e=>e.innerText.includes('接着完成'))"),false);
  await click("Array.from(document.querySelectorAll('button')).find(e=>['导出 Excel','保存全部结果为表格'].includes(e.innerText.trim()))");await waitFor("document.body.innerText.includes('已保存')||document.body.innerText.includes('模拟导出.xlsx')","legacy still exports");
  assert.equal(last("export").run_id,"legacy1");
  record("旧历史缺少输入执行范围时不续跑，已保存原结果仍可导出");
  // The old A component was unmounted while its request was in flight.
  await go("xhs");await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");
  await click(btn("处理私信"));await open("联系人设置");
  await fill(label("联系人昵称","input"),"旧任务延迟测试");
  const lateBind=holdBind=heldResponse();
  await click(btn("绑定并授权回复"));await waitHeld(lateBind);
  await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟乙手机'))");
  await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");
  lateBind.release();await sleep(500);
  assert.equal(await ev("!!document.querySelector('dialog[open]')"),false,"late old A lock response must not reopen unlock dialog");
  assert.equal(last("social-private-bind").device,"A");
  record("A→B→A不接受旧任务延迟解锁响应");

  active=[{run_id:"m56-a",device:"A",workflow:"xhs_note_review",title:"状态竞态甲",status:"running",state:"running",can_stop:true,detail_available:false},{run_id:"m56-b",device:"B",workflow:"douyin_review",title:"状态竞态乙",status:"running",state:"running",can_stop:true,detail_available:false}];
  await go();await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");
  await waitFor(available(btn("停止")),"A running stop");
  const lateStatus=holdStatus=heldResponse();await waitHeld(lateStatus);
  await click(btn("停止"));await waitFor(contains("正在停止"),"A stop acknowledgement");
  assert.deepEqual(last("remote-stop"),{run_id:"m56-a",device:"A"});
  lateStatus.release();await sleep(400);
  assert.equal(await ev(available(btn("停止"))),false,"old GET must not reenable acknowledged stop");
  assert.equal(await ev(`(${btn("正在停止")}).disabled`),true);
  await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟乙手机'))");
  await waitFor(available(btn("停止")),"B remains independent");
  active=[];
  record("停止回执不被旧状态覆盖，乙设备任务不受影响");

  const hardwareWrites=requests.length;
  phones=phones.map(p=>({...p,input_mode:p.alias==="A"?"hardware":"adb_compat",hardware_ready:false,hardware_lab:p.alias==="A"?{scope:"neutral_lab_only",production_ready:false,stages:{relative_pointer:"movement_observed_strict_pending"}}:null,status:"ready"}));
  await go();await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");
  await waitFor(contains("硬件待验证"),"hardware mode pending");
  await open("高级菜单");await open("硬件能力");await waitFor(contains("触摸、中文输入、系统解锁尚未认证"),"hardware capability gate shown");
  await waitFor(contains("实验室样本，不代表这台手机已通过认证"),"lab scope is not device certification");
  await waitFor(contains("相对鼠标：已观察真实移动，严格回执待验证"),"real observation still lacks strict receipt");
  await waitFor("Array.from(document.querySelectorAll('.simple-app')).length===3&&Array.from(document.querySelectorAll('.simple-app')).every(e=>e.disabled)","hardware cannot start tasks");
  await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟乙手机'))");
  await waitFor(contains("ADB 兼容"),"explicit compatible device");
  await waitFor("Array.from(document.querySelectorAll('.simple-app')).length===3&&Array.from(document.querySelectorAll('.simple-app')).every(e=>!e.disabled)","compatible device remains runnable");
  assert.equal(requests.length,hardwareWrites,"mode display and device selection must not submit");
  for(const platform of ["xhs","douyin"]){
    await go(platform);await click("Array.from(document.querySelectorAll('.remote-device-option')).find(e=>e.innerText.includes('模拟甲手机'))");
    await waitFor(contains("硬件输入尚未认证"),"direct platform hardware status");
    assert.equal(await ev(`(${btn("开始搜索")}).disabled`),true);
    await click(btn("查看私信授权"));
    await waitFor(contains("查看或撤销授权"),"local authorization remains accessible");
    await open("联系人设置");await fill(label("联系人昵称","input"),"硬件待认证测试");
    await open(platform==="xhs"?"原生评论通知（只读）":"原生互动通知（只读）");
    for(const title of ["回复未读（一次）","绑定并授权回复","查看原生通知"])
      assert.equal(await ev(`(${btn(title)}).disabled`),true);
    assert.equal(requests.length,hardwareWrites,"direct route and local view must not execute");
    await open("高级菜单");await open("历史记录与导出");
    await waitFor(available(btn("查看历史结果")),"local history remains accessible");
    if(platform==="xhs"){
      await waitFor(available(row("模拟普通联系人","撤销授权")),"local authorization revoke stays available");
    }
  }
  record("直达抖音和小红书：硬件不认证禁止新动作、保留本地私信授权");

  record("硬件待认证禁用任务、选另一台明确兼容设备、零提交");
  assert.deepEqual(unexpected,[],"unexpected API calls");assert.deepEqual(runtimeErrors,[],"runtime exceptions");
  console.log("COMPLETE",passed.length,"scenarios",requests.length,"fixture-only mutations",JSON.stringify(passed));
}catch(e){console.error(e);console.error("PASSED",JSON.stringify(passed));console.error("UNEXPECTED",JSON.stringify(unexpected));console.error("LAST REQUESTS",JSON.stringify(requests.slice(-10)));process.exitCode=1;}
finally{try{ws?.close()}catch{}child.kill();if(server.close)await server.close();else await new Promise(resolve=>server.httpServer.close(resolve));}
