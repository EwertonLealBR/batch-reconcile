"""Command-line interface."""

import argparse
import json
import sys

from . import AuditError, reconcile


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="batch-reconcile",
        description="Audit one downloaded batch offline. Never submits requests.",
        epilog="Exit 0: clean. 1: review findings. 2: input or file error.",
        allow_abbrev=False,
    )
    parser.add_argument("provider", choices=("openai", "anthropic"))
    parser.add_argument("requests", help="original request JSONL")
    parser.add_argument("results", nargs="+", help="result and error JSONL files")
    parser.add_argument("--manifest", help="single provider batch metadata JSON object")
    parser.add_argument("--details", action="store_true", help="include line references")
    parser.add_argument(
        "--retry-limit", type=int, metavar="N",
        help="withhold the entire retry export if more than N requests qualify",
    )
    parser.add_argument(
        "--retry", metavar="NEW.jsonl",
        help="export explicitly expired requests only. Contains original prompts",
    )
    args = parser.parse_args(argv)
    try:
        report = reconcile(**vars(args))
    except AuditError as exc:
        print(f"batch-reconcile: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
