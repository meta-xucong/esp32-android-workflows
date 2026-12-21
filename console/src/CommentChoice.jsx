import React, { useState } from "react";
import { Check } from "@phosphor-icons/react";

const amounts = [10, 50, 100];

export function CommentChoice({ value, update, video }) {
    const [manual, setCustom] = useState(![...amounts,0,-1].includes(value));
    const [last, remember] = useState(Number.isInteger(value) && value > 0 && value <= 10000 ? value : 20);
    const options = [...(value === 0 && !manual ? [[0,"快速看看"]] : []), ...amounts.map(n=>[n,n+" 条"]),
        ["custom","自定义"], [-1,"尽量采全"]];
    return <fieldset className="comment-choice">
        <legend>{video ? "每个视频" : "每篇"}最多收集多少条评论？</legend>
        <div className="choice-buttons">
            {options.map(([v,title])=>{
                const selected = manual ? v === "custom" : v === value;
                return <button type="button" key={v} aria-pressed={selected} onClick={()=>{
                    setCustom(v === "custom");
                    update("comment_limit",v === "custom" ? last : v);
                }}>{selected && <Check weight="bold" />}{title}</button>;
            })}
        </div>
        {manual && <label className="manual-count">{video ? "每个视频" : "每篇条数"}
            <input required type="number" min="1" max="10000" step="1" inputMode="numeric"
                aria-label={video ? "每个视频评论条数" : "每篇评论条数"} value={value} placeholder="例如 30"
                onChange={e=>{
                    const n=e.target.value === "" ? "" : Number(e.target.value);
                    if (n > 0 && n <= 10000 && Number.isInteger(n)) remember(n);
                    // Leave invalid input editable without turning it into a special mode.
                    update("comment_limit", n === -1 || n === 0 ? e.target.value : n);
                }} />条
        </label>}
        <small>{manual && (!Number.isInteger(value) || value < 1 || value > 10000)
            ? "请填 1 到 10000 之间的整数。"
            : value === -1 && !manual
            ? "会继续翻看，直到没有新评论或时间用完。隐藏或折叠的内容可能读不到，建议先试 1 " + (video ? "个视频。" : "篇。")
            : value === 0 && !manual ? "沿用旧任务的翻页范围，每篇条数可能不同。"
            : "回复也算一条。重复的只算一次，不够时按实际条数保存。"}</small>
    </fieldset>;
}

export function PlatformChoice({ preset, onChange }) {
    return <fieldset className="platform-choice">
        <legend>去哪里找？</legend>
        <div className="choice-buttons">
            {[["xhs_feedback","小红书"],["douyin_feedback","抖音"],["weekly_feedback","两个都找"]].map(([key,title])=>
                <button type="button" aria-pressed={key === preset} key={key} onClick={()=>onChange(key)}>
                    {key === preset && <Check weight="bold" />}{title}
                </button>)}
        </div>
    </fieldset>;
}
