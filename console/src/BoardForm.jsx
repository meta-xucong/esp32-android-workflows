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
    const phones=data.phones||[], anchor=data.board_anchors?.[form.id];
    const routing=form.routing || {mode:"single",targets:anchor?[anchor]:[]};
    const canRoute=!!anchor && phones.length>0;
    const missing=routing.targets.filter(alias=>!phones.some(d=>d.alias===alias));
    const routeValid=!canRoute||(!missing.length&&(routing.mode==="single"?routing.targets.length===1:routing.targets.length>=2&&routing.targets.length<=32));
    const slots = form.slots;
    const update = (key, value) => setForm({ ...form, [key]: value });
    const available = Object.keys(choices).filter(key => !slots.includes(key));
    const wire = Object.hasOwn(wires, form.id) ? wires[form.id] : null;
    async function submit(e) {
        e.preventDefault();
        if (pending) return;
        if(!removing&&!routeValid){fail("请完整选择本次按键要控制的手机。");return;}
        wait(true);
        try {
            // Display-only compatibility marker is not a writable field.
            const {requires_rebind:_,...payload}=form;
            if(canRoute)payload.routing={mode:routing.mode,targets:routing.targets};
            await api(removing ? "board-remove" : initial.exists ? "board-save" : "board-create",
                      removing ? { id: form.id } : payload);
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
                        <p>移除“{form.title}”的按键设置？已有任务和报告会保留，实体按键下次空闲时会恢复原来的一芯一机任务。</p>
                    ) : (
                        <>
                            <label>按键名称
                                <input required maxLength={40} value={form.title} placeholder="例如，书桌上的按键"
                                    onChange={e => update("title", e.target.value)} />
                            </label>
                            {form.requires_rebind&&<p className="warn">旧按键绑定，请重新保存。</p>}
                            {canRoute&&<section className="help-block">
                                <label>控制模式
                                    <Select aria-label="控制模式" value={routing.mode} onChange={e=>{
                                        const mode=e.target.value;
                                        const valid=routing.targets.filter(alias=>phones.some(d=>d.alias===alias));
                                        update("routing",{mode,targets:mode==="single"?[valid[0]||anchor]:valid});
                                    }}>
                                        <option value="single">一芯一机</option><option value="multi" disabled={phones.length<2}>一芯多机</option>
                                    </Select>
                                </label>
                                {routing.mode==="single"?<label>按键控制哪台手机？
                                    <Select aria-label="目标手机" value={routing.targets[0]||""} onChange={e=>update("routing",{mode:"single",targets:[e.target.value]})}>
                                        <option value="" disabled>请选择</option>{phones.map(d=><option key={d.alias} value={d.alias}>{d.label||d.alias}</option>)}
                                    </Select>
                                </label>:<div>
                                    <strong>按一下，启动选定设备组</strong>
                                    {phones.map(d=><label className="check" key={d.alias}><input type="checkbox" checked={routing.targets.includes(d.alias)} onChange={e=>{
                                        const targets=e.target.checked?[...routing.targets,d.alias]:routing.targets.filter(a=>a!==d.alias);
                                        update("routing",{mode:"multi",targets});
                                    }}/>{d.label||d.alias}</label>)}
                                    <p className="hint">已选 {routing.targets.length} 台，最多4台同时执行，其余排队。长按停止本批任务及未开始的排队，不影响其他任务。</p>
                                </div>}
                                {missing.length>0&&<p className="warn">部分手机配置已失效，请重新选择。 <button type="button" className="quiet" onClick={()=>update("routing",{mode:routing.mode,targets:routing.targets.filter(a=>!missing.includes(a))})}>移除失效设备</button></p>}
                            </section>}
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
                            <p className="hint">新设置在下一次空闲按键时生效，正在执行的原批任务和目标不会变化。</p>
                        </>
                    )}
                    {error && <p role="alert" className="bad">{error}</p>}
                </div>
                <footer className="modal-actions board-footer">
                    {initial.exists && !removing && <button type="button" className="board-delete" onClick={() => remove(true)}>
                        <Trash />移除设置
                    </button>}
                    <button type="button" className="quiet" onClick={() => removing ? remove(false) : close()}>取消</button>
                    <button disabled={pending||(!removing&&!routeValid)} className="primary">{removing ? "确认移除" : "保存设置"}</button>
                </footer>
            </form>
        </Modal>
    );
}
