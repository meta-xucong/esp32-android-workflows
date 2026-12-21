"""Readable Windows shortcut output, separate from the machine-readable CLI."""

import json
import os
from pathlib import Path

from .__main__ import dispatch, exit_code, parse_args
from .summary import compact

STATES = {"completed": "已完成", "partial": "部分完成", "failed": "执行失败",
          "interrupted": "已中断", "running": "运行中", "ambiguous": "多个任务运行中，未停止任何任务",
          "not_running": "没有正在运行的任务", "stop_requested": "已请求停止",
          "unknown": "结果未知", "skipped": "已跳过", "queued": "排队中",
          "stop_failed": "停止请求失败", "too_late": "任务已经结束"}
ERRORS = {"DeviceOffline": "设备离线", "DeviceNotConfigured": "本机未配置 ADB 设备",
          "AlreadyRunning": "任务已在运行", "DeviceMismatch": "设备绑定不匹配",
          "SerialException": "无法打开串口", "TriggerDisabled": "本机未启用串口入口",
          "LookupError": "没有任务记录", "CommandTimeout": "设备命令超时"}


def describe(result):
    if result.get("status") == "refresh_required":
        return "计划列表已变化或游标失效，请保留筛选，去掉 --cursor 从首页刷新。"
    for key, empty in (("runs", "没有任务记录"), ("active", "没有正在运行的任务"), ("fleets", "没有计划记录")):
        if isinstance(result.get(key), list):
            lines = [describe(item) for item in result[key]]
            if key == "fleets" and "total" in result:
                lines.insert(0, "共 {total} 份计划，活动 {active_count} 份，待恢复 {interrupted_count} 份".format(**result))
                if result.get("next_cursor"):
                    lines.append("保留原筛选，下一页请加 --cursor " + result["next_cursor"])
                elif result.get("next_before"):
                    lines.append("下一页请加 --before " + result["next_before"])
            if result.get("omitted"):
                lines.append(f"另有 {result['omitted']} 项，可用 --details 查看")
            return "\n\n".join(lines) or empty
    if "events" in result:
        text = "串口监听结束，启动了 %d 个任务" % result["events"].get("started", 0)
        if result.get("reason") == "disconnected":
            text += "，串口已断开"
        return text + ("\n" + describe(result["last"]) if result.get("last") else "")
    lines = ["任务统计" if "invocations" in result else STATES.get(result["status"], result["status"])]
    if result.get("created_at"):
        lines.append("创建时间  " + result["created_at"])
    if "pulses" in result:
        lines.append("运行 {elapsed_s} 秒，保活成功 {pulses} 次，设备使用中跳过 {busy} 次，纠偏 {retries} 次".format(**result))
        if result.get("error") in {"DeviceOffline", "CommandTimeout", "CommandError"}:
            lines.append("请查看手机无线调试开关和两端 Wi-Fi。恢复连接后可重新启动。")
    if result.get("run_id"):
        lines.append("任务编号  " + result["run_id"])
    if result.get("fleet_id"):
        lines.append("计划编号  " + result["fleet_id"])
    if "job_count" in result:
        lines.append("计划完成 {completed}/{job_count}，失败 {failed}，待办 {remaining}".format(**result))
    if "part_count" in result:
        lines.append("子任务完成 {parts_completed}/{part_count}".format(**result))
    for item in result.get("issues", []):
        ref = item.get("part") or item.get("run_id") or str(item["index"] + 1)
        state = STATES.get(item["status"], item["status"])
        lines.append(f"{ref}  {state}  {item.get('error') or item.get('reason', '')}".rstrip())
    if result.get("other_issues"):
        lines.append(f"另有 {result['other_issues']} 项异常")
    if result.get("resume_hint"):
        lines.append("同一工作目录续跑  " + result["resume_hint"])
    if result.get("export_hint"):
        lines.append("导出异常  " + result["export_error"])
        lines.append("重新导出  " + result["export_hint"])
    if result.get("mode") == "mock":
        lines.append("离线模拟")
    if "invocations" in result:
        total = result["invocations"]
        missing = result.get("incomplete", 0)
        if total:
            lines.append(f"统计覆盖 {total - missing}/{total} 次，未完成统计 {missing} 次")
        if "elapsed_ms" in result:
            lines.append("累计 {elapsed_ms} 毫秒，设备命令 {device_calls} 次，界面读取 {layout_reads} 次，"
                         "截图 {screenshots} 次，纠偏 {retries} 次".format(**result))
        else:
            lines.append("耗时及计数暂无数据" if total else "暂无统计")
    if "parts" in result:
        done = sum(p["status"] == "completed" for p in result["parts"])
        lines.append(f"子任务完成 {done}/{len(result['parts'])}")
    if "stress" in result:
        metrics = result["stress"]
        if "path" in metrics:
            labels = (("elapsed_ms", "耗时", "毫秒"), ("screen_overlap", "屏内及跨屏重复", "条"),
                      ("repeat_comments", "跨组重复", "条"))
            available = [f"{name} {metrics[k]} {unit}" for k, name, unit in labels if k in metrics]
            if available:
                lines.append("，".join(available))
            lines.append("压测统计  " + str(Path(metrics["path"]).resolve()))
        else:
            lines.append("未生成压测统计  " + metrics["error"])
    if "initial_comments" in result:
        lines.append("首轮 {initial_comments} 条，补采净增 {added} 条，无法判断 {undetermined} 篇".format(**result))
    if "cumulative_added" in result:
        lines.append("第 {round} 轮，累计净增 {cumulative_added} 条，待补采 {remaining_targets} 篇".format(**result))
    if result.get("time_deferred"):
        lines.append(f"时间不足，暂缓 {result['time_deferred']} 个分支")
    for field, unit in (("visited", "个浏览位置"), ("posts", "篇作品"), ("rows", "条记录"),
                        ("gaps", "处数据缺口"), ("skipped", "项跳过"), ("unknown", "项结果未知")):
        if result.get(field) or (field == "gaps" and field in result):
            lines.append(f"{result[field]} {unit}")
    for code in ([result["error"]] if result.get("error") else result.get("errors", {})):
        lines.append(ERRORS.get(code, code))
    if result.get("other_errors"):
        lines.append(f"另有 {result['other_errors']} 次错误")
    if result.get("path"):
        lines.append("报告  " + str(Path(result["path"]).resolve()))
    for path in result.get("reports", []):
        lines.append("报告  " + str(Path(path).resolve()))
    if result.get("report_count", 0) > len(result.get("reports", [])):
        lines.append("更多报告请用 fleet-status 和计划编号加 --details 查看")
    if result.get("gap_path"):
        lines.append("缺口明细  " + str(Path(result["gap_path"]).resolve()))
    return "\n".join(lines)


def main():
    args = parse_args(None, channel="windows")
    if hasattr(args, "view") and args.view is None:
        args.view = "summary"
    if os.getenv("PHONEFLOW_WORK_DIR") and getattr(args, "work_dir", None) == Path("."):
        args.work_dir = Path(os.environ["PHONEFLOW_WORK_DIR"])
    if args.command == "listen":
        print("正在监听按键。按 Ctrl+C 可以退出。", flush=True)
    elif args.command == "keepalive":
        print(f"无线调试保活，计划运行 {args.seconds} 秒，间隔 {args.interval} 秒。按 Ctrl+C 可停止。", flush=True)
    elif args.command in {"quick", "batch", "stress"}:
        print("正在执行手机任务…" if args.configured or args.device else "正在运行离线样例…", flush=True)
    try:
        result = dispatch(args)
    except KeyboardInterrupt:
        result = {"status": "interrupted"}
    except Exception as exc:
        result = {"status": "failed", "error": type(exc).__name__}
    if getattr(args, "view", None) == "details":
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(describe(compact(result) if hasattr(args, "view") else result))
    return exit_code(args.command, result)


if __name__ == "__main__":
    raise SystemExit(main())
