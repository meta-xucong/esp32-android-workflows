import {Plans} from "./Plans";
import {Knowledge} from "./Knowledge";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { ArrowClockwise, CheckCircle, ChatText, Pause, Play, Sparkle } from "@phosphor-icons/react";
import { api, platform, time } from "./common";

const phase = {empty:"没找到可用内容",discover:"还没挑完",draft:"草稿还没写完",review:"等你查看",done:"已整理好",cancelled:"已停止"};
const itemLabels = {hold:"需要你补充", drafted:"待看草稿", chosen:"挑出的内容", kept:"已保留", selected:"等着写回复",
    candidate:"初步选中", new:"还没看", reserve:"符合要求但超出数量", skip:"这次没选", declined:"不用回复",
    repeated:"同一账号的其他评论", dismissed:"已忽略", seen:"以前已处理", protected:"已有回复记录"};
const unit = {comment:"条评论",post:"篇作品",message:"条文字消息"};
const profileFields = {persona:"我的身份",style:"说话风格",rules:"回复时注意",avoid:"不要说的内容",memory:"记住的偏好"};
const stateOf = task => task.paused ? "已暂停" : phase[task.phase];
function taskHint(task) {
    if (task.paused || task.phase==="cancelled") return stateOf(task);
    const {hold,drafted} = task.counts;
    return [hold && hold+" 条需要补充",drafted && drafted+" 份草稿待看"].filter(Boolean).join("，") || stateOf(task);
}

export function Introduction() {
    return <section className="helper-empty">
        <Sparkle weight="duotone" />
        <h2>先告诉 Codex 你想做什么</h2>
        <p>比如，想从上次搜到的评论里挑几条回复，就这样说</p>
        <blockquote>用上次搜的“AI 培训”，挑 3 条值得回的评论，帮我写好回复，先别发。</blockquote>
        <p>把“AI 培训”换成你搜过的词。Codex 写好后，这里会自动更新草稿。</p>
    </section>;
}

export function Profiles({ profiles }) {
    return <section className="helper-profiles">
        <p>告诉 Codex “以后回复简短一点，帮我记住”，下次就会用。说“只这次正式些”，就不会改变平时的写法。</p>
        {!profiles.length && <h2>还没有保存人设或偏好</h2>}
        {profiles.map(p => <article key={p.name}>
            <div className="helper-row"><h2>{p.name}</h2>{p.default && <span className="helper-status">新任务默认用这套</span>}</div>
            {Object.entries(profileFields).map(([key,label])=>p[key] &&
                <div key={key}><strong>{label}</strong><p>{p[key]}</p></div>)}
        </article>)}
    </section>;
}

