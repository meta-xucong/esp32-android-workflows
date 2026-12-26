import React, { useEffect, useState } from "react";
import { ArrowClockwise, ArrowUpRight, Cpu, Check, CaretRight, PencilSimple } from "@phosphor-icons/react";
import { api, Empty, time } from "./common";
import { BoardForm } from "./BoardForm";
import { buttonChoices } from "./recovery";

const links = {
    connected:"电脑已连接按键", opening:"正在连接", reconnecting:"正在重新连接",
    error:"暂时收不到按键信号", disconnected:"按键已断开", stale:"暂时没有新信号", idle:"等待按键信号",
};
const states = {
    idle:"可以开始", waiting:"等待第二次按键", running:"进行中", stop_requested:"正在停止", resumed:"已从我的任务继续",
    busy:"进行中，不会重复开始", completed:"已完成", partial:"部分完成",
    interrupted:"已停止，进度已保留", failed:"没做完", stale:"状态暂未更新",
};
const nameOf = (key, choices) => choices[key] || "原任务已移除，请重新选择";
const connection = s => !s ? "等待按键连接" : links[s.link];
const batchStates={waiting:"等待",running:"执行中",completed:"完成",partial:"部分完成",interrupted:"已停止",not_started:"未启动",failed:"失败"};

export function BoardInfo({ row, choices, go, edit,stopBatch,stopping=false }) {
    const { profile, state, exists } = row;
    const slots = state?.slots || profile.slots;
    const key = state?.selected || slots[0];
    const status = state?.state || "idle";
    const enabled = state?.enabled ?? profile.enabled;
    const events = state?.events || {};
    const previous = state?.active && state.active !== key;
    const configuredTargets=profile.routing?.targets||[];
    const routeMode=profile.routing?.mode||"single";
    const label=a=>row.phones?.find(p=>p.alias===a)?.label||a;
    const children=state?.children||[];
    const changed = exists && state && (state.enabled !== profile.enabled ||
        (enabled && slots.join("|") !== profile.slots.join("|")));
    return (
        <section className="board-info">
            <div className="board-title">
                <div>
                    <h2>{profile.title}</h2>
                    <p>实体按键 · {routeMode==="multi"?"一芯多机":"一芯一机"} · {configuredTargets.length?configuredTargets.map(label).join("、"):row.phone||"尚未绑定手机"}</p>
                </div>
                <button className="quiet edit-board" onClick={() => edit(row)}><PencilSimple />{exists ? "改按键任务" : "选择任务"}</button>
            </div>
            {profile.requires_rebind&&<p className="warn">旧按键绑定，请重新保存。</p>}
            <div className="board-now">
                <div className="board-title">
                    <span>{state ? "当前选中" : profile.requires_rebind ? "原来的任务" : enabled ? "按一下开始" : "原来的任务"}</span>
                    <span className={"board-link " + (state?.link || "")}>{connection(state)}</span>
                </div>
                <h3>{state || enabled ? nameOf(key, choices) : nameOf(row.wire, choices)}</h3>
                <div className="board-status" aria-live="polite">
                    {previous && <span>上次任务 · {nameOf(state.active, choices)}</span>}
                    <strong className={"board-state " + status}>{profile.requires_rebind&&!state?.batch_active?"待重新保存":states[status]}</strong>

                    {state?.run_id && children.length<2 && <button onClick={() => go(state.run_id)}>{status === "interrupted" ? "查看进度" : "查看任务"}<ArrowUpRight /></button>}
                </div>
            </div>
            {children.length>0&&<section className="help-block" aria-label="本批手机任务">
                <div className="board-title"><strong>本批手机任务</strong>{stopBatch&&state?.batch_active&&state?.batch_id&&children.some(c=>["waiting","running","stop_requested"].includes(c.status))&&<button className="quiet danger" disabled={stopping||status==="stop_requested"} onClick={()=>stopBatch(row)}>停止本批</button>}</div><ul>{children.map(child=><li key={child.device}>{label(child.device)} · {batchStates[child.status]||"状态未知"}
                    {child.reason==="binding_changed"?"（配置已变化，未启动）":child.reason==="stopped"?"（未启动）":""}
                    {child.run_id&&<button className="quiet" onClick={()=>go(child.run_id)}>查看任务</button>}
                </li>)}</ul><small>长按停止这一批，不会停止其他手机上不属于本按键的任务。</small>
            </section>}
            {changed && <p className="board-help">这里显示上次使用的设置。下一次空闲按键才应用新设置。</p>}
            {!profile.requires_rebind&&<p className="board-help">{enabled && slots.length > 1 ? "按两下切换任务，按一下开始，长按停止。" :
                "按一下开始，长按停止。"}使用实体按键前，请保持手机解锁。</p>}
            {enabled && slots.length > 1 && <details className="help-block board-summary">
                <summary>查看切换顺序</summary>
                <ol className="board-slots">{slots.map((item,i) =>
                    <li key={item} aria-current={item === key ? "true" : undefined}>
                        <span>{i + 1}</span>{nameOf(item,choices)}{item === key && <Check aria-label="选中" />}
                    </li>)}</ol>
            </details>}
            <details className="help-block board-summary"><summary>技术详情</summary>
                <div className="board-counts"><span>设备标识 {profile.id}</span>
                    {state && <><span>启动 {events.started || 0} 次</span><span>切换 {events.switched || 0} 次</span>
                        <span>忙时忽略 {events.busy || 0} 次</span><span>已完成 {state.done || 0} 个动作</span>
                        <span>更新于 {time(state.updated_at, true)}</span></>}
                </div>
            </details>
        </section>
    );
}

