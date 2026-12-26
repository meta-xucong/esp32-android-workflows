import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {test} from "node:test";
import vm from "node:vm";

const html=await readFile(new URL("../../firmware/bench-pointer-test.html",import.meta.url),"utf8");
const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];

function fixture({withCrypto=true,seed=1}={}){
  const listeners={},nodes={"#result":{},"#lab":{},"#clear":{}};
  const document={visibilityState:"visible",focus:true,hasFocus(){return this.focus;},
    querySelector:id=>nodes[id],addEventListener:(name,cb)=>listeners[name]=cb};
  const context={document,addEventListener:(name,cb)=>listeners[name]=cb,
    ...(withCrypto?{crypto:{getRandomValues(bytes){bytes.fill(seed);return bytes}}}:{})};
  vm.runInNewContext(script,context);
  return {document,nodes,listeners};
}

test("neutral page exposes an independent page nonce, initial five zeros and visible epoch",()=>{
  const f=fixture();assert.match(f.nodes["#lab"].textContent,/^PF-LAB (01){16} VISIBLE 1 M 0 B 0 T 0 U 0 X 0 E 0$/);
  const fresh=fixture({seed:2});assert.notEqual(f.nodes["#lab"].textContent,fresh.nodes["#lab"].textContent);
  assert.match(f.nodes["#result"].textContent,/正向X 0/);
});
test("blur, hidden, pointer input and clear never preserve the previous epoch",()=>{
  const f=fixture();f.document.focus=false;f.listeners.blur();
  assert.match(f.nodes["#lab"].textContent,/VISIBLE 0 .* E 1$/);
  f.document.focus=true;f.listeners.focus();assert.match(f.nodes["#lab"].textContent,/VISIBLE 1 .* E 2$/);
  f.document.visibilityState="hidden";f.listeners.visibilitychange();assert.match(f.nodes["#lab"].textContent,/VISIBLE 0 .* E 3$/);
  f.document.visibilityState="visible";f.listeners.visibilitychange();assert.match(f.nodes["#lab"].textContent,/VISIBLE 1 .* E 4$/);
  f.listeners.pointermove({isTrusted:true,pointerType:"mouse",buttons:0,movementX:4});
  assert.match(f.nodes["#lab"].textContent,/M 1 B 0 T 0 U 0 X 1 E 5$/);
  f.nodes["#clear"].onclick();assert.match(f.nodes["#lab"].textContent,/M 0 B 0 T 0 U 0 X 0 E 6$/);
});
test("no secure random source or all-zero nonce cannot create a valid marker",()=>{
  assert.equal(fixture({withCrypto:false}).nodes["#lab"].textContent,"PF-LAB unavailable");
  assert.equal(fixture({seed:0}).nodes["#lab"].textContent,"PF-LAB unavailable");
});
test("normal page data is never submitted; synthetic pointer event remains separate",()=>{
  const f=fixture();f.listeners.pointerdown({isTrusted:false,pointerType:"mouse",buttons:0});
  assert.match(f.nodes["#lab"].textContent,/M 0 B 0 T 0 U 1 X 0 E 1$/);
  assert.doesNotMatch(script,/fetch\(|XMLHttpRequest|WebSocket|sendBeacon|localStorage|sessionStorage/);
});

test("other real browser events invalidate the sample without fabricating pointer counters",()=>{
 for(const kind of ["pointercancel","wheel","keydown","keyup","contextmenu"]){
  const f=fixture();f.listeners[kind]({isTrusted:true});
  assert.match(f.nodes["#lab"].textContent,/VISIBLE 0 M 0 B 0 T 0 U 0 X 0 E 1$/);
  assert.match(f.nodes["#result"].textContent,/样本中断/);
  f.listeners.pointermove({isTrusted:true,pointerType:"mouse",buttons:0,movementX:4});
  assert.match(f.nodes["#lab"].textContent,/VISIBLE 0 M 1 B 0 T 0 U 0 X 1 E 2$/);
  f.nodes["#clear"].onclick();
  assert.match(f.nodes["#lab"].textContent,/VISIBLE 1 M 0 B 0 T 0 U 0 X 0 E 3$/);
 }
});
