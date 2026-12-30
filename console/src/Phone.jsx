import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowClockwise, Plug, CheckCircle, DeviceMobile, LockKey, WifiSlash, WifiHigh } from "@phosphor-icons/react";
import { api, Modal } from "./common";
import { DeviceUnlock } from "./DeviceUnlock";

export const online = d => ["ready","locked","sleeping","call"].includes(d?.status);
// Hardware mode is not yet certified for production phone input.
export const remoteInputReady = d => online(d) && d.input_mode!=="hardware" && d.esp32_configured!==false;
export const phoneLabel = {ready:"已连接", locked:"已锁屏", sleeping:"已熄屏", call:"通话中", offline:"未连接", unknown:"状态未知", changed:"配置已变化"};
export const phoneName = device => device?.label || device?.alias || "";
// Select only a uniquely available phone for a NEW task. Never replace an
// already selected phone just because another reconnects or stays online.
export function initialDevice(devices,explicit="") {
    if(explicit)return explicit;
    const ready=devices.filter(online);
    return ready.length===1?ready[0].alias:devices.length===1?devices[0].alias:"";
}

// The active remote is an explicit choice, not a fallback to another online phone.
export function remoteSelection(devices=[],selected="") {
    return selected||initialDevice(devices);
}
export function remoteRuns(runs=[],alias="") {
    return alias?runs.filter(row=>row.device===alias):[];
}
export function RemoteDevicePicker({devices=[],selected="",onSelect=()=>{},active=[],checking=false,failed=false,refresh=()=>{},connect=()=>{}}){
    const alias=remoteSelection(devices,selected);
    const current=devices.find(d=>d.alias===alias);
    const connected=devices.filter(online).length;
    const status=d=>failed?"状态未知":phoneLabel[d?.status]||"未连接";
    const running=d=>active.some(r=>r.device===d.alias);
    return <section className="remote-device-picker" aria-label="切换手机遥控器">
        <div className="remote-device-heading"><div><h2>控制哪台手机</h2><small>{failed?"连接状态暂不可确认":devices.length?`${connected} 台已连接 · 共 ${devices.length} 台`:"还没有添加手机"}</small></div>
            <button type="button" className="quiet remote-refresh" disabled={checking} onClick={refresh}><ArrowClockwise aria-hidden="true"/>{checking?"检测中":"重新检测"}</button></div>
        <div className="remote-device-options" role="group" aria-label="已添加手机">
            {devices.map(d=><div className="remote-device-row" key={d.alias}><button type="button" className="remote-device-option" aria-pressed={d.alias===alias} onClick={()=>onSelect(d.alias)}>
                <DeviceMobile aria-hidden="true" weight="duotone"/><span><strong>{phoneName(d)}</strong>
                <small><i className={"connection-dot "+(!failed&&online(d)?"connected":"")} aria-hidden="true"/>{status(d)}{d.alias===alias&&d.input_mode?(d.input_mode==="hardware"?" · 硬件待验证":d.esp32_configured===false?" · 仅观察，未绑定 ESP32":d.transport==="cast"?" · ESP32 操作 · 本地投屏":" · ESP32 操作 · ADB 兼容观察"):""}{running(d)?" · 有任务":""}{d.alias===alias?" · 人设："+(d.ai_binding_state==="unconfigured"?"待设置":d.reply_profile||"通用默认"):""}</small></span>
                {d.alias===alias&&<span className="remote-selected">当前</span>}
            </button><DeviceUnlock device={d.alias} label={phoneName(d)}/></div>)}
        </div>
        {!current&&<p className="remote-device-note" role="status">{alias?"原选手机当前不在设备列表，请重新选择。":devices.length?"先选择一台手机，再开始操作。":"首次使用请先连接手机。"}</p>}
        {current&&!online(current)&&<p className="remote-device-note" role="status">{phoneName(current)}{failed||current.status==="unknown"?"状态暂不可确认":"未连接"}，不会自动改用其他手机。{connected?"可切换另一台，或等待原手机恢复。":"连接后再开始任务。"}</p>}
        {!connected&&!failed&&<button type="button" className="quiet remote-connect" onClick={connect}>连接手机 · 查看方法</button>}
    </section>;
}

