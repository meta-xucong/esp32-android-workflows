import React, { useState } from "react";
import { BeamSurface, beamPalette } from "./BeamSurface";
import {
    ArrowRight,
    Star,
    PencilSimple,
    Trash,
    Play,
    Plus,
    BookmarkSimple,
    DeviceMobile,
    CopySimple,
} from "@phosphor-icons/react";
import { online, phoneLabel, phoneName, initialDevice } from "./Phone";
import { api, Modal, Select, platform } from "./common";

import { goals, fieldsFor, planText, commentChoice, hasComments, suggestedTitle } from "./intent";
import { CommentChoice } from "./CommentChoice";
import { groups, legacyPresets, platformSearch } from "./navigation";
const fields = {
    keyword: "想查什么？",
    creator: "博主完整昵称",
    account: "公开抖音号（选填）",
    hit_ms: "感兴趣的视频看几秒",
    miss_ms: "其他视频看几秒",
    collect_limit: "要看几个感兴趣视频的评论？",
    posts: "每个平台选几篇？",
    screens: "搜索时最多看几页",
    comment_screens: "每篇最多看几页评论",
    threads: "每篇最多展开几处回复",
    sort: "优先看哪些作品？",
    include: "只看标题带这些词的作品",
    exclude: "跳过标题带这些词的作品",
    min_likes: "至少有几个赞",
    count: "最多刷几个视频？",
    seconds: "最多看多久（秒）",
    dwell_ms: "每个视频看几秒",
    match: "标题包含",
    first_screens: "先看几页评论",
    extra_screens: "补看几页评论",
    budget_s: "最多用多久（秒）",
    reserve_s: "剩几秒就不再补看",
    repair_limit: "每个平台最多补看几篇",
};
const small = { min_likes:"填 0 表示不限", include:"选填，多个词用逗号隔开", exclude:"选填，多个词用逗号隔开",
    collect_limit:"填 0 就只刷视频", seconds: "填 0 就只按条数浏览", budget_s: "填 0 就沿用默认时间", match: "选填，留空只浏览" };
function expandSettings(event) {
    const el = event.currentTarget;
    if (el.open && el.getBoundingClientRect().bottom > el.parentElement.getBoundingClientRect().bottom)
        el.querySelector("summary")?.scrollIntoView({block:"start"});
}

function Field({ name: k, preset, params, cfg, update, quick }) {
    const value = params[k];
    const range = cfg.ranges[k];
    const label = preset === "weekly_feedback" && k === "seconds" ? "最多用时（秒）" :
        preset === "douyin_creator" && k === "screens" ? "主页最多看几页" :
        preset === "douyin_interests" && k === "include" ? "喜欢看什么？（选填）" :
        k === "posts" ? (preset.startsWith("xhs_") ? "最多选几篇帖子？" : preset.startsWith("douyin_") ? "最多选几个视频？" : "每个平台选几篇？") :
        fields[k];
    if (k.endsWith("_ms")) return <label>{label}
        <input aria-label={label} type="number" required step="0.001" value={value === "" ? "" : value/1000}
            min={range[0]/1000} max={range[1]/1000}
            onChange={e=>update(k, e.target.value === "" ? "" : Math.round(Number(e.target.value)*1000))} />
    </label>;
    if (k === "draft") return <label className="check wide"><input type="checkbox" checked={value === 1}
        onChange={e => update(k, Number(e.target.checked))} />同时把文字草稿保存在电脑上</label>;
    if (k === "sort") return <label>{label}<Select value={value} onChange={e => update(k, e.target.value)}>
        <option value="likes">点赞最多</option>
        {preset === "xhs_feedback" && <option value="comments">评论最多</option>}
        {preset === "xhs_feedback" && <option value="published">最新发布</option>}
        <option value="visible">页面顺序</option>
    </Select></label>;
    return <label className={range ? "" : "wide"}>{label}
        <input aria-label={label} type={range ? "number" : "text"} value={value}
            data-initial-focus={["keyword","creator"].includes(k) ? "" : undefined}
            placeholder={k === "keyword" ? "输入想搜索的主题" : k === "creator" ? "输入博主完整昵称" : ""}
            required={!["match", "include", "exclude", "account"].includes(k)}
            min={preset === "weekly_feedback" && k === "seconds" ? 1 :
                preset === "douyin_interests" && k === "count" ? 0 : range?.[0]}
            max={range?.[1]} maxLength={256}
            onChange={e => update(k, range && e.target.value !== "" ? Number(e.target.value) : e.target.value)} />
        {!quick && k === "keyword" && params.budget_s !== undefined && <small>查多个关键词时，用逗号分开。</small>}
        {small[k] && preset !== "weekly_feedback" && <small>{small[k]}</small>}
        {preset === "douyin_interests" && k === "count" && <small>填 0 时只按时长浏览。</small>}
    </label>;
}

