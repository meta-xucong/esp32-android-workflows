import React,{useEffect,useRef,useState} from "react";
import { api } from "./common";

const eventLabels={read:"已读取",submitted:"已提交",unknown:"提交结果未知",reserved:"正在提交",not_submitted:"未提交"};
const mediaLabels={image:"图片",voice:"语音",file:"文件",video:"视频",sticker:"表情",system:"系统提示",unreadable:"无法识别"};
const ts=t=>t?new Date(t*1000).toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit",second:"2-digit"}):"";
export function useService(device,endpoint="wechat-service"){
 const [data,setData]=useState(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
 const generation=useRef(0),inflight=useRef(false),mutations=useRef(0);
 useEffect(()=>{
  let active=true,timer;const key=++generation.current;
  setData(null);setError("");setBusy(false);inflight.current=false;
  async function poll(){const revision=mutations.current;
   try{const value=await api(endpoint+"?device="+encodeURIComponent(device));
    if(active&&generation.current===key&&revision===mutations.current&&!inflight.current){setData(value);setError("");}}
   catch(e){if(active&&generation.current===key&&revision===mutations.current&&!inflight.current){setError(e.message);}}
   finally{if(active)timer=setTimeout(poll,2000);}
  }
  if(device)poll();
  return()=>{active=false;clearTimeout(timer)};
 },[device,endpoint]);
 async function change(body){
  if(!device||inflight.current)return false;
  const key=generation.current;inflight.current=true;mutations.current++;setBusy(true);setError("");
  try{const value=await api(endpoint,{device,...body});if(generation.current!==key)return false;setData(value);return true;}
  catch(e){if(generation.current===key)setError(e.message);return false;}
  finally{if(generation.current===key){inflight.current=false;setBusy(false);mutations.current++;}}
 }
 return {data,error,busy,change};
}
export function ServiceLog({events=[]}){
 return <section className="helper-summary wx-service-log"><div className="section-head"><h2>读发记录</h2><small>最近 {events.length} 条</small></div>
 {!events.length?<p className="hint">暂无读发记录</p>:<ol className="wx-event-list">{events.map((e,i)=><li key={(e.session||"")+":"+e.target+":"+e.revision+":"+e.kind+":"+i}>
  <header><strong>{e.target}</strong><span className={e.kind==="read"?"wx-event-read":e.status==="submitted"?"good":e.status==="unknown"?"warn":""}>{eventLabels[e.status]||"结果待确认"}</span><time>{ts(e.time)}</time></header>
  {e.kind==="read"?<div className="wx-event-messages">{(Array.isArray(e.content)?e.content:[]).map((m,j)=><p key={j}><small>{m.speaker==="customer"?"客户":m.speaker==="operator"?"我":"未识别"}：</small>{m.text||"["+ (mediaLabels[m.type]||"非文字消息")+"，正文未读取]"}</p>)}</div>:<p className="wx-event-text">{e.content}</p>}
 </li>)}</ol>}
 </section>;
}
function ScopeEditor({data,busy,change}){
 const [adding,setAdding]=useState(false),[value,setValue]=useState(""),[notice,setNotice]=useState("");
 const locked=!!data?.enabled||!!data?.draining||!!data?.foreign,disabled=locked||busy||!data;
 const names=data?.contacts||[];
 function begin(){setValue("");setNotice("");setAdding(true)}
 async function add(e){
  e.preventDefault();const name=value.trim();if(!name)return;
  if(names.includes(name)){setNotice("该好友已授权");return}
  if(names.length>=10){setNotice("最多10位好友");return}
  if(await change({op:"scope-add",name})){setValue("");setAdding(false);setNotice("")}
 }
 async function remove(name){if(disabled)return;setNotice("");await change({op:"scope-remove",name})}
 return <div className="wx-scope-editor">
 <div className="wx-scope-summary"><div className="wx-scope-title"><strong>本机授权</strong><small>{names.length} 位</small></div><button type="button" className="text-btn wx-scope-add" disabled={disabled||names.length>=10} title={locked?"先关闭客服":undefined} onClick={begin}>＋ 新增</button></div>
 {names.length?<ul className="wx-scope-cards" aria-label="已授权的微信好友">{names.map(name=><li className="wx-scope-contact" key={name}><span className="wx-scope-contact-icon" aria-hidden="true">{Array.from(name)[0]}</span><span className="wx-scope-contact-name">{name}</span><button type="button" className="wx-scope-remove" aria-label={"删除授权 "+name} title={locked?"先关闭客服":"取消该好友授权"} disabled={disabled} onClick={()=>remove(name)}>×</button></li>)}</ul>:<div className="wx-scope-empty">未添加好友</div>}
 {adding&&<form onSubmit={add} className="wx-scope-form"><input aria-label="授权微信姓名" value={value} disabled={disabled} onChange={e=>{setValue(e.target.value);setNotice("")}} placeholder="输入微信姓名或备注名" maxLength={80} required autoFocus/>
 <button type="submit" className="primary" disabled={disabled||!value.trim()}>添加</button><button type="button" className="quiet" onClick={()=>{setAdding(false);setNotice("")}}>取消</button></form>}
 {notice&&<p role="alert" className="warn">{notice}</p>}
 </div>;
}
export function WechatService({device,connected,failed,onAdvanced,onUnified}){
 const {data,error,busy,change}=useService(device);
 if(!device)return <section className="helper-summary"><p>请先选择要值守的手机。</p></section>;
 const enabled=!!data?.enabled,draining=!!data?.draining&&!enabled,plan=data?.plan;
 const status=busy?"处理中":error?"状态暂不可确认":data?.unified?"由首页 AI 托管管理":enabled?(data?.owner_state==="human"?"人工使用 · 已暂停":data?.owner_state==="observe"?"短暂停顿 · 正在观察":plan?.state==="running"?(plan?.last?.used_calls?"AI 正在处理回复":"正在扫描未读"):plan?.last?.reason?.startsWith("人工使用")?"人工使用 · 已暂停":plan?.last?.status==="device_wait"?"等待手机恢复":"运行中 · 等待新消息"):draining?"正在停止":"已关闭";
 const blocked=busy||!data||(!enabled&&(!connected||failed||!data.can_start||!!error));
 return <>
 <section className="helper-summary wx-service-card">
  <div className="wx-service-head"><div><h2>AI 客服</h2><p role="status"><span className={"wx-service-dot "+(enabled?"on":"")}></span>{status}</p></div>
   {onUnified&&!enabled?<button type="button" className="primary" onClick={onUnified}>管理 AI 托管</button>:
   <button type="button" role="switch" aria-label="AI 客服" aria-checked={enabled} className="wx-service-switch" disabled={blocked} onClick={()=>change({op:"enable",enabled:!enabled})}><span aria-hidden="true"/></button>}
  </div>
  <ScopeEditor data={data} busy={busy} change={change}/>
  {!connected&&<p className="warn">手机未连接</p>}
  {data?.unlock?.available&&!data.unlock.configured&&<p className="warn">未设置自动解锁密码</p>}
  {data?.issue&&<p className="warn">{data.issue} {!data.issue.includes("本机授权")&&<button className="text-btn" onClick={onAdvanced}>打开高级菜单</button>}</p>}
  {error&&<p className="warn" role="alert">{error}；正在重新读取状态。</p>}
  {plan?.last&&<div className="wx-service-result"><strong>最近进展</strong><p>{plan.last.reason||"正在执行本轮客服"}</p><small>已提交 {plan.send_status?.submitted||0} 条 · 未确认 {plan.send_status?.unknown||0} 条 · 已扫描 {plan.runs||0} 轮</small></div>}
 </section>
 <ServiceLog events={data?.events||[]}/>
 </>;
}
export function WechatServiceSettings({device,onBack,onModel}){
 const {data,error,busy,change}=useService(device);
 return <main className="library simple-settings"><button className="simple-back" onClick={onBack}>返回高级菜单</button><h1>微信客服范围</h1>
 <section className="setting-section"><ScopeEditor data={data} busy={busy} change={change}/>{error&&<p className="warn">{error}</p>}
 <button className="setting-link" onClick={onModel}><span><strong>AI 设置</strong><small>统一人设、业务资料与模型</small></span><span>›</span></button></section></main>
}
