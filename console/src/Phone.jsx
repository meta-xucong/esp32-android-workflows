import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowClockwise, Plug, CheckCircle, DeviceMobile, LockKey, WifiSlash, WifiHigh } from "@phosphor-icons/react";
import { api, Modal } from "./common";

export const online = d => ["ready","locked","sleeping"].includes(d?.status);
export const phoneLabel = {ready:"已连接", locked:"已锁屏", sleeping:"已熄屏", offline:"未连接", unknown:"状态未知"};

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
                    setPhones([]);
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
    const locked = phone?.status === "locked";
    const Icon = locked ? LockKey : DeviceMobile;
    return <span className={"phone-status " + (locked ? "warn" : "good")} role="status">
        <Icon weight="duotone" />
        {phones.length > 1 ? connected.length + " 台已连接" : "手机" + phoneLabel[phone?.status]}
    </span>;
}

export function ConnectionGate({ connection, active, stop, pending }) {
    const { phones, failed, checking, refresh } = connection;
    const dialog = useRef(null);
    useLayoutEffect(() => {
        const el = dialog.current;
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
    const title = failed ? "控制台连接中断" : unknown ? "暂时读不到手机状态" :
        !phones.length ? "还没有添加手机" : "手机未连接";
    return <dialog className="connection-gate" ref={dialog} aria-labelledby="connection-title"
        onCancel={e => e.preventDefault()}>
        <header>
            <span className="phone-icon"><WifiSlash weight="duotone" /></span>
            <div><h2 id="connection-title" role="alert">{title}</h2>
                <p>连接恢复后，控制台会自动开放操作。</p></div>
        </header>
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
        {active.map(row => <button className="quiet danger" key={row.run_id}
            onClick={() => stop(row)} disabled={pending || row.status === "stop_requested"}>
            停止任务 · {row.title}</button>)}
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