function Destination({ cfg, device, setDevice, preset, simple=false }) {
    const profile = cfg.devices.find(d => d.alias === device);
    const accounts = Object.entries(profile?.profiles || {}).filter(([key]) =>
        preset.startsWith(key) || (key === "wechat" && preset === "open_primary_wechat") ||
        (["cross_platform_review", "cross_platform_feedback", "weekly_feedback", "bounded_review"].includes(preset) && key !== "wechat")
    ).map(([key,v]) => (platform[key] || key) + " " + v).join("、");
    return <>
        {cfg.devices.length > 1 && (!simple||!device||!online(profile)||cfg.devices.filter(online).length>1) && <label>{simple?"使用手机":"用哪台手机？"}
            <Select required value={device} onChange={e => setDevice(e.target.value)}>
                <option disabled value="">选择已连接的手机</option>
                {cfg.devices.map(d => <option key={d.alias} value={d.alias} disabled={!online(d)}>
                    {phoneName(d)} · {phoneLabel[d.status]}</option>)}
            </Select>
        </label>}
        {device && <div className={"mode-note destination " + (online(profile) ? "live" : "bad")} role="status">
            <DeviceMobile />
            <span>手机 · {phoneName(profile)} · {phoneLabel[profile?.status] || "未连接"}
                {online(profile) && <small>{accounts ? accounts + " · " : ""}{!simple&&Object.keys(profile.defaults?.[preset]||{}).length?"已应用本机默认参数 · ":""}{profile.status === "locked"
                    ? "开始时会先解锁，不会发布内容。" : "不会发布内容。"}</small>}</span>
        </div>}
    </>;
}

export function deviceParams(base, current, explicit, target, preset){
    const next={...base,...(target?.defaults?.[preset]||{})};
    for(const key of explicit)if(Object.hasOwn(current,key))next[key]=current[key];
    return next;
}

