import React, { useEffect, useState } from "react";
import { ArrowClockwise, CheckCircle, ChatText, Notebook, Pause, Play, Sparkle } from "@phosphor-icons/react";
import { api, platform, time } from "./common";

const phase = {empty:"未读到内容",discover:"等待筛选",draft:"等待拟稿",review:"等你处理",done:"已整理",cancelled:"已停止"};
const itemLabels = {hold:"需要你决定", drafted:"草稿", chosen:"已入选", kept:"已保留", selected:"等待拟稿",
    candidate:"候选", new:"待筛选", reserve:"候补", skip:"未入选", declined:"无需拟稿",
    dismissed:"已忽略", seen:"以前已处理", protected:"已有回复记录"};
const unit = {comment:"条评论",post:"篇作品",message:"条文字消息"};
const profileFields = {persona:"我的身份",rules:"做事规则",style:"说话风格",memory:"长期偏好"};
const stateOf = task => task.paused ? "已暂停" : phase[task.phase];
function taskHint(task) {
    if (task.paused || task.phase==="cancelled") return stateOf(task);
    const {hold,drafted} = task.counts;
    return [hold && hold+" 条待补充",drafted && drafted+" 份草稿待看"].filter(Boolean).join("，") || stateOf(task);
}

export function Introduction() {
    return <section className="helper-empty">
        <Sparkle weight="duotone" />
        <h2>先告诉 Codex 你想找什么</h2>
        <p>用已经采到的内容就能开始。比如在对话里说</p>
        <blockquote>从上次的报告里挑出 3 条值得跟进的评论，帮我写好回复，拿不准的留给我。</blockquote>
        <p>完成后，回来刷新就能看到草稿和需要你决定的问题。</p>
    </section>;
}

export function Profiles({ profiles }) {
    return <section className="helper-profiles">
        <p>需要修改时，直接在 Codex 里说“以后回复尽量简短，帮我记住”。已开始的任务沿用当时的设置。</p>
        {!profiles.length && <h2>还没有保存人设或偏好</h2>}
        {profiles.map(p => <article key={p.name}>
            <h2>{p.name}</h2>
            {Object.entries(profileFields).map(([key,label])=>p[key] &&
                <div key={key}><strong>{label}</strong><p>{p[key]}</p></div>)}
        </article>)}
    </section>;
}

export function ReviewItem({ item, editable, busy, change }) {
    const [editing, edit] = useState(false);
    const [text, set] = useState(item.draft || "");
    const content = item.content;
    const held = item.state === "hold";
    const decide = (choice, extra={}) => change("review",{number:item.number,choice,...extra});
    const label = held ? "补充这条需要的信息" : "修改草稿";
    return <article className="helper-item">
        <div className="helper-row"><small>{platform[item.platform] || item.platform} · {content.post_title || content.title || "作品"}</small>
            <strong>{itemLabels[item.state]}</strong></div>
        {content.parent && <small>上一条评论　{content.parent.text}</small>}
        {content.text && <p>{content.commenter_name && <b>{content.commenter_name}　</b>}{content.text}</p>}
        {item.reason && item.reason !== item.question && <p className="helper-why">{item.reason}</p>}
        {item.question && <p className={held ? "helper-question" : "helper-why"}>{item.question}</p>}
        {item.draft && !editing && <blockquote>{item.draft}</blockquote>}
        {editable && ["drafted","hold"].includes(item.state) &&
            <div className="helper-review">
                {editing && <textarea aria-label={label} placeholder={label} rows={3} maxLength={4000}
                    value={text} onChange={e=>set(e.target.value)} disabled={busy}/>}
                <div className="helper-buttons">
                    {editing ? <>
                        <button className="primary" disabled={!text.trim() || busy}
                            onClick={()=>decide(held?"clarify":"keep",{text})}>{held?"保存补充":"保存修改"}</button>
                        <button className="quiet" disabled={busy} onClick={()=>{edit(false);set(item.draft || "");}}>取消</button>
                    </> : <>
                        {!held && <button className="primary" disabled={busy} onClick={()=>decide("keep")}><CheckCircle />保留草稿</button>}
                        <button className={held?"primary":"quiet"} disabled={busy} onClick={()=>edit(true)}>{held?"补充信息":"修改"}</button>
                        <button className="helper-skip" disabled={busy} onClick={()=>decide("dismiss")}>忽略这条</button>
                    </>}
                </div>
            </div>}
    </article>;
}

export function TaskSummary({ task, change, busy }) {
    const {counts, total, kind, paused, policy} = task;
    const active = ["discover","draft"].includes(task.phase);
    const measure = kind==="post" ? "篇" : "条";
    const untouched = (counts.seen || 0) + (counts.protected || 0);
    return <section className="helper-summary">
        <div className="helper-row"><small>手机 · {task.device}{task.profile && "　"+task.profile}</small>
            <span className="helper-status">{stateOf(task)}</span></div>
        <h2>{task.goal}</h2>
        <p>{policy === "discover" ? "只筛选内容" : "筛选并写草稿"} · 最多选 {task.max_targets} {unit[kind]}</p>
        <p>{Object.entries(task.platforms).map(([key,count])=>(platform[key] || key)+" "+count+" "+unit[kind]).join("，")}
            {total>0 && "。共 "+total+" "+unit[kind]+"，已判断 "+(total-(counts.new || 0)-untouched)+" "+measure+"。"}
            {untouched>0 && "其中 "+untouched+" "+measure+"已有记录，已跳过。"}</p>
        {task.source_status==="partial" && <p className="helper-question">原任务只采到一部分内容，以下仅包含已保存的部分。</p>}
        {task.phase==="empty" && <p>这份报告里没读到可用的内容。可以回到我的任务查看原报告。</p>}
        {task.phase==="done" && counts.skip===total && <p>没有符合这次条件的内容。</p>}
        {task.phase==="cancelled" && <p>已经停止，之前整理的结果还在。</p>}
        {active && <>
            <p>{paused ? "后续结果已暂停接收。继续时会保留已完成的部分。" :
                "回到原来的 Codex 对话说“继续这个任务”，就能处理剩余内容。"}</p>
            <div className="helper-buttons">
                <button className="quiet" disabled={busy} onClick={()=>change(paused?"resume":"pause")}>
                    {paused ? <><Play />允许继续</> : <><Pause />暂停处理</>}
                </button>
                <button className="helper-skip" disabled={busy} onClick={()=>change("cancel")}>停止并保留结果</button>
            </div>
        </>}
        {kind==="message" && <p>为保护聊天内容，这里只显示数量。请在原来的 Codex 对话中查看和处理。</p>}
    </section>;
}

