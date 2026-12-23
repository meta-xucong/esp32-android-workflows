import React,{useEffect,useState} from "react";
import {api,time,source,ongoing,Status} from "./common";
import {taskTitle,platformNames,platformSearch} from "./navigation";
import {historyCounts} from "./intent";
import {PublicInteraction} from "./PublicInteraction";
import {online} from "./Phone";

const labels={pending:"待处理",draft:"已存草稿",human:"人工处理",ignored:"无需回复",submitted:"已提交",unknown:"结果待核对"};
export const selectableReports=(list,platform="douyin")=>list.filter(r=>r.workflow?.startsWith(platform+"_")&&r.mode==="adb"&&["completed","partial"].includes(r.status)&&r.has_data&&Number(r.comments)>0);
export function CommentRows({entries,connected,onOpen,onDisposition,busy,filter,platform="douyin"}){
    const rows=entries.filter(r=>filter==="all"||["pending","draft","unknown"].includes(r.status));
    return <div className="recents">{rows.map(row=><article className="setting-section" key={row.key}>
        <small>{row.title} · {row.commenter_name||"未采到评论者昵称"}</small>
        <blockquote>{row.text}</blockquote><p>{labels[row.status]||"待核对"}</p>
        {row.context_stale&&<p className="warn">原内容有变化，请重新核对草稿。</p>}
        {row.knowledge_stale&&<p className="warn">资料已变化，请重新拟稿。</p>}
        {connected&&["pending","draft"].includes(row.status)&&<div className="actions">
            <button className="primary" disabled={busy} onClick={()=>onOpen(row)}>查看并回复</button>
            <button className="quiet" disabled={busy} onClick={()=>onDisposition(row,"human")}>交人工</button>
            <button className="quiet" disabled={busy} onClick={()=>onDisposition(row,"ignored")}>无需回复</button>
        </div>}
        {connected&&["human","ignored"].includes(row.status)&&<button className="quiet" disabled={busy} onClick={()=>onDisposition(row,"pending")}>恢复待处理</button>}
        {row.status==="unknown"&&<p className="warn">上次提交结果未确认，请在{platformNames[platform]}核对，不要重发。</p>}
    </article>)}{!rows.length&&<p className="hint">当前页没有符合筛选条件的评论。可以切换全部或下一页。</p>}</div>;
}

