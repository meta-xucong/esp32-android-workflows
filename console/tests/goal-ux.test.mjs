import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import assert from 'node:assert/strict';
const src=readFileSync(new URL('../src/Plans.jsx',import.meta.url),'utf8');
const home=readFileSync(new URL('../src/Home.jsx',import.meta.url),'utf8');
test('one-off goal is folded in advanced plans, not on remote home',()=>{
 assert.match(src,/useState\(false\),\[goalText/);assert.match(src,/goalOpen&&<div/);assert.doesNotMatch(home,/create-mobile-goal/);
});
test('goal is saved with fixed device/platform scope, no auto send',()=>{
 assert.match(src,/op:"create-mobile-goal",device:goalDevice,platforms:goalPlatforms,goal:goalText\.trim\(\)/);assert.match(src,/仅查看授权会话并拟稿，不会发送/);assert.match(src,/p\.goal&&m\.provider!=="harness"/);
});
