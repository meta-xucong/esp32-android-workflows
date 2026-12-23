import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
    ArrowLeft,
    ArrowsClockwise,
    BookmarkSimple,
    CheckCircle,
    Clock,
    CopySimple,
    ExclamationMark,
    Export,
    MusicNote,
    Play,
    Stop,
    WarningCircle,
    XCircle,
    CaretRight,
    MagnifyingGlass,
} from "@phosphor-icons/react";
import { Empty, Select, Status, ongoing, source, platform, time } from "./common";

import { findings, goals, clue, commentChoice, collectsComments } from "./intent";

import { taskTitle } from "./navigation";
import { PublicInteraction } from "./PublicInteraction";
import { recovery, canFill, describeGap } from "./recovery";
const accountOnly = row => row.gaps.length === 1 && row.gaps[0] === "author_id_unavailable";
const reasons = {
    creator_not_found: "没有找到完整昵称匹配的博主",
    ambiguous_creator: "当前页有多个同名博主，已跳过",
    account_mismatch: "公开抖音号与指定账号不同",
    account_unavailable: "未读取到公开抖音号",
    insufficient_works: "可读取的不重复作品少于请求数",
    DeviceOffline: "设备已离线",
    PhoneCallActive: "电话通话中，已暂停操作",
    PhoneCallStateUnknown: "暂时无法确认通话状态",
    DeviceLocked: "设备已锁屏",
    BudgetExpired: "本次运行时间已用完",
    StopRequested: "已请求停止",
    TimeoutError: "读取超时",
    DeviceMismatch: "原设备绑定已变化",
};
const titles = {
    select: "选取补采作品",
    draft: "保存本地文字草稿",
    search: "搜索作品",
    browse: "浏览推荐",
    interests: "按兴趣浏览",
    creator: "读取博主作品",
    review: "读取作品",
    comments: "读取评论",
    open: "打开应用",
    research: "整理作品",
    supplement: "合并新读到的评论",
    xlsx: "生成工作簿",
    json: "保存数据",
    notes: "整理明细",
};

function recordName(action) {
    const [app, verb] = action.split(".");
    return [platform[app], titles[verb] || verb || app].filter(Boolean).join(" · ");
}
function Record({ data, counts, copyId, show, readOnly=false }) {
    const steps = [];
    if (data.available && counts[0]) steps.push(["ok", "选中 " + counts[0] + " 篇作品", time(data.created_at, true)]);
    if (data.visited != null) steps.push(["ok", "浏览 " + data.visited + " 个视频", ""]);
    if (data.matched != null) {
        steps.push(["ok", "符合兴趣的有 " + data.matched + " 条，略过 " + data.passed + " 条", "其中排除 " + data.excluded + " 条"]);
        steps.push(["ok", "查看了 " + data.collected + " 篇作品", data.with_comments + " 篇有评论"]);
    }
    if (data.shortfall) steps.push(["warn", "作品清单还缺 " + data.shortfall + " 篇", ""]);
    if (data.has_draft) steps.push(["ok", "文字草稿已保存到电脑", "未发送"]);
    if (data.available && counts[0] && collectsComments(data))
        steps.push([
            counts[2] ? "warn" : "ok",
            "各篇合计采到 " + counts[1] + " 条评论",
            data.added != null ? "新增 " + data.added + " 条" : "",
        ]);
    if (data.reason && !["interrupted","failed"].includes(data.status)) steps.push(["warn", reasons[data.reason] || "有步骤未完成", ""]);
    const active = ongoing(data);
    steps.push([
        active ? "busy" : data.status === "failed" ? "bad" : data.status === "interrupted" || data.state === "empty" ? "warn" : "ok",
        active
            ? "任务正在执行"
            : data.status === "failed"
              ? "执行未完成"
              : data.status === "interrupted"
                ? (counts[0] || data.visited ? "已保留当前进度" : "已停止，暂无结果")
                : data.state === "empty" ? "未读到作品" : data.available
                  ? "已保留本次结果"
                  : "执行已结束",
        active ? "" : time(data.updated_at, true),
    ]);
    return (
        <section className="log">
            {steps.length > 1 && <><h2>这次做了什么</h2>
            <ol>
                {steps.map(([tone, name, stamp], i) => {
                    const Icon = { ok: CheckCircle, warn: WarningCircle, busy: Clock, bad: XCircle }[tone];
                    return (
                        <li key={i}>
                            <Icon className={tone} />
                            <div>
                                {name}
                                <time>{stamp}</time>
                            </div>
                        </li>
                    );
                })}
            </ol></>}
            <details>
                <summary>
                    <CaretRight />
                    技术详情
                </summary>
                <div className="id-row">
                    <code>{data.run_id}</code>
                    <button onClick={copyId}>
                        <CopySimple />
                        复制编号
                    </button>
                </div>
                {data.reason && <code>{data.reason}</code>}
                {data.events.map((event, i) => (
                    <div className="ev" key={i}>
                        <span>
                            {recordName(event.action)} × {event.count}
                        </span>
                        <span>
                            {{
                                completed: "已完成",
                                running: "执行中",
                                reading: "正在收集评论",
                                deferred: "等你接着完成",
                                skipped: "已跳过",
                                failed: "未完成",
                                unknown: "结果未知",
                            }[event.status] || event.status}
                        </span>
                    </div>
                ))}
            </details>
            {!readOnly && data.form && (
                <button className="text-btn" onClick={() => show(data.form, true)}>
                    <CopySimple />
                    存为常用任务
                </button>
            )}
        </section>
    );
}