export function SocialRemote({platform,list,active:allActive=list.filter(ongoing),cfg,show,changeView,runOnPhone,started,go,stop,pending,statusUnknown=false,lastUpdate=null,onHistoryToggle=()=>{}}){
    const name=platformNames[platform];
    const reports=selectableReports(list,platform);
    const active=allActive.filter(r=>r.platform===platform||r.workflow?.startsWith(platform+"_"));
    const [report,setReport]=useState("");
    const [offset,setOffset]=useState(0);
    const [result,setResult]=useState(null);
    const [err,setErr]=useState("");
    const [busy,setBusy]=useState(false);
    const [filter,setFilter]=useState("pending");
    const [selected,select]=useState(null);
    const [reload,setReload]=useState(0);
    const current=reports.find(r=>r.run_id===report);
    const connected=!!current&&cfg.devices.some(d=>d.alias===current.device&&online(d));
    const query=current?new URLSearchParams({device:current.device,source_run:current.run_id,offset:String(offset)}).toString():"";
    useEffect(()=>{
        let live=true;setErr("");setResult(null);
        if(query)api(platform+"-comment-inbox?"+query).then(r=>{if(live)setResult(r)}).catch(e=>{if(live)setErr(e.message)});
        return ()=>{live=false};
    },[platform,query,reload]);
    async function disposition(row,mode){
        if(!connected||!current||busy)return;
        setBusy(true);setErr("");
        try{
            await api(platform+"-comment-disposition",{device:current.device,source_run:current.run_id,ref:row.ref,comment_id:row.id,disposition:mode,expected_status:row.status,revision:row.revision});
            setReload(n=>n+1);
        }catch(e){setErr(e.message)}finally{setBusy(false)}
    }
    return <main className="library simple-settings">
        <button className="simple-back" onClick={()=>changeView("home")}>返回遥控器</button>
        <header className="section-head"><div><h1>{name}遥控器</h1><p className="hint">在 Codex 交代任务，当前实时状态在这里显示。</p></div></header>
        {statusUnknown&&lastUpdate&&<p role="status">状态暂不可确认 · 上次更新 {time(lastUpdate,true)}</p>}
        {active.length?active.map(r=><section className="simple-running" key={r.run_id}><div><small>正在进行</small><h3>{taskTitle(r)}</h3><Status value={r.state}/><p className="hint">{source(r)}{historyCounts(r)?" · "+historyCounts(r):Number.isInteger(r.steps_done)?" · 已处理 "+r.steps_done+" 步":""}</p></div><div className="actions">{r.detail_available!==false&&<button className="primary" onClick={()=>go(r.run_id,platform)}>看进度</button>}<button className="quiet danger" disabled={pending||r.status==="stop_requested"||r.can_stop===false} onClick={()=>stop(r)}>{r.status==="stop_requested"?"正在停止":"停止"}</button></div></section>):<section className="simple-running" role="status"><div><small>当前状态</small><h3>{statusUnknown?(lastUpdate?"状态暂不可确认":"正在确认任务状态"):"空闲 · 等待任务"}</h3></div><button className="primary" onClick={()=>show({preset:platformSearch[platform]})}>开始搜索</button></section>}
        <details className="simple-fold"><summary>历史记录与导出</summary><button className="quiet" onClick={()=>changeView("tasks",platform)}>查看历史结果</button></details>
        <details className="simple-fold" onToggle={e=>onHistoryToggle(e.currentTarget.open)} open={selected?true:undefined}><summary>手动核对评论（可选）</summary>
        <section className="setting-section">
            <h2>待处理评论</h2><p className="hint">从已经采集的公开评论中选择要回复的内容，不代表{name}实时未读。AI 只拟稿，发送前由你确认。</p>
            <label>选择最近已保存的搜索<select disabled={busy||!!selected} value={report} onChange={e=>{setReport(e.target.value);setOffset(0)}}>
                <option value="">请选择</option>{reports.map(r=><option key={r.run_id} value={r.run_id}>{r.title} · {time(r.created_at)} · {source(r)} · {r.comments} 条评论</option>)}
            </select></label>
            {!reports.length&&<p>还没有可处理的{name}评论。先搜索{platform==="douyin"?"视频":"帖子"}并采集评论。</p>}
            {current&&!connected&&<p role="status">原手机未连接，只能查看保存记录，不能拟稿、改待办或发送。</p>}
            {result&&result.source_run===report&&result.platform===platform&&<><div className="section-head"><p>本份记录 {result.total_candidates} 个评论对象，当前页 {result.entries.length} 条。</p>
                <label>显示<select value={filter} onChange={e=>setFilter(e.target.value)}><option value="pending">待处理</option><option value="all">全部</option></select></label></div>
                {result.unavailable_on_page>0&&<p className="warn">本页 {result.unavailable_on_page} 条无法唯一定位，不提供回复。</p>}
                <CommentRows entries={result.entries} connected={connected} platform={platform} filter={filter} busy={busy} onOpen={row=>select(row)} onDisposition={disposition}/>
                <div className="actions">{result.previous!==null&&<button className="quiet" disabled={busy} onClick={()=>setOffset(result.previous)}>上一页</button>}{result.next!==null&&<button disabled={busy} className="quiet" onClick={()=>setOffset(result.next)}>下一页</button>}</div></>}
            {query&&!result&&!err&&<p role="status">正在读取本机记录…</p>}{err&&<p role="alert">{err}</p>}
        </section></details>
        {selected&&current&&<PublicInteraction key={selected.key} data={{device:current.device,run_id:current.run_id}} selection={{kind:"reply",row:{...selected,platform}}} started={started} readOnly={!connected} runOnPhone={runOnPhone} close={()=>{select(null);setReload(n=>n+1)}}/>}
    </main>;
}

export function DouyinInbox(props){return <SocialRemote key="douyin" {...props} platform="douyin"/>;}
export function XhsInbox(props){return <SocialRemote key="xhs" {...props} platform="xhs"/>;}