export function Boards({ go, notify }) {
    const [data, setData] = useState(null);
    const [selected, select] = useState(null);
    const [error, fail] = useState("");
    const [tick, refresh] = useState(0);
    const [editing, setEditing] = useState(null);
    const [stopping,setStopping]=useState(false);
    useEffect(() => {
        let timer, disposed = false, reading = false;
        async function update() {
            if (disposed || document.hidden || reading) return;
            reading = true;
            try {
                const next = await api("boards");
                if (!disposed) {
                    setData(next);
                    fail("");
                }
            } catch (e) {
                if (!disposed) fail(e.message);
            } finally {
                reading = false;
                if (!disposed && !document.hidden) timer = setTimeout(update, 1000);
            }
        }
        function visible() {
            clearTimeout(timer);
            update();
        }
        document.addEventListener("visibilitychange", visible);
        update();
        return () => {
            disposed = true;
            clearTimeout(timer);
            document.removeEventListener("visibilitychange", visible);
        };
    }, [tick]);
    const ids = [...new Set([...(data?.profiles || []).map(p => p.id), ...Object.keys(data?.wires || {}),
        ...(data?.states || []).map(s => s.id)])];
    const rows = ids.map((id, i) => {
        const state = data.states.find(s => s.id === id);
        const saved = data.profiles.find(p => p.id === id);
        const profile = saved || { id, title: id === "default" ? "默认开发板" : "开发板 " + (i + 1),
            slots: state?.slots || [data.wires[id]], enabled: state?.enabled ?? false, double_ms: data.double_ms };
        return { profile, state, exists: !!saved, phone:data.assignments?.[id], phones:data.phones||[], wire: Object.hasOwn(data.wires, id) ? data.wires[id] : "douyin_feed" };
    });
    const row = rows.find(r => r.profile.id === selected) || rows[0];
    async function stopBatch(target){
        if(stopping||!target.state?.batch_id)return;
        setStopping(true);
        try{await api("board-stop-batch",{id:target.profile.id,batch_id:target.state.batch_id});notify("正在停止本批任务");refresh(n=>n+1);}
        catch(e){notify(e.message)}finally{setStopping(false)}
    }
    function edit(target) {
        const form = target.profile;
        const slots = target && !target.exists && !form.enabled ? [...new Set([target.wire, ...data.defaults])] : form.slots;
        setEditing({ profile: { ...form, slots }, exists: target.exists });
    }
    function saved(id, removed) {
        setEditing(null);
        select(removed ? null : id);
        refresh(n => n + 1);
        notify(removed ? "已移除按键设置" : "已保存，下一次空闲按键生效");
    }
    return (
        <main className="library boards">
            <div className="section-head">
                <h1>按键设置</h1>
                <div className="actions">
                    <button className="icon-btn" aria-label="刷新开发板" onClick={() => refresh(n => n + 1)}><ArrowClockwise /></button>
                </div>
            </div>
            <p className="board-help">选择已添加的开发板，设置实体按键对应的手机任务。</p>{data?.board_errors?.map((e,i)=><p key={i} className="warn">{e.board} · {e.phone}：{e.message}</p>)}
            {error && <p role="alert" className="bad">{error}</p>}
            {row ? (
                <div className="board-layout">
                    <aside aria-label="开发板列表">
                        {rows.map(({ profile: p, state: s }) => (
                            <button key={p.id} aria-pressed={row.profile.id === p.id} onClick={() => select(p.id)}>
                                <Cpu /><span>{p.title}<small>{connection(s)}</small></span><CaretRight />
                            </button>
                        ))}
                    </aside>
                    <BoardInfo key={row.profile.id} {...{ row, go, edit,stopBatch,stopping }} choices={buttonChoices(data.choices)} />
                </div>
            ) : <Empty title={data ? "还没有按键，请先连接并配置开发板" : "正在读取开发板"} />}
            {editing && <BoardForm initial={editing} data={data} close={() => setEditing(null)} saved={saved} />}
        </main>
    );
}
