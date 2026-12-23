import React, { useCallback, useEffect, useRef, useState } from "react";
import {
    ArrowClockwise,
    ArrowSquareOut,
    CheckCircle,
    DownloadSimple,
    FileXls,
    FileCode,
    FileText,
    MagnifyingGlass,
    Plus,
    X,
} from "@phosphor-icons/react";
import { api, base, Modal, Select, Status, Empty, ongoing, source, time } from "./common";
import { Detail } from "./Detail";
import { Form, Templates } from "./Templates";
import { Boards } from "./Boards";
import { Assistant } from "./Assistant";

import { ConnectionGate, DeviceOverview, Keepalive, PhoneStatus, Unlock, online, phoneName, usePhones } from "./Phone";
import { Home } from "./Home";
import { WechatInbox,rememberWechatRun } from "./WechatInbox";
import { formatFor, goals, suggestedTitle, historyCounts, taskParams } from "./intent";

import { belongsToPlatform, firstRecord, matches, platformNames, platformOf, platformSearch, readRoute, routeLink, taskTitle } from "./navigation";
const navItems = {home:"首页", tasks:"任务记录", assistant:"我的助手"};
const defaults = { query:"", device:"" };
export function initialTaskForm(item,cfg,edit=false){
    const preset=item?.preset;
    if(!preset||!cfg?.defaults?.[preset])return null;
    return {...item,pinned:edit?item?.pinned??true:true,preset,
        params:taskParams(cfg.defaults[preset],item||{}),
        explicitKeys:[...Object.keys(item.params||{}),...(item.topic?["keyword"]:[])],
        title:item?.title||(edit?suggestedTitle(preset,item?.params):undefined),
        id:edit?item?.id:undefined,origin:!edit?item?.id:undefined,edit};
}
export function Sidebar({ rows, selected, setId, filters, setFilters, cfg, view, changeView, loadMore, show, scope = "", readOnly=false }) {
    const topic = filters.query.trim();
    const aliases = [...new Set([...cfg.devices.map(d => d.alias), ...rows.map(r => r.device)])];
    const shown = rows.filter(r => matches(r, {...filters, scope}));
    return (
        <aside className="sidebar">
            <div className="task-tools">
                {scope ? <>
                    <h2>{platformNames[scope]}记录</h2>
                    {readOnly?<p className="hint">连接手机后可搜索新内容。</p>:<button className="primary" onClick={() => show({preset:platformSearch[scope],topic})}>搜{platformNames[scope]}新内容</button>}
                </> : <div className="scope-tabs">
                    <button aria-pressed={view === "tasks"} onClick={() => changeView("tasks")}>全部任务</button>
                    <button aria-pressed={view === "results"} onClick={() => changeView("results")}>查看历史结果</button>
                </div>}
                <label className="search"><MagnifyingGlass />
                    <input type="search" aria-label="搜索任务" value={filters.query}
                        placeholder={scope ? "在本平台记录里找" : "搜索做过的任务"} maxLength={256}
                        onChange={e => setFilters({...filters,query:e.target.value})} />
                </label>
                {topic && !scope && !readOnly && <section className="new-topic" aria-label="用这个词新建任务">
                    <p>想用这个词搜新内容？</p>
                    <div>
                        <button className="quiet" onClick={() => show({preset:"xhs_feedback", topic})}>搜小红书</button>
                        <button className="quiet" onClick={() => show({preset:"douyin_feedback", topic})}>搜抖音</button>
                    </div>
                </section>}
                {aliases.length > 1 && <Select aria-label="筛选设备" value={filters.device}
                    onChange={e => setFilters({...filters,device:e.target.value})}>
                    <option value="">全部设备</option>
                    {aliases.map(a => <option key={a} value={a}>手机 · {phoneName(cfg.devices.find(d=>d.alias===a))||a}</option>)}
                </Select>}
            </div>
            <nav className="task-list" aria-label="选择任务">
                {shown.map((r) => (
                    <button
                        key={r.run_id}
                        aria-pressed={selected === r.run_id}
                        title={taskTitle(r) + " · " + source(r) + " · " + time(r.created_at,true)}
                        onClick={() => setId(r.run_id)}
                    >
                        <span>
                            <strong>{taskTitle(r)}</strong>
                            <time>{time(r.created_at)}</time>
                        </span>
                        <span>
                            <span>
                                {[source(r), r.title !== r.label && (goals[r.workflow] || r.label)].filter(Boolean).join(" · ")}
                            </span>
                            <Status value={r.state} />
                        </span>
                        {historyCounts(r) && <small className="list-counts">{historyCounts(r)}</small>}
                    </button>
                ))}
                {!shown.length && <p className="hint">{loadMore ? "已加载的记录里没找到，可以加载更早的任务。" :
                    topic ? "还没有匹配的历史记录。" : rows.length ? "这台手机暂无匹配的任务。" : "这里还没有记录。"}</p>}
                {loadMore && (
                    <button className="more" onClick={loadMore}>
                        加载较早任务
                    </button>
                )}
            </nav>
        </aside>
    );
}
function ExportDialog({ row, close, request }) {
    const [file, change] = useState(null);
    const [error, fail] = useState("");
    const [pending, wait] = useState(!!request);
    useEffect(() => {
        if (!request) return;
        let current = true;
        request.then(f => { if (current) change(f); }, e => { if (current) fail(e.message); })
            .finally(() => { if (current) wait(false); });
        return () => { current = false; };
    }, [request]);
    async function submit(fmt) {
        wait(true);
        fail("");
        try {
            if (fmt) change(await api("export", { run_id: row.run_id, format: fmt }));
            else await api("open", { token: file.token });
        } catch (e) {
            fail(e.message);
        } finally {
            wait(false);
        }
    }
    return (
        <Modal title={file ? "已保存到电脑" : pending ? "正在保存…" : request ? "表格没保存成功" : "更多保存格式"} close={close}>
            <div className="form-scroll">
                <h3>{taskTitle(row)}</h3>
                {row.items?.length > 0 && <p className="hint">{historyCounts({...row,
                    posts:row.items.length, comments:row.items.reduce((n,item)=>n+item.comments.length,0)})}</p>}
                {file ? (
                    <>
                        <p className="good file-name" role="status">
                            <CheckCircle />
                            已保存新文件，原文件保留
                        </p>
                        <p className="saved-name">{file.name}</p><details className="help-block"><summary>查看保存位置</summary><code>{file.path}</code></details>
                        <div className="actions">
                            <a
                                className="quiet"
                                download={row.title.slice(0,48) + " · " + file.name}
                                href={base + "download?token=" + file.token}
                            >
                                <DownloadSimple />
                                下载副本
                            </a>
                            <button disabled={pending} className="primary" onClick={() => submit()}>
                                <ArrowSquareOut />
                                {file.name.endsWith(".xlsx") ? "打开表格" : "打开文件"}
                            </button>
                        </div>
                    </>
                ) : pending ? <p role="status">正在把全部结果保存到电脑。</p> : (
                    <>
                        <p className="hint">{request ? "任务结果还在，可以重新保存。" : "保存这次任务的全部结果，包含被筛选隐藏的内容。"}</p>
                        <div className="actions">
                            <button disabled={pending} className="primary" onClick={() => submit(formatFor(row))}>
                                <FileXls />
                                {request ? "重新保存表格" : "Excel 表格"}
                            </button>
                            <button disabled={pending} className="quiet" onClick={() => submit("json")}>
                                <FileCode />
                                JSON 数据
                            </button>
                            {row.coverage && row.workflow === "weekly_feedback" && (
                                <button disabled={pending} className="quiet" onClick={() => submit("draft")}>
                                    <FileText />
                                    本地文字草稿
                                </button>
                            )}
                        </div>
                    </>
                )}
                {error && (
                    <p role="alert" className="bad">
                        {error}
                    </p>
                )}
            </div>
        </Modal>
    );
}