export function Form({ initial, cfg, close, runOnPhone, setTemplates }) {
    const startDevice=initialDevice(cfg.devices,initial.device);
    const explicitInitial=initial.explicitKeys||Object.keys(initial.params||{});
    const [device, selectDevice] = useState(startDevice);
    const [explicit,setExplicit]=useState(explicitInitial);
    const [form, setForm] = useState(()=>({...initial,params:deviceParams(initial.params,initial.params,explicitInitial,cfg.devices.find(d=>d.alias===startDevice),initial.preset)}));
    function setDevice(alias){
        selectDevice(alias);
        setForm(old=>({...old,params:deviceParams(initial.params,old.params,explicit,cfg.devices.find(d=>d.alias===alias),old.preset)}));
    }
    const selected = cfg.devices.find(d => d.alias === device);
    const connected = online(selected);
    const [saving, setSaving] = useState(!!initial.edit);
    const [waiting, setWaiting] = useState(false);
    const [error, setError] = useState("");
    const { preset, params } = form;
    const [main, range, extra] = fieldsFor(preset, params);
    const quick = !saving && Object.values(platformSearch).includes(preset);
    const sampling = hasComments(preset, params);
    const primary = sampling ? range.filter(k=>k === "posts" || k === "sort") : [];
    const interests = preset === "douyin_interests";
    if (interests) primary.push("collect_limit");
    const optional = [...range, ...extra].filter(k=>!primary.includes(k));
    const title = saving ? (form.id ? "编辑常用任务" : "存为常用任务") : form.origin ? form.title : goals[preset];
    function update(k, v) {
        setExplicit(old=>old.includes(k)?old:[...old,k]);
        setForm({ ...form, params: { ...params, [k]: v } });
        setError("");
    }
    function fields(names) {
        return names.map(name => <Field key={preset+name} {...{ name, preset, params, cfg, update, quick }} />);
    }
    function savePreset() {
        setSaving(true);
        setForm({...form, title:(form.title || suggestedTitle(preset, params)).slice(0,40)});
    }
    async function submit(e) {
        e.preventDefault();
        if (waiting || (!saving && !connected)) return;
        setWaiting(true);
        setError("");
        try {
            const settings = { preset, params };
            if (saving) {
                const rows = await api("save", { ...settings, id: form.id, title: form.title, pinned: !!form.pinned });
                setTemplates(rows);
                close("已保存到常用任务");
            } else {
                await runOnPhone("start", { ...settings, device });
            }
        } catch (e) {
            setError(e.message);
        } finally {
            setWaiting(false);
        }
    }
    return <Modal title={title} close={() => !waiting && close()}>
        <form onSubmit={submit}>
            <div className={"form-scroll goal-form" + (quick ? " quick-search" : "")}>
                {saving && <label>常用任务名称
                    <input value={form.title || ""} maxLength={40} required placeholder="例如，城市骑行评价"
                        onChange={e => setForm({ ...form, title: e.target.value })} />
                </label>}
                {(saving || form.origin) && <p className="hint">{goals[preset]} · {saving ? "只保存做法，不会启动任务。" : "可以调整这一次的设置。"}</p>}
                {!saving && <Destination {...{ cfg, device, setDevice, preset }} simple={quick} />}
                {fields(main)}
                {!quick && primary.length > 0 && <div className="params main-counts">{fields(primary)}</div>}
                {!quick && sampling && <CommentChoice key={preset} video={preset.startsWith("douyin_")} value={params.comment_limit} update={update} />}
                {(optional.length > 0 || quick && (primary.length > 0 || sampling)) &&
                    <details className="fold" onToggle={expandSettings}>
                        <summary><ArrowRight />{quick ? "调整搜索范围" : "更多设置（可选）"}</summary>
                        {quick && primary.length > 0 && <div className="params main-counts">{fields(primary)}</div>}
                        {quick && sampling && <CommentChoice key={preset} video={preset.startsWith("douyin_")} value={params.comment_limit} update={update} />}
                        {optional.length > 0 && <div className="params">{fields(optional)}</div>}
                        {quick&&<p className="hint">{planText(preset,params)}</p>}
                        {quick && <button type="button" className="text-btn" onClick={savePreset}><BookmarkSimple />存为常用任务</button>}
                    </details>}
                {saving && <label className="check">
                    <input type="checkbox" checked={!!form.pinned}
                        onChange={e => setForm({ ...form, pinned: e.target.checked })} />在首页优先显示
                </label>}
            </div>
            <p className="scope-summary" aria-live="polite">{quick?`预计搜索 ${params.posts} ${preset.startsWith("douyin_")?"个视频":"篇帖子"}，自动采集评论。`:planText(preset, params)}</p>
            {error && <p className="bad form-error" role="alert">{error}</p>}
            <footer className="modal-actions">
                {saving ? <button type="button" className="quiet" onClick={() => initial.edit ? close() : setSaving(false)}>取消</button> :
                    !quick && <button type="button" className="text-btn" onClick={savePreset}><BookmarkSimple />存为常用任务</button>}
                <BeamSurface className="beam-cta" palette={quick?beamPalette[preset.startsWith("douyin_")?"douyin":"xhs"]:"ocean"} size="line" radius={8} duration={5} strength={.68} active={!waiting&&(saving||connected)}>
                    <button className="primary" disabled={waiting || (!saving && !connected)}>
                        {saving ? <Star /> : <Play />}
                        {waiting ? "处理中…" : saving ? "保存常用任务" : !device ? "请选择手机" :
                            !connected ? "手机未连接" : selected.status === "locked" ? "下一步，解锁手机" : quick ? "开始搜索" : "开始任务"}
                    </button>
                </BeamSurface>
            </footer>
        </form>
    </Modal>;
}