export function usePhones() {
    const [phones, setPhones] = useState(null);
    const [checking, check] = useState(false);
    const [failed, fail] = useState(false);
    const [revision, update] = useState(0);
    const refresh = useCallback(() => update(n => n + 1), []);
    useEffect(() => {
        let timer, disposed = false, reading = false;
        async function read() {
            clearTimeout(timer);
            if (disposed || document.hidden || reading) return;
            reading = true;
            check(true);
            try {
                const result = await api("phones");
                if (!disposed) {
                    setPhones(result.phones);
                    fail(false);
                }
            } catch {
                if (!disposed) {
                    setPhones(previous => previous || []);
                    fail(true);
                }
            } finally {
                reading = false;
                if (!disposed) {
                    check(false);
                    if (!document.hidden) timer = setTimeout(read, 5000);
                }
            }
        }
        document.addEventListener("visibilitychange", read);
        read();
        return () => {
            disposed = true;
            clearTimeout(timer);
            document.removeEventListener("visibilitychange", read);
        };
    }, [revision]);
    return { phones, checking, failed, refresh };
}

export function PhoneStatus({ phones }) {
    const connected = phones.filter(online);
    const phone = connected[0];
    const locked = ["locked","call"].includes(phone?.status);
    const Icon = locked ? LockKey : DeviceMobile;
    return <span className={"phone-status " + (locked ? "warn" : "good")} role="status">
        <Icon weight="duotone" />
        {phones.length > 1 ? connected.length + " 台已连接" : "手机" + phoneLabel[phone?.status]}
    </span>;
}

export function DeviceOverview({devices=[],issues=[],runs=[],always=false}){
    const active=runs.filter(r=>["running","stop_requested"].includes(r.status));
    if(!always&&devices.length<2&&!issues.length)return null;
    const routes={wireless:"无线调试",legacy_tcp:"无线连接",usb:"USB"};
    const apps={wechat:"微信",xhs:"小红书",douyin:"抖音"};
    return <section className="callout" aria-label="设备管理">
        <div className="section-head"><h2>我的设备</h2><small>{devices.filter(online).length} / {devices.length} 台已连接</small></div>
        <div className="recents">{devices.map(d=><article className="template" key={d.alias}>
            <div><strong>{phoneName(d)}</strong> <small>{routes[d.transport]||"手机"}</small>
                <p>{phoneLabel[d.status]||"未连接"}{active.some(r=>r.device===d.alias)?" · 正在执行任务":""}</p>
                <small>{Object.entries(d.profiles||{}).map(([app,profile])=>(apps[app]||app)+"："+profile).join(" · ")||"使用本机当前应用账号"}
                    {Object.keys(d.defaults||{}).length?" · 已配置独立任务参数":""} · 人设：{d.reply_profile||"通用默认"}</small>
            </div>
        </article>)}</div>
        <p className="hint">每台手机独立运行、独立保活；开始任务时明确选择设备，不会自动换到另一台。模型接口共用，人设和任务参数可按手机分别配置。</p>
        {issues.length>0&&<details><summary>有 {issues.length} 份设备配置需要处理</summary>
            {issues.map((issue,index)=><p className="warn" key={index}>{issue.profile}：{issue.message}</p>)}
            <small>修正本机各自的配置文件后重新打开控制台。</small></details>}
    </section>;
}

const keepaliveLabels = {off:"已关闭", starting:"正在启动", running:"后台运行中",
    waiting:"等待手机重连", busy:"手机忙 · 暂避", error:"后台未启动"};
const lastPulse = value => value ? new Date(value * 1000).toLocaleString("zh-CN",
    {month:"numeric", day:"numeric", hour:"2-digit", minute:"2-digit", second:"2-digit", hour12:false}) : "";

