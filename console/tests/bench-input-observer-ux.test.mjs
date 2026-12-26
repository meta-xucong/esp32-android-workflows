import {readFileSync} from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";
import {test} from "node:test";

function fixture(){
 const html=readFileSync(new URL("../../firmware/bench-input-observer.html",import.meta.url),"utf8");
 assert.doesNotMatch(html,/<(?:form|script\s+src)|fetch\(|XMLHttpRequest|WebSocket|localStorage|\.dispatchEvent\(/);
 const nodes={},events={},editorEvents={};
 for(const id of ["mode","editor","editor-label","result","reset"])nodes[id]={value:id==="mode"?"mouse_click":"",textContent:""};
 nodes.editor.addEventListener=(kind,fn)=>editorEvents[kind]=fn;
 vm.runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1],{document:{querySelector:s=>nodes[s.slice(1)],visibilityState:"visible",addEventListener:(kind,fn)=>events[kind]=fn},addEventListener:(kind,fn)=>events[kind]=fn});
 const setMode=value=>{nodes.mode.value=value;nodes.mode.onchange();};
 const read=()=>JSON.parse(nodes.result.textContent);
 const event=(id="a",overrides={})=>({target:{id},pointerType:"mouse",pointerId:1,button:0,buttons:0,isTrusted:true,clientX:1,clientY:2,timeStamp:1,...overrides});
 return {setMode,read,event,events,nodes,editorEvents};
}
test("neutral observer distinguishes fixed click, hold and A-to-B drag without executing actions",()=>{
 const f=fixture();
 f.events.pointerdown(f.event("a",{buttons:1}));f.events.pointerup(f.event("a",{timeStamp:30}));assert.deepEqual(f.read().counts,{unexpected:0,cancel:0,synthetic:0,down:1,up:1,same_target:1,moved:0,hold_ms:29});
 f.setMode("mouse_hold");f.events.pointerdown(f.event("a",{buttons:1}));f.events.pointerup(f.event("a",{timeStamp:701}));assert.equal(f.read().counts.hold_ms,700);
 f.setMode("mouse_drag");f.events.pointerdown(f.event("a",{buttons:1}));f.events.pointermove(f.event("b",{clientX:80,buttons:1}));f.events.pointerup(f.event("b",{timeStamp:100}));assert.deepEqual(f.read().counts,{unexpected:0,cancel:0,synthetic:0,down:1,up:1,source_target:1,dest_target:1,moves:1});
 assert.equal(f.read().certified,false);
});
test("observer counts fake, wrong-source, cancellation and extra-event negatives",()=>{
 const f=fixture();f.events.pointerdown(f.event("a",{isTrusted:false}));assert.equal(f.read().counts.synthetic,1);
 f.events.pointerdown(f.event("a",{pointerType:"touch"}));assert.equal(f.read().counts.unexpected,1);
 f.events.pointerdown(f.event("a",{buttons:1}));f.events.pointercancel();f.events.pointerup(f.event());assert.equal(f.read().counts.cancel,1);assert.equal(f.read().counts.up,0);
 f.setMode("direct_touch");f.events.pointerdown(f.event("a",{pointerType:"touch"}));f.events.pointerup(f.event("a",{pointerType:"touch"}));assert.equal(f.read().source,"browser_touch");assert.equal(f.read().counts.device_bound,0);
 f.setMode("mouse_wheel");f.events.wheel(f.event("a",{deltaY:12,deltaX:0}));assert.equal(f.read().source,"browser_wheel");assert.equal(f.read().counts.wheel_positive,1);
});
test("fixed text observation does not emit typed string or claim IME",()=>{
 const f=fixture();f.setMode("ascii_sample");f.nodes.editor.value="A1";f.editorEvents.input({isTrusted:true,isComposing:false});
 assert.equal(f.read().source,"browser_text");assert.equal(f.read().counts.matches,1);assert.doesNotMatch(f.nodes.result.textContent,/A1/);
 f.setMode("ime_sample");f.editorEvents.compositionstart({isTrusted:true});f.nodes.editor.value="你好";f.editorEvents.input({isTrusted:true,isComposing:true});
 assert.equal(f.read().counts.matches,0);assert.equal(f.read().counts.composing,1);
 f.editorEvents.compositionend({isTrusted:true});assert.equal(f.read().counts.matches,1);assert.equal(f.read().counts.ime_selected,0);assert.equal(f.read().counts.candidate_confirmed,0);assert.doesNotMatch(f.nodes.result.textContent,/你好/);
});

test("coalesced release, long click and incorrect drag buttons cannot look like a clean short point",()=>{
 const f=fixture();
 f.events.pointerdown(f.event("a",{buttons:1}));f.events.pointerup(f.event("a",{clientX:30,timeStamp:3001}));
 assert.equal(f.read().counts.moved,1);assert.equal(f.read().counts.hold_ms,3000);
 f.setMode("mouse_click");
 f.events.pointerdown(f.event("a",{buttons:1}));f.events.pointerup(f.event("a",{timeStamp:-1}));
 assert.equal(f.read().counts.unexpected,1);assert.equal(f.read().counts.up,0);
 f.setMode("mouse_drag");f.events.pointerdown(f.event("a",{buttons:1}));
 f.events.pointermove(f.event("b",{clientX:80,buttons:0}));f.events.pointerup(f.event("b",{timeStamp:100}));
 assert.equal(f.read().counts.unexpected,1);assert.equal(f.read().counts.moves,0);
});
test("additional wheel, lost visibility and paste remain contamination, never overwrite",()=>{
 const f=fixture();
 f.events.wheel(f.event("a",{deltaY:12,deltaX:0}));
 assert.equal(f.read().counts.unexpected,1);
 f.setMode("mouse_wheel");f.events.wheel(f.event("a",{deltaY:12,deltaX:0}));f.events.blur();
 assert.equal(f.read().counts.wheel_positive,1);assert.equal(f.read().counts.cancel,1);
 f.setMode("mouse_wheel");f.events.wheel(f.event("a",{deltaY:12,deltaX:3}));f.events.wheel(f.event("a",{deltaY:12,deltaX:0,ctrlKey:true}));
 assert.equal(f.read().counts.wheel_positive,0);assert.equal(f.read().counts.unexpected,2);
 f.setMode("ascii_sample");f.editorEvents.paste({isTrusted:true});
 f.nodes.editor.value="A1";f.editorEvents.input({isTrusted:true,isComposing:false});
 assert.equal(f.read().counts.matches,1);assert.equal(f.read().counts.unexpected,1);
 f.events.blur();assert.equal(f.read().counts.cancel,1);
 f.setMode("ascii_sample");f.nodes.editor.value="A1";f.editorEvents.input({isTrusted:true,isComposing:false,inputType:"insertFromPaste"});
 assert.equal(f.read().counts.unexpected,1);
 assert.equal(f.read().certified,false);
});
