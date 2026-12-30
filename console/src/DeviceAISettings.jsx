import React,{useEffect,useRef,useState} from "react";
import {api} from "./common";
import {online,phoneLabel} from "./Phone";
import {Knowledge} from "./Knowledge";
import {Plans} from "./Plans";

const fields={persona:"身份",style:"说话风格",rules:"回复时注意",avoid:"不要说的内容",memory:"长期偏好（仅存本机，需要应用到回复时请写入规则）"};
const labelOf=d=>d?.label||d?.alias||"";
export function DeviceAISettings({device="",devices=[],refreshKey=0,onStateChange=()=>{},onSaved=()=>{},onSelection=()=>{}}){
    const [selected,select]=useState(device),[data,setData]=useState(null),[profile,setProfile]=useState(""),[scope,setScope]=useState("");
    const [editing,edit]=useState(null),[libraryOpen,setLibraryOpen]=useState(false),[busy,wait]=useState(false),[error,fail]=useState(""),[notice,tell]=useState("");
    const [loading,setLoading]=useState(false),[retry,retryLoad]=useState(0),[candidate,setCandidate]=useState(null),[deleteTarget,setDeleteTarget]=useState(null),[needsRefresh,setNeedsRefresh]=useState(false);
    const inFlight=useRef(false),generation=useRef(0),mounted=useRef(true);
    useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;generation.current++}},[]);
    const alias=selected||device,current=devices.find(d=>d.alias===alias),activeData=data?.device===alias?data:null;
    const writable=!!current&&online(current),binding=activeData?.binding;
    const dirty=!!binding&&(profile!==(binding.profile_name||"")||scope!==(binding.knowledge_scope||""));
    const editingDirty=!!editing,hasChanges=dirty||editingDirty||!!deleteTarget;
    const blocked=busy||loading||!writable||needsRefresh;
    useEffect(()=>{onStateChange({dirty:hasChanges,busy});return()=>onStateChange({dirty:false,busy:false});},[hasChanges,busy,onStateChange]);
    function apply(r,expected){
        if(!r||r.device!==expected||!r.binding||!Array.isArray(r.profiles)||!Array.isArray(r.scopes))throw Error("AI 设置返回异常，请重新读取。");
        setNeedsRefresh(false);setData(r);setProfile(r.binding.profile_name||"");setScope(r.binding.knowledge_scope||"");onSelection(expected,r.binding.knowledge_scope||"");
    }
    useEffect(()=>{
        const seq=++generation.current;
        setData(null);setNeedsRefresh(false);edit(null);setLibraryOpen(false);setDeleteTarget(null);setCandidate(null);fail("");tell("");setLoading(!!alias&&!!current);
        if(alias&&current)api("ai-settings?"+new URLSearchParams({device:alias})).then(r=>{if(mounted.current&&seq===generation.current)apply(r,alias)},e=>{if(mounted.current&&seq===generation.current)fail(e.message)}).catch(e=>{if(mounted.current&&seq===generation.current)fail(e.message)}).finally(()=>{if(mounted.current&&seq===generation.current)setLoading(false)});
        return()=>{generation.current++};
    },[alias,!!current,retry,refreshKey]);
    function discard(){setProfile(binding?.profile_name||"");setScope(binding?.knowledge_scope||"");edit(null);setDeleteTarget(null);setCandidate(null);if(!needsRefresh)fail("");tell("");}
    function switchDevice(next){if(inFlight.current||next===alias)return;if(hasChanges){setCandidate(next);return;}select(next);onSelection(next,"");}
    async function change(payload){
        if(inFlight.current||blocked||!activeData)return;
        inFlight.current=true;wait(true);fail("");tell("");
        const seq=generation.current,expected=alias;
        try{
            const r=await api("ai-settings",{...payload,device:expected});
            if(!mounted.current||seq!==generation.current)return;
            apply(r,expected);edit(null);setDeleteTarget(null);
            if(payload.op==="bind")tell("已保存，三个平台共用本机设置。");
            else if(payload.op==="save-profile"){tell("人设已保存，可在上方选择并绑定。");if(payload.revision===0)setProfile(payload.name);}
            else tell("人设已删除。");
            onSaved();
        }catch(e){if(mounted.current&&seq===generation.current){fail(e.message);if(/版本冲突|已变化|重新读取|请刷新/.test(e.message))setNeedsRefresh(true);}}
        finally{inFlight.current=false;if(mounted.current)wait(false)}
    }
    function startEdit(p){if(blocked||dirty)return;setDeleteTarget(null);edit(p);}
    const feedback=<>{notice&&<p className="ai-notice" role="status">{notice}</p>}{error&&<div className="ai-error" role="alert"><p>{error}</p><button className="quiet" disabled={busy||hasChanges} onClick={()=>retryLoad(n=>n+1)}>重新读取</button>{hasChanges&&<button className="quiet" disabled={busy} onClick={()=>{discard();retryLoad(n=>n+1)}}>放弃修改并重新读取</button>}</div>}</>;
    return <section className="helper-summary device-ai-settings" aria-label="手机 AI 设置">
        <h2>手机 AI 设置</h2><p>一个手机一个人设。微信、抖音和小红书共用回复规则和业务资料。</p>
        <label className="ai-field">配置哪台手机<select value={alias} disabled={busy} onChange={e=>switchDevice(e.target.value)}>
            <option value="" disabled>请选择手机</option>{devices.map(d=><option key={d.alias} value={d.alias}>{labelOf(d)} · {phoneLabel[d.status]||"状态未知"}</option>)}</select></label>
        {!alias&&<p className="hint" role="status">{devices.length?"先选择一台手机，再设置它的 AI。":"尚未添加手机，请先连接手机。"}</p>}
        {alias&&!current&&<p className="warn" role="status">原选手机已不在设备列表，请重新选择。</p>}
        {current&&!writable&&<p className="hint" role="status">当前手机未连接，只能查看已保存设置；重新连接同一台后可保存。</p>}
        {loading&&<p className="hint" role="status">正在读取 {labelOf(current)} 的 AI 设置…</p>}
        {candidate!==null&&<div className="ai-inline-confirm" role="alert"><p>有未保存的修改，是否放弃并切换手机？</p><div className="actions"><button className="quiet" onClick={()=>setCandidate(null)}>继续编辑</button><button className="primary" onClick={()=>{const next=candidate;discard();select(next);onSelection(next,"");}}>放弃并切换</button></div></div>}
        {activeData&&<>
          <div className="ai-binding-status"><span>{binding.state==="unconfigured"?"尚未配置": "当前生效"}</span><strong>{binding.state==="unconfigured"?"请选择并保存":binding.profile_name||"通用默认"}</strong><small>{binding.knowledge_scope||"不使用业务资料"}</small></div>
          <label className="ai-field">当前人设<select value={profile} disabled={blocked||editingDirty||!!deleteTarget} onChange={e=>setProfile(e.target.value)}><option value="">通用默认</option>{activeData.profiles.map(p=><option value={p.name} key={p.name}>{p.name}</option>)}</select></label>
          <label className="ai-field">共用业务资料<select value={scope} disabled={blocked||editingDirty||!!deleteTarget} onChange={e=>setScope(e.target.value)}><option value="">不使用业务资料</option>{activeData.scopes.map(s=><option key={s}>{s}</option>)}</select></label>
          {!activeData.scopes.length&&<p className="hint">还没有资料范围，可在上方「业务资料」导入后回来选择。</p>}
          <div className="actions"><button className="primary" disabled={blocked||editingDirty||!!deleteTarget||(!dirty&&binding.state!=="unconfigured")} onClick={()=>change({op:"bind",expected_revision:binding.revision,profile_name:profile||null,knowledge_scope:scope||null})}>{busy?"正在保存…":"保存本机 AI 设置"}</button>{dirty&&<button className="quiet" disabled={busy} onClick={discard}>放弃修改</button>}</div>
          {dirty&&<p className="hint" role="status">尚未保存，实际生效设置仍为上方所示。</p>}
          {!editingDirty&&!deleteTarget&&feedback}
          <details className="simple-fold ai-profile-library" open={libraryOpen||editingDirty||!!deleteTarget}><summary onClick={e=>{e.preventDefault();if(!editingDirty&&!deleteTarget)setLibraryOpen(v=>!v)}}>管理人设库</summary><p>同一人设可以绑定多台手机。编辑会影响这些手机；需要不同风格时复制为新人设。只想临时换写法，请直接在当前 Codex 对话说明。</p>
            {dirty&&<p className="hint">请先保存或放弃本机配置，再编辑人设库。</p>}
            {!activeData.profiles.length&&<p className="hint">暂无自定义人设，可在下方新建。</p>}
            {activeData.profiles.map(p=>{
                const using=devices.filter(d=>(d.alias===alias?binding.profile_name:d.reply_profile)===p.name);
                return <article className="ai-profile-row" key={p.name}><div><strong>{p.name}</strong><small>{using.length?"已绑定："+using.map(labelOf).join("、"):"未绑定已显示的手机"}</small></div><div className="actions"><button className="quiet" disabled={blocked||dirty||editingDirty||!!deleteTarget} onClick={()=>startEdit({...p})}>编辑</button><button className="quiet" disabled={blocked||dirty||editingDirty||!!deleteTarget} onClick={()=>startEdit({...p,name:(p.name+" 副本").slice(0,80),revision:0,default:false})}>复制</button><button className="quiet danger" disabled={blocked||dirty||editingDirty||!!deleteTarget||using.length>0} onClick={()=>setDeleteTarget(p)}>删除</button></div></article>
            })}
            {deleteTarget&&<div className="ai-inline-confirm" role="alert"><p>确定删除「{deleteTarget.name}」？已绑定的人设不能删除。</p><div className="actions"><button className="quiet" disabled={busy} onClick={()=>setDeleteTarget(null)}>取消</button><button className="quiet danger" disabled={blocked} onClick={()=>change({op:"delete-profile",name:deleteTarget.name,revision:deleteTarget.revision})}>确认删除</button></div></div>}
            <button className="quiet" disabled={blocked||dirty||editingDirty||!!deleteTarget} onClick={()=>startEdit({name:"",revision:0})}>新建人设</button>
            {editing&&<div className="ai-profile-editor"><h3>{editing.revision?"编辑人设":"新增人设"}</h3><label className="ai-field">人设名称<input maxLength={80} disabled={blocked||editing.revision>0} value={editing.name} onChange={e=>edit({...editing,name:e.target.value})}/></label>
              {Object.entries(fields).map(([k,v])=><label className="ai-field" key={k}>{v}<textarea rows={3} maxLength={4000} disabled={blocked} value={editing[k]||""} onChange={e=>edit({...editing,[k]:e.target.value})}/></label>)}
              <div className="actions"><button className="primary" disabled={blocked||!editing.name.trim()} onClick={()=>change({op:"save-profile",name:editing.name.trim(),revision:editing.revision,...Object.fromEntries(Object.keys(fields).map(k=>[k,editing[k]||""]))})}>保存人设</button><button className="quiet" disabled={busy} onClick={()=>edit(null)}>取消编辑</button></div></div>}
          </details></>}
        {!activeData||editingDirty||deleteTarget?feedback:null}
    </section>;
}
export function AISettingsPage({device="",devices=[],onBack=()=>{},refreshPhones=()=>{},onGuardChange=()=>{}}){
    const [tab,setTab]=useState("profiles"),[choice,setChoice]=useState({device,scope:""}),[state,setState]=useState({dirty:false,busy:false}),[tip,setTip]=useState("");
    useEffect(()=>{onGuardChange(state);return()=>onGuardChange({dirty:false,busy:false})},[state.dirty,state.busy,onGuardChange]);
    useEffect(()=>{if(!state.dirty&&!state.busy)return;const before=e=>{e.preventDefault();e.returnValue=""};window.addEventListener("beforeunload",before);return()=>window.removeEventListener("beforeunload",before)},[state.dirty,state.busy]);
    useEffect(()=>{if(!state.dirty&&!state.busy)setTip("")},[state.dirty,state.busy]);
    const changeTab=k=>{if(k===tab)return;if(state.dirty||state.busy){setTip("请先保存或放弃当前修改，再切换设置。");return;}setTip("");setTab(k);};
    const selected=React.useCallback((alias,scope)=>setChoice({device:alias,scope}),[]);
    const saved=React.useCallback(()=>{refreshPhones();},[refreshPhones]);
    return <main className="helper ai-settings-page"><div className="helper-shell">
      <button className="simple-back" onClick={()=>{if(state.dirty||state.busy){setTip("请先保存或放弃当前修改，再返回。");return;}onBack();}}>返回高级菜单</button>
      <header className="ai-page-heading"><h1>AI 设置</h1><p>在这里统一配置三平台，不必分别设置。</p></header>
      <nav className="ai-settings-tabs" aria-label="AI 设置分类">{[["profiles","人设与偏好"],["knowledge","业务资料"],["plans","模型与计划"]].map(([k,label])=><button key={k} aria-pressed={k===tab} onClick={()=>changeTab(k)}>{label}</button>)}</nav>
      {tip&&<p role="alert" className="warn">{tip}</p>}
      {tab==="profiles"?<DeviceAISettings device={choice.device||device} devices={devices} onStateChange={setState} onSelection={selected} onSaved={saved}/>:tab==="knowledge"?<Knowledge initialScope={choice.scope} onStateChange={setState}/>:<Plans phone={devices.find(d=>d.alias===(choice.device||device))} onStateChange={setState}/>}
    </div></main>;
}
