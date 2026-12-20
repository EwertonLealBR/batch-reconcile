"""Offline, line-oriented batch audit."""

from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Iterable, Literal, NamedTuple

from .providers import Outcome, classify, request_shape

PathArg = str | os.PathLike[str]
Provider = Literal["openai", "anthropic"]


class AuditError(ValueError):
    """An input, I/O or usage problem. Messages omit paths, IDs and payloads."""


class Receipt(NamedTuple):
    file: int
    line: int
    outcome: Outcome


@dataclass(slots=True)
class Group:
    requests: list[int] = field(default_factory=list)
    results: list[Receipt] = field(default_factory=list)

    def status(self) -> str:
        if not self.requests:
            return "unexpected"
        if len(self.requests) > 1:
            return "duplicate_request"
        if not self.results:
            return "missing"
        if len(self.results) > 1:
            return "duplicate_result"
        return self.results[0].outcome.status


def _unique_keys(pairs: list) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError()
        obj[key] = value
    return obj


def _reject_constant(_: str) -> None:
    raise ValueError()


def _object(raw: bytes, where: str) -> dict:
    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_keys,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        raise AuditError(f"{where}: invalid UTF-8 JSON or duplicate key") from None
    if not isinstance(value, dict):
        raise AuditError(f"{where}: expected an object")
    return value


def _rows(path: Path, label: str, digest=None):
    with path.open("rb") as source:
        for line, raw in enumerate(source, 1):
            if digest is not None:
                digest.update(raw)
            where = f"{label} line {line}"
            row = _object(raw, where)
            cid = row.get("custom_id")
            if not isinstance(cid, str) or not cid.strip():
                raise AuditError(f"{where}: expected a nonempty string custom_id")
            try:
                cid.encode("utf-8")
            except UnicodeError:
                raise AuditError(f"{where}: invalid custom_id encoding") from None
            yield line, cid, row


def _manifest_check(
    provider: Provider, path: Path, total: int, receipts: Counter, expired: int
) -> str:
    meta = _object(path.read_bytes(), "manifest")
    counts = meta.get("request_counts")
    if not isinstance(counts, dict):
        raise AuditError("manifest: expected request_counts")

    if provider == "openai":
        status = meta.get("status")
        if status == "failed":
            return "validation_failed"
        if status not in ("completed", "expired", "cancelled"):
            return "not_terminal"
        if expired and status != "expired":
            return "mismatch"
        expected = {"total": total, "completed": receipts["completed"]}
        if status == "completed":
            expected["failed"] = receipts["failed"]
        else:
            # Do not assume expired/canceled items count as failed HTTP requests.
            failed = counts.get("failed")
            if type(failed) is not int or not 0 <= failed <= total - expected["completed"]:
                return "mismatch"
    else:
        if meta.get("processing_status") != "ended":
            return "not_terminal"
        expected = {
            key: receipts[key] for key in ("succeeded", "errored", "canceled", "expired")
        }
        expected["processing"] = 0
        if sum(expected.values()) != total:
            return "mismatch"
    if any(
        type(counts.get(key)) is not int or counts[key] != n
        for key, n in expected.items()
    ):
        return "mismatch"
    return "matched"