function GapList({ rows, action, canRepair, pending, openPost, device }) {
    if (!rows.length)
        return (
            <div className="all-good">
                <CheckCircle />
                暂时没有需要补看的作品
            </div>
        );
    const single = rows.length === 1;
    const command = (item) =>
        item.eligible &&
        canRepair && (
            <button
                className="primary"
                disabled={pending}
                onClick={() => action("repair", { platform: item.platform, ref: String(item.ref) })}
            >
                <ArrowsClockwise />
                用 {device} 补看这篇
            </button>
        );
    const missing = rows.every((item) => item.gaps.length === 1 && item.gaps[0] === "no_visible_text");
    const accounts = rows.every(accountOnly);
    return (
        <section aria-label={accounts ? "未读到博主账号的作品" : "没读完的作品"}>
            <div className="callout">
                <div className="callout-label">
                    <ExclamationMark weight="bold" />
                    <h2>
                        {rows.length} 篇作品{accounts ? "未读到博主账号" : missing ? "没读到评论" : "没读完"}
                    </h2>
                </div>
                {single && command(rows[0])}
            </div>
            {rows.map((item) => (
                <div className="gap-row" key={item.key}>
                    <button className="gap-link" onClick={() => openPost(item)}>
                        {item.platform === "xhs" ? (
                            <BookmarkSimple className="xhs" />
                        ) : (
                            <MusicNote className="douyin" />
                        )}
                        <span>
                            <b>{platform[item.platform]}</b>{" "}
                            {item.title?.startsWith(item.keyword + " · ")
                                ? item.title.slice(item.keyword.length + 3)
                                : item.title}
                            <small>
                                {describeGap(item)}
                                {!item.eligible && " · 暂时不能单独补看"}
                            </small>
                        </span>
                    </button>
                    {!single && command(item)}
                </div>
            ))}
            <p className="hint">{canRepair && rows.some(r => r.eligible)
                ? "补看会新建一份结果，只再看选中的作品，原报告保留。"
                : "可以先查看已有内容。暂时不能补看时，不会自动重做整份任务。"}</p>
        </section>
    );
}