export function Keepalive({ phones, refresh, compact = false }) {
    const [busy, wait] = useState("");
    const [error, fail] = useState("");
    const [confirmed, setConfirmed] = useState({});
    useEffect(() => {
        setConfirmed(old => Object.keys(old).length ? {} : old);
    }, [phones]);
    const available = phones.filter(d => d.keepalive?.supported || d.keepalive?.enabled);
    if (!available.length) return null;
    async function toggle(phone, enabled) {
        if (busy) return;
        wait(phone.alias);
        fail("");
        try {
            const value = await api("keepalive", {device:phone.alias, enabled});
            setConfirmed({[phone.alias]:value});
            refresh();
        } catch (e) {
            fail(e.message);
        } finally {
            wait("");
        }
    }
    return <section className={"keepalive-panel" + (compact ? " compact" : "")} aria-label="无线调试保活">
        <div className="keepalive-intro"><strong>无线调试保活</strong>
            {!compact && <small>关掉网页也会继续。不唤醒手机，不替你打开无线调试。</small>}</div>
        <div className="keepalive-devices">
            {available.map(phone => {
                const status = confirmed[phone.alias] || phone.keepalive;
                const state = status.enabled && !online(phone) && status.state === "running" ? "waiting" : status.state;
                const label = keepaliveLabels[state] || keepaliveLabels.starting;
                return <div className="keepalive-device" key={phone.alias}>
                    <div className="keepalive-readout">
                        <span className="keepalive-state" data-state={state} role="status">
                            <i aria-hidden="true" />{available.length > 1 ? phoneName(phone) + " · " : ""}{label}
                        </span>
                        {!!status.last_ok && <small className="keepalive-last">最近成功 {lastPulse(status.last_ok)}</small>}
                    </div>
                    <div className="keepalive-control">
                        <span aria-hidden="true">保活</span>
                        <button className="keepalive-switch" type="button" role="switch"
                            aria-label={"无线调试保活 · " + phoneName(phone)} aria-checked={status.enabled}
                            disabled={!!busy} onClick={() => toggle(phone, !status.enabled)}>
                            <span aria-hidden="true" />{status.enabled ? "开" : "关"}
                        </button>
                    </div>
                </div>;
            })}
        </div>
        {error && <p className="bad" role="alert">{error}</p>}
    </section>;
}

export function ConnectionGate({ connection, active, stop, pending, issues=[], browse, close }) {
    const { phones, failed, checking, refresh } = connection;
    const dialog = useRef(null);
    const [planCount,setPlanCount]=useState(0),[stoppingPlans,stopPlans]=useState(false),[planError,setPlanError]=useState("");
    useEffect(()=>{
        let live=true;let timer;
        async function poll(){try{const r=await api("plans-status");if(live)setPlanCount(r.enabled)}catch{}finally{if(live)timer=setTimeout(poll,3000)}}
        poll();return ()=>{live=false;clearTimeout(timer)}
    },[]);
    async function pausePlans(){
        stopPlans(true);setPlanError("");
        try{await api("plans-stop",{});setPlanCount(0)}catch(e){setPlanError(e.message)}
        finally{stopPlans(false)}
    }
    useLayoutEffect(() => {
        const el = dialog.current;
        if(close){el.showModal();return ()=>el.close();}
        // A browser may dispatch a non-cancelable close request on Escape.
        // Only an actual connection change releases the modal.
        const keepOpen = () => {
            if (el.isConnected && !el.open) el.showModal();
        };
        const blockEscape = event => {
            if (event.key === "Escape") event.preventDefault();
        };
        el.setAttribute("closedby", "none");
        el.addEventListener("close", keepOpen);
        document.addEventListener("keydown", blockEscape, true);
        keepOpen();
        return () => {
            document.removeEventListener("keydown", blockEscape, true);
            el.removeEventListener("close", keepOpen);
            el.close();
        };
    }, []);
    const unknown = phones.some(d => d.status === "unknown");
    const title = failed ? "控制台连接中断" : phones.some(d=>d.status==="changed") ? "手机配置已变化，请重开控制台" : unknown ? "暂时读不到手机状态" :
        !phones.length ? "还没有添加手机" : "手机未连接";
    return <dialog className="connection-gate" ref={dialog} aria-labelledby="connection-title"
        onCancel={e => {e.preventDefault();close?.();}}>
        <header>
            <span className="phone-icon"><WifiSlash weight="duotone" /></span>
            <div><h2 id="connection-title" role="alert">{title}</h2>
                <p>连接恢复后，控制台会自动开放操作。</p></div>
        </header>
        {issues.length>0&&<details><summary>查看无效设备配置（{issues.length}）</summary>{issues.map((d,i)=><p className="warn" key={i}>{d.profile}：{d.message}</p>)}</details>}
        {failed ? <p>请确认电脑上的 PhoneFlow 正在运行。</p> :
            unknown ? <p>请先在手机上解锁，再检查一次连接。</p> : <>
            <div className="connection-route"><WifiHigh />
                <div><strong>无线连接</strong><p>手机和电脑连同一个 Wi-Fi，在手机的“开发者选项”里打开“无线调试”。</p></div>
            </div>
            <div className="connection-route"><Plug />
                <div><strong>数据线连接</strong><p>用数据线连接已设置的手机，解锁并允许 USB 调试。</p></div>
            </div>
            {!phones.length && <p>首次使用需要先在电脑上配对并添加手机，然后重新打开控制台。</p>}
        </>}
        {!failed && <Keepalive phones={phones} refresh={refresh} compact />}
        {active.map(row => <button className="quiet danger" key={row.run_id}
            onClick={() => stop(row)} disabled={pending || row.status === "stop_requested"}>
            停止任务 · {row.title}</button>)}
        {planCount>0&&<p><button className="quiet danger" onClick={pausePlans} disabled={stoppingPlans}>暂停全部后台 AI 计划（{planCount}）</button></p>}
        {planError&&<p role="alert">{planError}</p>}
        {browse&&!failed&&<button className="quiet" onClick={browse}>只看已保存的结果</button>}
        {close&&<button className="quiet" onClick={close}>返回，稍后连接</button>}
        <footer><span role="status"><i />{checking ? "正在检查连接" : "每 5 秒自动检查"}</span>
            <button type="button" disabled={checking} onClick={refresh} className="primary">
                <ArrowClockwise className={checking ? "spin" : ""} />重新检测</button></footer>
    </dialog>;
}

