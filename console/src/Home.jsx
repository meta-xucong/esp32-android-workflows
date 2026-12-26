import React from "react";
import { BeamSurface, beamPalette } from "./BeamSurface";
import { HeroAtmosphere } from "./HeroAtmosphere";
import { MotionButton } from "./Appearance";
import { MobileService } from "./MobileService";
import { BookOpenText, TiktokLogo, WechatLogo, ClockCounterClockwise, Stop, CaretRight, Cpu, ArrowUpRight } from "@phosphor-icons/react";
import { ongoing, source, Status, time } from "./common";
import { historyCounts } from "./intent";
import { online, remoteInputReady, phoneName, remoteSelection, remoteRuns, RemoteDevicePicker } from "./Phone";
import { legacyPresets, platformNames, platformOf, visibleRun, taskTitle } from "./navigation";

const apps = [
    ["小红书", "xhs", BookOpenText, "搜索帖子，采集评论、点赞转发及回复私信。", "打开小红书", "book"],
    ["抖音", "douyin", TiktokLogo, "搜索视频，采集评论、点赞转发及回复私信。", "打开抖音", "note"],
    ["微信", "wechat", WechatLogo, "自动扫描未读，AI 根据人设完成回复。", "AI 客服", "chat"],
];
function reflectPointer(event){
    if(event.pointerType==="touch")return;
    const chip=event.currentTarget.querySelector('.hero-atmosphere[data-motion="on"] .chip-plate');
    if(!chip||!chip.offsetWidth)return;
    const bounds=chip.getBoundingClientRect();
    chip.style.setProperty("--spark-x",Math.round(event.clientX-bounds.left)+"px");
    chip.style.setProperty("--spark-y",Math.round(event.clientY-bounds.top)+"px");
}

