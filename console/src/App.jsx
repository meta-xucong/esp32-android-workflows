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
    GearSix,
    X,
} from "@phosphor-icons/react";
import { api, base, Modal, Select, Status, Empty, ongoing, source, time } from "./common";
import { Detail } from "./Detail";
import { Form, Templates } from "./Templates";
import { Boards } from "./Boards";
import { Assistant } from "./Assistant";
import { AISettingsPage } from "./DeviceAISettings";

import { ConnectionGate, DeviceOverview, Keepalive, PhoneStatus, Unlock, online, remoteInputReady, phoneName, usePhones, remoteSelection, remoteRuns, RemoteDevicePicker } from "./Phone";
import { Home, RemoteTaskStatus } from "./Home";
import { ThemeButton } from "./Appearance";
import { DouyinInbox, XhsInbox } from "./DouyinInbox";
import { WechatInbox,rememberWechatRun } from "./WechatInbox";
import { WechatService,WechatServiceSettings } from "./WechatService";
import { formatFor, goals, suggestedTitle, historyCounts, taskParams } from "./intent";

import { belongsToPlatform, matches, platformNames, platformOf, platformSearch, readRoute, routeLink, taskTitle, visibleRun } from "./navigation";
const navItems = {home:"遥控器", tasks:"历史结果", assistant:"AI 待处理"};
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
    const aliases=[...new Set([...cfg.devices.map(d=>d.alias),...rows.map(r=>r.device)])];
    const shown=rows.filter(r=>matches(r,{...filters,scope}));
    return <main className="library simple-results">
        <div className="section-head"><div><h1>{scope?platformNames[scope]+"结果":"全部结果"}</h1><p className="hint">点开一项，就能查看内容和进度。</p></div></div>
        <label className="search results-search"><MagnifyingGlass/><input type="search" aria-label="搜索任务" value={filters.query} placeholder="搜索关键词或任务" maxLength={256} onChange={e=>setFilters({...filters,query:e.target.value})}/></label>
        <details className="simple-fold results-filter"><summary>筛选结果</summary><div className="scope-tabs"><button aria-pressed={!scope} onClick={()=>changeView("tasks")}>全部</button><button aria-pressed={scope==="xhs"} onClick={()=>changeView("tasks","xhs")}>小红书</button><button aria-pressed={scope==="douyin"} onClick={()=>changeView("tasks","douyin")}>抖音</button></div>
            {aliases.length>1&&<Select aria-label="筛选设备" value={filters.device} onChange={e=>setFilters({...filters,device:e.target.value})}><option value="">全部手机</option>{aliases.map(a=><option key={a} value={a}>{phoneName(cfg.devices.find(d=>d.alias===a))||a}</option>)}</Select>}
            {scope&&(readOnly?<p className="hint">连接手机后可搜索新内容。</p>:<button className="quiet" onClick={()=>show({preset:platformSearch[scope],topic:filters.query.trim()})}>搜{platformNames[scope]}新内容</button>)}
        </details>
        <nav className="simple-result-list" aria-label="选择任务">{shown.map(r=><button key={r.run_id} aria-pressed={selected===r.run_id} onClick={()=>setId(r.run_id)}><span className="result-text"><strong>{taskTitle(r)}</strong><small>{r.title!==r.label?(goals[r.workflow]||r.label):r.label} · {source(r)}</small>{historyCounts(r)&&<small className="result-count">{historyCounts(r)}</small>}</span><span className="result-tail"><Status value={r.state}/><time>{time(r.created_at)}</time><span aria-hidden="true">›</span></span></button>)}</nav>
        {!shown.length&&<Empty title={filters.query||filters.device?"没找到符合条件的结果":"还没有任务结果"}>{filters.query||filters.device?<button className="quiet" onClick={()=>setFilters(defaults)}>清除筛选</button>:<button className="primary" onClick={()=>changeView("home")}>开始第一项任务</button>}</Empty>}
        {loadMore&&<button className="quiet load-more" onClick={loadMore}>查看更早的结果</button>}
    </main>;
}
function SettingsPage({cfg,phones,refresh,changeView,list,connect,available}) {
    const link=(key,title,desc)=> <button className="setting-link" key={key} onClick={()=>["ai","wechat-setup","tasks"].includes(key)||available?changeView(key):connect()}><span><strong>{title}</strong>{desc&&<small>{desc}</small>}</span><span aria-hidden="true">›</span></button>;
    return <main className="library simple-settings">
        <header className="section-head"><div><h1>高级菜单</h1><p className="hint">日常操作都在遥控器。</p></div></header>
        <section className="setting-section"><h2>AI 与客服</h2>
            {link("ai","AI 设置","人设、业务资料、模型")}
            {link("wechat-setup","微信客服范围","选择自动回复的联系人")}
        </section>
        <section className="setting-section"><h2>设备</h2>
            <details className="simple-fold"><summary>设备详情与保活</summary>
                <p>{phones.filter(online).length} 台已连接，共 {phones.length} 台已添加</p>
                <button className="quiet" onClick={available?refresh:connect}>检查手机连接</button>
                <DeviceOverview devices={cfg.devices} issues={cfg.device_errors||[]} runs={list} always/><Keepalive phones={phones} refresh={refresh}/>
            </details>
            {link("boards","芯片按键","")}
        </section>
        <details className="setting-section simple-fold settings-extra"><summary>更多工具</summary>
            {link("tasks","历史记录与导出","")}
            {cfg.assistant&&link("assistant","AI 待处理","")}
            {link("templates","常用任务","")}
            {link("catalog","更多手机功能","")}
        </details>
    </main>;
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
    const available = !connection.failed&&phones?.some(online);
    const [unlock, askUnlock] = useState(null);
    const [connectRequest,requestConnection]=useState(null);
    const [wechatScan, setWechatScan] = useState(null);

    const [publicStarted,setPublicStarted]=useState(null);
    const [remoteActive,setRemoteActive]=useState(null);
    const [remoteUnknown,setRemoteUnknown]=useState(true);
    const [remoteLast,setRemoteLast]=useState(null);
    const cfg = config && {...config, devices: config.devices.map(d => ({
        ...d, ...(phones?.find(p=>p.alias===d.alias)||{}), status:connection.failed?"unknown":phones?.find(p => p.alias === d.alias)?.status || "offline",
    }))};
    const [chosenRemote,chooseRemote]=useState("");
    const remoteAlias=remoteSelection(cfg?.devices||[],chosenRemote);
    const remoteDevice=cfg?.devices.find(d=>d.alias===remoteAlias);
    const latestRemote=useRef(remoteAlias);latestRemote.current=remoteAlias;
    // An A → B → A round trip must not resurrect A's old callback or request.
    const remoteGeneration=useRef(0),renderedGeneration=remoteGeneration.current;
    const stopEpoch=useRef(0),stoppingRemote=useRef(false);
    const remoteCfg=cfg?{...cfg,devices:remoteDevice?[remoteDevice]:[]}:null;
    useEffect(()=>{if(!chosenRemote&&remoteAlias)chooseRemote(remoteAlias)},[chosenRemote,remoteAlias]);
    const unlocking = phones?.find(d => d.alias === unlock?.body.device);
    useEffect(() => {
        if (unlock && (!online(unlocking)||unlock.remoteBound&&(!remoteInputReady(remoteDevice)||remoteAlias!==unlock.body.device||connection.failed))) askUnlock(null);
    }, [unlock, unlocking, remoteDevice, remoteAlias, connection.failed]);
    const [view, navigate] = useState(() => readRoute(location.search).view);
    const viewRef=useRef(view);viewRef.current=view;
    const aiGuard=useRef({dirty:false,busy:false});
    const onAIGuard=useCallback(state=>{aiGuard.current=state;if(!state.dirty&&!state.busy)say(t=>t==="请先保存或放弃当前 AI 设置的修改。"?"":t)},[]);
    const [assistantId,setAssistantId]=useState(()=>readRoute(location.search).assistantId||"");
    const [scope, setScope] = useState(() => readRoute(location.search).scope || "");
    const isTasks = view === "tasks" || view === "results";
    const offlineResults = (isTasks || view === "assistant"&&!!assistantId) && !available && !connection.failed;
    const nav = isTasks ? "tasks" : view==="assistant" ? "assistant" : ["settings","boards","templates","catalog","ai"].includes(view)?"settings":"home";
    const [list, setList] = useState([]);
    const [historyOpen,setHistoryOpen]=useState(false);
    useEffect(()=>setHistoryOpen(false),[view]);
    useEffect(()=>{
        let live=true,timer,epoch=0;
        const changed=()=>{epoch++;setRemoteUnknown(true);clearTimeout(timer);if(!document.hidden)poll()};
        document.addEventListener("visibilitychange",changed);
        async function poll(){
            if(!live||document.hidden)return;const requestEpoch=epoch,requestStopEpoch=stopEpoch.current;
            try{const r=await api("remote-status");if(live&&epoch===requestEpoch&&stopEpoch.current===requestStopEpoch){setRemoteActive(r.active);setRemoteUnknown(false);setRemoteLast(new Date().toISOString())}}
            catch{if(live&&epoch===requestEpoch&&stopEpoch.current===requestStopEpoch)setRemoteUnknown(true)}finally{if(live&&epoch===requestEpoch)timer=setTimeout(poll,1500)}
        }
        poll();return ()=>{live=false;clearTimeout(timer);document.removeEventListener("visibilitychange",changed)};
    },[]);
    const active=remoteActive===null?list.filter(ongoing):remoteActive.map(r=>({...list.find(v=>v.run_id===r.run_id),...r}));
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
        const title = {douyin:"抖音运营",xhs:"小红书运营",wechat:"微信 AI 客服","wechat-setup":"微信客服范围","wechat-manual":"微信人工核对", templates:"常用任务", catalog:"更多手机功能", boards:"按键设置", results:"结果",settings:"设置",ai:"AI 设置"}[view] || navItems[view];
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
        if(!available){requestConnection({item,edit});return;}
        const initial=initialTaskForm(item,cfg,edit);
        if(initial)setForm(initial);
    }
    function showRemote(item,edit=false) {
        if(!remoteDevice||!online(remoteDevice)||connection.failed){notify("先选择一台已连接的手机。");return;}
        if(!remoteInputReady(remoteDevice)){notify("这台手机的硬件输入尚未认证，不能开始新手机任务。");return;}
        if(remoteRuns(active,remoteAlias).length){notify("这台手机正在执行任务，结束后再开始。");return;}
        if(remoteUnknown){notify("正在确认这台手机的任务状态，请稍后再试。");return;}
        show({...item,device:remoteAlias,remoteScoped:true},edit);
    }
    function switchRemote(alias) {
        if(!cfg?.devices.some(d=>d.alias===alias)||alias===remoteAlias)return;
        remoteGeneration.current+=1;latestRemote.current=alias;
        setForm(null);
        askUnlock(null);
        chooseRemote(alias);
    }
    function remoteConnect(){if(!available)requestConnection({});else refresh();}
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
        if(view==="ai"&&name!=="ai"&&(aiGuard.current.dirty||aiGuard.current.busy)){notify("请先保存或放弃当前 AI 设置的修改。");return;}
        if(!available&&["boards","templates","catalog"].includes(name)){requestConnection({view:name,scope:nextScope});return;}
        setAssistantId("");
        select(null);
        setFilters(defaults);
        setError("");
        navigate(name);
        setScope(nextScope);
        follow(name, null, nextScope);
        focus(false);
    }
    useEffect(()=>{
        if(!available||!connectRequest||!cfg)return;
        const request=connectRequest;requestConnection(null);
        // Reopen the requested task setup, never replay or submit an action.
        if(request.item)show(request.item,request.edit);
        else if(request.view)changeView(request.view,request.scope||"");
    },[available,connectRequest,!!cfg]);
    useEffect(() => {
        function restore() {
            if(viewRef.current==="ai"&&(aiGuard.current.dirty||aiGuard.current.busy)){follow("ai",null,"");notify("请先保存或放弃当前 AI 设置的修改。");return;}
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
    const rows = list.filter(r => visibleRun(r)&&belongsToPlatform(r, scope));
    function filterList(value) {setFilters(value);}
    async function stopRemote(row){
        if(pending||stoppingRemote.current||!row?.device||!row?.run_id)return;
        stoppingRemote.current=true;setPending(true);
        try{const r=await api("remote-stop",{run_id:row.run_id,device:row.device});if(r.status==="stop_requested"){stopEpoch.current+=1;setRemoteActive(old=>old?.map(item=>item.run_id===row.run_id&&item.device===row.device?{...item,status:"stop_requested",state:"stop_requested"}:item));notify("已收到停止请求");}else notify("任务已结束，请查看状态");}
        catch(e){notify(e.message)}finally{stoppingRemote.current=false;setPending(false)}
    }

    useEffect(()=>{
        if(config)return;
        let live=true;api("config").then(c=>{if(live)setConfig(c)}).catch(e=>{if(live)setError(e.message)});
        return ()=>{live=false};
    },[!!config,tick]);
    useEffect(() => {
        let timer,
            reading = false;
        if (!isTasks && !historyOpen) return;
        const sequence = ++pid.current;
        async function refresh() {
            if (reading) return;
            reading = true;
            clearTimeout(timer);
            try {
                const cached = lastRow.current;
                const reuse =
                    cached?.run_id === id && ["completed", "partial", "failed"].includes(cached?.status);
                const [result, detail] = await Promise.all([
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
                const wrongScope = detail && !detail.waiting && !detail.unavailable && !belongsToPlatform(detail, scope);
                setError(detail?.unavailable || (wrongScope ? "这条记录不属于当前平台。" : ""));
                setList(rows);
                setNext(cursor);
                // Show the result list first; opening a report is an explicit click.
                if (detail && !detail.unavailable && !wrongScope) {
                    lastRow.current = detail;
                    setRow(detail);
                }
                const quick = detail?.waiting || ongoing(detail) || rows.some(ongoing);
                if (!document.hidden && isTasks) timer = setTimeout(refresh, quick ? 1100 : 10000);
            } catch (e) {
                if (sequence !== pid.current) return;
                setError(e.message);
                if (!document.hidden && isTasks) timer = setTimeout(refresh, 12000);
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
    }, [id, view, scope, tick, historyOpen]);
    useEffect(() => {
        if (pane.current) pane.current.scrollTop = 0;
    }, [id, view]);
    async function runOnRemotePhone(name,body){
        if(body.device!==remoteAlias||latestRemote.current!==body.device||remoteGeneration.current!==renderedGeneration)throw Error("遥控器已经切换，请在当前手机重新打开操作。");
        if(!remoteDevice||!online(remoteDevice)||connection.failed)throw Error("原手机未连接，不会改用另一台。");
        if(!remoteInputReady(remoteDevice))throw Error("这台手机的硬件输入尚未认证，不能开始新手机任务。");
        if(remoteUnknown)throw Error("当前任务状态暂不可确认，请稍后再试。");
        if(remoteRuns(active,remoteAlias).length)throw Error("这台手机正在执行任务，请等待结束。");
        return runOnPhone(name,body,true,renderedGeneration);
    }
    async function runOnPhone(name, body, remoteBound=false, generation=remoteGeneration.current) {
        const stale=()=>remoteBound&&(latestRemote.current!==body.device||remoteGeneration.current!==generation);
        try {
            const result = await api(name, body);
            if(stale()){update(n=>n+1);return {stale:true};}
            if (["wechat-scan","wechat-read","wechat-send"].includes(name)) { rememberWechatRun(body.device,result.run_id,name);setWechatScan({device:body.device, id:result.run_id, kind:name}); return result; }
            if (name === "public-send") { setPublicStarted({id:result.run_id,key:result.key}); return result; }
            if (name === "repair") notify("已安排单篇补看，原报告保留");
            if (name === "start") go(result.run_id, platformOf(body.preset));
            else if (selected.current === body.run_id) go(result.run_id, name === "repair" ? "" : scope);
            else update(n => n+1);
            return result;
        } catch (e) {
            if(stale()){update(n=>n+1);return {stale:true};}
            if (["locked", "manual", "unknown"].includes(e.phone)) {
                askUnlock({name, body, remoteBound, generation, challenge:e.challenge, message:e.message});
                return {pendingUnlock:true};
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
        <div className="app simple-console">
            <header className="top">
                <div className="brand">
                    <img src="/mark.png" alt="" />
                    PhoneFlow
                </div>
                <nav aria-label="主导航">
                    {Object.entries(navItems).filter(([key]) => key === "home").map(([i,label]) => (
                        <button
                            key={i}
                            aria-current={nav === i ? "page" : undefined}
                            onClick={() => changeView(i)}
                        >
                            {label}
                        </button>
                    ))}
                </nav>
                <button className="connection-chip" onClick={()=>changeView("home")} aria-label="回到手机遥控器选择设备"><span className={"connection-dot "+(!connection.failed&&(online(remoteDevice)||!remoteDevice&&available)?"connected":"")}/><span className="connection-chip-label">{connection.failed?"连接状态未知":remoteDevice?(phoneName(remoteDevice)+(online(remoteDevice)?" · 已连接":" · 未连接")):available?phones.filter(online).length+" 台已连接":"手机未连接"}</span></button>
                <ThemeButton/>
                {view!=="home"&&<button className="settings-button" aria-current={nav==="settings"?"page":undefined} onClick={()=>changeView("settings")}><GearSix/>高级菜单</button>}
            </header>
            {offlineResults&&<div className="simple-offline-note" role="status">手机未连接，仍可查看和导出已保存的结果。</div>}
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
                <Home {...{ list, active, go, changeView, cfg, pending, refresh }} show={showRemote} selected={remoteAlias} onSelect={switchRemote} checking={connection.checking} failed={connection.failed} connect={remoteConnect} statusUnknown={remoteUnknown} lastUpdate={remoteLast} onHistoryToggle={setHistoryOpen} stop={stopRemote} />
            ) : view === "settings" ? (
                <SettingsPage {...{cfg,phones,refresh,changeView,list,available}} connect={()=>requestConnection({})}/>
            ) : view === "templates" || view === "catalog" ? (
                available?<Templates key={view} {...{ cfg, setTemplates, show, notify, view, changeView }}/>:<Empty title="连接手机后使用这项功能"><button className="primary" onClick={()=>requestConnection({view})}>连接手机</button></Empty>
            ) : view === "douyin" ? (
                <DouyinInbox key={remoteAlias} {...{list,active,cfg,changeView,go,pending,refresh}} runOnPhone={runOnRemotePhone} refreshKey={tick} show={showRemote} selected={remoteAlias} onSelect={switchRemote} checking={connection.checking} failed={connection.failed} connect={remoteConnect} statusUnknown={remoteUnknown} lastUpdate={remoteLast} onHistoryToggle={setHistoryOpen} stop={stopRemote} started={publicStarted}/>
            ) : view === "xhs" ? (
                <XhsInbox key={remoteAlias} {...{list,active,cfg,changeView,go,pending,refresh}} runOnPhone={runOnRemotePhone} refreshKey={tick} show={showRemote} selected={remoteAlias} onSelect={switchRemote} checking={connection.checking} failed={connection.failed} connect={remoteConnect} statusUnknown={remoteUnknown} lastUpdate={remoteLast} onHistoryToggle={setHistoryOpen} stop={stopRemote} started={publicStarted}/>
            ) : view === "wechat" ? (
                <main className="library simple-settings wx-service-page"><button className="simple-back" onClick={()=>changeView("home")}>返回遥控器</button><h1>微信 AI 客服</h1>
                    <RemoteDevicePicker devices={cfg.devices} active={active} selected={remoteAlias} onSelect={switchRemote} checking={connection.checking} failed={connection.failed} {...{refresh}} connect={remoteConnect}/>
                    <WechatService key={remoteAlias} device={remoteAlias} connected={online(remoteDevice)} failed={connection.failed} onAdvanced={()=>changeView("settings")} onUnified={()=>changeView("home")}/>
                </main>
            ) : view === "wechat-setup" ? (
                <main className="library simple-settings"><RemoteDevicePicker devices={cfg.devices} active={active} selected={remoteAlias} onSelect={switchRemote} checking={connection.checking} failed={connection.failed} {...{refresh}} connect={remoteConnect}/><WechatServiceSettings key={remoteAlias} device={remoteAlias} onBack={()=>changeView("settings")} onModel={()=>changeView("ai")}/></main>
            ) : view === "wechat-manual" ? (
                <main className="library simple-settings"><RemoteDevicePicker devices={cfg.devices} active={active} selected={remoteAlias} onSelect={switchRemote} checking={connection.checking} failed={connection.failed} {...{refresh}} connect={remoteConnect}/>{remoteDevice&&<WechatInbox key={remoteAlias} devices={remoteCfg.devices} started={wechatScan?.device===remoteAlias?wechatScan:null} runOnPhone={runOnRemotePhone} onConnect={remoteConnect}/>}</main>
            ) : view === "assistant" ? (
                !cfg.assistant ? <Empty title="更新控制台后可以查看助手任务" /> :
                    available||offlineResults ? <Assistant key={assistantId} requestedId={assistantId} readOnly={offlineResults}/> : <Empty title="连接手机后查看待处理内容"><button className="primary" onClick={()=>requestConnection({view:"assistant"})}>连接手机</button></Empty>
            ) : view === "ai" ? (
                <AISettingsPage device={remoteAlias} devices={cfg.devices} onBack={()=>changeView("settings")} refreshPhones={refresh} onGuardChange={onAIGuard}/>
            ) : view === "boards" ? (
                available?<Boards {...{ cfg, go, notify }}/>:<Empty title="连接手机后设置按键"><button className="primary" onClick={()=>requestConnection({view:"boards"})}>连接手机</button></Empty>
            ) : (
                <div className={"simple-workspace "+(id?"show-detail":"")}>
                    {!id&&<Sidebar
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
                    />}
                    {id&&<main className="reader simple-reader" ref={pane}>
                        {current ? (
                            <Detail
                                key={id + ":" + view}
                                data={current}
                                devices={cfg.devices.filter(online)}
                                results={view === "results"} readOnly={offlineResults}
                                compact={!!platformOf(current.workflow)} simple interactionStarted={publicStarted} runOnPhone={runOnPhone}
                                exportFile={(direct) => {
                                    // Triggered only by the click, never by a render or StrictMode effect.
                                    const request = direct ? api("export", { run_id: current.run_id, format: formatFor(current) }) : null;
                                    exportFile({ row: current, request });
                                }}
                                {...{ action, pending, go, notify, show }}
                                back={() => {select(null);follow(view);focus(false);}}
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
                    </main>}
                </div>
            )}
            {form && !offlineResults && (
                <Form
                    initial={form}
                    cfg={form.remoteScoped?{...cfg,devices:cfg.devices.filter(d=>d.alias===form.device)}:cfg} runOnPhone={form.remoteScoped?runOnRemotePhone:runOnPhone} setTemplates={setTemplates}
                    close={(m) => {
                        setForm(null);
                        if (m) notify(m);
                    }}
                />
            )}
            {exportRow && <ExportDialog {...exportRow} close={() => exportFile(null)} />}
            {unlock && online(unlocking) && (!unlock.remoteBound||remoteInputReady(remoteDevice)&&remoteAlias===unlock.body.device&&!connection.failed) && <Unlock request={unlock} refresh={refresh}
                ready={unlocking.status === "ready"} close={() => askUnlock(null)}
                onDone={r => { askUnlock(null);
                    if(unlock.remoteBound&&(latestRemote.current!==unlock.body.device||remoteGeneration.current!==unlock.generation)){update(n=>n+1);refresh();return;}
                    if (["wechat-scan","wechat-read","wechat-send"].includes(unlock.name)) { rememberWechatRun(unlock.body.device,r.run_id,unlock.name);setWechatScan({device:unlock.body.device,id:r.run_id,kind:unlock.name}); return; }
                    if (unlock.name==="public-send") {setPublicStarted({id:r.run_id,key:r.key});return;}
                    if (unlock.name.startsWith("social-private-")) {update(n=>n+1);refresh();return;}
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
        {connectRequest&&!available&&<ConnectionGate connection={connection} issues={cfg?.device_errors||[]} active={active} pending={pending} stop={stopRemote} close={()=>requestConnection(null)} browse={cfg?()=>{requestConnection(null);changeView("results");}:undefined}/>}
        </>
    );
}
