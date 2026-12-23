import React, { useEffect, useRef, useState } from "react";
import { BeamSurface } from "./BeamSurface";
import { api } from "./common";
import { online, phoneName, Unlock, initialDevice } from "./Phone";

const running = state => state === "running" || state === "stop_requested";
const sessionKey = device => "phoneflow/wechat-inbox/" + device;
const sessionRead=key=>{try{return sessionStorage.getItem(key)||"";}catch{return "";}};
const sessionSet=(key,value)=>{try{sessionStorage.setItem(key,value);}catch{}};
const sessionClear=key=>{try{sessionStorage.removeItem(key);}catch{}};
export function rememberWechatRun(device,id,kind){sessionSet(sessionKey(device),id);sessionSet(sessionKey(device)+"/kind",kind||"");}
const contentTypes={image:"图片",voice:"语音",file:"文件",video:"视频",sticker:"表情",system:"系统提示",unreadable:"无法读取的气泡"};

export function MediaDraftChoice({choices=[],model,value="",busy=false,onChange}){
    if(!choices.length||!model?.ready||!model?.allow_private)return null;
    return <label>参考附件（可选）<select aria-label="选择本轮附件" value={value} disabled={busy} onChange={e=>onChange(e.target.value)}>
        <option value="">仅参考聊天文字</option>{choices.map(c=><option key={c.index} value={String(c.index)}>第 {c.index+1} 条 · {contentTypes[c.kind]}{c.filename?" · "+c.filename:c.duration_seconds?" · "+c.duration_seconds+" 秒":""}</option>)}
    </select><small>每次选一条；识别不清会提示你，不会自动发送。</small></label>;
}

export function ConversationMessages({context}){
    return <>
        <p className="hint">{Number.isInteger(context.new_visible_start)?"已标出上一份已处理记录之后的可见消息。":"当前可见或近期消息。"}尚不能精确确定微信原生未读边界；请核对原话。{context.unclassified_lines>0?"部分内容或发言方无法识别，请核对。":""}{context.history_gap?"前文可能不完整。":""}</p>
            <ol>{context.messages.map((msg,i)=><li key={i}>{i===context.new_visible_start&&<p className="hint"><strong>上次已处理记录之后</strong></p>}{i===context.current_turn_start&&<p className="hint"><strong>本轮客户发言</strong></p>}{context.media_choices?.some(c=>c.index===i)&&<small>第 {i+1} 条 · </small>}<strong>{msg.speaker==="customer"?"客户":msg.speaker==="operator"?"我":"未识别"}</strong>：{msg.text||(contentTypes[msg.type]||"非文字消息")+(msg.type==="voice"&&msg.transcript?"（已原生转写）":"（正文未读取）")}{msg.filename&&<p className="hint">文件名：{msg.filename}</p>}{msg.transcript&&<p className="hint">微信原生语音转写：{msg.transcript}（请核对）</p>}{msg.quote_text&&<p className="hint">引用消息（不是本轮新正文）：{msg.quote_text}</p>}</li>)}</ol>
    </>;
}

export function DispositionButtons({state,disabled,dirty,refreshRequired,onChoose}){
    if(state==="handoff")return <div className="actions"><button className="quiet" disabled={disabled} onClick={()=>onChoose("reopen")}>恢复待办</button><button className="quiet" disabled={disabled||refreshRequired} onClick={()=>onChoose("no_reply")}>无需回复</button></div>;
    if(!["pending","unread","manual","needs_review","reopened"].includes(state))return null;
    return <><div className="actions"><button className="quiet" disabled={disabled||dirty||refreshRequired} onClick={()=>onChoose("handoff")}>转人工</button><button className="quiet" disabled={disabled||dirty||refreshRequired} onClick={()=>onChoose("no_reply")}>无需回复</button></div>{dirty&&<p className="hint">先保存已编辑的草稿，再改变会话处理状态。</p>}</>;
}

