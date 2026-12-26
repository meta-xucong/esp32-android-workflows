import { test } from "node:test";
import assert from "node:assert/strict";
import { recovery, buttonChoices, canFill, describeGap, moveChoice } from "../src/recovery.js";

test("停止和中断不会把进度当作成功，断开的原手机不能换成另一台",()=>{
    const task = {mode:"adb",device:"A",status:"interrupted",reason:"DeviceOffline",items:[{},{}],history_resume_ready:true};
    assert.match(recovery(task).hint,/保留 2 篇/);
    assert.equal(recovery(task,[{alias:"B"}]).resume,false);
    assert.equal(recovery(task,[{alias:"A"}]).resume,true);
    assert.equal(recovery({...task,mode:"mock"}).resume,false);
    assert.match(recovery({status:"stop_requested"}).title,/正在停止/);
    assert.ok(!recovery({status:"failed"}).resume);
});
test("小红书要求安全验证时说明要在手机上操作，保留接续入口",()=>{
    const task = {mode:"adb",device:"A",status:"interrupted",reason:"XhsVerificationRequired",items:[{}],history_resume_ready:true};
    const state = recovery(task,[{alias:"A"}]);
    assert.match(state.title,/手机上完成小红书安全验证/);
    assert.match(state.hint,/已保留/);
    assert.equal(state.resume,true);
    assert.equal(canFill(task,[{alias:"A"}]),false);
});
test("已有历史记录但原控制范围无法核实时只保留结果，不显示旧任务续跑",()=>{
    const data={mode:"adb",device:"A",status:"interrupted",reason:"DeviceOffline",items:[{}],history_resume_ready:false};
    const current=[{alias:"A"}];
    assert.equal(recovery(data,current).resume,false);
    assert.match(recovery(data,current).hint,/已保留.*原任务配置无法核对，请新建读取任务/);
    assert.equal(recovery({...data,history_resume_ready:true},current).resume,true);
    assert.equal(recovery({...data,history_resume_ready:true},[{alias:"B"}]).resume,false);
    assert.equal(recovery({...data,history_resume_ready:"true"},current).resume,false);
});
test("按当前动作描述进度，不估百分比",()=>{
    assert.match(recovery({status:"running",events:[{status:"running",action:"xhs.comments"}]}).title,/小红书评论/);
    assert.ok(!recovery({status:"running",events:[]}).title.includes("%"));
});
test("补看只适用于已结束的任务和原目标",()=>{
    const data = {mode:"adb",device:"work",status:"partial"};
    assert.equal(canFill(data,[]),false);
    assert.equal(canFill(data,[{alias:"work"}]),true);
    assert.equal(canFill({status:"interrupted"},[]),false);
    assert.match(describeGap({gaps:["no_visible_text"]}),/没读到/);
});
test("顺序编辑不修改原设置，保留常用名称",()=>{
    const slots=["a","b","c"];
    assert.deepEqual(moveChoice(slots,1,-1),["b","a","c"]);
    assert.deepEqual(slots,["a","b","c"]);
    assert.deepEqual(buttonChoices({"template:example":"骑行",douyin_feed:"抖音限量浏览"}),{"template:example":"常用 · 骑行",douyin_feed:"浏览抖音"});
});

test("中断前只保存了设置、已保存评论、正在采集要分清",()=>{
    const task={mode:"adb",device:"original",form:{},workflow:"xhs_feedback",status:"interrupted",reason:"StopRequested"};
    const devices=[{alias:"original"}];
    assert.match(recovery(task,devices).hint,/已保留任务设置，还没有采集结果/);
    const posts=[{read:true,comments:[{},{}]},{read:true,comments:[{}],comment_stop:"reading"},{read:false,comments:[]}];
    assert.match(recovery({...task,items:posts},devices).hint,/保留 3 篇作品，共采到 3 条评论/);
    assert.match(recovery({...task,status:"running",items:posts},devices).hint,/已处理 1 篇作品，共采到 3 条评论/);
});

test("公开一级评论不误标为已采全",()=>{
    assert.equal(describeGap({gaps:["thread_layout_unverified"]}),"楼中楼完整范围未验证，尚未采全");
});
