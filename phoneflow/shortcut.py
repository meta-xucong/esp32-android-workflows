"""Readable Windows shortcut output, separate from the machine-readable CLI."""

import os
from pathlib import Path

from .__main__ import EXIT_CODES, dispatch, parse_args

STATES = {"completed": "已完成", "partial": "部分完成", "failed": "执行失败",
          "interrupted": "已中断", "running": "运行中", "ambiguous": "多个任务运行中，未停止任何任务",
          "not_running": "没有正在运行的任务", "stop_requested": "已请求停止"}
ERRORS = {"DeviceOffline": "设备离线", "DeviceNotConfigured": "本机未配置 ADB 设备",
          "AlreadyRunning": "该设备已有一个保活窗口",
          "SerialException": "无法打开串口", "TriggerDisabled": "本机未启用串口入口",
          "LookupError": "没有任务记录", "CommandTimeout": "设备命令超时"}


def describe(result):
    if "runs" in result:
        return "\n\n".join(
            f"{r['created_at'][:19]} UTC  {r['workflow']}  {r['mode']}\n{describe(r)}"
            for r in result["runs"]) or "没有任务记录"
    if "active" in result and isinstance(result["active"], list):
        if not result["active"]:
            return "没有正在运行的任务"
        return "\n".join(describe(item) for item in result["active"])
    if "events" in result:
        text = "串口监听结束，启动了 %d 个任务" % result["events"].get("started", 0)
        if result.get("reason") == "disconnected":
            text += "，串口已断开"
        return text + ("\n" + describe(result["last"]) if result.get("last") else "")
    lines = [STATES.get(result["status"], result["status"])]
    if "pulses" in result:
        lines.append("运行 {elapsed_s} 秒，保活成功 {pulses} 次，设备使用中跳过 {busy} 次，纠偏 {retries} 次".format(**result))
        if result.get("error") in {"DeviceOffline", "CommandTimeout", "CommandError"}:
            lines.append("请查看手机无线调试开关和两端 Wi-Fi。恢复连接后可重新启动。")
    if result.get("run_id"):
        lines.append("任务编号  " + result["run_id"])
    if result.get("mode") == "mock":
        lines.append("离线模拟")
    if "invocations" in result:
        if result["invocations"]:
            lines.append("累计 {elapsed_ms} 毫秒，设备命令 {device_calls} 次，界面读取 {layout_reads} 次，"
                         "截图 {screenshots} 次，纠偏 {retries} 次".format(**result))
        else:
            lines.append("暂无统计")
    if "parts" in result:
        done = sum(p["status"] == "completed" for p in result["parts"])
        lines.append(f"子任务完成 {done}/{len(result['parts'])}")
    if "stress" in result:
        metrics = result["stress"]
        if "path" in metrics:
            lines.append("耗时 {elapsed_ms} 毫秒，屏内及跨屏重复 {screen_overlap} 条，"
                         "跨组重复 {repeat_comments} 条".format(**metrics))
            lines.append("压测统计  " + str(Path(metrics["path"]).resolve()))
        else:
            lines.append("未生成压测统计  " + metrics["error"])
    for field, unit in (("visited", "个浏览位置"), ("posts", "篇作品"), ("rows", "条记录"),
                        ("gaps", "处数据缺口"), ("skipped", "项跳过"), ("unknown", "项结果未知")):
        if result.get(field) or (field == "gaps" and field in result):
            lines.append(f"{result[field]} {unit}")
    for code in ([result["error"]] if result.get("error") else result.get("errors", {})):
        lines.append(ERRORS.get(code, code))
    if result.get("path"):
        lines.append("报告  " + str(Path(result["path"]).resolve()))
    return "\n".join(lines)


def main():
    args = parse_args(None)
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
    print(describe(result))
    return EXIT_CODES.get(result["status"], 0)


if __name__ == "__main__":
    raise SystemExit(main())