function Observations({ tab, items, comments, openPost, filter, setFilter, active, collects, interact }) {
    const [limit, more] = useState(40);
    const feedback = tab === 1 && comments.some((r) => r.opinion);
    const negative = clue;
    const bySource = (r) => !filter.source || r.platform === filter.source;
    const posts = items.filter(bySource);
    const platforms = [...new Set(items.map((i) => i.platform))];
    const multi = platforms.length > 1;
    const filtered = !!(filter.query.trim() || filter.key || filter.source || filter.opinion);
    const chosenPost = filter.key && posts.find(r=>r.key === filter.key);
    const sample = comments.filter((r) => bySource(r) && (!filter.key || r.key === filter.key));
    const rows = (tab === 0 ? items : comments).filter(
        (r) =>
            bySource(r) &&
            (!filter.key || r.key === filter.key) &&
            (!feedback || !filter.opinion || (filter.opinion === "clues" ? negative(r) : filter.opinion === r.opinion)) &&
            [r.title, r.author_name, r.author_ref, r.keyword, r.text, r.commenter_name, r.reply_to, r.topics, r.evidence]
                .join(" ")
                .toLowerCase()
                .includes(filter.query.toLowerCase().trim()),
    );
    return (
        <>
            <div className={"filters" + (feedback && multi ? " multi-source" : !feedback && !multi ? " single-source" : "")}>
                {feedback && (
                    <Select aria-label="评价倾向" value={filter.opinion || ""}
                            onChange={(e) => setFilter({ ...filter, opinion: e.target.value })}>
                        <option value="">全部评价</option>
                        <option value="clues">负面线索 · {sample.filter(negative).length} 条</option>
                        {["疑似负面", "褒贬并存", "正面", "待判断"].map((v) => (
                            <option key={v} value={v}>{v} · {sample.filter((r) => r.opinion === v).length} 条</option>
                        ))}
                    </Select>
                )}
                {multi && <Select
                    aria-label="平台"
                    value={filter.source}
                    onChange={(e) => setFilter({ ...filter, source: e.target.value, key: "" })}
                >
                    <option value="">全部平台</option>
                    {platforms.map((k) => (
                        <option key={k} value={k}>
                            {platform[k] || k}
                        </option>
                    ))}
                </Select>}
                <Select
                    aria-label="作品"
                    value={filter.key}
                    onChange={(e) => setFilter({ ...filter, key: e.target.value })}
                >
                    <option value="">全部作品</option>
                    {posts.map((i) => (
                        <option value={i.key} key={i.key}>
                            {i.title}
                        </option>
                    ))}
                </Select>
                <label className="search">
                    <MagnifyingGlass />
                    <input
                        type="search"
                        aria-label="在本次结果中查找"
                        placeholder={tab === 0 ? "查找标题或博主" : "查找评论内容或昵称"}
                        value={filter.query}
                        onChange={(e) => setFilter({ ...filter, query: e.target.value })}
                    />
                </label>
            </div>
            {filtered && <div className="filter-context">
                <div aria-live="polite">
                    {chosenPost && <strong>《{chosenPost.title}》</strong>}
                    <span>当前符合条件的{tab === 0 ? "作品有 " + rows.length + " 篇" : "评论有 " + rows.length + " 条"}。</span>
                    {!active && <span>导出时会保存全部 {items.length} 篇{collects && "，共 " + comments.length + " 条评论"}。</span>}
                </div>
                <button className="text-btn" onClick={() => setFilter(clean)}>清除筛选</button>
            </div>}
            {!rows.length ? (
                <Empty title={tab === 1 && chosenPost && !chosenPost.comments.length
                    ? chosenPost.comments_total === 0 ? "平台显示这篇没有评论" : "还没采到这篇的评论"
                    : filtered ? "没有匹配的内容" : "还没采到评论"} />
            ) : (
                <section className="observations">
                    {rows.slice(0, limit).map((r, i) => (
                        <article key={r.key + i}>
                            <span className={"platform " + r.platform}>
                                {platform[r.platform] || r.platform}
                            </span>
                            {tab === 0 ? (
                                <button className="row-content" disabled={!collects || !r.comments.length} onClick={() => openPost(r, 1)}>
                                    <strong>{r.pinned && "置顶 · "}{r.title}</strong>
                                    <small>{[r.author_name, r.author_ref && (r.platform === "xhs" ? "小红书号 " : "抖音号 ") + r.author_ref,
                                        r.interest_hits?.join("、")].filter(Boolean).join(" · ")}</small>
                                    {r.comment_reason && r.comment_stop !== "empty" && <small className="read-note">{r.comment_reason}</small>}
                                </button>
                            ) : (
                                <div className="row-content">
                                    {r.opinion && (
                                        <div className="opinion-line">
                                            <strong className={negative(r) ? "warn" : r.opinion === "正面" ? "good" : ""}>
                                                {r.opinion}
                                            </strong>
                                            <span>{r.commenter_name || "未显示昵称"}{r.reply_to && " 回复 " + r.reply_to}</span>
                                            <span>{r.topics.join("、")}</span>
                                        </div>
                                    )}
                                    <p>{r.text}</p>
                                    {r.evidence && <details className="explain"><summary>为什么标出这条？</summary>
                                        <small>根据词语“{r.evidence}”初步判断{r.negators && "，也出现了“" + r.negators + "”"}，请结合原文阅读。</small></details>}
                                    <button
                                        className="origin"
                                        title="查看这篇作品"
                                        onClick={() => openPost(r, 0)}
                                    >
                                        来自《{r.title}》
                                    </button>
                                </div>
                            )}
                            <aside>
                                {tab === 0
                                    ? !collects || r.sample_requested === false
                                      ? r.likes != null ? r.likes + " 赞" : "仅浏览"
                                      : <>{postCount(r, active)}
                                          {r.comments_total != null && <small>平台显示共 {r.comments_total} 条</small>}</>
                                    : r.likes != null
                                      ? r.likes + " 赞"
                                      : ""}
                                {tab === 0 && !active && r.gaps.length > 0 && <small className="warn">{accountOnly(r) ? "未读到博主账号" : "没读完"}</small>}
                                {!active && interact && r.interaction_available && tab===0 && <details className="interact-fold"><summary>互动</summary><div className="interaction-options">
                                    <button className="text-btn" onClick={()=>interact(r,"like")}>点赞</button>
                                    <button className="text-btn" onClick={()=>interact(r,"comment")}>评论</button>
                                    <button className="text-btn" onClick={()=>interact(r,"forward")}>转发</button>
                                </div></details>}
                                {!active && interact && r.interaction_available && tab===1 && r.id && r.text &&
                                    <button className="text-btn" onClick={()=>interact(r,"reply")}>回复</button>}
                                {tab === 1 && r.sample_origin === "supplement" && (
                                    <small className="good">补看</small>
                                )}
                            </aside>
                        </article>
                    ))}
                    {limit < rows.length && (
                        <button className="quiet" onClick={() => more(limit + 40)}>
                            再看 {Math.min(40, rows.length - limit)} {tab === 0 ? "篇" : "条"}（还剩 {rows.length - limit}）
                        </button>
                    )}
                </section>
            )}
        </>
    );
}