// The code lives only in an uncontrolled field and a single unlock request.
// Retain the intended operation separately so the original form survives cancellation.
export function Unlock({ request, close, refresh, ready, onDone }) {
    const input = useRef(null);
    const mounted = useRef(false);
    useLayoutEffect(() => {
        mounted.current = true;
        return () => { mounted.current = false; };
    }, []);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [spent, setSpent] = useState(false);
    const { body, name, challenge, message } = request;
    const canType = !!challenge && !spent && !ready;
    async function proceed(withCode) {
        if (busy) return;
        setBusy(true);
        setError("");
        try {
            if (withCode) {
                const unlock = api("unlock", {device:body.device, challenge, pin:input.current.value});
                input.current.value = "";
                setSpent(true);
                if ((await unlock).ready !== true) throw Error("未能解锁，请在手机上解锁后继续。");
            } else {
                if (input.current) input.current.value = "";
                const status = (await api("phones")).phones.find(p => p.alias === body.device);
                if (!online(status)) throw Error("手机未连接，请重新连接后继续。");
                if (status.status !== "ready") throw Error("请在手机上解锁后再点继续。");
            }
            if (!mounted.current) return;
            const result = await api(name, body);
            if (mounted.current) onDone(result);
        } catch (err) {
            setError(err.phone === "locked" ? "手机仍然锁着，请先解锁。" : err.message);
        } finally {
            refresh();
            setBusy(false);
        }
    }
    return <Modal title={ready ? "手机已解锁" : "解锁手机后继续"} close={() => !busy && close()}>
        <form autoComplete="off" onSubmit={e => { e.preventDefault(); proceed(canType); }}>
            <div className="form-scroll unlock-form">
                <div className="unlock-info" role="status">{ready ? <CheckCircle /> : <LockKey />}
                    <div><strong>手机 · {body.device}</strong>
                        <p>{ready ? "现在可以继续刚才的任务。" : canType ? "已唤醒手机。解锁成功后会自动开始刚才的任务。" :
                            busy ? "正在检查解锁结果…" : spent ? "请手动解锁手机后继续。" : message}</p></div>
                </div>
                {canType && <label>手机锁屏密码
                    <input data-initial-focus ref={input} type="password" inputMode="numeric" autoComplete="off" required
                        minLength={4} maxLength={16} pattern="[0-9]{4,16}" title="4 至 16 位数字"
                        placeholder="输入数字密码" />
                    <small>仅在本机使用一次，不保存密码。也可以直接在手机上解锁。</small>
                </label>}
                {error && <p className="bad" role="alert">{error}</p>}
            </div>
            <footer className="modal-actions">
                {canType ? <button type="button" disabled={busy} className="quiet"
                    onClick={() => proceed(false)}>我已解锁，继续</button> :
                    <button type="button" className="quiet" disabled={busy} onClick={close}>取消</button>}
                <button className="primary" disabled={busy}>
                    {busy ? "正在处理…" : canType ? "解锁并开始" : ready ? "继续任务" : "我已解锁，继续"}
                </button>
            </footer>
        </form>
    </Modal>;
}