export function RemoteTaskStatus({device,active=[],go,stop,pending,statusUnknown=false,lastUpdate=null,canStart=false,start,startLabel="开始任务"}) {
    const tasks=remoteRuns(active,device?.alias);
    const selected=!!device;
    return <>
        {statusUnknown&&lastUpdate&&<p className="remote-status-note" role="status">状态暂不可确认 · 上次更新 {time(lastUpdate,true)}</p>}
        {!tasks.length&&<section className="simple-running" role="status"><div><small>当前状态{selected?" · "+phoneName(device):""}</small><h3>{!selected?"尚未选择手机":statusUnknown?(lastUpdate?"状态暂不可确认":"正在确认任务状态"):device.status==="unknown"?"手机连接状态暂不可确认":!online(device)?"手机未连接":device.input_mode==="hardware"?"硬件输入尚未认证":device.status==="locked"?"已锁屏 · 等待任务":device.status==="sleeping"?"已熄屏 · 等待任务":device.status==="call"?"手机通话中":"空闲 · 等待任务"}</h3></div>
            {start&&<button type="button" className="primary" disabled={!canStart} onClick={start}>{startLabel}</button>}</section>}
        {tasks.map((row,i)=>row.external_lease?<section className="simple-running" role="status" key={row.run_id}><div><small>{statusUnknown?"上次确认的占用状态":"当前状态 · "+phoneName(device)}</small><h3>{row.title}</h3><p className="hint">{row.external_lease==="occupied"?"请等原入口释放后再开始任务。":"暂时不能确认，请稍后重新检测。"}</p></div></section>:<BeamSurface className="beam-running" key={row.run_id} palette="colorful" size="line" radius={13} strength={.7} active={i===0}><section className="simple-running">
            <div className="remote-task-copy"><small>{statusUnknown?"上次确认的任务":device?.status==="unknown"?"连接状态暂不可确认 · 保留任务":!online(device)?"原手机未连接 · 保留任务":"正在进行"}</small><h3>{taskTitle(row)}</h3><Status value={row.state||row.status}/><p className="hint">{source(row)}{row.phase?" · "+row.phase:""}{historyCounts(row)?" · "+historyCounts(row):Number.isInteger(row.steps_done)?" · 已处理 "+row.steps_done+" 步":""}</p></div>
            <div className="actions">{row.detail_available!==false&&<button className="primary" onClick={()=>go(row.run_id)}>看进度</button>}<button className="quiet danger" disabled={pending||row.status==="stop_requested"||row.can_stop===false} onClick={()=>stop(row)}><Stop/>{row.status==="stop_requested"?"正在停止":"停止"}</button></div>
        </section></BeamSurface>)}
    </>;
}
export function Home({ list, active=list.filter(ongoing), show, go, changeView, cfg, stop, pending, statusUnknown=false,lastUpdate=null,onHistoryToggle=()=>{},selected="",onSelect,checking=false,failed=false,refresh,connect }) {
    const alias=remoteSelection(cfg.devices,selected);
    const device=cfg.devices.find(d=>d.alias===alias);
    const canOpen=remoteInputReady(device)&&!failed;
    const recent = list.filter(r => !ongoing(r)&&visibleRun(r)&&(!alias||r.device===alias)).slice(0,3);
    const pinned=cfg.templates.filter(r=>r.pinned&&!legacyPresets.has(r.preset)).slice(0,3);
    return <main className="home library simple-home">
        <div className="command-hero" onPointerMove={reflectPointer}>
            <HeroAtmosphere/>
            <header className="welcome hero-copy"><div className="hero-kicker"><Cpu weight="duotone"/>ESP32 <span>手机控制台</span></div><h1>AI 手机遥控器</h1><p>选一台手机，查看它正在做什么，或开始新任务。</p></header>
            <MotionButton/>
        </div>
        <RemoteDevicePicker devices={cfg.devices} selected={alias} onSelect={onSelect} active={active} {...{checking,failed,refresh,connect}}/>
        <RemoteTaskStatus {...{device,active,go,stop,pending,statusUnknown,lastUpdate}}/>
        {alias&&<MobileService key={alias} device={alias} connected={remoteInputReady(device)&&!remoteRuns(active,alias).some(r=>r.external_lease)} failed={failed} changeView={changeView}/>}
        <h2 className="remote-actions-title">能做什么</h2>
        <div className="simple-choices" aria-label="开始任务">
            {apps.map(([name,key,Icon,desc,label,art],i)=><BeamSurface className="beam-tile" key={key} palette={beamPalette[key]} strength={.92} duration={6+i*1.2} active={canOpen}><button type="button" className={"simple-app "+key} disabled={!canOpen} onClick={()=>changeView(key)}>
                <span className="simple-app-icon"><Icon weight="duotone"/></span>
                <span className="simple-app-copy"><strong>{name}</strong><span>{desc}</span></span>
                <span className="start-label">{label}<ArrowUpRight weight="bold"/></span><img className="app-glass" src={"/circuit/"+art+".webp"} alt="" width="440" height="440" draggable="false"/>
            </button></BeamSurface>)}
        </div>
        <details className="simple-fold remote-advanced" onToggle={e=>{if(e.target===e.currentTarget)onHistoryToggle(e.currentTarget.open&&!!e.currentTarget.querySelector(".recent-block[open]"))}}><summary>高级菜单</summary>
        {device?.input_mode==="hardware"&&<details className="simple-fold"><summary>硬件能力</summary><p className="hint">触摸、中文输入、系统解锁尚未认证</p>
          {device?.hardware_lab?.scope==="neutral_lab_only"&&<div className="hint" aria-label="中立台架研究进度"><p>实验室样本，不代表这台手机已通过认证。</p><ul>
            <li>固定 F8：单次样本已实测</li>
            <li>相对鼠标：{device.hardware_lab.stages?.relative_pointer==="movement_observed_strict_pending"?"已观察真实移动，严格回执待验证":"等待实机"}</li>
            <li>点击、按住、拖动、滚轮：仅准备观察</li>
            <li>触屏及中文：须分别验证输入源与输入法</li>
          </ul></div>}
        </details>}
          <button className="setting-link" onClick={()=>changeView("settings")}><span><strong>高级设置</strong><small>手机、授权、模型与自动化设置</small></span><CaretRight/></button>
        <details className="simple-fold recent-block" onToggle={e=>onHistoryToggle(e.currentTarget.open)}><summary>历史记录与导出</summary><div className="section-head"><h2><ClockCounterClockwise/>最近结果</h2><button className="text-btn" onClick={()=>changeView("tasks")}>查看全部 <CaretRight/></button></div>
            <div className="recents">{recent.map(r=><button key={r.run_id} onClick={()=>go(r.run_id)}><span><strong>{taskTitle(r)}</strong><small>{[platformNames[platformOf(r.workflow)],historyCounts(r)||source(r)].filter(Boolean).join(" · ")}</small></span><time>{time(r.created_at)}</time><Status value={r.state}/></button>)}
                {!recent.length&&<p className="hint">完成第一个任务后，结果会出现在这里。</p>}</div>
        </details>
        {cfg.assistant&&<details className="simple-fold"><summary>手动核对与设置</summary><button className="quiet" onClick={()=>changeView("assistant")}>查看 AI 待处理内容</button></details>}
        {!!pinned.length&&<details className="simple-fold"><summary>我的常用任务</summary><div className="recents">{pinned.map(row=><button key={row.id} onClick={()=>show(row)}><strong>{row.title}</strong><CaretRight/></button>)}</div></details>}
        <p className="codex-tip">复杂任务请直接在 Codex 对话里交给 AI。</p></details>
    </main>;
}