function postCount(row, active) {
    if (row.comments.length) return (row.platform === "douyin" ? "这个视频采到 " : "这篇采到 ") + row.comments.length + " 条";
    if (row.read === false) return active ? "等待采集" : "还没读到";
    return row.comments_total === 0 ? "没有评论" : "未采到评论";
}

function SampleTotals({ items, data, comments, active, compact }) {
    const params = data.form?.params || {};
    const selected = items.filter(r=>r.sample_requested !== false);
    const seen = selected.filter(r=>r.comments.length > 0).length;
    const scope = [...new Set(selected.map(r=>r.platform))];
    const video = scope.length === 1 && scope[0] === "douyin";
    const kind = video ? "视频" : scope.length === 1 && scope[0] === "xhs" ? "帖子" : "作品";
    const unit = video ? "个" : "篇";
    const target = commentChoice(params.comment_limit, video);
    const split = scope.length > 1 ? scope.map(key=>{
        const group = selected.filter(r=>r.platform === key);
        return (platform[key] || key) + " " + group.length + (key === "douyin" ? " 个视频，共 " : " 篇帖子，共 ") +
            group.reduce((sum,r)=>sum+r.comments.length,0) + " 条";
    }).join("，") : "";
    const counts = selected.map(r=>r.comments.length);
    const arithmetic = !active && comments.length > 0 && selected.length > 1 && selected.length <= 6 &&
        selected.every(r=>r.read !== false && r.comment_stop !== "reading");
    const explanation = arithmetic ? "按选中顺序相加，" + counts.join(" + ") + " = " + comments.length + " 条。"
        : selected.length > 1 ? "合计只算本次实际采到的评论。" : "";
    if (compact) return <section className="sample-total compact-total" aria-label="本次结果">
        <strong>{active ? "目前" : "本次"}：{selected.length} {unit}{kind}，共采到 {comments.length} 条评论</strong>
        <p>其中 {seen} {unit}{kind}读到了评论。{target && target + "。"}{explanation}</p>
    </section>;
    return <section className="sample-total" aria-label="这次收集了多少">
        <div className="totals-grid">
            <div><span>选中的{kind}</span><strong>{selected.length}<small> {unit}</small></strong></div>
            <div><span>采到评论的{kind}</span><strong>{seen}<small> {unit}</small></strong></div>
            <div><span>{active ? "目前" : "本次"}共采到评论</span><strong>{comments.length}<small> 条</small></strong></div>
        </div>
        <p>{target && <b>{target}。 </b>}{explanation}含回复，同一{unit}{kind}里重复的只算一次。</p>
        {split && <p>{split}</p>}
    </section>;
}

const coverageState = {
    empty: "未搜到作品", zero: "页面显示零评论", unread: "未采到文字", unavailable: "读取失败",
    interrupted: "采集中断", partial: "有些内容没读到",
};

