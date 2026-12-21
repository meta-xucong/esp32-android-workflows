import { test } from "node:test";
import assert from "node:assert/strict";
import { groups, taskTitle, readRoute, routeLink, matches } from "../src/navigation.js";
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
test("所有13个入口恰好归到一个用途，每项都有动作说明", () => {
    const all=groups.flatMap(([,items])=>items);
    assert.equal(new Set(all.map(([key])=>key)).size,13);
    assert.equal(all.length,13);
    assert.ok(all.every(([key,desc])=>goals[key] && desc));
});
test("历史记录用新旧名称都能找到，不同手机分开",()=>{
    const row={mode:"adb",title:"双平台反馈周报",label:"双平台反馈周报",workflow:"weekly_feedback",device:"B"};
    assert.equal(taskTitle(row),"看看大家怎么评价");
    for(const query of ["周报","评价"]) assert.ok(matches(row,{query,device:"B"}));
    assert.equal(matches({...row,mode:"adb",device:"A"},{query:"",device:"B"}),false);
    assert.equal(taskTitle({...row,title:"城市骑行"}),"城市骑行");
});
