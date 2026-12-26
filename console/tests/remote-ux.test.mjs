import test,{after} from "node:test";
import assert from "node:assert/strict";
import {fileURLToPath} from "node:url";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {createServer} from "vite";

const server=await createServer({
  root:fileURLToPath(new URL("../",import.meta.url)),configFile:false,
  server:{middlewareMode:true,hmr:false,watch:null},optimizeDeps:{noDiscovery:true}
});
after(()=>server.close());
const {Home}=await server.ssrLoadModule("/src/Home.jsx");
const {remoteSelection,remoteRuns}=await server.ssrLoadModule("/src/Phone.jsx");
const {DouyinInbox,XhsInbox}=await server.ssrLoadModule("/src/DouyinInbox.jsx");
const A={alias:"A",label:"甲手机",status:"ready"},B={alias:"B",label:"乙手机",status:"ready"},C={alias:"C",label:"丙手机",status:"offline"};
const config=devices=>({devices,templates:[],assistant:true});
const runs=[{device:"A",run_id:"a",title:"甲的独立任务",workflow:"xhs_note_review",status:"running",steps_done:2},{device:"B",run_id:"b",title:"乙的独立任务",workflow:"douyin_review",status:"stop_requested",steps_done:3}];
const render=(View,args)=>renderToStaticMarkup(createElement(View,args));
const home=(devices,selected="",extra={})=>render(Home,{cfg:config(devices),list:[],active:runs,selected,...extra});
test("多在线手机必须选定一台，切换不自动替换原选项",()=>{
  assert.equal(remoteSelection([A,B,C]),"");
  assert.equal(remoteSelection([A,C]),"A");
  assert.equal(remoteSelection([{...A,status:"offline"},B],"A"),"A");
  assert.equal(remoteSelection([B],"A"),"A");
  assert.deepEqual(remoteRuns(runs,"B").map(r=>r.run_id),["b"]);
  const html=home([A,B,C]);assert.match(html,/尚未选择手机/);assert.match(html,/甲手机.*乙手机.*丙手机/s);
  assert.equal((html.match(/class="simple-app [^"]+" disabled=""/g)||[]).length,3);
  assert.doesNotMatch(html,/甲的独立任务|乙的独立任务/);
});
test("选中手机的任务、停止、连接状态隔离；高级菜单默认折叠",()=>{
  const html=home([A,B,C],"B");
  assert.match(html,/乙的独立任务/);assert.doesNotMatch(html,/甲的独立任务/);
  assert.match(html,/正在停止/);assert.match(html,/乙手机.*当前/s);
  assert.match(html,/<details class="simple-fold remote-advanced"><summary>高级菜单/);
  assert.match(html,/历史记录与导出/);
  const offline=home([{...A,status:"offline"},B],"A");
  assert.match(offline,/甲手机未连接.*不会自动改用其他手机/);
  assert.match(offline,/甲的独立任务/);assert.doesNotMatch(offline,/乙的独立任务/);
  assert.equal((offline.match(/class="simple-app [^"]+" disabled=""/g)||[]).length,3);
});
test("连接/任务状态未知不冒充空闲，未添加设备有明确下一步",()=>{
  const unknown=home([{...A,status:"unknown"},B],"A",{failed:true,statusUnknown:true,lastUpdate:"2026-12-23T11:00:00Z"});
  assert.match(unknown,/状态暂不可确认/);assert.match(unknown,/上次确认的任务/);assert.doesNotMatch(unknown,/空闲 · 等待任务/);
  const blank=home([]);assert.match(blank,/还没有添加手机/);assert.match(blank,/连接手机 · 查看方法/);
});
test("应用遥控器显示同一台手机的实际任务，不因平台不同假称空闲",()=>{
  const dy=render(DouyinInbox,{cfg:config([A,B]),list:[],active:runs,selected:"A"});
  assert.match(dy,/甲的独立任务/);assert.doesNotMatch(dy,/乙的独立任务|空闲 · 等待任务/);
  const idle=render(DouyinInbox,{cfg:config([A,B]),list:[],active:[runs[0]],selected:"B"});
  assert.match(idle,/空闲 · 等待任务/);assert.match(idle,/class="primary">开始搜索/);
  const disconnected=render(DouyinInbox,{cfg:config([A,{...B,status:"offline"}]),list:[],active:[],selected:"B"});
  assert.match(disconnected,/class="primary" disabled="">开始搜索/);
});

test("硬件待认证不会显示为可执行，不自动切换ADB兼容",()=>{
  const html=home([{...A,input_mode:"hardware",hardware_ready:false,hardware_lab:{scope:"neutral_lab_only",production_ready:false,stages:{relative_pointer:"movement_observed_strict_pending"}}},B],"A");
  assert.match(html,/硬件待验证/);
  assert.match(html,/<summary>硬件能力<\/summary><p[^>]*>触摸、中文输入、系统解锁尚未认证/);
  assert.match(html,/实验室样本，不代表这台手机已通过认证/);
  assert.match(html,/固定 F8：单次样本已实测/);
  assert.match(html,/相对鼠标：已观察真实移动，严格回执待验证/);
  assert.match(html,/硬件输入尚未认证|甲的独立任务/);
  assert.equal((html.match(/class="simple-app [^"]+" disabled=""/g)||[]).length,3);
  assert.doesNotMatch(html,/乙的独立任务/);
  const compat=home([{...A,input_mode:"adb_compat"}],"A");
  assert.match(compat,/ADB 兼容/);
  assert.doesNotMatch(compat,/实验室样本，不代表这台手机已通过认证/);
});
test("直接进入两个平台不能绕过硬件待认证，仍可查看本地授权",()=>{
  for(const Inbox of [DouyinInbox,XhsInbox]){
    const html=render(Inbox,{cfg:config([{...A,input_mode:"hardware",hardware_ready:false},B]),list:[],active:[],selected:"A"});
    assert.match(html,/硬件输入尚未认证/);
    assert.match(html,/class="primary" disabled="">开始搜索/);
    assert.match(html,/aria-expanded="false">查看私信授权/);
    const compat=render(Inbox,{cfg:config([{...A,input_mode:"hardware"},B]),list:[],active:[],selected:"B"});
    assert.match(compat,/class="primary">开始搜索/);
  }
});
