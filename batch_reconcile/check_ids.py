"""Check planned request IDs before retrieval or submission, without rewriting them."""

import argparse
from collections import Counter
from collections.abc import Iterable
import json
from pathlib import Path
import re
import sys

from .audit import AuditError, Provider, _object

LIMITS = {"openai": 50_000, "anthropic": 100_000}
ANTHROPIC_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")


def check_ids(provider: Provider, values: Iterable[object]) -> dict:
    """Check a single batch of decoded IDs in order. Line numbers start at one."""
    if provider not in LIMITS:
        raise AuditError("expected openai or anthropic")
    if isinstance(values, (str, bytes)):
        raise AuditError("expected a sequence of IDs, not a single string")

    counts: Counter[str] = Counter()
    examples = []
    first: dict[str, int] = {}

    def flag(reason: str, **location: int) -> None:
        counts[reason] += 1
        if len(examples) < 20:
            examples.append({"reason": reason, **location})

    line = 0
    for line, value in enumerate(values, 1):
        if line > LIMITS[provider]:
            flag("too_many", line=line)
            break
        if not isinstance(value, str) or not value.strip():
            flag("invalid_id", line=line)
            continue
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            flag("invalid_id", line=line)
            continue
        if provider == "anthropic" and not ANTHROPIC_ID.fullmatch(value):
            flag("anthropic_format", line=line)
        previous = first.setdefault(value, line)
        if previous != line:
            flag("duplicate", line=line, first_line=previous)
    if not line:
        flag("empty")
    return {
        "ok": not counts, "provider": provider, "lines_read": line,
        "limit": LIMITS[provider], "stopped_at_limit": "too_many" in counts,
        "counts": dict(counts), "examples": examples,
    }


def _ids(source: Iterable[bytes]):
    for line, raw in enumerate(source, 1):
        yield _object(raw, f"requests line {line}").get("custom_id")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check only custom IDs and request count. Never sends requests.",
        epilog="Exit 0: clean. 1: review findings. 2: input or file error.",
        allow_abbrev=False,
    )
    parser.add_argument("provider", choices=tuple(LIMITS))
    parser.add_argument("requests", help="JSONL with custom_id per line, or - for stdin")
    args = parser.parse_args(argv)
    try:
        if args.requests == "-":
            report = check_ids(args.provider, _ids(sys.stdin.buffer))
        else:
            with Path(args.requests).open("rb") as source:
                report = check_ids(args.provider, _ids(source))
    except AuditError as exc:
        print(f"check_ids: {exc}", file=sys.stderr)
        return 2
    except OSError:
        print("check_ids: cannot read input", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
