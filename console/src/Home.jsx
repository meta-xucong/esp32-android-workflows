import React from "react";
import { BeamSurface, beamPalette } from "./BeamSurface";
import { HeroAtmosphere } from "./HeroAtmosphere";
import { BookOpenText, PlayCircle, WechatLogo, ClockCounterClockwise, Stop, CaretRight } from "@phosphor-icons/react";
import { ongoing, source, Status, time } from "./common";
import { historyCounts } from "./intent";
import { legacyPresets, platformNames, platformOf, visibleRun, taskTitle } from "./navigation";

const apps = [
    ["小红书", "xhs", BookOpenText, "搜索帖子，自动收集评论。", "打开小红书"],
    ["抖音", "douyin", PlayCircle, "搜索视频，自动收集评论。", "打开抖音"],
    ["微信", "wechat", WechatLogo, "查看未读消息，AI 帮你拟回复。", "处理消息"],
];
export function Home({ list, active=list.filter(ongoing), show, go, changeView, cfg, stop, pending, statusUnknown=false,lastUpdate=null,onHistoryToggle=()=>{} }) {
    const recent = list.filter(r => !ongoing(r)&&visibleRun(r)).slice(0,3);
    const pinned=cfg.templates.filter(r=>r.pinned&&!legacyPresets.has(r.preset)).slice(0,3);
    return <main className="home library simple-home">
        <HeroAtmosphere/>
        <header className="welcome hero-copy"><h1>AI 手机遥控器</h1><p>在 Codex 交代任务，这里看状态、进度和控制设备。</p></header>
        {statusUnknown&&lastUpdate&&<p role="status">状态暂不可确认 · 上次更新 {time(lastUpdate,true)}</p>}
        {!active.length&&<section className="simple-running" role="status"><div><small>当前状态</small><h3>{statusUnknown?(lastUpdate?"状态暂不可确认":"正在确认任务状态"):"空闲 · 等待任务"}</h3></div></section>}
        {active.map((row,i) => <BeamSurface className="beam-running" key={row.run_id} palette="colorful" size="line" radius={13} strength={.7} active={i===0}><section className="simple-running">
            <div><small>正在进行</small><h3>{taskTitle(row)}</h3><Status value={row.state}/><p className="hint">{source(row)}{historyCounts(row)?" · "+historyCounts(row):Number.isInteger(row.steps_done)?" · 已处理 "+row.steps_done+" 步":""}</p></div>
            <div className="actions">{row.detail_available!==false&&<button className="primary" onClick={()=>go(row.run_id)}>看进度</button>}<button className="quiet danger" disabled={pending||row.status==="stop_requested"||row.can_stop===false} onClick={()=>stop(row)}><Stop/>{row.status==="stop_requested"?"正在停止":"停止"}</button></div>
        </section></BeamSurface>)}
        <div className="simple-choices" aria-label="开始任务">
            {apps.map(([name,key,Icon,desc,label],i)=><BeamSurface className="beam-tile" key={key} palette={beamPalette[key]} strength={.92} duration={6+i*1.2}><button type="button" className={"simple-app "+key} onClick={()=>changeView(key)}>
                <span className="simple-app-icon"><Icon weight="duotone"/></span>
                <span className="simple-app-copy"><strong>{name}</strong><span>{desc}</span></span>
                <span className="start-label">{label}<CaretRight/></span>
            </button></BeamSurface>)}
        </div>
        <details className="simple-fold recent-block" onToggle={e=>onHistoryToggle(e.currentTarget.open)}><summary>历史记录与导出</summary><div className="section-head"><h2><ClockCounterClockwise/>最近结果</h2><button className="text-btn" onClick={()=>changeView("tasks")}>查看全部 <CaretRight/></button></div>
            <div className="recents">{recent.map(r=><button key={r.run_id} onClick={()=>go(r.run_id)}><span><strong>{taskTitle(r)}</strong><small>{[platformNames[platformOf(r.workflow)],historyCounts(r)||source(r)].filter(Boolean).join(" · ")}</small></span><time>{time(r.created_at)}</time><Status value={r.state}/></button>)}
                {!recent.length&&<p className="hint">完成第一个任务后，结果会出现在这里。</p>}</div>
        </details>
        {cfg.assistant&&<details className="simple-fold"><summary>手动核对与设置</summary><button className="quiet" onClick={()=>changeView("assistant")}>查看 AI 待处理内容</button></details>}
        {!!pinned.length&&<details className="simple-fold"><summary>我的常用任务</summary><div className="recents">{pinned.map(row=><button key={row.id} onClick={()=>show(row)}><strong>{row.title}</strong><CaretRight/></button>)}</div></details>}
        <p className="codex-tip">复杂任务请直接在 Codex 对话里交给 AI。</p>
    </main>;
}