def _export(source: Path, target: Path, lines: set[int], digest: bytes) -> None:
    """Stage a second pass and publish only if the input is unchanged."""
    current = sha256()
    tmp = NamedTemporaryFile(dir=target.parent, prefix=".retry-", delete=False)
    try:
        with tmp, source.open("rb") as stream:
            for number, raw in enumerate(stream, 1):
                current.update(raw)
                if number in lines:
                    tmp.write(raw.rstrip(b"\r\n") + b"\n")
        if current.digest() != digest:
            raise AuditError("request file changed during audit")
        # A link creates the destination atomically and fails if it already exists.
        try:
            os.link(tmp.name, target)
        except FileExistsError:
            raise AuditError("retry destination exists, refusing to overwrite") from None
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def reconcile(
    requests: PathArg,
    results: Iterable[PathArg],
    *,
    provider: Provider,
    manifest: PathArg | None = None,
    retry: PathArg | None = None,
    retry_limit: int | None = None,
    details: bool = False,
) -> dict:
    """Audit one batch and optionally export only unambiguous expired requests.

    Pass results in a list, including any separate error files. The returned
    JSON-compatible report never includes prompts, paths, IDs or generations.
    A report with ok=False is still a completed audit, not an AuditError.
    If more than retry_limit requests qualify, the entire export is withheld.
    """
    if provider not in ("openai", "anthropic"):
        raise AuditError("provider must be openai or anthropic")
    if isinstance(results, (str, bytes, os.PathLike)):
        raise AuditError("pass result paths as a list")
    if retry_limit is not None and (type(retry_limit) is not int or retry_limit < 0):
        raise AuditError("retry_limit must be a non-negative integer")
    try:
        return _reconcile(
            Path(requests), results, provider, manifest, retry, details, retry_limit
        )
    except (OSError, UnicodeError):
        raise AuditError("file operation failed, check paths, permissions and link support") from None


def _reconcile(
    source: Path, results: Iterable[PathArg], provider: Provider,
    manifest: PathArg | None, retry: PathArg | None, details: bool,
    retry_limit: int | None,
) -> dict:
    groups: dict[str, Group] = defaultdict(Group)
    digest = sha256()
    request_count = 0
    for line, cid, row in _rows(source, "requests", digest):
        if not request_shape(provider, row):
            raise AuditError(f"requests line {line}: wrong provider or request envelope")
        groups[cid].requests.append(line)
        request_count += 1
    if not request_count:
        raise AuditError("empty request file")

    receipt_counts: Counter = Counter()
    result_files = 0
    for result_files, path in enumerate(results, 1):
        for line, cid, row in _rows(Path(path), f"results[{result_files}]"):
            outcome = classify(provider, row)
            groups[cid].results.append(Receipt(result_files, line, outcome))
            receipt_counts[outcome.counter] += 1
    if not result_files:
        raise AuditError("at least one results file is required")

    outcomes: Counter = Counter()
    candidates: set[int] = set()
    duplicate_requests = duplicate_results = unexpected = 0
    findings = []
    for group in groups.values():
        status = group.status()
        duplicate_requests += len(group.requests) > 1
        duplicate_results += len(group.results) > 1
        if status == "unexpected":
            unexpected += len(group.results)
        else:
            outcomes[status] += len(group.requests)
        if status == "expired":
            candidates.add(group.requests[0])
        if details and status != "success":
            findings.append({
                "status": status,
                "request_lines": group.requests,
                "results": [
                    {"file": r.file, "line": r.line, "status": r.outcome.status}
                    for r in group.results
                ],
            })

    check = (
        _manifest_check(
            provider, Path(manifest), request_count, receipt_counts, len(candidates)
        )
        if manifest is not None else "not_provided"
    )
    blockers = [
        name for name, present in (
            ("duplicate_request", duplicate_requests),
            ("duplicate_result", duplicate_results),
            ("unexpected", unexpected),
            ("missing", outcomes["missing"]),
            ("unverified", outcomes["unverified"]),
            ("manifest", check not in ("matched", "not_provided")),
            ("retry_limit", retry_limit is not None and len(candidates) > retry_limit),
        ) if present
    ]
    written = 0
    if retry is not None and candidates and not blockers:
        _export(source, Path(retry), candidates, digest.digest())
        written = len(candidates)

    report = {
        "provider": provider,
        "ok": not blockers and outcomes["success"] == request_count,
        "requests": request_count,
        "results": sum(receipt_counts.values()),
        "outcomes": dict(sorted(outcomes.items())),
        "duplicate_request_ids": duplicate_requests,
        "duplicate_result_ids": duplicate_results,
        "unexpected_result_rows": unexpected,
        "manifest": check,
        "retry_blockers": blockers,
        "retry_candidates": len(candidates),
        "retry_written": written,
    }
    if details:
        report["findings"] = findings
    return report
