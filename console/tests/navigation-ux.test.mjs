import { test } from "node:test";
import assert from "node:assert/strict";
import { groups, taskTitle, readRoute, routeLink, matches, belongsToPlatform, legacyPresets, firstRecord } from "../src/navigation.js";
import { goals } from "../src/intent.js";

test("新首页、旧报告、按键及历史结果都能直接打开", () => {
    assert.deepEqual(readRoute(""),{view:"home",id:null});
    assert.deepEqual(readRoute("?run=123"),{view:"tasks",id:"123"});
    assert.deepEqual(readRoute("?demo=1&view=boards"),{view:"boards",id:null});
    assert.deepEqual(readRoute("?view=results&run=42"),{view:"results",id:"42"});
    assert.deepEqual(readRoute("?view=templates"),{view:"templates",id:null});
});
test("导航清理旧的示例参数，切到按键不携带上次任务编号", () => {
    const url=routeLink("?demo=1&run=old","boards","old");
    assert.equal(url,"/?view=boards");
    assert.deepEqual(readRoute(new URL(routeLink("?demo=1","tasks","abc"),"http://localhost").search),
        {view:"tasks",id:"abc"});
});
test("新任务目录按应用分组，不提供旧组合预设", () => {
    const all=groups.flatMap(([,items])=>items);
    assert.deepEqual(groups.map(([name])=>name),["小红书","抖音","微信"]);
    assert.equal(new Set(all.map(([key])=>key)).size,9);
    assert.equal(all.length,9);
    assert.ok(all.every(([key,desc])=>goals[key] && desc && !legacyPresets.has(key)));
});
test("单平台历史只接受本平台，外来链接和旧组合不串入", () => {
    assert.deepEqual(readRoute("?view=results&platform=xhs&run=42"),{view:"results",id:"42",scope:"xhs"});
    assert.deepEqual(readRoute("?view=results&platform=both"),{view:"results",id:null});
    assert.equal(routeLink("?view=results&platform=xhs&run=42","tasks","fresh","douyin"),
        "/?view=tasks&platform=douyin&run=fresh");
    assert.equal(routeLink("?view=results&platform=xhs&run=42","home"),"/");
    const xhs={workflow:"xhs_note_review",items:[{platform:"xhs"}],title:"骑行"};
    const dy={workflow:"douyin_review",items:[{platform:"douyin"}],title:"骑行"};
    const mixed={...xhs, items:[...xhs.items,...dy.items]};
    assert.equal(belongsToPlatform(xhs,"xhs"),true);
    assert.equal(belongsToPlatform(mixed,"xhs"),false);
    assert.equal(matches(dy,{scope:"xhs",query:"骑行"}),false);
    assert.equal(matches({workflow:"weekly_feedback",title:"骑行"},{scope:"xhs",query:"骑行"}),false);
    assert.equal(matches({workflow:"weekly_feedback",title:"骑行"},{query:"骑行"}),true);
});
test("首次打开平台记录时优先展示有内容的原报告",()=>{
    const rows=[{workflow:"xhs_note_review",run_id:"new",has_data:false},
        {workflow:"douyin_review",run_id:"other",has_data:true},
        {workflow:"xhs_feedback",run_id:"saved",has_data:true}];
    const filters={query:"",device:""};
    assert.equal(firstRecord(rows,"tasks",filters,"xhs").run_id,"saved");
    assert.equal(firstRecord(rows.slice(0,2),"tasks",filters,"xhs").run_id,"new");
    assert.equal(firstRecord(rows,"tasks",filters,"douyin").run_id,"other");
});
test("历史记录用新旧名称都能找到，不同手机分开",()=>{
    const row={mode:"adb",title:"双平台反馈周报",label:"双平台反馈周报",workflow:"weekly_feedback",device:"B"};
    assert.equal(taskTitle(row),"看看大家怎么评价");
    for(const query of ["周报","评价"]) assert.ok(matches(row,{query,device:"B"}));
    assert.equal(matches({...row,mode:"adb",device:"A"},{query:"",device:"B"}),false);
    assert.equal(taskTitle({...row,title:"城市骑行"}),"城市骑行");
});

 test("Codex 助手深链接精确选择任务，离开时清除",()=>{
  const id="a".repeat(32);assert.deepEqual(readRoute("?view=assistant&task="+id),{view:"assistant",id:null,assistantId:id});
  assert.deepEqual(readRoute("?view=assistant&task=invalid"),{view:"assistant",id:null});
  assert.equal(routeLink("?view=assistant&task="+id,"results","run"),"/?view=results&run=run");
 });

 test("小白版设置和 AI 设置都有独立入口，精确历史链接保留",()=>{
 assert.deepEqual(readRoute("?view=settings"),{view:"settings",id:null});
 assert.deepEqual(readRoute("?view=ai"),{view:"ai",id:null});
 assert.deepEqual(readRoute("?view=results&platform=xhs&run=known"),{view:"results",id:"known",scope:"xhs"});
 });
