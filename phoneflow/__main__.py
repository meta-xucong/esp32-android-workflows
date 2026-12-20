"""Run, resume, inspect or stop a local workflow."""

import argparse
import json
import tomllib
from pathlib import Path

from . import __version__, entry, tasks
from .publishing import Permit

EXIT_CODES = {"completed": 0, "partial": 2, "failed": 1, "interrupted": 130,
              "not_running": 2, "ambiguous": 2}


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Run local workflows. Defaults to offline simulation.")
    parser.add_argument("--version", action="version", version=f"PhoneFlow {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Start a workflow")
    run.add_argument("workflow", type=Path)
    run.add_argument("--fixture", type=Path, help="Offline source data JSON")
    run.add_argument("--faults", type=Path, help="Optional simulated failures JSON")
    quick = commands.add_parser("quick", help="Start a built-in preset")
    quick.add_argument("preset", choices=entry.PRESETS)
    collect = commands.add_parser("recollect", help="Revisit one saved search result, read only")
    collect.add_argument("run_id")
    collect.add_argument("--platform", required=True, choices=("xhs", "douyin"))
    collect.add_argument("--ref", required=True)
    collect.add_argument("--comment-screens", type=int, default=2)
    collect.add_argument("--search-screens", type=int,
                         help="Maximum search screens on one recovery attempt after a missed reference")
    batch = commands.add_parser("batch", help="Read-only keyword and platform matrix")
    batch.add_argument("--plan", type=Path, help="Local JSON batch parameters")
    batch.add_argument("--keyword", action="append", dest="keywords")
    batch.add_argument("--platform", action="append", choices=("xhs", "douyin"), dest="platforms")
    for option in ("posts", "screens", "comment-screens", "seconds"):
        batch.add_argument("--" + option, type=int)
    batch.add_argument("--fixture", type=Path)
    batch.add_argument("--faults", type=Path)
    stress = commands.add_parser("stress", help="Measure read-only research. Synthetic by default")
    stress.add_argument("--keyword", action="append", dest="keywords", help="Required for ADB")
    stress.add_argument("--topics", type=int, help="Synthetic keyword count (default 8)")
    stress.add_argument("--comments", type=int, help="Synthetic comments per post (default 50)")
    stress.add_argument("--inject-faults", action="store_true", help="Offline timeouts in two parts")
    for option, default in (("posts", 2), ("screens", 2), ("comment-screens", 2), ("seconds", 180)):
        stress.add_argument("--" + option, type=int, default=default)
    commands.add_parser("presets", help="List available shortcuts")
    resume = commands.add_parser("resume", help="Resume a saved run using its snapshot")
    resume.add_argument("run_id")
    resume.add_argument("--part", help="Resume just this batch part")
    history = commands.add_parser("history", help="List recent tasks without accessing devices")
    history.add_argument("--limit", type=int, default=10)
    history.add_argument("--status")
    history.add_argument("--gaps", action="store_true")
    export = commands.add_parser("export", help="Rebuild reports from local checkpoints")
    stats = commands.add_parser("stats", help="Local counters for a run or the most recent task")
    stats.add_argument("run_id", nargs="?")
    export.add_argument("--supplement", action="append", type=Path, default=[])
    gaps = commands.add_parser("gaps", help="Export missing references from saved observations")
    for command in (export, gaps):
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument("run_id", nargs="?")
        source.add_argument("--latest", action="store_true", help="Last research run with data")
    export.add_argument("--format", choices=("auto", "xlsx", "json", "html"), default="auto")
    status = commands.add_parser("status", help="Read a saved summary, by default the latest")
    target = status.add_mutually_exclusive_group()
    target.add_argument("run_id", nargs="?")
    target.add_argument("--active", action="store_true")
    stop = commands.add_parser("stop", help="Interrupt one running task")
    choice = stop.add_mutually_exclusive_group(required=True)
    choice.add_argument("run_id", nargs="?")
    choice.add_argument("--only-active", action="store_true")
    stop.add_argument("--part", help="Stop a running or queued batch part")
    listen = commands.add_parser("listen", help="Handle bounded button events or replay a fixture")
    info = commands.add_parser("board-info", help="Query the M6 board without starting a phone task")
    keepalive = commands.add_parser("keepalive", help="Send bounded, idle-only ADB traffic without screen input")
    keepalive.add_argument("--seconds", type=int, default=7200, help="Total duration, default two hours")
    keepalive.add_argument("--interval", type=int, default=60, help="Seconds between attempts, default 60")
    input_test = commands.add_parser("input-test", help="Write, read and clear fixed samples in Settings search")
    draft = commands.add_parser("draft-test", help="Test and clear one app editor without publishing")
    draft.add_argument("--platform", choices=("xhs", "douyin"), required=True)
    draft.add_argument("--kind", choices=("comment", "reply"), required=True)
    source = draft.add_mutually_exclusive_group(required=True)
    source.add_argument("--keyword", help="Pick a visible public post and, for replies, one visible comment")
    source.add_argument("--target-file", type=Path, help="Address an existing target and optional comment_ref")
    info.add_argument("--config", type=Path, default=Path("config/local.toml"))
    listen.add_argument("--replay", type=Path, help="Offline only, JSON array of serial events")
    listen.add_argument("--seconds", type=int, default=300, help="Serial listening window")
    listen.add_argument("--jobs", type=int, default=0, help="Leave after N accepted starts have finished")
    listen.add_argument("--reconnect-seconds", type=int, help="Wait up to 180 seconds for the same USB board")
    reply = commands.add_parser("reply", help="Local external-draft exchange")
    operations = reply.add_subparsers(dest="operation", required=True)
    operations.add_parser("demo", help="Replay the bundled example in an isolated offline workspace")
    request = operations.add_parser("request", help="Bind a local request to a source run")
    request.add_argument("run_id")
    request.add_argument("--ttl", type=int, default=300, help="Lifetime in seconds")
    ready = operations.add_parser("ready", help="Consume one completed draft")
    ready.add_argument("--permit", type=Path, help="Required local M5 grant for ADB")
    for command in (request, ready):
        command.add_argument("event", type=Path, help="UTF-8 JSON file containing one v1 event")
        command.add_argument("--device", help="Original ADB alias for explicitly enabled replies")
        command.add_argument("--config", type=Path, default=Path("config/local.toml"))
    result = operations.add_parser("result", help="Get a summary or final reply.result")
    cancel = operations.add_parser("cancel", help="Withdraw one outstanding request")
    for command in (result, cancel):
        command.add_argument("request_id")
    for command in (run, quick):
        command.add_argument("--param", action="append", default=[], metavar="NAME=VALUE")
    for command in (run, resume):
        command.add_argument("--permit", type=Path, help="One local JSON request for an explicit publish step")
    for command in (run, resume, quick, listen, batch, stress, collect, keepalive, input_test, draft):
        binding = command.add_mutually_exclusive_group(required=command in (keepalive, input_test, draft))
        binding.add_argument("--device", help="Enable ADB for this local device alias")
        binding.add_argument("--configured", action="store_true", help="Use the local ADB alias")
        command.add_argument("--config", type=Path, default=Path("config/local.toml"))
    for command in (run, resume, quick, listen, status, stop, request, ready, result, cancel,
                    history, export, gaps, batch, stress, stats, collect):
        command.add_argument("--work-dir", type=Path, default=Path("."))
    return parser.parse_args(argv)