export function WechatInbox({ devices, runOnPhone, started, onConnect }) {
    const [alias, choose] = useState(()=>initialDevice(devices));
    useEffect(()=>{if(!alias){const next=initialDevice(devices);if(next)choose(next);}},[alias,devices]);
    const device = alias;
    const selectedDevice=devices.find(d=>d.alias===device);
    const connected=online(selectedDevice);
    return <main className="home library simple-wechat">
        <div className="section-head"><h1>微信消息</h1></div><p className="intro">先找到未读消息，再让 AI 帮你准备回复。不会自动发送。</p>
        {!connected&&<div className="simple-offline-note" role="status">手机未连接，已打开的原话和草稿会留在本页。 <button className="quiet" onClick={onConnect}>连接手机</button></div>}
        {devices.length > 1 && (!device||!online(devices.find(d=>d.alias===device))||devices.filter(online).length>1) && <label>使用手机 <select value={device} onChange={e => choose(e.target.value)}>
            <option value="">请选择手机</option>{devices.map(d => <option key={d.alias} value={d.alias}>{phoneName(d)}{online(d)?"":" · 未连接"}</option>)}
        </select></label>}
        {selectedDevice&&selectedDevice.status!=="changed" && <Inbox key={device+":"+(selectedDevice.profiles?.wechat||"")} {...{device,runOnPhone,started}} deviceLabel={phoneName(selectedDevice)||device} connected={connected} />}
    </main>;
}

function Inbox({ device, deviceLabel, runOnPhone, started, connected }) {
    const [data, setData] = useState(null);
    const [selected,setSelected]=useState("");
    const [manualName,setManualName]=useState("");
    const [editing, setEditing] = useState(false);
    const [form, setForm] = useState("");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [status, setStatus] = useState(null);
    const [rid, setRid] = useState(() => sessionRead(sessionKey(device)));
    const [kind,setKind]=useState(()=>sessionRead(sessionKey(device)+"/kind"));
    const query = new URLSearchParams({device}).toString();
    useEffect(() => {
        if(!connected||data)return;
        let active = true;
        api("wechat-inbox?" + query).then(d => {
            if (active) { setData(d); setForm(d.names.join("\n")); }
        }).catch(e => { if (active) setError(e.message); });
        return () => { active = false; };
    }, [query,connected,!!data]);
    useEffect(() => {
        if (!started || started.device !== device) return;
        rememberWechatRun(device,started.id,started.kind); setKind(started.kind||"");
        setStatus(null);
        setRid(started.id);
    }, [device, started]);
    useEffect(() => {
        if (!rid||!connected) return;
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
                    sessionClear(sessionKey(device)); sessionClear(sessionKey(device)+"/kind");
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
    }, [query, rid, device, connected]);
    const active = !!rid && (!status || running(status.status));
    async function perform(action, body) {
        if (busy||(!connected&&action!=="stop")) return;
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
    return <section className="wechat-inbox" aria-label="微信客服收件箱">
        <p className="wechat-device-line">手机 · {deviceLabel}{data?.account === "main" ? " · 主微信" : data?.account ? " · " + data.account : ""}</p>
        <p className="hint">点击扫描未读，只找有新消息的会话，不打开聊天、不发送。</p>
        {data && (editing || !data.names.length) && <form onSubmit={e => {
            e.preventDefault();
            perform("wechat-scope", {device, names:form.split("\n").map(n => n.trim()).filter(Boolean)});
        }}>
            <label className="wechat-scope-input">填写要处理的联系人或群（每行一个全名）
                <textarea value={form} onChange={e => setForm(e.target.value)} rows={3} maxLength={5050} />
            </label>
            <div className="actions"><button className="primary" disabled={!connected||busy || active}>保存联系人</button>
                {editing && <button type="button" className="quiet" onClick={() => {
                    setForm(data.names.join("\n")); setEditing(false);
                }}>取消</button>}
            </div>
        </form>}
        {data && !!data.names.length && !editing && <div className="actions">
            <BeamSurface className="beam-cta" palette="forest" size="line" strength={.68} duration={5} radius={8} active={!busy&&!active&&status?.status!=="unknown"&&connected}>
                <button className="primary" disabled={busy || active || status?.status === "unknown" || !connected} onClick={() => perform("wechat-scan", {device})}>扫描未读</button>
            </BeamSurface>
            {active && kind==="wechat-send" ? <span>正在提交，请勿重复操作</span> : active ? <button className="quiet danger" disabled={busy || !status || status.status === "stop_requested"}
                onClick={() => perform("stop", {device,run_id:rid})}>{kind==="wechat-read"?"停止读取":"停止扫描"}</button> :
                <button className="quiet" disabled={!connected} onClick={() => setEditing(true)}>管理联系人（{data.names.length}）</button>}
        </div>}
        {active && <p role="status">{kind==="wechat-send"?"正在提交微信消息…":kind==="wechat-read"?"正在读取会话…":"正在扫描未读消息…"}</p>}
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
            <button className="quiet" disabled={!connected||!manualName||active||busy}
                onClick={()=>perform("wechat-manual",{device,name:manualName})}>加入待办（不打开微信）</button>
        </details>}
        <h2 className="inbox-heading">待回复 {data?.items.length??""}</h2>
        {data?.items.length ? <ul className="inbox-list">{data.items.map(item => <li key={item.name}>
            <div className="conversation-row"><div><strong>{item.name}</strong><small>{item.state === "send_unknown" ? "提交结果不确定，请检查微信" : item.state === "handoff" ? "已转人工，AI 不再处理" : item.state === "reopened" ? "已恢复待办，待人工核对" : item.state === "manual" ? "手动加入待办" : item.state === "needs_review" ? "发现疑似未读，需核对会话" :
                item.count === null ? "有未读，条数不明" : "发现时有 " + item.count + " 条未读"}</small></div>
            <button className="quiet" disabled={busy||active} onClick={()=>{
                if(selected===item.name){setSelected("");return;}
                setSelected(item.name);
                if(connected&&!item.context_available&&["pending","manual","unread","needs_review","reopened"].includes(item.state))perform("wechat-read",{device,name:item.name});
            }}>{selected===item.name?"收起":!item.context_available&&connected&&["pending","manual","unread","needs_review","reopened"].includes(item.state)?"读取会话（标为已读）":"查看"}</button></div>
            {selected===item.name&&<ContextCard key={item.name} {...{device,item,active,perform}} busy={busy} refreshKey={data} connected={connected}/>}
        </li>)}</ul> : <p className="hint">{data ? "还没有记录到待回复会话。" : connected?"正在读取本机收件箱…":"连接手机后查看收件箱。"}</p>}
        {data?.handled?.length>0 && <details><summary>已处理（{data.handled.length}）</summary>
            <ul>{data.handled.map(item=><li key={item.name}>{item.name} · {item.state==="no_reply"?"无需回复（没有发送消息）":"已提交"}{item.state==="no_reply"&&item.revision&&<button className="quiet" disabled={!connected||active||busy} onClick={()=>perform("wechat-disposition",{device,name:item.name,revision:item.revision,expected_state:item.state,operation:"reopen"})}>恢复待办</button>}</li>)}</ul>
        </details>}
    </section>;
}

