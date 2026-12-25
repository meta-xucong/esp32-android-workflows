import test, {after} from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {fileURLToPath} from "node:url";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {createServer} from "vite";

const server=await createServer({
    root:fileURLToPath(new URL("..",import.meta.url)),configFile:false,
    server:{middlewareMode:true,hmr:false,watch:null},appType:"custom",optimizeDeps:{noDiscovery:true},
});
after(()=>server.close());
const {Home}=await server.ssrLoadModule("/src/Home.jsx");
const {Appearance}=await server.ssrLoadModule("/src/Appearance.jsx");
const render=(states=[],options={},failed=false)=>renderToStaticMarkup(
    createElement(Appearance.Provider,{value:{light:false,paused:false,...options}},
        createElement(Home,{list:[],cfg:{templates:[],devices:states.map((status,i)=>({status,alias:"手机"+i}))},selected:states.length===1?"手机0":"",failed})));

test("首页状态保留熄屏、通话、断连和不确定状态，不冒充任务空闲",()=>{
    assert.match(render(["offline"]),/手机0未连接/);
    assert.match(render(["unknown"]),/状态暂不可确认/);
    assert.match(render(["ready"],{},true),/连接状态暂不可确认/);
    assert.match(render(["call"]),/手机通话中/);
    assert.match(render(["sleeping"]),/已熄屏 · 等待任务/);
    assert.match(render(["locked","call"]),/尚未选择手机/);
    assert.match(render(["locked","ready"]),/尚未选择手机/);
});

test("暂停与主题切换仍保留原生任务入口，装饰不替代可读的操作",()=>{
    for(const light of [false,true]){
        const html=render([],{light,paused:true});
        assert.match(html,/aria-label="播放动效"/);
        assert.match(html,/aria-hidden="true" data-motion="off"/);
        assert.equal((html.match(/<button type="button" class="simple-app /g)||[]).length,3);
        assert.equal((html.match(/<img [^>]*class="app-glass"[^>]*alt=""/g)||[]).length,3);
    }
});

test("本地芯片和三个入口使用有效的 WebP 资源",()=>{
    for(const name of ["chip","book","note","chat"]){
        const buf=readFileSync(new URL("../public/circuit/"+name+".webp",import.meta.url));
        assert.equal(buf.toString("ascii",0,4),"RIFF");
        assert.equal(buf.toString("ascii",8,12),"WEBP");
        assert.equal(buf.readUInt32LE(4)+8,buf.length);
    }
});

function luminance(hex){
    return hex.match(/../g).map((x)=>parseInt(x,16)/255)
        .map(x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4)
        .reduce((sum,x,i)=>sum+x*[.2126,.7152,.0722][i],0);
}
test("夜间文字与状态色在深色背景及面板上的对比度至少为 4.5",()=>{
    const css=readFileSync(new URL("../src/circuit.css",import.meta.url),"utf8");
    for(const name of ["ink","soft","muted","blue","warn","bad","good"]){
        const hex=css.match(new RegExp("--"+name+":#([0-9a-f]{6})"))[1];
        for(const bg of ["060b15","112139"]){
            assert.ok((luminance(hex)+.05)/(luminance(bg)+.05)>=4.5,name+" / "+bg);
        }
    }
});
