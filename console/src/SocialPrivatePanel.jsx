import React,{useEffect,useRef,useState} from 'react';
import {api} from './common';
import {online,remoteInputReady} from './Phone';

const labels={idle:'等待新消息',pending:'待处理',reading:'读取中',understood:'已理解',needs_review:'需要核对',submitting:'等待确认',submitted:'已提交 · 待核对',unknown:'结果未知 · 不重发',confirmed:'已回复',manual_handled:'已由人工回复',manual_closed:'已人工核对 · 不补发',media_review:'内容待人工核对',revoked:'授权已撤销'};
const mediaLabels={image:'图片',voice:'语音',file:'文件',video_attachment:'视频附件',quote:'引用',unreadable:'未知内容',text:'文字不完整'};
const outcome={no_contacts:'还没有已授权联系人',no_unread:'本次没有新的私信',account_changed:'当前账号不在授权范围内',completed:'本次处理完成',partial:'部分完成，请核对待办',needs_review:'需要核对原会话，未确认的发送不会重试',interrupted:'已暂停，待办保留',bound:'已绑定联系人'};

export function privateSummaryText(summary){
    const done=summary.results?.filter(r=>r.status==='confirmed'||r.status==='submitted').length||0;
    return [
        summary.status==='no_unread'&&summary.coverage==='bounded_visible'?'本次查看范围内没有新私信':outcome[summary.status]||'本次处理结束',
        summary.results?`已确认或提交 ${done} 条`:'',
        summary.remaining_count?`下轮 ${summary.remaining_count} 人`:'',
        summary.remaining_unseen?`列表未显示 ${summary.remaining_unseen} 项`:'',
        summary.unseen_contacts?`尚有 ${summary.unseen_contacts} 位联系人未查到`:'',
        summary.continuation?'下一轮将继续查看更深的名单':'',
        summary.scan_limit_reached?'已到本次安全扫描上限，未覆盖名单请人工核对':'',
        summary.remaining_review?`待人工核对 ${summary.remaining_review} 项`:'',
        summary.reason||''
    ].filter(Boolean).join(' · ');
}

function ManualCloseButton({disabled,onResolve}){
    const [confirm,setConfirm]=useState(false);
    if(!confirm)return <button className="quiet" disabled={disabled} onClick={()=>setConfirm(true)}>人工核对本轮</button>;
    return <div className="help-block"><small>确认已检查手机，本轮不再自动补发。原草稿不删除，新来信仍可处理。</small><div className="actions"><button className="quiet" disabled={disabled} onClick={async()=>{await onResolve();setConfirm(false);}}>确认不补发</button><button className="text-btn" onClick={()=>setConfirm(false)}>取消</button></div></div>
}

function ManualAttachmentDraft({row,disabled,onSubmit}){
    const [content,setContent]=useState({}),[checked,setChecked]=useState(false);
    const choices=row.review_choices||[];
    const supplied=choices.filter(c=>typeof content[c.number]==='string'&&content[c.number].trim())
        .map(c=>({number:c.number,kind:c.kind,source:c.source,text:content[c.number].trim(),confirmed:true}));
    const total=supplied.reduce((sum,c)=>sum+c.text.length,0);
    if(!choices.length||!row.review_ref)return null;
    return <details className="simple-fold"><summary>补充已核对附件内容（可选）</summary>
        <small>只有你实际听过、读过或看过的内容才能填写。未提供的附件仍标记为未读取，不自动发送。</small>
        {choices.map(c=><label key={c.number}>第 {c.number} 条 · {mediaLabels[c.kind]||'附件'}<textarea rows={2} maxLength={3500} value={content[c.number]||''} disabled={disabled} onChange={e=>{setContent(v=>({...v,[c.number]:e.target.value}));setChecked(false);}}/></label>)}
        <label><input type="checkbox" checked={checked} disabled={disabled} onChange={e=>setChecked(e.target.checked)}/>我已核对填写的文字与对应附件一致</label>
        {(total>10000||supplied.length>8)&&<small role="alert">本轮最多提供 8 项、共 10000 字，请保留与回复最相关的内容。</small>}
        <button className="quiet" disabled={disabled||!checked||!supplied.length||total>10000||supplied.length>8} onClick={()=>onSubmit(supplied)}>根据已核对内容拟稿</button>
    </details>
}

