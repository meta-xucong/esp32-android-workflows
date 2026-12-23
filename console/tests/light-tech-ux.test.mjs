import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
const css=readFileSync(new URL("../src/light-tech.css",import.meta.url),"utf8");
const main=readFileSync(new URL("../src/main.jsx",import.meta.url),"utf8");
const beam=readFileSync(new URL("../src/BeamSurface.jsx",import.meta.url),"utf8");
function luminance(hex){return hex.match(/../g).map(x=>parseInt(x,16)/255).map(x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4).reduce((sum,x,i)=>sum+x*[.2126,.7152,.0722][i],0)}
const contrast=(a,b)=>{const l=[luminance(a),luminance(b)].sort((x,y)=>y-x);return(l[0]+.05)/(l[1]+.05)};
const token=name=>css.match(new RegExp(`--${name}:#([0-9a-f]{6})\\b`))?.[1];
test("白色科技主题的主要文字、状态色在白色和浅灰面板上达到正常文字对比度",()=>{
    for(const name of ["ink","soft","muted","blue","good","warn","bad"]){const hex=token(name);assert.ok(hex,name);for(const bg of ["ffffff","f3f7fb"])assert.ok(contrast(hex,bg)>=4.5,`${name} / ${bg}`)}
    for(const bg of ["1c70bd","125eac","1a65ad","104f91"])assert.ok(contrast("ffffff",bg)>=4.5,`primary ${bg}`);
});
test("浅色主题在所有页最后加载，中文字体有本地优先与系统回退，正版 Beam 使用浅色模式",()=>{
    assert.match(main,/import ".\/light-tech\.css"/);assert.match(css,/color-scheme:light/);assert.match(css,/"Inter Variable","Noto Sans SC","PingFang SC","Microsoft YaHei UI"/);assert.match(css,/font-size:max\(13px,\.91rem\)/);assert.match(beam,/theme="light"/);assert.match(css,/prefers-reduced-motion:reduce/);
});