def dispatch(args):
    if args.command == "stats":
        return tasks.stats(args.work_dir, args.run_id)
    if args.command in {"history", "export", "gaps"}:
        from . import archive
        if args.command == "history":
            return archive.history(args.work_dir, limit=args.limit, status=args.status, gaps=args.gaps)
        run_id = archive.latest(args.work_dir) if args.latest else args.run_id
        if args.command == "gaps":
            return archive.gaps(args.work_dir, run_id)
        return archive.export(args.work_dir, run_id, fmt=args.format, supplements=args.supplement)
    if args.command == "reply":
        from . import replies
        if args.operation == "demo":
            return replies.demo()
        if args.operation in {"cancel", "result"}:
            return replies.result(args.work_dir, args.request_id, cancel=args.operation == "cancel")
        event = json.loads(args.event.read_text(encoding="utf-8-sig"))
        if args.operation == "request":
            return replies.request(args.work_dir, args.run_id, event, ttl=args.ttl,
                                   device=args.device, config=args.config)
        permit = Permit.load(args.permit) if args.permit else None
        return replies.ready(args.work_dir, event, device=args.device, config=args.config, permit=permit)
    if args.command == "presets":
        return {"status": "ok", "presets": list(entry.PRESETS)}
    if args.command == "board-info":
        from .buttons import board_info
        return board_info(args.config)
    if args.command == "status":
        return tasks.status(args.work_dir, args.run_id, args.active)
    if args.command == "stop":
        if args.part is not None:
            if not args.run_id:
                raise ValueError("Stopping a part needs a batch ID")
            return tasks.stop_part(args.work_dir, args.run_id, args.part)
        if not args.only_active and not args.run_id:
            raise ValueError("Empty run ID")
        return tasks.stop(args.work_dir, args.run_id)
    if args.configured:
        local = tomllib.loads(args.config.read_text(encoding="utf-8"))
        args.device = local["device"]["alias"]
        if not args.device:
            raise ValueError("Missing device alias")
    if args.command == "keepalive":
        from .keepalive import run
        return run(args.config, args.device, seconds=args.seconds, interval=args.interval)
    if args.command == "input-test":
        from .input_test import run
        return run(args.config, args.device)
    if args.command == "draft-test":
        from .draft_test import run
        return run(args.config, args.device, platform=args.platform, kind=args.kind,
                   keyword=args.keyword, target_file=args.target_file)
    if args.command == "recollect":
        return entry.recollect(args.work_dir, args.run_id, args.platform, args.ref,
                               screens=args.comment_screens, search_screens=args.search_screens,
                               config=args.config, device=args.device)
    if args.command == "stress":
        from .stress import start
        return start(args.work_dir, keywords=args.keywords, topics=args.topics, comments=args.comments,
                     posts=args.posts, screens=args.screens, comment_screens=args.comment_screens,
                     seconds=args.seconds, faults=args.inject_faults, device=args.device, config=args.config)
    if args.command == "batch":
        plan = json.loads(args.plan.read_text(encoding="utf-8-sig")) if args.plan else {}
        for field in ("keywords", "platforms", "posts", "screens", "comment_screens", "seconds"):
            value = getattr(args, field)
            if value is not None:
                plan[field] = value
        return entry.launch(args.work_dir, batch_plan=plan, config=args.config, device=args.device,
                            fixture=args.fixture, faults=args.faults)
    if args.command == "listen":
        from .buttons import listen
        return listen(args.work_dir, args.config, args.device, args.seconds, args.replay, args.jobs,
                      args.reconnect_seconds)
    fields = vars(args).copy()
    fields.pop("command")
    fields.pop("configured")
    fields["params"] = dict(item.split("=", 1) for item in fields.pop("param", []))
    if fields.get("permit"):
        fields["permit"] = Permit.load(fields["permit"])
    return entry.launch(**fields)


def main(argv=None):
    args = parse_args(argv)
    try:
        result = dispatch(args)
    except KeyboardInterrupt:
        result = {"status": "interrupted"}
    except Exception as exc:
        result = {"status": "failed", "error": type(exc).__name__}
    if args.command in {"batch", "resume", "stress"} and "parts" in result:
        parts = result.pop("parts")
        result["part_count"] = len(parts)
        result["parts_completed"] = sum(p["status"] == "completed" for p in parts)
    print(json.dumps(result, separators=(",", ":")))
    if args.command == "reply" and result["status"] in {"skipped", "unknown"}:
        return 2
    if args.command == "status" and "run_id" in result:
        return 0
    return EXIT_CODES.get(result["status"], 0)


if __name__ == "__main__":
    raise SystemExit(main())