export function ReviewItem({ item, editable, busy, change, onEditing=()=>{} }) {
    const [editing, edit] = useState(false);
    const onEditingRef=useRef(onEditing);onEditingRef.current=onEditing;
    useEffect(()=>()=>onEditingRef.current(item.number,false),[item.number]);
    function setEditing(value){onEditing(item.number,value);edit(value);}
    const [text, set] = useState(item.state==="hold"?"":item.draft || "");
    const [copied, showCopy] = useState("");
    async function copy() {
        try {
            await navigator.clipboard.writeText(item.draft);
            showCopy("已复制");
        } catch { showCopy("请选中草稿文字复制"); }
    }
    const editor = useRef(null);
    useEffect(()=>{
        if (editing) editor.current?.scrollIntoView({block:"nearest"});
    },[editing]);
    const content = item.content;
    const parentText = content.parent?.text?.trim();
    const previousReply = {unknown:"上次提交后没收到结果，不会自动重发。",submitted:"之前已提交，是否送达还不确定。",
        pending:"已有回复在等待处理。",preparing:"已有回复在处理中。"}[content.previous_reply];
    const subject = content.ref != null ? "这篇作品" : "这条评论";
    const previousWork = {drafted:"之前为"+subject+"写过草稿。",kept:"之前为"+subject+"保留过草稿。",
        chosen:"之前选过"+subject+"。",dismissed:"之前忽略了"+subject+"。"}[item.previous];
    const held = item.state === "hold";
    const decide = (choice, extra={}) => change("review",{number:item.number,choice,...extra});
    const label = held ? "补充这条需要的信息" : "修改草稿";
    return <article className="helper-item">
        <div className="helper-row"><small>{platform[item.platform] || item.platform} · {content.post_title || content.title || "作品"}</small>
            <strong>{itemLabels[item.state]}</strong></div>
        {(content.post_excerpt || content.earlier?.length > 0) && <details className="helper-why">
            <summary>{content.earlier?.length ? "看看前面聊了什么" : "看看作品内容"}</summary>
            {content.post_excerpt && <p><b>作品摘录　</b>{content.post_excerpt}</p>}
            {content.earlier?.map((line,i)=><p key={i}><b>{line.commenter_name || "网友"}　</b>
                {line.text}{line.truncated && "…"}</p>)}
        </details>}
        {parentText ? <>
            {content.context_issue && <small>{content.context_issue==="limit" ? "只列出最近几条对话。" : "更早的对话不完整。"}</small>}
            <small>这条评论回复的是　{content.parent.commenter_name && content.parent.commenter_name+"　"}{parentText}</small>
        </> : (content.depth > 0 || content.context_issue) && <small>这是对另一条评论的回复，没读到原评论。</small>}
        {content.text && <p>{content.commenter_name && <b>{content.commenter_name}　</b>}{content.text}</p>}
        {(previousReply || previousWork) && <small>{previousReply || previousWork}</small>}
        {item.reason && item.reason !== item.question && <p className="helper-why">
            {["chosen","drafted","kept","selected"].includes(item.state) && <b>为什么选这条　</b>}{item.reason}</p>}
        {item.question && <p className={held ? "helper-question" : "helper-why"}>{item.question}</p>}
        {item.draft && (!editing || held) && <blockquote><small>
            {held || item.state==="selected" ? "之前的草稿" : item.state==="kept" ? "已保留的草稿" : "建议这样回"}
        </small>{item.draft}</blockquote>}
        {item.state==="kept" && <div className="helper-buttons">
            <button className="quiet" onClick={copy}>复制草稿</button><small role="status">{copied}</small>
        </div>}
        {editable && ["drafted","hold"].includes(item.state) &&
            <div className="helper-review" ref={editor}>
                {editing && <textarea autoFocus aria-label={label} placeholder={label} rows={3} maxLength={4000}
                    value={text} onChange={e=>set(e.target.value)} disabled={busy}/>}
                <div className="helper-buttons">
                    {editing ? <>
                        <button className="primary" disabled={!text.trim() || busy}
                            onClick={()=>decide(held?"clarify":"keep",{text})}>{held?"保存补充":"保存草稿"}</button>
                        <button className="quiet" disabled={busy} onClick={()=>{setEditing(false);set(held?"":item.draft || "");}}>取消</button>
                    </> : <>
                        {!held && <button className="primary" disabled={busy} onClick={()=>decide("keep")}><CheckCircle />保留草稿</button>}
                        <button className={held?"primary":"quiet"} disabled={busy} onClick={()=>setEditing(true)}>{held?"补充信息":"修改草稿"}</button>
                        <button className="helper-skip" disabled={busy} onClick={()=>decide("dismiss")}>忽略这条</button>
                    </>}
                </div>
            </div>}
        {item.can_restore && editable && !editing &&
            <button className="helper-skip" disabled={busy} onClick={()=>decide("restore")}>换回上一版</button>}
    </article>;
}

