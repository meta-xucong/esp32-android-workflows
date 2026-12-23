import React from "react";
import { BookOpenText, PlayCircle, WechatLogo, ClockCounterClockwise, Star, Stop } from "@phosphor-icons/react";
import { ongoing, source, Status, time } from "./common";
import { goals, historyCounts, commentChoice, hasComments } from "./intent";
import { legacyPresets, platformSearch, taskTitle } from "./navigation";

const apps = [
    ["小红书", "xhs", BookOpenText, "按话题找帖子，看看大家怎么说。", [[platformSearch.xhs,"搜帖子和评论"]]],
    ["抖音", "douyin", PlayCircle, "按话题找视频，查看原评论。", [[platformSearch.douyin,"搜视频和评论"]]],
    ["微信", "wechat", WechatLogo, "扫描未读，查看待回复会话。", []],
];

export function Home({ list, show, go, changeView, cfg, stop, pending }) {
    const active = list.filter(ongoing);
    const recent = list.filter(r => !ongoing(r)).slice(0,4);
    const templates = cfg.templates.filter(r => !legacyPresets.has(r.preset));
    const pinned = templates.filter(r => r.pinned);
    const common = [...pinned,...templates.filter(r => !r.pinned)].slice(0,4);
    return <main className="home library">
        {active.map(row => <section className="callout now" key={row.run_id}>
            <div><Status value={row.state} /><h3>{taskTitle(row)}</h3><small>{source(row)}</small></div>
            <div className="actions">
                <button className="quiet" onClick={() => go(row.run_id)}>看进度</button>
                <button className="quiet danger" disabled={pending || row.status === "stop_requested"}
                    onClick={() => stop(row)}><Stop />停止本次任务</button>
            </div>
        </section>)}
        <div className="section-head">
            <h1>今天想用哪个应用？</h1>
        </div>
        <p className="intro">直接在 Codex 输入一句话，或在这里选择应用。任务自动执行，结果和待核对草稿可以在控制台查看。</p>
        <div className="quick-actions">
            {apps.map(([name, key, Icon, desc, actions]) => <section key={key} className={"app-choice " + key}>
                <h2><span><Icon weight="duotone" /></span>{name}</h2>
                <p>{desc}</p>
                <div>{actions.map(([preset, label]) => <button key={preset}
                    onClick={() => show({preset})}>{label}</button>)}
                    {key === "wechat" && <button onClick={() => changeView("wechat")}>微信客服</button>}
                    {platformSearch[key] && <button onClick={() => changeView("tasks", key)}>看{name}记录</button>}
                </div>
            </section>)}
        </div>
        <div className={"home-columns" + (common.length ? "" : " no-favorites")}>
        <section>
            <div className="section-head">
                <h2><ClockCounterClockwise />最近的任务</h2>
                <button className="text-btn" onClick={() => changeView("tasks")}>查看全部</button>
            </div>
            <div className="recents">
                {recent.map(r => <button key={r.run_id} onClick={() => go(r.run_id)}>
                    <span>
                        <strong>{taskTitle(r)}</strong>
                        <small>{[r.title !== r.label && (goals[r.workflow] || r.label), historyCounts(r) || source(r)]
                            .filter(Boolean).join(" · ")}</small>
                    </span>
                    <time>{time(r.created_at)}</time><Status value={r.state} />
                </button>)}
                {!recent.length && <p className="hint">还没有记录。第一次查看评论，可以从上面选一个应用。</p>}
            </div>
        </section>
        {common.length > 0 && <section>
            <div className="section-head">
                <h2><Star />我的常用任务</h2>
                <button className="text-btn" onClick={() => changeView("templates")}>管理常用任务</button>
            </div>
            <div className="recents favorites">
                {common.map(row => <button key={row.id} onClick={() => show(row)}>
                    <span><strong>{row.title}</strong>
                        <small>{[goals[row.preset], row.params.keyword, hasComments(row.preset,row.params) && commentChoice(row.params.comment_limit,row.preset.startsWith("douyin_"))]
                            .filter(Boolean).join(" · ")}</small></span>
                </button>)}
            </div>
        </section>}
        </div>
    </main>;
}
