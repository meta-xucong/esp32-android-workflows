import React, { useState } from "react";
import { Plus, Trash } from "@phosphor-icons/react";
import { api, Modal, Select } from "./common";

import { buttonChoices, moveChoice } from "./recovery";

export function BoardForm({ initial, data, close, saved }) {
    const [form, setForm] = useState(initial.profile);
    const [pending, wait] = useState(false);
    const [error, fail] = useState("");
    const [removing, remove] = useState(false);
    const choices = buttonChoices(data.choices);
    const { wires } = data;
    const slots = form.slots;
    const update = (key, value) => setForm({ ...form, [key]: value });
    const available = Object.keys(choices).filter(key => !slots.includes(key));
    const wire = Object.hasOwn(wires, form.id) ? wires[form.id] : null;
    async function submit(e) {
        e.preventDefault();
        if (pending) return;
        wait(true);
        try {
            await api(removing ? "board-remove" : initial.exists ? "board-save" : "board-create",
                      removing ? { id: form.id } : form);
            saved(form.id, removing);
        } catch (err) {
            fail(err.message);
            wait(false);
        }
    }
    return (
        <Modal title={initial.exists ? "改按键任务" : "设置按键"} close={close}>
            <form onSubmit={submit}>
                <div className="form-scroll board-form">
                    {removing ? (
                        <p>移除“{form.title}”的按键设置？已有任务和报告会保留，实体按键下次连接时会用回原来的任务。</p>
                    ) : (
                        <>
                            <label>按键名称
                                <input required maxLength={40} value={form.title} placeholder="例如，书桌上的按键"
                                    onChange={e => update("title", e.target.value)} />
                            </label>
                            {form.enabled ? (
                                <>
                                    <div className="board-title">
                                        <strong>按一下要做什么？</strong>
                                        <button type="button" className="board-add" disabled={!available.length || slots.length >= 12}
                                            onClick={() => update("slots", [...slots, available[0]])}><Plus />再加一个任务</button>
                                    </div>
                                    <div className="board-order">
                                        {slots.map((item, i) => (
                                            <div key={i}>
                                                <span>{i === 0 ? "默认" : i + 1}</span>
                                                <Select value={item} aria-label={"第 " + (i + 1) + " 个任务"}
                                                    onChange={e => update("slots", slots.map((s, j) => j === i ? e.target.value : s))}>
                                                    {!choices[item] && <option value={item} disabled>原任务已移除，请重新选</option>}
                                                    {Object.entries(choices).map(([key, label]) => (
                                                        <option key={key} value={key} disabled={item !== key && slots.includes(key)}>
                                                            {label}
                                                        </option>
                                                    ))}
                                                </Select>
                                                <div className="order-tools">
                                                    <button type="button" aria-label={"上移第 " + (i+1) + " 项"}
                                                        disabled={!i} onClick={() => update("slots", moveChoice(slots, i, -1))}>上移</button>
                                                    <button type="button" aria-label={"下移第 " + (i+1) + " 项"}
                                                        disabled={i === slots.length - 1} onClick={() => update("slots", moveChoice(slots, i, 1))}>下移</button>
                                                    <button type="button" aria-label={"移出第 " + (i+1) + " 项"}
                                                        disabled={slots.length === 1} onClick={() => update("slots", slots.filter((_, j) => j !== i))}>移出</button>
                                                </div>
                                            </div>
                                        ))}
                                    </div>
                                    <p className="hint">{slots.length > 1 ? "按两下换到下一个任务，再按一下才开始。" : "只有一个任务，按一下就开始。"}移出列表不会删除任务。</p>
                                </>
                            ) : <p className="hint">按一下会启动原来的任务“{choices[wire || "douyin_feed"]}”。</p>}
                            <details className="fold help-block">
                                <summary>更多设置</summary>
                                <div className="board-extra">
                                    <label className="check">
                                        <input type="checkbox" checked={form.enabled} onChange={e => update("enabled",e.target.checked)} />
                                        自己指定任务，按两下切换
                                    </label>
                                    {form.enabled && slots.length > 1 && <>
                                        <label>按两下的速度
                                            <Select value={form.double_ms} onChange={e => update("double_ms",Number(e.target.value))}>
                                                <option value="250">快</option><option value="350">普通</option><option value="550">慢</option>
                                                {![250,350,550].includes(form.double_ms) && <option value={form.double_ms}>自定义</option>}
                                            </Select>
                                        </label>
                                        <p className="hint">如果按两下常被当成按一下，选“慢”。</p>
                                        <details><summary>自己设定两次按键的间隔</summary>
                                            <label>间隔几秒？
                                                <input key={form.double_ms} type="number" min="0.18" max="0.65" step="0.001"
                                                    defaultValue={form.double_ms/1000}
                                                    onBlur={e=>{ if (e.target.value && e.target.validity.valid)
                                                        update("double_ms", Math.round(Number(e.target.value)*1000)); }} />
                                            </label>
                                        </details>
                                    </>}
                                    <label>设备标识
                                        <input readOnly value={form.id} />
                                    </label>
                                </div>
                            </details>
                            <p className="hint">实体按键在电脑下次开始接收信号时使用新设置。</p>
                        </>
                    )}
                    {error && <p role="alert" className="bad">{error}</p>}
                </div>
                <footer className="modal-actions board-footer">
                    {initial.exists && !removing && <button type="button" className="board-delete" onClick={() => remove(true)}>
                        <Trash />移除设置
                    </button>}
                    <button type="button" className="quiet" onClick={() => removing ? remove(false) : close()}>取消</button>
                    <button disabled={pending} className="primary">{removing ? "确认移除" : "保存设置"}</button>
                </footer>
            </form>
        </Modal>
    );
}
