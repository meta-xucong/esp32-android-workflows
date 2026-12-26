import React,{useEffect,useRef,useState} from "react";
import {api,Modal} from "./common";

const names={xhs:"小红书",douyin:"抖音"};
export const interactionLocked=(entry,outcome="")=>entry?.state==="submitted"||entry?.state==="unknown"||/^(暂时不能确认|提交结果不确定|已提交)/.test(outcome);
export function PublicInteraction({data,selection,started,runOnPhone,close,readOnly=false,inputBlocked=false}){
    const {row,kind}=selection;
    const forward=kind==="forward";
    const draft=kind==="comment"||kind==="reply";
    const [recipient,setRecipient]=useState("");
    const [note,setNote]=useState("");
    const request={device:data.device,source_run:data.run_id,platform:row.platform,ref:row.ref,kind,
        ...(kind==="reply"?{comment_id:row.id}:{}),...(forward?{recipient:recipient.trim(),...(row.platform==="xhs"&&note.trim()?{note:note.trim()}: {})}: {})};
    const query=new URLSearchParams(request).toString();
    const [entry,setEntry]=useState(null);
    const [text,setText]=useState("");
    const [pending,setPending]=useState(false),inFlight=useRef(false);
    const [generated,setGenerated]=useState(null);
    const [running,setRunning]=useState(false);
    const [outcome,setOutcome]=useState("");
    const [error,setError]=useState("");
    const label=kind==="like"?"点赞":kind==="reply"?"回复":forward?"转发":"评论";
    useEffect(()=>{
        let live=true;
        setEntry(null);setError("");setOutcome("");setGenerated(null);
        if(forward&&!recipient.trim())return;
        api("public-interaction?"+query).then(r=>{
            if(live){setEntry(r);setText(r.text||"");}
        }).catch(e=>{if(live)setError(e.message)});
        return ()=>{live=false};
    },[query]);
    useEffect(()=>{
        if(!started||!entry||started.key!==entry.key)return;
        let live=true,timer;
        setRunning(true);
        async function poll(){
            try{
                const s=await api("public-interaction-status?"+new URLSearchParams({device:request.device,id:started.id}));
                if(!live)return;
                if(["running","stop_requested"].includes(s.status)){
                    timer=setTimeout(poll,900);return;
                }
                setOutcome(s.send_state==="submitted"?"已提交，是否显示请以平台为准。":
                    s.send_state==="unknown"?"提交结果不确定，请到平台检查，不要再提交。":"没有提交，原草稿已保留。"+(s.reason?"原因："+s.reason:""));
                setRunning(false);
                const e=await api("public-interaction?"+query);
                if(live)setEntry(e);
            }catch(e){if(live){setOutcome("暂时不能确认提交状态，请勿重复操作。");setError(e.message);setRunning(false);}}
        }
        poll();
        return()=>{live=false;clearTimeout(timer)};
    },[started?.id,entry?.key,query]);
    async function save(){
        if(!entry||readOnly||inFlight.current||running||interactionLocked(entry,outcome))return;
        inFlight.current=true;setPending(true);setError("");
        try{
            const r=await api("public-draft",{...request,revision:entry.revision,text,...(generated!==null?{knowledge_refs:generated.refs,ai_binding:generated.binding}:{})});
            setEntry(r);setText(r.text);setGenerated(null);setOutcome("已存在此电脑，尚未公开发送。");
        }catch(e){setError(e.message);}finally{inFlight.current=false;setPending(false);}
    }
    async function generate(){
        if(!entry||readOnly||inFlight.current||running||interactionLocked(entry,outcome))return;
        inFlight.current=true;setPending(true);setError("");
        try{
            const result=await api("public-ai-draft",{...request,revision:entry.revision,confirmed:true});
            if(result.text){setText(result.text);setGenerated({refs:result.knowledge_refs||[],binding:result.ai_binding||null});setOutcome("AI 已拟稿，请核对后保存；尚未发送。");}
            else setOutcome("AI 需要更多信息："+result.reason);
        }catch(e){setError(e.message);}finally{inFlight.current=false;setPending(false);}
    }
    async function submit(){
        if(!entry||inFlight.current||running||blocked||(draft&&(!text.trim()||text!==entry.text)))return;
        inFlight.current=true;setPending(true);setError("");
        try{
            const result=await runOnPhone("public-send",{...request,revision:entry.revision,text:entry.text,confirm:true});
            if(result?.run_id)setRunning(true);
        }catch(e){setError(e.message);}finally{inFlight.current=false;setPending(false);}
    }
    const draftLocked=interactionLocked(entry,outcome);
    const blocked=readOnly||inputBlocked||entry?.submission_available===false||entry?.knowledge_stale||entry?.context_stale||draftLocked||
        (forward&&(entry?.target.recipient!==recipient.trim()|| (row.platform==="xhs"&&(entry?.target.note||"")!==note.trim())));
    return <Modal title={names[row.platform]+" · "+label} close={()=>!running&&!pending&&close()}>
        <section className="form-scroll public-interaction">
            <p>手机 · {data.device}　使用这台手机当前登录的账号</p>
            {inputBlocked&&!readOnly&&<p role="status">硬件输入尚未认证，草稿保留，暂不能发送。</p>}
            {entry?.submission_available===false&&<p role="status">原回复位置尚未确认，仅查看和拟稿。</p>}
            {readOnly&&<p role="status">原手机已断开，草稿保留，连接后核对再处理。</p>}
            <h3>{entry?.target.title||row.title}</h3>
            <p>{entry?.target.author||row.author_name}</p>
            {kind==="reply"&&<blockquote><strong>回复 {entry?.target.commenter||row.commenter_name||"原评论（昵称未采到）"} 的评论：</strong><br/>{entry?.target.comment||row.text}</blockquote>}
            <p className="hint">{kind==="like"?"这次只给指定作品点赞，不会取消已有点赞。":forward?"通过"+names[row.platform]+"私信分享此作品给一个指定联系人，不会发到公开动态。":"这条内容会公开显示，其他平台用户能看到。"}</p>
            {forward&&<label>平台内联系人昵称
                <input type="text" value={recipient} maxLength={80} placeholder="输入准确昵称" disabled={running||pending||entry?.state==="unknown"} onChange={e=>setRecipient(e.target.value)}/>
            </label>}
            {forward&&row.platform==="xhs"&&<label>分享备注（选填）<input type="text" value={note} maxLength={500} disabled={running||pending||entry?.state==="unknown"} onChange={e=>setNote(e.target.value)}/><small>带备注的分享适用于原生面板中已有的近期联系人。</small></label>}
            {draft&&entry&&<label>本地草稿（可让当前 Codex 按已设人设拟写）
                <textarea rows={4} maxLength={1000} value={text} onChange={e=>setText(e.target.value)} disabled={readOnly||running||pending||draftLocked} />
            </label>}
            {draft&&entry&&<p className="hint">{entry.draft_model?.ready?"用 "+entry.draft_model.model+" 拟稿，不会发送。"+(entry.draft_model.provider==="harness"?" 当前助手需在线。":""):"先在高级菜单的 AI 设置中配置模型，或直接手写。"}</p>}
            <div className="actions">
                {draft&&<button className="quiet" disabled={readOnly||!entry?.draft_model?.ready||pending||running||draftLocked} onClick={generate}>{pending?"请稍候…":"AI 拟稿"}</button>}
                {draft&&<button className="quiet" disabled={readOnly||!entry||pending||running||draftLocked||!text.trim()||text===entry.text&&!entry.context_stale}
                    onClick={save}>保存草稿</button>}
                <button className="primary" disabled={!entry||pending||running||blocked||
                    (draft&&(!text.trim()||text!==entry.text))}
                    onClick={submit}>{kind==="like"?"给这个作品点赞":kind==="reply"?"公开回复这条评论":forward?"转发给 "+recipient.trim():"公开发表评论"}</button>
            </div>
            {running&&<p role="status">正在处理指定作品，请勿重复操作。</p>}
            {entry?.context_stale&&<p role="alert">原评论或讨论关系已变化，请核对后重新保存草稿。</p>}
            {entry?.knowledge_stale&&<p role="alert">引用的业务资料已变化，请重新查询并拟稿。</p>}
            {entry?.state==="submitted"&&<p role="status">此操作已提交。</p>}
            {entry?.state==="unknown"&&<p role="alert">上次提交结果不确定，不允许自动重发。</p>}
            {outcome&&<p role="status">{outcome}</p>}
            {error&&<p role="alert">{error}</p>}
        </section>
    </Modal>;
}