const start = {id:"",state:"",after:0};
export function Assistant({ notify }) {
    const [tab, choose] = useState("all");
    const [cursor, navigate] = useState(start);
    const [tick, refresh] = useState(0);
    const [data, show] = useState(null);
    const [error, fail] = useState("");
    const [busy, wait] = useState(false);
    const profiles = tab==="profiles";
    useEffect(()=>{
        let disposed = false;
        async function load() {
            fail("");
            if (profiles) return await api("assistant?view=profiles");
            const index = await api(tab==="attention" ? "assistant?view=attention" : "assistant");
            const list = index.jobs;
            const selected = list.find(t=>t.id===cursor.id) || list[0];
            if (!selected) return {...index,list};
            const states = Object.keys(itemLabels).filter(s=>selected.counts[s]);
            const focus = selected.phase==="draft" && selected.counts.selected && tab!=="attention" ? "selected" : states[0];
            const state = states.includes(cursor.state) && cursor.id===selected.id ? cursor.state : focus;
            const after = state===cursor.state && cursor.id===selected.id ? cursor.after : 0;
            const params = new URLSearchParams({id:selected.id,state:state||"",after});
            const task = await api("assistant?"+params);
            return {...index,list,task,state,after};
        }
        load().then(result=>{if(!disposed)show(result);},e=>{if(!disposed)fail(e.message);})
            .finally(()=>{if(!disposed)wait(false);});
        return ()=>{disposed=true;};
    },[tab,cursor,tick]);
    const task = data?.task;
    function move(next) {show(null);navigate(next);}
    async function change(operation, info={}) {
        if (!task || busy) return;
        wait(true);
        try {
            await api("assistant",{operation,id:task.id,revision:task.revision,...info});
            const clarify = info.choice==="clarify";
            notify(clarify ? "已保存补充。回到 Codex 说“继续这个任务”。" :
                operation==="review" ? "已在电脑上更新，未发送。" : "任务状态已更新。");
            move({id:task.id,state:clarify ? "" : data.state,after:0});
        } catch(e) {fail(e.message);wait(false);}
    }
    return <main className="helper">
        <div className="helper-shell">
            <div className="helper-row"><h1>我的助手</h1>
                <button className="quiet" disabled={busy} onClick={()=>{show(null);refresh(n=>n+1);}}><ArrowClockwise/>刷新</button>
            </div>
            <p className="helper-lead">在 Codex 里说出要求，在这里查看结果。草稿只存在电脑上，不会自动发送。</p>
            <nav className="helper-tabs" aria-label="助手内容">
                {[["all","最近任务"],["attention","待我处理"],["profiles","人设与偏好"]].map(([k,label])=>
                    <button key={k} disabled={busy} aria-pressed={k===tab} onClick={()=>{choose(k);move({...start});}}>{label}</button>)}
            </nav>
            {error && <p className="helper-question" role="alert">{error}</p>}
            {!data ? !error && <p role="status">正在读取本机资料…</p> :
                profiles ? <Profiles profiles={data.profiles}/> :
                !data.list.length ? tab==="attention" ? <section className="helper-empty"><CheckCircle/><h2>暂时没有需要你处理的内容</h2></section> :
                    <Introduction/> :
                <div className="helper-grid">
                    <nav className="helper-list" aria-label="助手任务列表">
                        {data.list.map(t=><button key={t.id} disabled={busy} aria-pressed={t.id===task.id}
                            onClick={()=>move({...start,id:t.id})}>
                            <span><ChatText weight="duotone"/>{t.goal}</span>
                            <small>{time(t.updated)} · {taskHint(t)}</small>
                        </button>)}
                        {data.more && <small>这里只显示最近 50 个任务。</small>}
                    </nav>
                    <section className="helper-detail">
                        <TaskSummary {...{task,busy,change}}/>
                        <nav className="helper-filter" aria-label="按结果查看">
                            {Object.entries(itemLabels).filter(([key])=>task.counts[key]).map(([key,label])=>
                                <button key={key} disabled={busy || task.kind==="message"} aria-pressed={data.state===key}
                                    onClick={()=>move({id:task.id,state:key,after:0})}>{label} {task.counts[key]}</button>)}
                        </nav>
                        {task.items.map(item=><ReviewItem key={task.id+"-"+item.number+"-"+task.revision}
                            {...{item,busy,change}} editable={!task.paused && task.phase!=="cancelled"}/>)}
                        {task.more && <button className="quiet" disabled={busy}
                            onClick={()=>move({id:task.id,state:data.state,after:task.items.at(-1).number})}>下一页</button>}
                        {data.after>0 && <button className="quiet" disabled={busy}
                            onClick={()=>move({id:task.id,state:data.state,after:0})}>回到第一页</button>}
                    </section>
                </div>}
        </div>
    </main>;
}
