"""Rebuild daily option chunks from already downloaded bhavcopy ZIP files."""
from __future__ import annotations

import argparse
import json

from download_bhavcopy import rebuild_from_archives


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-root", help="Defaults to data/options/archive")
    parser.add_argument("--report", help="Defaults to data/options/archive_rebuild_report.json")
    parser.add_argument("--underlyings", nargs="+", help="Defaults to configured pooled symbols, with SENSEX excluded")
    args = parser.parse_args()
    report = rebuild_from_archives(args.archive_root, underlyings=args.underlyings, report_path=args.report)
    print(json.dumps({key: value for key, value in report.items() if key != "per_day"}, indent=2))


if __name__ == "__main__":
    main()
