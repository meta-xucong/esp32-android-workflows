import React,{useState,useEffect,useRef} from "react";
import {api} from "./common";

const states={pending:"待确认",confirmed:"已启用",withdrawn:"已停用"};
const outcomes={confirmed:"找到已确认的资料",conflict:"资料存在冲突，不能直接作为答案",expired:"匹配资料已过期",
    not_yet_effective:"匹配资料尚未生效",unconfirmed:"有相关资料但尚未确认",missing:"这个业务范围没有对应资料"};

function filePacket(file){
    return new Promise((resolve,reject)=>{
        if(file.size>6*1024*1024){reject(Error("请选择 6MB 以内的资料文件。"));return}
        const reader=new FileReader();
        reader.onload=()=>resolve({name:file.name,data:String(reader.result).split(",")[1]});
        reader.onerror=()=>reject(Error("无法读取这个文件。"));
        reader.readAsDataURL(file);
    });
}

export function Knowledge({refreshKey=0,initialScope="",onStateChange=()=>{}}){
    const [scope,setScope]=useState(initialScope||"默认业务");
    const [loaded,setLoaded]=useState(initialScope||"默认业务");
    const [docs,setDocs]=useState([]);
    const [detail,setDetail]=useState(null);
    const [form,setForm]=useState({name:"",source:"",body:"",valid_from:"",valid_until:"",public_allowed:false});
    const [file,setFile]=useState(null);
    const [adding,add]=useState(false);
    const [busy,wait]=useState(false),inFlight=useRef(false);
    const [knownScopes,setKnownScopes]=useState([]);
    const [error,fail]=useState("");
    const [notice,tell]=useState("");
    const [question,setQuestion]=useState("");
    const [answer,setAnswer]=useState(null);
    const [fileKey,setFileKey]=useState(0);
    const dirty=adding&&!!(file||form.name||form.source||form.body||form.valid_from||form.valid_until||form.public_allowed);
    useEffect(()=>{onStateChange({dirty,busy});return()=>onStateChange({dirty:false,busy:false})},[dirty,busy,onStateChange]);
    useEffect(()=>{let live=true;api("knowledge?op=scopes").then(r=>{if(live)setKnownScopes(r.scopes||[])},()=>{});return()=>{live=false}},[refreshKey,loaded,docs.length]);
    function query(op,params={}){return api("knowledge?"+new URLSearchParams({op,scope:loaded,...params}))}
    useEffect(()=>{
        let live=true;
        setDetail(null);setAnswer(null);fail("");tell("");setDocs([]);
        query("list").then(r=>{if(live)setDocs(r.documents)},e=>{if(live)fail(e.message)});
        return ()=>{live=false};
    },[loaded,refreshKey]);
    async function perform(fn){
        if(inFlight.current)return;inFlight.current=true;wait(true);fail("");tell("");
        try{await fn()}catch(e){fail(e.message)}
        finally{inFlight.current=false;wait(false)}
    }
    async function importDoc(){
        const payload={...form,name:form.name.trim(),source:form.source.trim()||(file?file.name:"手动录入"),scope:loaded,op:"stage"};
        if(file){payload.file=await filePacket(file);payload.body=""}
        const result=await api("knowledge",payload);
        setDocs((await query("list")).documents);setDetail(result);add(false);setFile(null);setFileKey(n=>n+1);
        setForm({name:"",source:"",body:"",valid_from:"",valid_until:"",public_allowed:false});tell("已导入，确认后才会用于 AI。");
    }
    async function change(doc,op){
        const current=docs.find(d=>d.name===doc.name&&d.id!==doc.id&&d.state==="confirmed");
        const result=await api("knowledge",{scope:loaded,id:doc.id,op,...(op==="confirm"&&current?{replace:current.id}:{})});
        setDocs((await query("list")).documents);setDetail(result);setAnswer(null);
        tell(op==="confirm"?"该版本已启用。":"该资料已停用，原内容保留。");
    }
    const prior=detail&&docs.find(d=>d.name===detail.name&&d.id!==detail.id&&d.state==="confirmed");
    const update=(k,v)=>setForm(f=>({...f,[k]:v}));
    return <section className="helper-summary knowledge-panel">
        <h2>业务资料库</h2><p>保存产品、价格、交付规则等资料。未确认、过期或冲突的资料不会作为确定事实。</p>
        <div className="knowledge-scope">
            <label>业务范围<input list="known-knowledge-scopes" value={scope} maxLength={80} disabled={busy||dirty} onChange={e=>setScope(e.target.value)}/><datalist id="known-knowledge-scopes">{knownScopes.map(s=><option key={s} value={s}/>)}</datalist><small>选择已有范围，或填写新范围。</small></label>
            <button className="quiet" disabled={!scope.trim()||busy||dirty} onClick={()=>{if(loaded!==scope.trim()){setLoaded(scope.trim());add(false);setFile(null);setForm({name:"",source:"",body:"",valid_from:"",valid_until:"",public_allowed:false});}else perform(async()=>setDocs((await query("list")).documents));}}>查看此范围</button>
        </div>
        <small>正在查看：{loaded} · 不会混用其他业务的资料</small>
        <div className="helper-row"><h3>已导入资料</h3><button className="primary" disabled={busy} onClick={()=>{if(adding){setFile(null);setFileKey(n=>n+1);setForm({name:"",source:"",body:"",valid_from:"",valid_until:"",public_allowed:false})}add(v=>!v)}}>{adding?(dirty?"放弃导入":"关闭导入"):"导入资料"}</button></div>
        {adding&&<div className="knowledge-form">
            <label>资料名称<input value={form.name} maxLength={240} disabled={busy} onChange={e=>update("name",e.target.value)} placeholder="例如：产品报价表"/></label>
            <label>资料来源<input value={form.source} maxLength={1000} disabled={busy} onChange={e=>update("source",e.target.value)} placeholder="例如：销售部确认的报价"/></label>
            <label>选择本机文件（CSV、JSON、Word、文本等）<input key={fileKey} type="file" accept=".csv,.json,.docx,.txt,.md" disabled={busy} onChange={e=>{const f=e.target.files?.[0]||null;setFile(f);if(f&&!form.name)update("name",f.name.replace(/\.[^.]+$/,""));}}/></label>
            {!file&&<label>或粘贴已掌握的业务说明<textarea rows={4} maxLength={400000} value={form.body} disabled={busy} onChange={e=>update("body",e.target.value)}/></label>}
            <details><summary>公开使用权限（高级）</summary><label><input type="checkbox" checked={!!form.public_allowed} onChange={e=>update("public_allowed",e.target.checked)} disabled={busy}/> 整份资料可用于公开评论（默认仅私信使用）</label></details><div className="knowledge-scope"><label>生效日（可选）<input type="date" value={form.valid_from} onChange={e=>update("valid_from",e.target.value)} disabled={busy}/></label>
            <label>有效期至（可选）<input type="date" value={form.valid_until} onChange={e=>update("valid_until",e.target.value)} disabled={busy}/></label></div>
            <button className="primary" disabled={busy||!form.name.trim()||(!file&&!form.body.trim())} onClick={()=>perform(importDoc)}>导入待确认</button>
        </div>}
        {!docs.length&&!adding&&<p className="hint">该范围暂无资料，导入后就可以核对并启用。</p>}
        {docs.map(d=><button key={d.id} className="knowledge-document" disabled={busy} aria-pressed={detail?.id===d.id} onClick={()=>perform(async()=>{setDetail(await query("get",{id:d.id}));})}>
            <span><b>{d.name}</b><small>版本 {d.version} · {d.source}</small></span><span>{states[d.state]}</span>
        </button>)}
        {detail&&<article className="knowledge-detail">
            <h3>{detail.name} · 版本 {detail.version}</h3>
            <p>来源：{detail.source}　{states[detail.state]}</p><small>{detail.public_allowed?"可用于公开评论":"仅用于私信"}</small>
            {(detail.valid_from||detail.valid_until)&&<small>{detail.valid_from||"不限"} 至 {detail.valid_until||"不限"}</small>}
            {detail.body&&<pre>{detail.body}</pre>}
            {detail.facts.map((f,i)=><p key={i}><b>{f.key}：</b>{f.value} {f.unit} <small>{f.conditions} {f.locator}</small></p>)}
            <div className="helper-buttons">
                {detail.state!=="confirmed"&&<button className="primary" disabled={busy} onClick={()=>perform(()=>change(detail,"confirm"))}>
                    {detail.state==="withdrawn"?"恢复此版本":"确认启用"}{prior?"（替换版本 "+prior.version+"）":""}</button>}
                {detail.state!=="withdrawn"&&<button className="quiet" disabled={busy} onClick={()=>perform(()=>change(detail,"withdraw"))}>停用该资料</button>}
                <button className="quiet" disabled={busy} onClick={()=>setDetail(null)}>收起</button>
            </div>
        </article>}
        <div className="helper-row"><h3>检索资料</h3></div>
        <div className="knowledge-scope"><label>名称或关键词<input value={question} maxLength={240} onChange={e=>setQuestion(e.target.value)} placeholder="例如：A款单价" disabled={busy}/></label>
        <button className="quiet" disabled={!question.trim()||busy} onClick={()=>perform(async()=>setAnswer(await query("lookup",{question:question.trim()})))}>查找</button></div>
        {answer&&<article className="knowledge-detail"><strong>{outcomes[answer.status]||"暂不可用"}</strong>
            {answer.facts.map((f,i)=><p key={i}><b>{f.excerpt?"原文片段：":f.key+"："} </b>{f.value} {f.unit}<br/><small>{f.version} · {f.locator} · {f.source}{f.conditions?" · "+f.conditions:""}</small></p>)}
        </article>}
        {notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
    </section>
}
