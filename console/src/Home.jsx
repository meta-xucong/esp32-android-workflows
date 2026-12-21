import React from "react";
import { BookOpenText, PlayCircle, WechatLogo, ClockCounterClockwise, Star, Stop, BookmarkSimple } from "@phosphor-icons/react";
import { ongoing, source, Status, time } from "./common";
import { goals, historyCounts, commentChoice, hasComments } from "./intent";
import { taskTitle } from "./navigation";

const apps = [
    ["小红书", "xhs", BookOpenText, "按话题找帖子，看看大家怎么说。", [["xhs_feedback","搜帖子和评论"], ["xhs_visible_posts","只找热门帖"]]],
    ["抖音", "douyin", PlayCircle, "按话题查评论，或者直接刷视频。", [["douyin_feedback","搜视频和评论"], ["douyin_feed","刷视频"]]],
    ["微信", "wechat", WechatLogo, "只打开主微信，不读聊天，不发消息。", [["open_primary_wechat","打开主微信"]]],
];

export function Home({ list, show, go, changeView, cfg, stop, pending }) {
    const active = list.filter(ongoing);
    const recent = list.filter(r => !ongoing(r)).slice(0,4);
    const pinned = cfg.templates.filter(r => r.pinned);
    const common = [...pinned,...cfg.templates.filter(r => !r.pinned)].slice(0,4);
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
            <button className="quiet" onClick={() => show({preset:"weekly_feedback"})}>
                小红书和抖音一起查
            </button>
        </div>
        <p className="intro">任选一项。点进去可以先改设置，按“开始任务”后手机才会操作。</p>
        <div className="quick-actions">
            {apps.map(([name, key, Icon, desc, actions]) => <section key={key} className={"app-choice " + key}>
                <h2><span><Icon weight="duotone" /></span>{name}</h2>
                <p>{desc}</p>
                <div>{actions.map(([preset, label]) => <button key={preset}
                    onClick={() => show({preset})}>{label}</button>)}</div>
            </section>)}
        </div>
        <div className="home-columns">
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
                {!recent.length && <button onClick={() => show({preset:"weekly_feedback"})}>
                    <span><strong>第一次查看评论</strong>
                        <small>输入想查的主题，整理一份评价报告。</small></span>
                </button>}
            </div>
        </section>
        <section>
            <div className="section-head">
                <h2><Star />我的常用任务</h2>
                <button className="text-btn" onClick={() => changeView("templates")}>管理常用任务</button>
            </div>
            {common.length ? <div className="recents favorites">
                {common.map(row => <button key={row.id} onClick={() => show(row)}>
                    <span><strong>{row.title}</strong>
                        <small>{[goals[row.preset], row.params.keyword, hasComments(row.preset,row.params) && commentChoice(row.params.comment_limit,row.preset.startsWith("douyin_"))]
                            .filter(Boolean).join(" · ")}</small></span>
                </button>)}
            </div> : <div className="first-save">
                <BookmarkSimple weight="duotone" />
                <strong>下次不用重新填写</strong>
                <p>在任务里选“存为常用任务”，以后就能从这里打开。</p>
                <button className="quiet" onClick={() => changeView("catalog")}>选择一个任务</button>
            </div>}
        </section>
        </div>
    </main>;
}