export function Templates({ cfg, setTemplates, show, notify, changeView, view }) {
    const [remove, setRemove] = useState(null);
    const [waiting, wait] = useState(false);
    const [group, selectGroup] = useState("");
    const library = view === "templates";
    async function change(row, deleting = false) {
        wait(true);
        try {
            setTemplates(await api(deleting ? "delete" : "save", { ...row, pinned: !row.pinned }));
            setRemove(null);
            notify(deleting ? "已移除常用任务，原报告保留" : row.pinned ? "已取消优先显示" : "已在首页优先显示");
        } catch (e) {
            setRemove(null);
            notify(e.message);
        } finally {
            wait(false);
        }
    }
    return <main className="library choices">
        <div className="section-head">
            <h1>{library ? "我的常用任务" : "更多工具"}</h1>
            <div className="actions">
                {!library && <button className="quiet" onClick={() => changeView("boards")}>按键设置</button>}
                <button className="quiet" onClick={() => changeView(library ? "catalog" : "templates")}>
                    {library ? <><Plus />选择新任务</> : <><Star />管理常用任务</>}
                </button>
            </div>
        </div>
        {library ? <>
            <p className="intro">点“使用”后可以再调整。保存或编辑不会启动任务，也不会改变已有报告。</p>
            {!cfg.templates.length && <section className="first-save">
                <BookmarkSimple weight="duotone" /><strong>还没有常用任务</strong>
                <p>先选好想做的事，填好内容，再点“存为常用任务”。</p>
                <button className="primary" onClick={() => changeView("catalog")}>去选任务</button>
            </section>}
            {cfg.templates.map(row => <article className="template" key={row.id}>
                <div>
                    <h3>{row.title}</h3>
                    {legacyPresets.has(row.preset) && <small className="hint">旧组合模板 · 仅保留兼容</small>}
                    <p>{[goals[row.preset],row.params.keyword || row.params.creator || row.params.include || row.params.match,
                        row.params.count && row.params.count + " 条", hasComments(row.preset,row.params) && commentChoice(row.params.comment_limit,row.preset.startsWith("douyin_"))].filter(Boolean).join(" · ")}</p>
                </div>
                <section className="actions" aria-label={row.title}>
                    <button disabled={waiting} className={row.pinned ? "star" : ""} aria-pressed={row.pinned}
                        onClick={() => change(row)}>
                        <Star weight={row.pinned ? "fill" : "regular"} />{row.pinned ? "已优先显示" : "首页优先"}
                    </button>
                    <button onClick={() => show(row,true)}><PencilSimple />编辑</button>
                    <button onClick={() => show({...row, id:undefined, pinned:false, title:row.title.slice(0,35)+" · 副本"},true)}>
                        <CopySimple />复制
                    </button>
                    <button disabled={waiting} onClick={() => setRemove(row)}><Trash />移除</button>
                    <button className="quiet" onClick={() => show(row)}>使用</button>
                </section>
            </article>)}
            {remove && <Modal title="移除常用任务" close={() => setRemove(null)}>
                <div className="form-scroll">
                    <p>移除“{remove.title}”后，原报告会保留。如果按键用到了它，请为按键另选一个任务。</p>
                    <div className="actions">
                        <button className="quiet" onClick={() => setRemove(null)}>保留</button>
                        <button className="quiet danger" disabled={waiting} onClick={() => change(remove,true)}>移除这项设置</button>
                    </div>
                </div>
            </Modal>}
        </> : <>
            <p className="intro">先选应用，再选想做的事。设置好以后，点“开始任务”才会操作手机。</p>
            <nav className="scope-tabs" aria-label="按应用找任务">
                {["", ...groups.map(([title]) => title)].map(title =>
                    <button key={title} aria-pressed={group === title} onClick={() => selectGroup(title)}>{title || "全部"}</button>)}
            </nav>
            {groups.filter(([title]) => !group || group === title).map(([title, tasks]) =>
                <section key={title}>
                    <h2>{title}</h2>
                    <div className="catalog">
                        {tasks.filter(([key]) => cfg.names[key]).map(([preset,desc]) =>
                            <button key={preset} onClick={() => show({ preset })}>
                                <span>{goals[preset]}<small>{desc}</small></span>
                            </button>)}
                    </div>
                </section>
            )}
        </>}
    </main>;
}