function ContextCard({device,item,active,busy,perform,refreshKey,connected}) {
    const [context,setContext]=useState(null);
    const [draft,setDraft]=useState("");
    const edited=useRef(false);
    const [error,setError]=useState("");
    const [saved,setSaved]=useState(false);
    const [model,setModel]=useState(null),[drafting,setDrafting]=useState(false),[generated,setGenerated]=useState(null),[note,setNote]=useState(""),[useKnowledge,setUseKnowledge]=useState(false),[scope,setScope]=useState("默认业务");
    const [mediaUnlock,setMediaUnlock]=useState(null);
    const [mediaChoice,setMediaChoice]=useState("");
    const selectedMedia=context?.media_choices?.find(c=>String(c.index)===mediaChoice);
    const inspectImage=selectedMedia?.kind==="image",inspectVoice=selectedMedia?.kind==="voice",inspectFile=selectedMedia?.kind==="file";
    const query=new URLSearchParams({device,name:item.name});
    useEffect(()=>{
        if (!item.context_available||!connected) return;
        let live=true;
        api("wechat-context?"+query).then(d=>{
            if(live){setContext(d.context);if(!edited.current)setDraft(d.context?.draft||"");setModel(d.draft_model);setSaved(false);setGenerated(null);setNote(edited.current?"已保留未保存的草稿，请核对最新原话后再保存。":"");setMediaChoice("");setMediaUnlock(null);setDrafting(false);}
        }).catch(e=>{if(live)setError(e.message)});
        return ()=>{live=false};
    },[device,item.name,item.context_available,refreshKey,connected]);
    async function save(){
        if(!connected)return;
        try{
            const d=await api("wechat-draft",{device,name:item.name,revision:context.revision,text:draft,expected_draft:context.draft,...(generated!==null?{knowledge_refs:generated}:{})});
            setContext(d.context);edited.current=false;setSaved(true);setGenerated(null);setError("");
        }catch(e){setError(e.message)}
    }
    function receiveDraft(d){
            const preview=d.image_preview==="viewer"?"已参考核对过的大图预览。":d.image_preview==="thumbnail"?"仅参考可见缩略图，细节可能不足。":d.file_preview?.coverage==="partial_visible_excerpt"?"已参考文件当前可见文字，未确认全文。"+(d.file_preview.excerpt_truncated?"部分文字受长度限制。":""):d.file_preview?"已参考文件 "+d.file_preview.read_pages+"／"+(d.file_preview.total_pages||"?")+" 页可见文字。"+(d.file_preview.missing_pages?.length?" 未覆盖第 "+d.file_preview.missing_pages.join("、")+" 页。":"")+(d.file_preview.truncated_text_pages?.length?"其中部分页文字受长度限制，未完整读取。":""):d.voice_preview?"已参考微信原生语音转写。"+(d.voice_preview.new_conversion?"新转写已显示，保存/发送前请重新读取原话。":""):"";
            if(d.text){edited.current=true;setDraft(d.text);setSaved(false);setGenerated(d.knowledge_refs||[]);setNote("AI 已拟稿，请核对后保存；未发送。"+preview+(d.knowledge_refs?.length?" 已附确认资料引用。":"")+(d.unconfirmed_facts?.length?" 待人工核实："+d.unconfirmed_facts.join("、")+"。":""));}
            else setNote(preview+"AI 需要更多信息："+d.reason);
    }
    async function generate(){
        if(!context||!connected)return;
        const body={device,name:item.name,revision:context.revision,expected_draft:context.draft,confirmed:true,...(selectedMedia?{media_index:selectedMedia.index}:{}),...(inspectImage?{inspect_image:true}:{}),...(inspectVoice?{inspect_voice:true}:{}),...(inspectFile?{inspect_file:true}:{}),...(useKnowledge&&scope.trim()?{knowledge_scope:scope.trim()}:{})};
        setDrafting(true);setError("");setNote("");
        try{receiveDraft(await api("wechat-ai-draft",body));setDrafting(false);}
        catch(e){
            if(["locked","manual","unknown"].includes(e.phone))setMediaUnlock({name:"wechat-ai-draft",body,challenge:e.challenge,message:e.message});
            else{setError(e.message);setDrafting(false);}
        }
    }
    const blocked=["handoff","no_reply","send_unknown","handled"].includes(item.state);
    function dispose(operation){if(context||!item.context_available)perform("wechat-disposition",{device,name:item.name,revision:context?.revision||null,expected_seen:item.seen,expected_state:item.state,operation});}
    return <section className="wechat-context">
        {!connected&&<p className="hint" role="status">原手机已断开，已读取的文字与草稿仍保留。连接后再读附件或发送。</p>}
        <button className="quiet" disabled={!connected||active||busy||drafting||blocked} onClick={()=>perform("wechat-read",{device,name:item.name})}>
            {context?"重新读取会话":"读取会话"}（会标为已读）
        </button>
        {!item.context_available&&["pending","unread","manual","needs_review","reopened","handoff"].includes(item.state)&&<p className="hint">{item.state==="handoff"?"已转人工，尚未读取正文。":"无法读取或暂不处理时，可以直接转人工。"} <button className="quiet" disabled={!connected||active||busy||drafting} onClick={()=>dispose(item.state==="handoff"?"reopen":"handoff")}>{item.state==="handoff"?"恢复待办":"转人工（不读取）"}</button></p>}
        {context && <>
            <div className="wechat-original"><h3>聊天原话</h3><ConversationMessages context={context}/></div>
            {context.review_reason&&<p className="warn">需要人工处理：{context.review_reason}</p>}
            {item.state==="handoff"&&<p className="hint">已转人工：保留原话和已保存草稿，不自动拟稿或发送。恢复待办后重新读取会话。</p>}
            <label className="wechat-scope-input reply-editor">回复草稿（尚未发送）
                <textarea rows={3} value={draft} maxLength={4000} disabled={drafting||active||busy||blocked} onChange={e=>{edited.current=true;setDraft(e.target.value);setSaved(false)}} />
            </label>
            {context.draft_stale&&<p className="warn">{context.knowledge_stale?"引用的业务资料已变更或过期，请重新核对后拟稿。":"会话内容已变化，请根据最新原话检查旧草稿。"}</p>}
            {!blocked&&<><p className="hint">{model?.ready&&model.allow_private?"用 "+model.model+" 拟稿，仅供核对；不会发送。"+(model.provider==="harness"?" 当前助手需在线。":""):"可在我的助手设置模型并允许选定微信文字；也可手写。"}</p>
            {model?.ready&&model.allow_private&&<details className="simple-fold"><summary>使用业务资料（可选）</summary><label><input type="checkbox" style={{display:"inline",width:"auto",marginRight:8}} checked={useKnowledge} disabled={drafting} onChange={e=>setUseKnowledge(e.target.checked)}/>允许查阅选定的已确认业务资料</label>{useKnowledge&&<label>资料范围<input value={scope} maxLength={80} disabled={drafting} onChange={e=>setScope(e.target.value)}/><small>如有需要，最多增加一次模型请求；不使用其他范围。</small></label>}</details>}
            {context.media_choices?.length>0&&model?.ready&&model.allow_private&&<details className="simple-fold" open={mediaChoice?true:undefined}><summary>参考聊天附件（可选）</summary><MediaDraftChoice choices={context.media_choices} model={model} value={mediaChoice} busy={!connected||active||busy||drafting} onChange={setMediaChoice}/></details>}
            <div className="actions draft-controls"><button className="primary" disabled={!connected||active||busy||drafting||context.refresh_required||!!context.send_state||!model?.ready||!model?.allow_private||useKnowledge&&!scope.trim()} onClick={generate}>{drafting?(inspectImage?"正在读取图片并拟稿…":inspectFile?"正在读取文件并拟稿…":inspectVoice?"正在转写语音并拟稿…":"AI 正在拟稿…"):"AI 拟稿"}</button>
            <button className="quiet" disabled={!connected||active||busy||drafting||context.refresh_required||!!context.send_state} onClick={save}>保存草稿</button></div>{note&&<p role="status">{note}</p>}
            {saved&&<p role="status">已保存，未发送。</p>}
            {context.send_state ? <p role="status">{context.send_state==="submitted"?"这份回复已提交":"这份回复结果不确定，请在微信核对"}</p> :
                <button className="primary" disabled={!connected||active||busy||drafting||!draft.trim()||draft!==context.draft||context.draft_stale||context.refresh_required}
                    onClick={()=>perform("wechat-send",{device,name:item.name,revision:context.revision,text:draft,confirm:true})}>发送给 {item.name}</button>}</>}
            {["handoff","pending","unread","manual","needs_review","reopened"].includes(item.state)&&<details className="simple-fold"><summary>其他处理方式</summary><DispositionButtons state={item.state} disabled={!connected||active||busy||drafting||!!context.send_state} dirty={draft!==context.draft} refreshRequired={context.refresh_required} onChoose={dispose}/></details>}
            {item.state==="send_unknown"&&<p role="status">这份回复结果不确定，请在微信核对，不允许重复提交。</p>}
        </>}
        {mediaUnlock&&<Unlock request={mediaUnlock} ready={false} refresh={()=>{}} close={()=>{setMediaUnlock(null);setDrafting(false)}} onDone={d=>{setMediaUnlock(null);setDrafting(false);receiveDraft(d)}}/>}
        {error&&<p role="alert">{error}</p>}
    </section>
}
