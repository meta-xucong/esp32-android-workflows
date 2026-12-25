import React,{useEffect,useState} from "react";
import {useService} from "./WechatService";

export function MobileService({device,connected,failed,changeView}){
 const {data,error,busy,change}=useService(device,"mobile-service");
 const [choice,setChoice]=useState(null);
 useEffect(()=>{setChoice(null)},[device]);
 if(!device)return null;
 const enabled=data?.enabled===true,draining=data?.draining&&!enabled;
 const options=data?.platforms||[];
 const available=options.filter(p=>p.available).map(p=>p.platform);
 const remembered=(data?.selected||[]).filter(p=>available.includes(p));
 const selected=enabled?data.selected:(choice??(remembered.length?remembered:available));
 const valid=selected.length>0&&selected.every(p=>options.some(q=>q.platform===p&&q.available));
 const status=busy?"处理中":error?"状态暂不可确认":enabled?(data.owner_state==="human"?"人工使用 · 已暂停":data.owner_state==="observe"?"短暂停顿 · 正在观察":data.plan?.state==="running"?(data.plan?.last?.reason||"正在处理消息"):data.plan?.last?.status==="device_wait"?"等待手机恢复":"运行中 · 等待新消息"):draining?"正在停止":"已关闭";
 const blocked=busy||!data||(!enabled&&(!connected||failed||!data.can_start||!valid||!!error));
 function toggle(platform){
   if(enabled||busy||draining)return;
   setChoice(selected.includes(platform)?selected.filter(p=>p!==platform):[...selected,platform]);
 }
 return <section className="helper-summary wx-service-card mobile-service-card">
 <div className="wx-service-head"><div><h2>AI 托管</h2><p role="status"><span className={"wx-service-dot "+(enabled?"on":"")}></span>{status}</p></div>
   <button type="button" role="switch" aria-label="AI 托管" aria-checked={enabled} className="wx-service-switch" disabled={blocked} onClick={()=>change(enabled?{enabled:false}:{enabled:true,platforms:selected})}><span aria-hidden="true"/></button></div>
 <div className="mobile-service-platforms" aria-label="自动回复已授权好友">
  {options.map(p=><div key={p.platform} className="mobile-service-option">
    <button type="button" aria-pressed={selected.includes(p.platform)} disabled={busy||enabled||draining||!p.available&&!selected.includes(p.platform)} onClick={()=>toggle(p.platform)}>
      <strong>{p.label}</strong><small>{p.available?p.count+" 位已授权":p.issue}</small></button>
    {!p.available&&<button className="text-btn" disabled={enabled||busy||draining} onClick={()=>changeView(p.platform==="wechat"?"wechat":p.platform)}>设置</button>}
   </div>)}
 </div>
 {data?.issue&&<p className="warn">{data.issue} {data.foreign&&<button className="text-btn" onClick={()=>changeView("settings")}>高级菜单</button>}</p>}
 {error&&<p className="warn" role="alert">{error}</p>}
 {data?.plan?.last&&<div className="wx-service-result"><strong>最近进展</strong><p>{data.plan.last.reason||"正在执行本轮任务"}</p><small>已提交 {data.plan.send_status?.submitted||0} 条 · 未确认 {data.plan.send_status?.unknown||0} 条</small></div>}
 </section>
}
