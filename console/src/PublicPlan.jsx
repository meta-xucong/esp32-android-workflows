import React,{useState} from "react";
import {online,phoneLabel} from "./Phone";

const names={xhs:"小红书",douyin:"抖音"};
const caps=[
 ["posts","每轮最多选几篇作品",10],["rounds","最多找几轮",10],
 ["pages","每篇最多看几屏评论",6],["comments","每篇最多采几条评论",200],
 ["drafts","每篇最多拟几条回复",6],["interval_minutes","两次运行间隔几分钟",1440]
];

function Limits({options:o}){
 const n=o.posts*o.rounds;
 return <p>最多 {o.rounds} 轮，每轮选 {o.posts} 篇，合计最多 {n} 篇。每篇最多看 {o.pages} 屏，采 {o.comments} 条评论，拟 {o.drafts??o.limit} 条回复。整次最多采 {n*o.comments} 条，拟 {n*Math.min(o.comments,o.drafts??o.limit)} 条。没有合适的可以跳过。</p>;
}

export function ReviewForm({phone,app,change,busy,close,model}){
 const local=model?.provider==="harness";
 const [goal,setGoal]=useState(""),[keyword,setKeyword]=useState("");
 const [opts,set]=useState({posts:2,rounds:3,pages:2,comments:10,drafts:2,interval_minutes:15});
 const usable=online(phone)&&phone.status!=="call";
 const valid=caps.every(([key,,max])=>Number.isInteger(opts[key])&&opts[key]>0&&opts[key]<=max);
 return <>
  <p className={usable?"hint":"warn"}>{phone?<>使用 {phone.label||phone.alias} · {phoneLabel[phone.status]||"状态未知"}</>:"请先在手机列表选择已绑定 ESP32 的手机"}</p>
  <label>让 AI 在{names[app]}找什么<textarea value={goal} maxLength={400} onChange={e=>setGoal(e.target.value)} placeholder="写下选帖条件、想看的评论和回复语气"/></label>
  <details><summary>更多设置</summary>
   <label>固定搜索词（留空由 AI 决定）<input value={keyword} maxLength={36} onChange={e=>setKeyword(e.target.value)}/></label>
   {caps.map(([key,label,max])=><label key={key}>{label}<input type="number" min="1" max={max} value={opts[key]} onChange={e=>set({...opts,[key]:e.target.value===""?"":Number(e.target.value)})}/></label>)}
  </details>
  {valid?<Limits options={opts}/>:<p role="alert">请在更多设置中填写允许范围内的整数。</p>}
  <p className="hint">{local?"本机 Codex":"已选的 AI 服务"}负责找帖和拟回复。每 {opts.interval_minutes} 分钟运行一次。启用后 24 小时内最多运行 12 次，包含中断接续。只在本机保存草稿，不发送。创建时检查手机连接和解锁，计划默认暂停。</p>
  <button className="primary" disabled={!usable||!valid||!goal.trim()||busy} onClick={async()=>{
    if(await change({op:"create-review",device:phone.alias,app,codex:local,goal:goal.trim(),keyword:keyword.trim(),...opts}))close()
  }}>保存{names[app]}找帖计划</button>
 </>;
}

export function ReviewProgress({plan:p,model,phone,busy,enable,children}){
 const r=p.progress;
 const ready=online(phone)&&phone.status!=="call"&&phone.alias===p.device;
 const api=p.local_codex?model.provider==="harness"&&model.ready&&model.allow_private:
    model.provider==="openai"&&model.ready&&model.allow_social_private;
 return <div className="knowledge-detail">
   <Limits options={p.review}/>
   {p.review.keyword&&<p>固定搜索词 · {p.review.keyword}</p>}
   {r&&<>
     <p>已选 {r.selected} 篇，其中 {r.with_comments} 篇采到评论。按作品去重后共 {r.observed} 条评论，拟好 {r.drafted} 条，未发送。</p>
     {r.items.length>0&&<details><summary>查看每篇结果和本机草稿</summary>
      {r.items.map((row,i)=><article key={i}>
       <strong>第 {row.round} 轮 · {row.title}</strong>
       <p>{row.observed?"这篇采到 "+row.observed+" 条":row.total===0?"没有评论":"暂未读到评论"} · {row.total==null?"未读到平台总数":"平台显示共 "+row.total+" 条"}{row.failure?" · 这篇未完成，已保留读到的内容":""}</p>
       {row.replies.map((d,j)=><div key={j}><p>原评论 · {d.source}</p>{d.context&&<p>图片或语境 · {d.context}</p>}<p>草稿 · {d.text}</p></div>)}
      </article>)}
     </details>}
   </>}
   {!p.enabled&&p.state==="paused"&&<>
      <p>启用后，ESP32 操作{names[p.platforms[0]]}。目标、人设、公开内容和必要的现场截图会交给{p.local_codex?"本机 Codex":"所选 AI 服务"}，仅拟稿。可随时暂停。</p>
      {!api&&<p className="warn">{p.local_codex?"请连接本机 Codex 并允许处理本次内容。":"请先配置原来的 AI 服务，确认允许它处理本次内容。"}</p>}
      {!ready&&<p className="warn">请选回原手机并确认连接正常、通话已结束。</p>}
      {ready&&children}
      <button className="primary" disabled={busy||!ready||!api} onClick={()=>enable(p)}>确认启用找帖计划</button>
   </>}
 </div>
}
