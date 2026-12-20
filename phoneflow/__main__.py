"""Run a local workflow or continue it from the original snapshot."""

import argparse
import json
from pathlib import Path

import yaml

from .offline import execute

DEFAULT_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "fixtures" / "review.json"
EXIT_CODES = {"completed": 0, "partial": 2, "failed": 1, "interrupted": 130}


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Run offline workflows using synthetic data.")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Start a new offline run")
    run.add_argument("workflow", type=Path)
    run.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE, help="Source data JSON")
    run.add_argument("--faults", type=Path, help="Optional simulated failures JSON")
    resume = commands.add_parser("resume", help="Resume a saved run using its snapshot")
    resume.add_argument("run_id")
    for command in (run, resume):
        command.add_argument("--work-dir", type=Path, default=Path("."),
                             help="Parent of .local/ and outputs/ (default: current directory)")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        if args.command == "resume":
            result = execute(args.work_dir, run_id=args.run_id)
        else:
            snapshot = {
                "flow": yaml.safe_load(args.workflow.read_text(encoding="utf-8")),
                "fixture": json.loads(args.fixture.read_text(encoding="utf-8")),
                "failures": (json.loads(args.faults.read_text(encoding="utf-8"))["failures"]
                             if args.faults else {}),
            }
            result = execute(args.work_dir, snapshot=snapshot)
    except KeyboardInterrupt:
        result = {"status": "interrupted"}
    except Exception as exc:
        result = {"status": "failed", "error": type(exc).__name__}
    print(json.dumps(result, separators=(",", ":")))
    return EXIT_CODES[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
