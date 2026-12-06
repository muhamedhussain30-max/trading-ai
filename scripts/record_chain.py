"""Start, stop, inspect, or run the standalone NIFTY option-chain recorder."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.options.chain_recorder import (  # noqa: E402
    get_recorder_status,
    recorder_status_line,
    run_recorder,
    set_recorder_intent,
    start_recorder,
    stop_recorder,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="Start the recorder in a detached process")
    start.add_argument("--interval", type=int, default=5, help="Snapshot interval in minutes (1-60)")
    run = commands.add_parser("run", help="Run the recorder in the foreground")
    run.add_argument("--interval", type=int, default=5, help="Snapshot interval in minutes (1-60)")
    run.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    commands.add_parser("stop", help="Request a graceful stop")
    commands.add_parser("status", help="Print the recorder status line")
    args = parser.parse_args()

    (ROOT / "data/options/live").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)] if args.command == "run" else None)

    if args.command == "start":
        result = start_recorder(args.interval)
        print(json.dumps(result, indent=2, default=str))
    elif args.command == "stop":
        print(json.dumps(stop_recorder(), indent=2, default=str))
    elif args.command == "status":
        print(recorder_status_line())
        print(json.dumps(get_recorder_status(), indent=2, default=str))
    else:
        if not 1 <= args.interval <= 60:
            parser.error("--interval must be between 1 and 60")
        if not args.managed:
            set_recorder_intent(args.interval, True)
        asyncio.run(run_recorder(args.interval))


if __name__ == "__main__":
    main()
