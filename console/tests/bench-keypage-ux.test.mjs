import {readFileSync} from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";
import {test} from "node:test";
test("local neutral F8 page only counts a single press and release",()=>{
 const html=readFileSync(new URL("../../firmware/bench-key-test.html",import.meta.url),"utf8");
 assert.match(html,/<output id="result">按下 0 次 · 释放 0 次 · 未按下<\/output>/);
 const source=html.match(/<script>([\s\S]*?)<\/script>/)[1];
 const result={textContent:""},button={},handlers={};
 vm.runInNewContext(source,{document:{querySelector:s=>s==="#result"?result:button},addEventListener:(kind,fn)=>handlers[kind]=fn});
 let prevented=0;const event=(key,repeat=false)=>({key,repeat,preventDefault(){prevented++}});
 handlers.keydown(event("F7"));handlers.keyup(event("F7"));assert.equal(prevented,0);
 handlers.keydown(event("F8"));handlers.keydown(event("F8",true));
 assert.match(result.textContent,/按下 1 次 · 释放 0 次 · 仍按下/);
 handlers.keyup(event("F8"));assert.match(result.textContent,/按下 1 次 · 释放 1 次 · 未按下/);
 handlers.keyup(event("F8"));assert.match(result.textContent,/释放 1 次/);
 button.onclick();assert.match(result.textContent,/按下 0 次 · 释放 0 次/);
});