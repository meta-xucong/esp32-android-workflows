"""Run a local workflow or continue it from the original snapshot."""

import argparse
import json
from pathlib import Path

from . import live, offline, workflows
from .publishing import Permit

DEFAULT_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "fixtures" / "review.json"
EXIT_CODES = {"completed": 0, "partial": 2, "failed": 1, "interrupted": 130}


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Run local workflows. Defaults to offline simulation.")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Start a workflow")
    run.add_argument("workflow", type=Path)
    run.add_argument("--param", action="append", default=[], metavar="NAME=VALUE",
                     help="Override a workflow parameter. Repeat for additional values.")
    run.add_argument("--fixture", type=Path, help="Offline source data JSON")
    run.add_argument("--faults", type=Path, help="Optional simulated failures JSON")
    resume = commands.add_parser("resume", help="Resume a saved run using its snapshot")
    resume.add_argument("run_id")
    for command in (run, resume):
        command.add_argument("--permit", type=Path, help="One local JSON request for an explicit publish step")
        command.add_argument("--device", help="Enable ADB for this local device alias")
        command.add_argument("--config", type=Path, default=Path("config/local.toml"),
                             help="Local TOML settings for --device")
        command.add_argument("--work-dir", type=Path, default=Path("."),
                             help="Parent of .local/ and outputs/ (default: current directory)")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        snapshot = None
        if args.command == "run":
            snapshot = {"flow": workflows.load(args.workflow)}
            for assignment in args.param:
                name, value = assignment.split("=", 1)
                params = snapshot["flow"]["params"]
                params[name] = int(value) if type(params[name]) is int else value
            if args.device and (args.fixture or args.faults):
                raise ValueError("Fixtures only apply to offline runs")
            if not args.device:
                fixture = args.fixture or DEFAULT_FIXTURE
                snapshot["fixture"] = json.loads(fixture.read_text(encoding="utf-8"))
                if args.faults:
                    snapshot["failures"] = json.loads(args.faults.read_text(encoding="utf-8"))["failures"]
        run_id = getattr(args, "run_id", None)
        permit = Permit.load(args.permit) if args.permit else None
        if args.device:
            result = live.execute(args.work_dir, snapshot=snapshot, run_id=run_id,
                                  alias=args.device, config=args.config, permit=permit)
        else:
            result = offline.execute(args.work_dir, snapshot=snapshot, run_id=run_id, permit=permit)
    except KeyboardInterrupt:
        result = {"status": "interrupted"}
    except Exception as exc:
        result = {"status": "failed", "error": type(exc).__name__}
    print(json.dumps(result, separators=(",", ":")))
    return EXIT_CODES[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