export function TaskSummary({ task, change, busy, focus=false, readOnly=false }) {
    const {counts, total, kind, paused, policy} = task;
    const active = ["discover","draft"].includes(task.phase);
    const measure = kind==="post" ? "篇" : "条";
    const untouched = (counts.seen || 0) + (counts.protected || 0);
    if (focus && kind!=="message") return <section className="helper-focus">
        <h2>{task.goal}</h2>
        <small>{task.device} · 共 {total} {unit[kind]}{task.source_status==="partial" && " · 上次只保存了一部分"}</small>
    </section>;
    return <section className="helper-summary">
        <div className="helper-row"><small>{kind!=="message" && task.keyword &&
            <>{task.searched_at && time(task.searched_at)+" "}搜的「{task.keyword}」 · </>}
            {task.device}{task.profile && " · "+task.profile}</small>
            <span className="helper-status">{stateOf(task)}</span></div>
        <h2>{task.goal}</h2>
        {task.phase!=="review" && task.phase!=="done" && <p>最多挑 {task.max_targets} {unit[kind]}，{policy === "discover" ? "只列清单。" : "帮你写回复草稿。"}</p>}
        {task.authors && (task.authors.known>0 || task.authors.unknown>0) &&
            <p>{task.authors.known>0 && "选中的评论来自 "+task.authors.known+" 个可区分的平台账号。"}
                {task.authors.unknown>0 && "选中的评论里有 "+task.authors.unknown+" 条看不到账号，无法确定人数。"}</p>}
        {total>0 && <p>{Object.entries(task.platforms).map(([key,count])=>(platform[key] || key)+" "+count+" "+unit[kind]).join("，")}
            {Object.keys(task.platforms).length>1 && "，合计 "+total+" "+unit[kind]}。
            {"已看过 "+(total-(counts.new || 0)-untouched)+" "+measure+"。"}
            {untouched>0 && "另有 "+untouched+" "+measure+"以前处理过，这次跳过了。"}</p>}
        {task.source_status==="partial" && <p className="helper-question">上次只保存了一部分内容。这次只整理了保存下来的部分。</p>}
        {task.phase==="empty" && <p>上次没保存可用的{kind==="comment"?"评论":kind==="post"?"作品":"文字消息"}。可以到“我的任务”看看上次的结果。</p>}
        {task.phase==="done" && counts.skip===total && <p>没有符合这次条件的内容。</p>}
        {task.phase==="cancelled" && <p>已经停止，之前整理的结果还在。</p>}
        {active && !readOnly && <>
            <p>{paused ? "之前的结果都在。想继续时，点“恢复任务”，再回 Codex 说“接着做”。" :
                "想接着做，回到原来的 Codex 对话说“继续这个任务”。"}</p>
            <div className="helper-buttons">
                <button className="quiet" disabled={busy} onClick={()=>change(paused?"resume":"pause")}>
                    {paused ? <><Play />恢复任务</> : <><Pause />暂停处理</>}
                </button>
                <button className="helper-skip" disabled={busy} onClick={()=>change("cancel")}>停止并保留结果</button>
            </div>
        </>}
        {kind==="message" && <p>为保护聊天内容，这里只显示数量。请在原来的 Codex 对话中查看和处理。</p>}
    </section>;
}

export function ResultFilters({ task, state, busy, select, tab }) {
    const states = Object.keys(itemLabels).filter(k=>task.counts[k] &&
        (tab!=="attention" || ["hold","drafted"].includes(k)));
    if (tab==="kept") return null;
    if (task.kind==="message" || !states.length) return null;
    const primary = states.length<=3 ? states : states.filter(k=>
        ["hold","drafted","chosen","kept"].includes(k) || state===k);
    const rest = states.filter(k=>!primary.includes(k));
    const button = k=><button key={k} disabled={busy} aria-pressed={state===k}
        onClick={()=>select(k)}>{itemLabels[k]} {task.counts[k]} {["drafted","kept"].includes(k)?"份":task.kind==="post"?"篇":"条"}</button>;
    return <nav className="helper-filter" aria-label="按结果查看">
        {primary.map(button)}
        {rest.length>0 && <details key={state}><summary>其他结果</summary>{rest.map(button)}</details>}
    </nav>;
}

const start = {id:"",state:"",after:0};
export function AllCaughtUp({ saved, open }) {
    return <section className="helper-empty">
        <CheckCircle/>
        <h2>暂时没有需要你处理的内容</h2>
        <p>{saved ? "草稿已保存在电脑上，没有发送。" : "之前整理好的内容都在“最近任务”里。"}</p>
        <button className="quiet" onClick={open}>{saved ? "查看刚保留的草稿" : "查看最近任务"}</button>
    </section>;
}

