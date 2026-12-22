import React, { useEffect, useState } from "react";
import { api } from "./common";
import { online } from "./Phone";

const running = state => state === "running" || state === "stop_requested";
const sessionKey = device => "phoneflow/wechat-inbox/" + device;

export function ConversationMessages({context}){
    return <>
        <p className="hint">{Number.isInteger(context.new_visible_start)?"已标出上一份已处理记录之后的可见消息。":"当前可见或近期消息。"}尚不能精确确定微信原生未读边界；请核对原话。{context.unclassified_lines>0?"部分内容无法识别发言方。":""}{context.history_gap?"前文可能不完整。":""}</p>
            <ol>{context.messages.map((msg,i)=><li key={i}>{i===context.new_visible_start&&<p className="hint"><strong>上次已处理记录之后</strong></p>}{i===context.current_turn_start&&<p className="hint"><strong>本轮客户发言</strong></p>}<strong>{msg.speaker==="customer"?"客户":msg.speaker==="operator"?"我":"未识别"}</strong>：{msg.text||"非文字消息"}</li>)}</ol>
    </>;
}

export function WechatInbox({ devices, runOnPhone, started }) {
    const [alias, choose] = useState("");
    const device = alias || devices[0]?.alias || "";
    return <main className="home library">
        <div className="section-head"><h1>微信客服</h1></div>
        {devices.length > 1 && <label>使用手机 <select value={device} onChange={e => choose(e.target.value)}>
            {devices.map(d => <option key={d.alias} value={d.alias}>{d.alias}</option>)}
        </select></label>}
        {device && <Inbox key={device} {...{device,runOnPhone,started}}
            connected={devices.some(d => d.alias === device && online(d))} />}
    </main>;
}

function Inbox({ device, runOnPhone, started, connected }) {
    const [data, setData] = useState(null);
    const [selected,setSelected]=useState("");
    const [manualName,setManualName]=useState("");
    const [editing, setEditing] = useState(false);
    const [form, setForm] = useState("");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [status, setStatus] = useState(null);
    const [rid, setRid] = useState(() => sessionStorage.getItem(sessionKey(device)) || "");
    const [kind,setKind]=useState(()=>sessionStorage.getItem(sessionKey(device)+"/kind")||"");
    const query = new URLSearchParams({device}).toString();
    useEffect(() => {
        let active = true;
        api("wechat-inbox?" + query).then(d => {
            if (active) { setData(d); setForm(d.names.join("\n")); }
        }).catch(e => { if (active) setError(e.message); });
        return () => { active = false; };
    }, [query]);
    useEffect(() => {
        if (!started || started.device !== device) return;
        sessionStorage.setItem(sessionKey(device), started.id); sessionStorage.setItem(sessionKey(device)+"/kind",started.kind||""); setKind(started.kind||"");
        setStatus(null);
        setRid(started.id);
    }, [device, started]);
    useEffect(() => {
        if (!rid) return;
        let active = true;
        let timer;
        let failures = 0;
        async function poll() {
            try {
                const next = await api("wechat-scan-status?" + query + "&id=" + encodeURIComponent(rid));
                if (!active) return;
                failures = 0;
                setError("");
                setStatus(next);
                if (running(next.status)) timer = setTimeout(poll, 1000);
                else {
                    sessionStorage.removeItem(sessionKey(device)); sessionStorage.removeItem(sessionKey(device)+"/kind");
                    const d = await api("wechat-inbox?" + query);
                    if (active) setData(d);
                }
            } catch (e) {
                if (!active) return;
                setError(e.message);
                if (++failures < 3) timer = setTimeout(poll, 3000);
                else setStatus({status:"unknown"});
            }
        }
        poll();
        return () => { active = false; clearTimeout(timer); };
    }, [query, rid, device]);
    const active = !!rid && (!status || running(status.status));
    async function perform(action, body) {
        if (busy) return;
        setBusy(true);
        setError("");
        try {
            if (["wechat-scan","wechat-read","wechat-send"].includes(action)) await runOnPhone(action, body);
            else if (action === "stop") await api(action, body);
            else {
                const d = await api(action, body);
                setData(d);
                setForm(d.names.join("\n"));
                setEditing(false);
            }
        } catch (e) { setError(e.message); }
        finally { setBusy(false); }
    }
    return <section className="callout" aria-label="微信客服收件箱">
        <p>手机 · {device}{data?.account === "main" ? " · 主微信" : data?.account ? " · " + data.account : ""}</p>
        <p className="hint">扫描可见的未读标记；部分手机会先用微信自带的未读跳转。不打开对话、不读取聊天正文、不发消息。</p>
        {data && (editing || !data.names.length) && <form onSubmit={e => {
            e.preventDefault();
            perform("wechat-scope", {device, names:form.split("\n").map(n => n.trim()).filter(Boolean)});
        }}>
            <label className="wechat-scope-input">要处理的微信会话（每行填一个全名）
                <textarea value={form} onChange={e => setForm(e.target.value)} rows={3} maxLength={5050} />
            </label>
            <div className="actions"><button className="primary" disabled={busy || active}>保存范围</button>
                {editing && <button type="button" className="quiet" onClick={() => {
                    setForm(data.names.join("\n")); setEditing(false);
                }}>取消</button>}
            </div>
        </form>}
        {data && !!data.names.length && !editing && <div className="actions">
            <button className="primary" disabled={busy || active || status?.status === "unknown" || !connected} onClick={() => perform("wechat-scan", {device})}>
                扫描未读
            </button>
            {active && kind==="wechat-send" ? <span>正在提交，请勿重复操作</span> : active ? <button className="quiet danger" disabled={busy || !status || status.status === "stop_requested"}
                onClick={() => perform("stop", {device,run_id:rid})}>停止扫描</button> :
                <button className="quiet" onClick={() => setEditing(true)}>管理扫描范围（{data.names.length}）</button>}
        </div>}
        {active && <p role="status">{kind==="wechat-send"?"正在提交微信消息…":"正在处理微信任务…"}</p>}
        {status && !active && <p role="status">{status.unsupported ? "这台手机的微信列表暂未识别，不能判断有没有未读。已保留原收件箱。" :
            status.send ? (status.send_state==="submitted" ? "已提交消息，不等同于送达。" :
                status.send_state==="unknown" ? "提交结果不确定，请在微信核对，不要重发。" : "未提交消息，检查会话与草稿。") :
            status.context_read && status.status === "completed" ? "会话读取完成，识别到 " + (status.count || 0) + " 条可见消息。" :
            status.status === "completed" ? (status.partial ? "只读完部分列表。" : "本次已按范围扫描。") +
                " 扫到 " + (status.count || 0) + " 个有未读标记的会话。未扫到的区域不计入。" :
                "本次扫描未完成，已保留原收件箱。可重新扫描。"}</p>}
        {error && <p role="alert" className="bad">{error}</p>}
        {status?.status === "unknown" && <button className="quiet" onClick={() => location.reload()}>重新查看扫描状态</button>}
        {data?.names.length>0&&<details><summary>主动处理指定会话</summary>
            <select value={manualName} onChange={e=>setManualName(e.target.value)} aria-label="选择会话">
                <option value="">请选择</option>{data.names.map(n=><option value={n} key={n}>{n}</option>)}
            </select>
            <button className="quiet" disabled={!manualName||active||busy}
                onClick={()=>perform("wechat-manual",{device,name:manualName})}>加入待办（不打开微信）</button>
        </details>}
        <h2>待回复</h2>
        {data?.items.length ? <ul>{data.items.map(item => <li key={item.name}>
            <strong>{item.name}</strong> · {item.state === "send_unknown" ? "提交结果不确定，请检查微信" : item.state === "manual" ? "手动加入待办" : item.state === "needs_review" ? "发现疑似未读，需核对会话" :
                item.count === null ? "有未读，条数不明" : "发现时有 " + item.count + " 条未读"}
            <button className="quiet" onClick={()=>setSelected(selected===item.name?"":item.name)}>{selected===item.name?"收起":"处理"}</button>
            {selected===item.name&&<ContextCard key={item.name} {...{device,item,active,perform}} refreshKey={data}/>}
        </li>)}</ul> : <p className="hint">{data ? "还没有记录到待回复会话。" : "正在读取本机收件箱…"}</p>}
        {data?.handled?.length>0 && <details><summary>已处理（{data.handled.length}）</summary>
            <ul>{data.handled.map(item=><li key={item.name}>{item.name} · 已提交</li>)}</ul>
        </details>}
    </section>;
}

