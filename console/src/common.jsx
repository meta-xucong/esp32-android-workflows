import React, { useId, useLayoutEffect, useRef } from "react";
import {
    CheckCircle,
    ArrowsClockwise,
    WarningCircle,
    PauseCircle,
    StopCircle,
    XCircle,
    X,
    CaretDown,
    Tray,
} from "@phosphor-icons/react";

export const base = "/api/";
export const platform = { xhs: "小红书", douyin: "抖音", wechat: "微信" };
export const ongoing = (row) => ["running", "stop_requested"].includes(row?.status);
export const source = row => "手机 · " + (row.device_label || row.device);

export function requestTimeout(path,body) {
    // Local-harness handoffs can take up to 90 seconds after the phone preview.
    if(path==="wechat-ai-draft"&&body?.inspect_file===true)return 220000;
    if(path==="wechat-ai-draft"&&(body?.inspect_image===true||body?.inspect_voice===true))return 180000;
    if(path==="wechat-ai-draft"||path==="public-ai-draft"||path==="social-notification-draft")return 110000;
    return 30000;
}

export async function api(path, body) {
    const ctrl = new AbortController();
    // One explicitly requested visual draft can use a bounded phone read and
    // model call; ordinary operations preserve the original 30-second limit.
    const wait = requestTimeout(path,body);
    const timer = setTimeout(() => ctrl.abort(), wait);
    try {
        const res = await fetch(base + path, {
            method: body ? "POST" : "GET",
            credentials: "same-origin",
            headers: { "X-PhoneFlow": "console", ...(body && { "Content-Type": "application/json" }) },
            body: body ? JSON.stringify(body) : undefined,
            signal: ctrl.signal,
        });
        const data = await res.json();
        if (!res.ok) throw Object.assign(Error(data.error || "请求未完成。"),
            {phone:data.phone, challenge:data.challenge});
        return data;
    } catch (e) {
        if (e.name === "AbortError" || e instanceof TypeError)
            throw Error("本机服务暂时没有响应，请刷新查看任务状态。");
        throw e;
    } finally {
        clearTimeout(timer);
    }
}

export function time(value, full = false) {
    if (!value) return "";
    const d = new Date(value),
        today = new Date();
    const stamp = d.toLocaleTimeString("zh-CN", {
        hour12: false,
        hour: "2-digit",
        minute: "2-digit",
        ...(full && { second: "2-digit" }),
    });
    if (today.toDateString() === d.toDateString()) return stamp;
    today.setDate(today.getDate() - 1);
    return (
        (today.toDateString() === d.toDateString() ? "昨天" : d.getMonth() + 1 + "-" + d.getDate()) +
        " " +
        stamp
    );
}

const states = {
    empty: ["未读到作品", WarningCircle, "warn"],
    completed: ["已完成", CheckCircle, "good"],
    partial: ["部分完成", WarningCircle, "warn"],
    running: ["进行中", ArrowsClockwise, "busy"],
    stop_requested: ["停止中", StopCircle, "warn"],
    interrupted: ["已停止", PauseCircle, "warn"],
    failed: ["未完成", XCircle, "bad"],
    queued: ["待执行", PauseCircle, "busy"],
};
export function Status({ value, badge = false }) {
    const [label, Icon, tone] = states[value] || ["待处理", WarningCircle, "warn"];
    return (
        <span className={"status " + tone + (badge ? " badge" : "")}>
            {!badge && <Icon className={value === "running" ? "spin" : ""} />} {label}
        </span>
    );
}
export function Select({ children, ...props }) {
    return (
        <span className="select">
            <select {...props}>{children}</select>
            <CaretDown aria-hidden="true" />
        </span>
    );
}
export function Modal({ title, close, children }) {
    const ref = useRef(null);
    const titleId = useId();
    useLayoutEffect(() => {
        const el = ref.current;
        const trigger = document.activeElement;
        el.showModal();
        el.querySelector("[data-initial-focus]")?.focus({preventScroll:true});
        return () => {
            el.close();
            if (trigger?.isConnected) trigger.focus({preventScroll:true});
        };
    }, []);
    return (
        <dialog
            aria-labelledby={titleId}
            ref={ref}
            onCancel={(e) => {
                e.preventDefault();
                close();
            }}
            onClick={(e) => {
                if (e.target === ref.current) close();
            }}
        >
            <div className="modal-body">
                <header className="modal-head">
                    <h2 id={titleId}>{title}</h2>
                    <button aria-label="关闭" className="icon-btn" onClick={close}>
                        <X />
                    </button>
                </header>
                {children}
            </div>
        </dialog>
    );
}
export function Empty({ title, children }) {
    return (
        <section className="empty">
            <Tray size={40} />
            <h3>{title}</h3>
            {children}
        </section>
    );
}