export function App() {
    const [config, setConfig] = useState(null);
    const connection = usePhones();
    const { phones, refresh } = connection;
    const available = phones?.some(online);
    const [unlock, askUnlock] = useState(null);
    const [wechatScan, setWechatScan] = useState(null);
    const [publicStarted,setPublicStarted]=useState(null);
    const cfg = config && {...config, devices: config.devices.map(d => ({
        ...d, status:phones?.find(p => p.alias === d.alias)?.status || "offline",
    }))};
    const unlocking = phones?.find(d => d.alias === unlock?.body.device);
    useEffect(() => {
        if (unlock && !online(unlocking)) askUnlock(null);
    }, [unlock, unlocking]);
    const [view, navigate] = useState(() => readRoute(location.search).view);
    const [assistantId,setAssistantId]=useState(()=>readRoute(location.search).assistantId||"");
    const [scope, setScope] = useState(() => readRoute(location.search).scope || "");
    const isTasks = view === "tasks" || view === "results";
    const offlineResults = (view === "results" || view === "assistant"&&!!assistantId) && !available && !connection.failed;
    const nav = isTasks ? "tasks" : ["boards","assistant"].includes(view) ? view : "home";
    const [list, setList] = useState([]);
    const [next, setNext] = useState(null);
    const [id, select] = useState(() => readRoute(location.search).id);
    const [row, setRow] = useState(null);
    const [form, setForm] = useState(null);
    const [exportRow, exportFile] = useState(null);
    const [filters, setFilters] = useState(defaults);
    const [error, setError] = useState("");
    const [toast, say] = useState("");
    const [pending, setPending] = useState(false);
    const [mobileDetail, focus] = useState(!!id);
    const [tick, update] = useState(0);
    useEffect(() => {
        const title = {wechat:"微信客服", templates:"我的常用任务", catalog:"更多工具", boards:"按键设置", results:"历史结果"}[view] || navItems[view];
        document.title = "PhoneFlow · " + (scope ? platformNames[scope] + " · " : "") + title;
    }, [view, scope]);
    const pages = useRef(1);
    const pane = useRef(null);
    const lastRow = useRef(null);
    const selected = useRef(id);
    const latestFilters = useRef(filters);
    latestFilters.current = filters;
    selected.current = id;
    const pid = useRef(0);
    const toastTimer = useRef(null);
    const notify = useCallback((message) => {
        say(message);
        clearTimeout(toastTimer.current);
        toastTimer.current = setTimeout(() => say(""), 3600);
    }, []);
    function setTemplates(templates) {
        setConfig((c) => ({ ...c, templates }));
    }
    function show(item, edit = false) {
        if(!available){notify("请先连接手机，再创建或编辑任务。");return;}
        const initial=initialTaskForm(item,cfg,edit);
        if(initial)setForm(initial);
    }
    function follow(page, rid = null, nextScope = scope) {
        const link = routeLink(location.search, page, rid, nextScope);
        if (location.pathname + location.search !== link) history.pushState(null,"",link);
    }
    function go(rid, nextScope = "") {
        setForm(null);
        setFilters(defaults);
        const nextView=available?"tasks":"results";
        navigate(nextView);
        setScope(nextScope);
        setError("");
        follow(nextView, rid, nextScope);
        select(rid);
        focus(true);
        update(n => n+1);
    }
    function changeView(name, nextScope = "") {
        setAssistantId("");
        select(null);
        setFilters(defaults);
        setError("");
        navigate(name);
        setScope(nextScope);
        follow(name, null, nextScope);
        focus(false);
    }
    useEffect(() => {
        function restore() {
            const route = readRoute(location.search);
            setFilters(defaults);
            setForm(null);
            exportFile(null);
            askUnlock(null);
            setError("");
            navigate(route.view);
            setAssistantId(route.assistantId||"");
            setScope(route.scope || "");
            select(route.id);
            focus(!!route.id);
        }
        window.addEventListener("popstate", restore);
        return () => window.removeEventListener("popstate", restore);
    }, []);
    const rows = list.filter(r => belongsToPlatform(r, scope) && (view !== "results" || scope || r.has_data));
    function filterList(value) {
        setFilters(value);
        if (!rows.some((r) => r.run_id === id && matches(r, value))) {
            select(rows.find(r => matches(r,value))?.run_id || null);
            history.replaceState(null,"",routeLink(location.search, view, null, scope));
        }
    }

    useEffect(() => {
        let timer,
            reading = false;
        if (!isTasks && view !== "home" && cfg) return;
        const sequence = ++pid.current;
        async function refresh() {
            if (reading) return;
            reading = true;
            clearTimeout(timer);
            try {
                const cached = lastRow.current;
                const reuse =
                    cached?.run_id === id && ["completed", "partial", "failed"].includes(cached?.status);
                const [configuration, result, detail] = await Promise.all([
                    cfg ? null : api("config"),
                    api("history"),
                    id && isTasks ? (reuse ? cached : api("detail?id=" + encodeURIComponent(id))
                        .catch(error => ({unavailable:error.message}))) : null,
                ]);
                let rows = result.runs,
                    cursor = result.next;
                for (let n = 1; n < pages.current && cursor; n++) {
                    const more = await api("history?before=" + encodeURIComponent(cursor));
                    rows = rows.concat(more.runs);
                    cursor = more.next;
                }
                if (sequence !== pid.current) return;
                if (configuration) setConfig(configuration);
                const wrongScope = detail && !detail.waiting && !detail.unavailable && !belongsToPlatform(detail, scope);
                setError(detail?.unavailable || (wrongScope ? "这条记录不属于当前平台。" : ""));
                setList(rows);
                setNext(cursor);
                const first = firstRecord(rows, view, latestFilters.current, scope);
                if (!id && first && isTasks) select(first.run_id);
                if (detail && !detail.unavailable && !wrongScope) {
                    lastRow.current = detail;
                    setRow(detail);
                }
                const quick = detail?.waiting || ongoing(detail) || rows.some(ongoing);
                if (!document.hidden) timer = setTimeout(refresh, quick ? 1100 : 10000);
            } catch (e) {
                if (sequence !== pid.current) return;
                setError(e.message);
                if (!document.hidden) timer = setTimeout(refresh, 12000);
            } finally {
                reading = false;
            }
        }
        function visible() {
            if (document.hidden) clearTimeout(timer);
            else refresh();
        }
        document.addEventListener("visibilitychange", visible);
        refresh();
        return () => {
            clearTimeout(timer);
            pid.current++;
            document.removeEventListener("visibilitychange", visible);
        };
    }, [id, view, scope, tick, !!cfg]);
    useEffect(() => {
        if (pane.current) pane.current.scrollTop = 0;
    }, [id, view]);
    async function runOnPhone(name, body) {
        try {
            const result = await api(name, body);
            if (["wechat-scan","wechat-read","wechat-send"].includes(name)) { rememberWechatRun(body.device,result.run_id,name);setWechatScan({device:body.device, id:result.run_id, kind:name}); return; }
            if (name === "public-send") { setPublicStarted({id:result.run_id,key:result.key}); return; }
            if (name === "repair") notify("已安排单篇补看，原报告保留");
            if (name === "start") go(result.run_id, platformOf(body.preset));
            else if (selected.current === body.run_id) go(result.run_id, name === "repair" ? "" : scope);
            else update(n => n+1);
        } catch (e) {
            if (["locked", "manual", "unknown"].includes(e.phone)) {
                askUnlock({name, body, challenge:e.challenge, message:e.message});
            } else throw e;
        } finally {
            refresh();
        }
    }
    async function action(name, args = {}, target = row) {
        if (pending || !target) return;
        setPending(true);
        const from = target.run_id;
        try {
            const body = {run_id:from, device:target.device, ...args};
            if (name !== "stop") return await runOnPhone(name, body);
            const r = await api("stop", body);
            notify(r.status === "stop_requested" ? "已收到停止请求" : "任务已结束");
            if (isTasks && selected.current === from) go(r.run_id, scope);
            else update(n => n+1);
        } catch (e) {
            notify(e.message);
            update((n) => n + 1);
        } finally {
            setPending(false);
        }
    }
    if (!phones) return <div className="app"><Empty title="正在检查手机连接…" /></div>;
    const current = row?.run_id === id && !row.waiting && belongsToPlatform(row, scope) ? row : null;
    return (
        <>
        <div className="app" inert={!available&&!offlineResults}>
            <header className="top">
                <div className="brand">
                    <img src="/mark.png" alt="" />
                    PhoneFlow
                </div>
                <nav aria-label="主导航">
                    {Object.entries(navItems).filter(([key]) => key !== "assistant" || cfg?.assistant).map(([i,label]) => (
                        <button
                            key={i}
                            aria-current={nav === i ? "page" : undefined}
                            onClick={() => changeView(i)}
                        >
                            {label}
                        </button>
                    ))}
                </nav>
                {available && <PhoneStatus phones={phones} />}
                <button disabled={!cfg || !available} className="primary" onClick={() => changeView(view === "catalog" ? "home" : "catalog")}>
                    {view === "catalog" ? "返回首页" : <><Plus />更多工具</>}
                </button>
            </header>
            {available && <Keepalive phones={phones} refresh={refresh} />}
            {offlineResults&&<section className="callout offline-result-note" role="status"><div><strong>只看本机结果 · 手机未连接</strong><p>已保存的内容可以查看和导出。连接后才能新建任务或互动。</p></div><button className="quiet" onClick={()=>changeView("home")}>连接手机</button></section>}
            {error && (
                <div role="alert" className="error-line">
                    {error}
                    <button
                        onClick={() => {
                            select(null);
                            follow(view);
                            focus(false);
                            update((n) => n + 1);
                        }}
                    >
                        <ArrowClockwise />
                        刷新列表
                    </button>
                </div>
            )}
            {!cfg ? (
                <Empty title={error ? "暂时无法加载" : "正在读取本地任务"} />
            ) : view === "home" ? (
                <><DeviceOverview devices={cfg.devices} issues={cfg.device_errors||[]} runs={list}/><Home {...{ list, show, go, changeView, cfg, pending }} stop={target => action("stop", {}, target)} /></>
            ) : view === "templates" || view === "catalog" ? (
                <Templates key={view} {...{ cfg, setTemplates, show, notify, view, changeView }} />
            ) : view === "wechat" ? (
                <WechatInbox devices={cfg.devices} started={wechatScan} runOnPhone={runOnPhone} />
            ) : view === "assistant" ? (
                !cfg.assistant ? <Empty title="更新控制台后可以查看助手任务" /> :
                    available||offlineResults ? <Assistant key={assistantId} requestedId={assistantId} readOnly={offlineResults}/> : null
            ) : view === "boards" ? (
                <Boards {...{ cfg, go, notify }} />
            ) : (
                <div className={"workspace " + (mobileDetail ? "focused" : "")}>
                    <Sidebar
                        rows={rows}
                        selected={id}
                        setId={(rid) => {
                            follow(view,rid);
                            select(rid);
                            focus(true);
                        }}
                        setFilters={filterList}
                        {...{ filters, cfg, view, scope, changeView, show }} readOnly={offlineResults}
                        loadMore={
                            next
                                ? () => {
                                      pages.current++;
                                      update((n) => n + 1);
                                  }
                                : null
                        }
                    />
                    <main className="reader" ref={pane}>
                        {current ? (
                            <Detail
                                key={id + ":" + view}
                                data={current}
                                devices={cfg.devices.filter(online)}
                                results={view === "results"} readOnly={offlineResults}
                                compact={!!scope} interactionStarted={publicStarted} runOnPhone={runOnPhone}
                                exportFile={(direct) => {
                                    // Triggered only by the click, never by a render or StrictMode effect.
                                    const request = direct ? api("export", { run_id: current.run_id, format: formatFor(current) }) : null;
                                    exportFile({ row: current, request });
                                }}
                                {...{ action, pending, go, notify, show }}
                                back={() => { follow(view); focus(false); }}
                            />
                        ) : (
                            <Empty
                                title={
                                    id
                                        ? error
                                            ? "暂时无法读取任务"
                                            : "正在读取任务"
                                        : filters.query || filters.device
                                          ? "没找到匹配的历史记录"
                                          : scope
                                            ? "还没有" + platformNames[scope] + "记录"
                                            : view === "results"
                                            ? "暂无采集结果"
                                            : "开始第一项任务"
                                }
                            >
                                {id ? (
                                    <button
                                        className="quiet"
                                        onClick={() => {
                                            select(null);
                                            follow(view);
                                            focus(false);
                                        }}
                                    >
                                        返回列表
                                    </button>
                                ) : filters.query || filters.device ? (
                                    <button className="quiet" onClick={() => filterList(defaults)}>
                                        清除筛选
                                    </button>
                                ) : (
                                    scope ? <p className="hint">点左侧「搜{platformNames[scope]}新内容」开始。</p> :
                                        <button className="quiet" onClick={() => changeView("home")}>返回首页</button>
                                )}
                            </Empty>
                        )}
                    </main>
                </div>
            )}
            {form && !offlineResults && (
                <Form
                    initial={form}
                    {...{ cfg, runOnPhone, setTemplates }}
                    close={(m) => {
                        setForm(null);
                        if (m) notify(m);
                    }}
                />
            )}
            {exportRow && <ExportDialog {...exportRow} close={() => exportFile(null)} />}
            {unlock && online(unlocking) && <Unlock request={unlock} refresh={refresh}
                ready={unlocking.status === "ready"} close={() => askUnlock(null)}
                onDone={r => { askUnlock(null);
                    if (["wechat-scan","wechat-read","wechat-send"].includes(unlock.name)) { rememberWechatRun(unlock.body.device,r.run_id,unlock.name);setWechatScan({device:unlock.body.device,id:r.run_id,kind:unlock.name}); return; }
                    if (unlock.name==="public-send") {setPublicStarted({id:r.run_id,key:r.key});return;}
                    go(r.run_id, unlock.name === "start" ? platformOf(unlock.body.preset) :
                    unlock.name === "repair" ? "" : scope); }} />}
            {toast && (
                <div role="status" className="toast">
                    {toast}
                    <button aria-label="关闭提示" onClick={() => say("")}>
                        <X />
                    </button>
                </div>
            )}
        </div>
        {!available && !offlineResults && <ConnectionGate connection={connection} issues={cfg?.device_errors||[]} active={list.filter(ongoing)}
            pending={pending} stop={target => action("stop", {}, target)} browse={cfg?()=>changeView("results"):undefined} />}
        </>
    );
}