export function SocialPrivatePanel({platform,devices,active,runOnPhone,refreshKey=0,inputBlocked=false}){
    const [phone,setPhone]=useState(''),[name,setName]=useState(''),[test,setTest]=useState(false);
    const [state,setState]=useState(null),[error,setError]=useState(''),[working,setWorking]=useState(false),workingRef=useRef(false),[revision,bump]=useState(0);
    const [noticeFields,setNoticeFields]=useState({title:'',author_name:'',commenter_name:'',text:'',depth:0,parent_commenter_name:'',parent_text:'',reviewed:false}),[linked,setLinked]=useState(null),linkToken=useRef(0);
    const available=devices.filter(online),alias=phone||(devices.length===1?devices[0].alias:available.length===1?available[0].alias:'');
    const connected=available.some(d=>d.alias===alias),inputReady=remoteInputReady(devices.find(d=>d.alias===alias))&&!inputBlocked,running=active.some(r=>r.device===alias);
    useEffect(()=>{linkToken.current+=1;setState(null);setError('');setLinked(null);setNoticeFields({title:'',author_name:'',commenter_name:'',text:'',depth:0,parent_commenter_name:'',parent_text:'',reviewed:false})},[platform,alias]);
    useEffect(()=>{
        let disposed=false,timer;
        if(!alias)return;
        const load=async()=>{
            try{const result=await api('social-private?'+new URLSearchParams({platform,device:alias}));if(!disposed){setState(result);if([result.job?.status,result.notice_job?.status,result.preview_job?.status].some(s=>s==='running'||s==='stop_requested'))timer=setTimeout(load,1500);}}
            catch(e){if(!disposed)setError(e.message);}
        };load();return()=>{disposed=true;clearTimeout(timer)};
    },[platform,alias,revision,running,refreshKey]);
    useEffect(()=>{linkToken.current+=1;setLinked(null);setNoticeFields(f=>({...f,reviewed:false}))},[state?.notice_job?.run_id]);
    useEffect(()=>{const j=state?.job;if(j?.operation==='bind'&&j.status==='completed'&&j.result?.status==='bound'&&j.result.name)setName(v=>v.trim()===j.result.name?'':v)},[state?.job?.run_id,state?.job?.status]);
    async function launch(operation,body){
        if(!inputReady||running||workingRef.current)return;
        workingRef.current=true;setWorking(true);setError('');
        try{const result=await runOnPhone(operation,{device:alias,platform,...body});if(result?.pendingUnlock||result?.stale)return;bump(n=>n+1);if(operation==='social-private-bind'&&result?.run_id)setName('');}
        catch(e){setError(e.message);}finally{workingRef.current=false;setWorking(false);}
    }
    async function revoke(row){
        if(workingRef.current)return;workingRef.current=true;setWorking(true);setError('');
        try{await api('social-private-revoke',{device:alias,platform,account:row.account,contact:row.id});bump(n=>n+1);}
        catch(e){setError(e.message);}finally{workingRef.current=false;setWorking(false);}
    }
    async function takeover(row,held){
        if(workingRef.current||(!held&&running))return;workingRef.current=true;setWorking(true);setError('');
        try{await api('social-private-hold',{device:alias,platform,account:row.account,contact:row.id,held});bump(n=>n+1);}
        catch(e){setError(e.message);}finally{workingRef.current=false;setWorking(false);}
    }
    async function resolveUnknown(row){
        if(workingRef.current||running||!row.resolution_request)return;
        workingRef.current=true;setWorking(true);setError('');
        try{await api('social-private-resolve',{device:alias,platform,account:row.account,contact:row.id,request_id:row.resolution_request,reviewed:true});bump(n=>n+1);}
        catch(e){setError(e.message);}finally{workingRef.current=false;setWorking(false);}
    }
    function updateNotice(key,value){setLinked(null);setNoticeFields(f=>({...f,[key]:value,...(key==='reviewed'?{}:{reviewed:false})}))}
    async function linkOriginal(draft){
        if(workingRef.current||running||!noticeFields.reviewed||!state?.notice_job?.run_id)return;
        workingRef.current=true;setWorking(true);setError('');const token=++linkToken.current;
        const {title,author_name,commenter_name,text,depth,parent_commenter_name,parent_text}=noticeFields;
        try{const result=await api(draft?'social-notification-draft':'social-notification-associate',{device:alias,platform,job_id:state.notice_job.run_id,title,author_name,commenter_name,text,depth,reviewed:true,...(depth?{parent_commenter_name,parent_text}:{})});if(token===linkToken.current)setLinked(result);}
        catch(e){if(token===linkToken.current)setError(e.message);}finally{workingRef.current=false;setWorking(false);}
    }
    const linkReady=noticeFields.reviewed&&['title','author_name','commenter_name','text'].every(k=>noticeFields[k].trim())&&(!noticeFields.depth||noticeFields.parent_commenter_name.trim()&&noticeFields.parent_text.trim());
    const enabled=(state?.contacts||[]).filter(c=>c.enabled),actionable=enabled.filter(c=>!c.held&&c.status!=='media_review'),job=state?.job,summary=job?.result;
    return <section className="setting-section social-private-panel">
        <div className="section-head"><div><h2>AI 私信回复</h2><p className="hint">只回复已授权的联系人。转发的帖子和视频会先打开理解，再回复。</p></div></div>
        {devices.length>1&&<label>使用手机<select value={alias} disabled={running||working} onChange={e=>setPhone(e.target.value)}><option value="">请选择手机</option>{devices.map(d=><option key={d.alias} value={d.alias}>{d.label||d.alias}{online(d)?' · 可用':' · 未连接'}</option>)}</select></label>}
        <p>{alias?connected?(state?'本机已授权 '+enabled.length+' 人':'正在读取授权状态'):'手机未连接':'请选择一台已连接手机'}</p>
        {connected&&!inputReady&&<p role="status">{devices.find(d=>d.alias===alias)?.input_mode==="hardware"?"硬件输入尚未认证，仍可查看或撤销授权。":"设备任务状态暂不可确认。"}</p>}
        <div className="actions"><button className="primary" disabled={!inputReady||!actionable.length||running||working} onClick={()=>launch('social-private-once',{send:true})}>回复未读（一次）</button></div>
        <small>仅处理当前登录账号，本次最多 3 位已授权联系人，按轮次公平处理。人工接管及未读取附件不会自动回复。</small>
        {job&&['running','stop_requested'].includes(job.status)&&<p role="status">{job.phase} · {job.status==='stop_requested'?'正在停止':'进行中'}</p>}
        {summary&&<p role="status">{privateSummaryText(summary)}</p>}
        <details className="simple-fold"><summary>联系人设置</summary>
            <p className="hint">将联系人保持在该平台消息列表中。输入准确昵称，程序会核实原生账号再建立授权。</p>
            <label>联系人昵称<input value={name} maxLength={80} onChange={e=>setName(e.target.value)} placeholder="输入准确昵称" disabled={running||working}/></label>
            <label><input type="checkbox" checked={test} onChange={e=>setTest(e.target.checked)} disabled={running||working}/> 测试回复加“ESP32芯片测试”</label>
            <button className="quiet" disabled={!inputReady||!name.trim()||running||working} onClick={()=>launch('social-private-bind',{name:name.trim(),test,authorized:true})}>绑定并授权回复</button>
            {enabled.map(c=><div key={c.account+'/'+c.id}><div className="section-head"><div><strong>{c.name}</strong><p className="hint">账号尾号 {c.account.slice(-4)} · {c.held?'人工接管中':labels[c.status]||'等待核对'}{c.status==='media_review'&&c.review_types?.length?' · '+c.review_types.map(k=>mediaLabels[k]||'未知内容').join('、'):''}</p></div><div className="actions">{c.resolution_request&&<ManualCloseButton key={c.resolution_request} disabled={working||running} onResolve={()=>resolveUnknown(c)}/>}{c.status==='media_review'&&!c.held&&c.review_types?.length>0&&<button className="quiet" disabled={!inputReady||working||running} onClick={()=>launch('social-private-preview',{account:c.account,contact:c.id})}>{c.review_types.includes('image')?'看图拟稿':'核对附件'}</button>}<button className="quiet" disabled={working||((c.held||c.status==='media_review')&&running)} onClick={()=>takeover(c,!(c.held||c.status==='media_review'))}>{c.held||c.status==='media_review'?'恢复处理':'人工接管'}</button><button className="quiet" disabled={working} onClick={()=>revoke(c)}>撤销授权</button></div></div>{c.status==='media_review'&&!c.held&&<ManualAttachmentDraft key={c.review_ref||'none'} row={c} disabled={!inputReady||working||running} onSubmit={supplied=>launch('social-private-preview',{account:c.account,contact:c.id,review_ref:c.review_ref,supplied})}/>}</div>)}
            {!enabled.length&&<small>尚未绑定联系人。</small>}
            {state?.preview_job&&<p role="status">{state.preview_job.result?.reason||state.preview_job.phase}{state.preview_job.result?.text&&<><br/>{state.preview_job.result.name}：{state.preview_job.result.text}</>}</p>}
        </details>
        <details className="simple-fold"><summary>{platform==='douyin'?'原生互动通知（只读）':'原生评论通知（只读）'}</summary>
            <p className="hint">检查当前账号的平台通知，不发布或回复。打开通知可能清除平台红点；非空或未知布局仍需核对原评论。</p>
            <button className="quiet" disabled={!inputReady||running||working} onClick={()=>launch('social-private-notice',{})}>查看原生通知</button>
            {state?.notice_job&&<p role="status">{state.notice_job.result?.reason||state.notice_job.phase}{state.notice_job.result?.returned_to_inbox?' · 已返回消息列表':''}</p>}
            {!!state?.notice_job?.result?.visible_preview?.length&&<details className="simple-fold"><summary>可见通知文字（未核对）</summary>{state.notice_job.result.visible_preview.map((line,i)=><p key={i}>{line}</p>)}</details>}
            {state?.notice_job?.result?.requires_original_confirmation&&<details className="simple-fold">
                <summary>关联已核实的原评论（可选）</summary>
                <p className="hint">打开手机上的原作品及原评论，复制准确原文。只匹配本机已采集的唯一原评论，不自动发布。</p>
                {[[ 'title','原作品标题'],['author_name','作品作者'],['commenter_name','评论者']].map(([key,label])=><label key={key}>{label}<input value={noticeFields[key]} maxLength={key==='title'?1000:300} onChange={e=>updateNotice(key,e.target.value)} disabled={working||running}/></label>)}
                <label>完整评论原文<textarea rows={2} value={noticeFields.text} maxLength={4000} onChange={e=>updateNotice('text',e.target.value)} disabled={working||running}/></label>
                <label><input type="checkbox" checked={noticeFields.depth===1} onChange={e=>updateNotice('depth',e.target.checked?1:0)} disabled={working||running}/>这是一条楼中楼回复</label>
                {!!noticeFields.depth&&<><label>父评论作者<input value={noticeFields.parent_commenter_name} maxLength={300} onChange={e=>updateNotice('parent_commenter_name',e.target.value)} disabled={working||running}/></label><label>父评论完整原文<textarea rows={2} value={noticeFields.parent_text} maxLength={4000} onChange={e=>updateNotice('parent_text',e.target.value)} disabled={working||running}/></label></>}
                <label><input type="checkbox" checked={noticeFields.reviewed} onChange={e=>updateNotice('reviewed',e.target.checked)} disabled={working||running}/>我已打开并核对原作品、原评论、当前账号</label>
                <div className="actions"><button className="quiet" disabled={!linkReady||working||running} onClick={()=>linkOriginal(false)}>查找原评论</button><button className="quiet" disabled={!linkReady||!linked?.can_draft||working||running} onClick={()=>linkOriginal(true)}>AI 拟稿（不发送）</button></div>
                {linked&&<p role="status">{linked.reason}{(linked.text||linked.existing_draft)&&<><br/>{linked.text||linked.existing_draft}</>}</p>}
            </details>}

        </details>
        {error&&<p role="alert" className="warn">{error}</p>}
    </section>;
}