function ContextCard({device,item,active,perform,refreshKey}) {
    const [context,setContext]=useState(null);
    const [draft,setDraft]=useState("");
    const [error,setError]=useState("");
    const [saved,setSaved]=useState(false);
    const query=new URLSearchParams({device,name:item.name});
    useEffect(()=>{
        if (!item.context_available) return;
        let live=true;
        api("wechat-context?"+query).then(d=>{
            if(live){setContext(d.context);setDraft(d.context?.draft||"");setSaved(false);}
        }).catch(e=>{if(live)setError(e.message)});
        return ()=>{live=false};
    },[device,item.name,item.context_available,refreshKey]);
    async function save(){
        try{
            const d=await api("wechat-draft",{device,name:item.name,revision:context.revision,text:draft,expected_draft:context.draft});
            setContext(d.context);setSaved(true);setError("");
        }catch(e){setError(e.message)}
    }
    return <section className="wechat-context">
        <button className="quiet" disabled={active} onClick={()=>perform("wechat-read",{device,name:item.name})}>
            {context?"重新读取会话":"读取会话"}（会标为已读）
        </button>
        {context && <>
            <ConversationMessages context={context}/>
            {context.review_reason&&<p className="warn">需要人工处理：{context.review_reason}</p>}
            <label className="wechat-scope-input">回复草稿（仅本机）
                <textarea rows={3} value={draft} maxLength={4000} onChange={e=>{setDraft(e.target.value);setSaved(false)}} />
            </label>
            {context.draft_stale&&<p className="warn">{context.knowledge_stale?"引用的业务资料已变更或过期，请重新核对后拟稿。":"会话内容已变化，请根据最新原话检查旧草稿。"}</p>}
            <button className="quiet" disabled={active||context.refresh_required} onClick={save}>保存草稿</button>
            {saved&&<p role="status">已保存，未发送。</p>}
            {context.send_state ? <p role="status">{context.send_state==="submitted"?"这份回复已提交":"这份回复结果不确定，请在微信核对"}</p> :
                <button className="primary" disabled={active||!draft.trim()||draft!==context.draft||context.draft_stale||context.refresh_required}
                    onClick={()=>perform("wechat-send",{device,name:item.name,revision:context.revision,text:draft,confirm:true})}>发送给 {item.name}</button>}
        </>}
        {error&&<p role="alert">{error}</p>}
    </section>
}