export function Assistant({requestedId="",readOnly=false,startTab="attention"}={}) {
    const [tab, choose] = useState(requestedId?"all":startTab);
    const [offset, setOffset] = useState(0);
    const [cursor, navigate] = useState(()=>({...start,id:requestedId}));
    const [tick, refresh] = useState(0);
    const [data, show] = useState(null);
    const [error, fail] = useState("");
    const [receipt, report] = useState("");
    const [busy, wait] = useState(false);
    const busyRef=useRef(busy);busyRef.current=busy;
    const editingRef=useRef(new Set());
    const [editCount,setEditCount]=useState(0);
    const onEditing=useCallback((number,value)=>{if(value)editingRef.current.add(number);else editingRef.current.delete(number);setEditCount(editingRef.current.size);},[]);
    const profiles = tab==="profiles";
    const knowledge = tab==="knowledge"&&!readOnly;
    const plans = tab==="plans"&&!readOnly;
    useEffect(()=>{if(readOnly&&["knowledge","plans"].includes(tab)){choose("all");setOffset(0);navigate({...start,id:requestedId});}},[readOnly,tab,requestedId]);
    useEffect(()=>{
        let disposed = false, timer, reading=false;
        if(knowledge||plans)return;
        async function load() {
            if(readOnly){
                const id=requestedId;
                const first=await api("assistant?"+new URLSearchParams({id,offline:"1"}));
                const states=Object.keys(itemLabels).filter(s=>first.counts[s]);
                const state=states.includes(cursor.state)?cursor.state:states[0];
                const after=state===cursor.state?cursor.after:0;
                const task=state?await api("assistant?"+new URLSearchParams({id,offline:"1",state,after})):first;
                return {list:[first],task,state,after,more:false};
            }
            if (profiles) return await api("assistant?view=profiles");
            const index = await api("assistant?view="+tab+"&offset="+offset);
            let list = index.jobs;
            let match = list.find(t=>t.id===cursor.id);
            // A Codex deep link must resolve even if the task is older than the
            // first history page. Never substitute a different task silently.
            if (tab==="all"&&cursor.id&&!match) {
                match=await api("assistant?"+new URLSearchParams({id:cursor.id}));
                list=[match,...list];
            }
            if (cursor.reopen && !match) throw Error("暂时找不到刚保留的草稿。请回到“最近任务”查看。");
            const selected = match || list[0];
            if (!selected) return {...index,list};
            const states = Object.keys(itemLabels).filter(s=>selected.counts[s]);
            const state = tab==="kept" ? "kept" :
                states.includes(cursor.state) && cursor.id===selected.id ? cursor.state : states[0];
            const after = state===cursor.state && cursor.id===selected.id ? cursor.after : 0;
            const params = new URLSearchParams({id:selected.id,state:state||"",after});
            const task = await api("assistant?"+params);
            return {...index,list,task,state,after};
        }
        const idle=()=>!document.hidden&&!busyRef.current&&!editingRef.current.size;
        async function refreshNow(force=false){
            if(disposed||reading||!force&&!idle())return;
            reading=true;
            try{const result=await load();if(!disposed&&(force||idle())){show(result);fail("");}}
            catch(e){if(!disposed&&(force||idle()))fail(e.message);}
            finally{reading=false;if(!disposed&&force)wait(false);}
        }
        function next(){clearTimeout(timer);if(!disposed)timer=setTimeout(async()=>{await refreshNow();next();},5000);}
        function visible(){if(!document.hidden)refreshNow();}
        document.addEventListener("visibilitychange",visible);window.addEventListener("focus",visible);
        refreshNow(true).finally(next);
        return ()=>{disposed=true;clearTimeout(timer);document.removeEventListener("visibilitychange",visible);window.removeEventListener("focus",visible);};
    },[tab,cursor,tick,offset,readOnly,requestedId]);
    const task = data?.task;
    function move(next, message="") {report(message);show(null);navigate(next);}
    function switchTab(nextTab, next=start) {choose(nextTab);setOffset(0);move({...next});}
    async function change(operation, info={}) {
        if (!task || busy || readOnly) return;
        wait(true);
        try {
            await api("assistant",{operation,id:task.id,revision:task.revision,...info});
            const clarify = info.choice==="clarify";
            const message = {pause:"已暂停，之前的结果都在。",resume:"已恢复。回到 Codex 说“继续这个任务”。",
                cancel:"已停止，之前的结果都在。",keep:"草稿已保存在电脑上，未发送。",dismiss:"这条已忽略。",
                restore:"已换回上一版，其他草稿都没变。",
                clarify:"已保存补充。回到 Codex 说“继续这个任务”。"};
            if (offset) setOffset(0);
            move({id:task.id,state:clarify ? "" : data.state,after:0,
                saved:info.choice==="keep" ? info.number : null}, message[info.choice || operation]);
        } catch(e) {fail(e.message);wait(false);}
    }
    return <main className="helper">
        <div className="helper-shell">
            <div className="helper-row"><h1>待处理</h1>
                <button className="quiet" disabled={busy||!!editCount} onClick={()=>{report("");show(null);refresh(n=>n+1);}}><ArrowClockwise/>刷新</button>
            </div>
            <p className="helper-lead" role="status">
                {receipt && !(cursor.saved && data?.list?.length===0) ? receipt :
                    "在 Codex 里说出要求，在这里看结果。草稿只保存在电脑上，不会自动发送。"}
            </p>
            <nav className="helper-tabs" aria-label="助手内容">
                {[["attention","待我处理"],["all","所有记录"],["kept","已保存草稿"]].filter(([k])=>!readOnly||k==="all").map(([k,label])=><button key={k} disabled={busy||!!editCount} aria-pressed={k===tab} onClick={()=>switchTab(k)}>{label}</button>)}
                {!readOnly&&<details className="helper-advanced" open={profiles||knowledge||plans?true:undefined}><summary>AI 设置</summary>{[["profiles","人设与偏好"],["knowledge","业务资料"],["plans","独立 AI 计划"]].map(([k,label])=><button key={k} disabled={busy||!!editCount} aria-pressed={k===tab} onClick={()=>switchTab(k)}>{label}</button>)}</details>}
            </nav>
            {error && <p className="helper-question" role="alert">{error}</p>}
            {plans ? <Plans refreshKey={tick}/> : knowledge ? <Knowledge refreshKey={tick}/> : !data ? !error && <p role="status">正在查找电脑上的记录…</p> :
                profiles ? <Profiles profiles={data.profiles}/> :
                !data.list.length ? offset>0 ? <button className="quiet" onClick={()=>switchTab(tab)}>回到最新任务</button> :
                tab==="kept" ? <section className="helper-empty">
                    <ChatText/><h2>还没有保留的草稿</h2><p>看到满意的回复时，点“保留草稿”，以后就能在这里找到。</p>
                    <button className="quiet" onClick={()=>switchTab("attention")}>去看待处理的内容</button>
                </section> :
                tab==="attention" ? <AllCaughtUp saved={cursor.saved} open={()=>
                    cursor.saved ? switchTab("kept",{id:cursor.id,state:"kept",after:cursor.saved-1,reopen:true}) : switchTab("all")
                }/> :
                    <Introduction/> :
                <div className="helper-grid">
                    <nav className="helper-list" aria-label="助手任务列表">
                        {data.list.map(t=><button key={t.id} disabled={busy||!!editCount} aria-pressed={t.id===task.id}
                            onClick={()=>move({...start,id:t.id})}>
                            <span><ChatText weight="duotone"/>{t.goal}</span>
                            <small>{t.kind!=="message" && t.keyword && <>「{t.keyword}」 · </>}{time(t.updated)} · {tab==="kept"?t.counts.kept+" 份已保留":taskHint(t)}</small>
                        </button>)}
                        {data.more && <button disabled={busy} onClick={()=>{setOffset(offset+50);move({...start});}}>查看更早的任务</button>}
                        {offset>0 && <button disabled={busy} onClick={()=>{setOffset(offset-50);move({...start});}}>查看更新的任务</button>}
                    </nav>
                    <section className="helper-detail">
                        {tab==="kept" ? <section className="helper-summary">
                            <div className="helper-row"><small>{task.device} · {time(task.updated)}</small>
                                <span className="helper-status">仅保存在电脑上</span></div>
                            <h2>{task.goal}</h2>
                            <p>这次保留了 {task.counts.kept} 份草稿。复制只会把文字放到剪贴板，不会发送。</p>
                        </section> : <TaskSummary {...{task,busy,change,readOnly}} focus={tab==="attention"}/>}
                        <ResultFilters task={task} state={data.state} busy={busy||!!editCount} tab={tab}
                            select={state=>move({id:task.id,state,after:0})}/>
                        {task.items.map(item=><ReviewItem key={task.id+"-"+item.number+"-"+task.revision}
                            {...{item,busy,change,onEditing}} editable={!readOnly&&!task.paused && task.phase!=="cancelled"}/>)}
                        {task.more && <button className="quiet" disabled={busy}
                            onClick={()=>move({id:task.id,state:data.state,after:task.items.at(-1).number})}>下一页</button>}
                        {data.after>0 && <button className="quiet" disabled={busy}
                            onClick={()=>move({id:task.id,state:data.state,after:0})}>
                            {cursor.reopen?"查看这次保留的所有草稿":"回到第一页"}</button>}
                    </section>
                </div>}
        </div>
    </main>;
}