function Summary({ data, items, comments, onClues, onAll, filtered }) {
    const { count, summary } = findings(items.length, comments);
    return <section className="callout weekly" aria-label="本次结果">
        <div>
            <strong>{summary}</strong>
            <div className="weekly-sources">
                {data.coverage && Object.entries(data.coverage).filter(([,s])=>coverageState[s.state]).map(([key, source]) => (
                    <span key={key}>
                        <b>{platform[key] || key}</b> · {coverageState[source.state]}
                    </span>
                ))}
            </div>
            {!!comments.length && <p className="hint">只分析本次采到的评论。点作品标题可以看这篇的原话。</p>}
        </div>
        {comments.length > 0 && <button className="quiet" onClick={count && !filtered ? onClues : onAll}>
            {count && !filtered ? "查看这 " + count + " 条原话" : "看采到的评论"}<CaretRight />
        </button>}
    </section>;
}

const clean = { source: "", key: "", query: "" };
export function Detail({ data, devices=[], action, pending, exportFile, show, go, notify, back, results, compact = false, interactionStarted,runOnPhone,readOnly=false,simple=false }) {
    const [interaction,setInteraction]=useState(null);
    const targetOnline=devices.some(d=>d.alias===data.device);
    useEffect(()=>{if(!targetOnline)setInteraction(null);},[targetOnline]);
    const [chosen, choose] = useState(null);
    const [filter, setFilter] = useState(clean);
    const tabs = useRef(null);
    const scrollToTabs = useRef(false);
    useLayoutEffect(() => {
        if (scrollToTabs.current) {
            scrollToTabs.current = false;
            tabs.current?.scrollIntoView({block:"start"});
        }
    }, [filter]);
    const items = data.items.map((r) => ({ ...r, key: JSON.stringify([r.platform, r.ref]) }));
    const comments = items.flatMap(({ comments, ...r }) =>
        comments.map((c) => ({ ...r, ...c, likes: c.likes ?? null })),
    );
    const gaps = items.filter((r) => r.gaps.length);
    const counts = [items.length, comments.length, gaps.length];
    const accounts = data.status === "completed" && gaps.length > 0 && gaps.every(accountOnly);
    const active = ongoing(data);
    const showMissingFirst = !results && !accounts && !active && !comments.length &&
        data.status !== "interrupted" && gaps.length > 0;
    const tab = chosen === 2 && (!gaps.length || active) ? 0 : chosen ?? (showMissingFirst ? 2 : 0);
    const collects = collectsComments(data);
    const progress = recovery(data, devices);
    function openPost(r, index = 0) {
        scrollToTabs.current = true;
        choose(index);
        setFilter({ ...clean, key: r.key });
    }
    async function copyId() {
        try {
            await navigator.clipboard.writeText(data.run_id);
            notify("已复制任务编号");
        } catch {
            notify("可选中编号手动复制");
        }
    }
    return (
        <section className={"detail"+(simple?" simple-detail":"")}>
            {interaction&&!readOnly&&devices.some(d=>d.alias===data.device)&&<PublicInteraction key={interaction.kind+":"+interaction.row.key+":"+(interaction.row.id||"")}
                data={data} selection={interaction} started={interactionStarted} runOnPhone={runOnPhone} close={()=>setInteraction(null)}/>}
            <button className={simple?"simple-back":"mobile-back"} onClick={back}>
                <ArrowLeft />
                {simple?"返回结果列表":"任务列表"}
            </button>
            <div className="detail-head">
                <div className="title-block">
                    <div>
                        <h1>{taskTitle(data)}</h1>
                        <Status value={data.state} badge />
                    </div>
                    <div className="metadata">
                        {data.title !== data.label && <>{goals[data.workflow] || data.label}<i>/</i></>}
                        {source(data)}
                        <i>/</i>
                        <time title={new Date(data.created_at).toLocaleString()}>
                            {time(data.created_at)}
                        </time>
                    </div>
                </div>
                <div className="actions">
                    {active && (
                        <button
                            className="quiet danger"
                            disabled={pending || data.status === "stop_requested"}
                            onClick={() => action("stop")}
                        >
                            <Stop />
                            {data.status === "stop_requested" ? "正在停止" : "停止本次任务"}
                        </button>
                    )}
                    {progress.resume && (
                        <button className="primary" disabled={pending} onClick={() => action("resume")}>
                            <Play />
                            用 {data.device} 接着完成
                        </button>
                    )}
                    {!readOnly && !compact && collects && data.form && !active && data.status !== "interrupted" && items.length > 0 &&
                        <button className="quiet" onClick={()=>show({...data.form,device:data.device})}>改数量再查一次</button>}
                    {data.available && items.length > 0 && !active && <div className="save-options">
                        <button className={simple?"primary":compact || progress.resume || (tab === 2 && gaps.some(r => r.eligible) && canFill(data, devices)) ? "quiet" : "primary"} onClick={() => exportFile(true)}><Export />{simple?"导出 Excel":"保存全部结果为表格"}</button>
                        <button className="text-btn" onClick={() => exportFile(false)}>更多格式</button>
                    </div>}
                </div>
            </div>
            {data.parent && (
                <button className="text-btn parent" onClick={() => go(data.parent)}>
                    <ArrowLeft />
                    返回原任务
                </button>
            )}
            {accounts && !progress.title && <p className="callout task-progress" role="status">
                {comments.length > 0 ? "共采到 " + comments.length + " 条评论。" : ""}
                有 {gaps.length} 篇作品未读到博主账号，可以直接保存表格，缺少的账号会留空。
            </p>}
            {!accounts && !progress.title && gaps.length > 0 && tab !== 2 && collects &&
                <div className="callout task-progress">
                    <div><strong>{gaps.length} 篇作品有些内容没读到</strong>
                        <p className="hint">已采到的内容可以先保存。</p></div>
                    <button className="quiet" onClick={() => { choose(2); setFilter(clean); }}>查看没读完的作品</button>
                </div>}
            {progress.title && <div className="callout task-progress" role="status">
                <div><strong>{active && <ArrowsClockwise className="spin" />}{progress.title}</strong>
                    {progress.hint && <p className="hint">{progress.hint}</p>}
                </div>
                {!readOnly && data.status === "failed" && data.form && <button className="quiet"
                    onClick={() => show({...data.form,device:data.device})}>调整后再试</button>}
            </div>}
            {data.available && !items.length && !progress.title && (
                <div className="callout no-sample">
                    <div><strong>这次没有读到作品</strong>
                        <p className="hint">{readOnly?"这次没有可展示的采集结果，连接原手机后可以重新开始。":"可以用原来的关键词再试一次。开始前会自动检查连接和锁屏状态。"}</p></div>
                    {!readOnly && data.form && <button className="primary" onClick={() => show({...data.form,device:data.device})}>再试一次</button>}
                </div>
            )}
            {data.available && items.length > 0 && (
                <>
                    {collects && <SampleTotals {...{items,data,comments,active,compact}} />}
                    {collects && data.feedback && !active && (
                        <Summary {...{ data, items, comments }} filtered={filter.opinion === "clues"} onAll={() => { choose(1); setFilter(clean); }} onClues={() => {
                            choose(1);
                            setFilter({ ...clean, opinion: "clues" });
                        }} />
                    )}
                    <nav className="tabs" ref={tabs} aria-label="结果视图">
                        {[data.workflow.startsWith("douyin_") ? "视频列表" : compact ? "作品列表" : "逐篇查看", "评论原文", accounts ? "缺少账号" : "没读完"].slice(0, !collects ? 1 : (gaps.length && !active ? 3 : 2)).map((v, i) => (
                            <button
                                key={v}
                                aria-pressed={tab === i}
                                onClick={() => {
                                    choose(i);
                                    setFilter(clean);
                                }}
                            >
                                {v} <span>{counts[i]} {i === 1 ? "条" : data.workflow.startsWith("douyin_") ? "个" : "篇"}</span>
                            </button>
                        ))}
                    </nav>
                    {tab === 2 ? (
                        <GapList
                            rows={gaps}
                            canRepair={canFill(data, devices)}
                            {...{ action, pending, openPost }}
                            device={data.device}
                        />
                    ) : (
                        <Observations key={tab} {...{ items, comments, tab, filter, setFilter, openPost, active, collects }}
                            interact={compact&&runOnPhone&&!active&&["completed","partial"].includes(data.status)&&devices.some(d=>d.alias===data.device)
                                ? (row,kind)=>setInteraction({row,kind}):null} />
                    )}
                </>
            )}
            {!active && data.workflow === "open_primary_wechat" && data.state === "completed" &&
                <p className="callout task-progress">已发出打开主微信的指令。没有读取或发送消息。</p>}
            {data.parent && !active && data.added != null && <p className="hint repair-note" role="status">
                这次补看新增 {data.added} 条评论，原报告仍然保留。
            </p>}
            <Record {...{ data, counts, copyId, show, readOnly }} />
        </section>
    );
}
