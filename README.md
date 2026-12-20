# batch-reconcile

[Português do Brasil](README.pt-BR.md) · [Contribute](CONTRIBUTING.md) · Python 3.10+ · MIT

**Find out which requests actually came back before you pay for another batch.**

Match downloaded [OpenAI Batch](https://developers.openai.com/api/docs/guides/batch)
or [Anthropic Message Batches](https://platform.claude.com/docs/en/build-with-claude/batch-processing)
results against your original requests by `custom_id`. Run it offline, even on a machine
without a provider SDK. It makes no API calls and needs no API key or third-party runtime package.

A batch with three requests and three results may still be missing one ID.
And a successful HTTP response can contain a truncated generation. This tool
checks both situations and keeps missing, ambiguous and truncated requests out of a retry file.

## Try it in the checkout

From the repository root, replace `python` with `python3` or `py` if needed.
The fixtures use fictitious models and shortened envelopes.

```sh
python -m batch_reconcile openai examples/openai/requests.jsonl examples/openai/output.jsonl examples/openai/errors.jsonl --manifest examples/openai/batch.json --details
```

This example **exits 1 by design**. Its report points to these lines, counted from 1.

| Request | Result | Outcome | Next action |
| --- | --- | --- | --- |
| 1 | Output line 2 | success | Keep |
| 2 | Errors line 1 | expired | Review for resubmission |
| 3 | Output line 1 | truncated | Review the generation limit |

To write the single expired request, repeat the command with
`--retry retry.jsonl` in a private working directory. Use a **new filename**
and check `retry_written` every time. A previous file with the same name can
still exist when the current audit writes nothing.

The second example exits 0. Both results arrived in reverse order.

```sh
python -m batch_reconcile anthropic examples/anthropic/requests.jsonl examples/anthropic/results.jsonl --manifest examples/anthropic/batch.json
```

Optional installation from a local checkout in a virtual environment uses
`python -m pip install .` and provides `batch-reconcile`. Pip may fetch
setuptools for the build. Running from source needs no installation.

## Check IDs before building the prompts

If the IDs come from document names, a single dot in `doc.1` can stop an Anthropic
batch at submission. Check them before retrieving the documents or building prompts.

```python
from batch_reconcile.check_ids import check_ids

report = check_ids("anthropic", ["doc-1", "doc.2", "doc-1"])
assert report["examples"] == [
    {"reason": "anthropic_format", "line": 2},
    {"reason": "duplicate", "line": 3, "first_line": 1},
]
```

For a file, use one JSON object per line. Only `custom_id` is needed.
Use `-` to read JSONL from stdin. For Anthropic, pass the individual requests,
one per line, before wrapping them in the API's `requests` array.

```sh
python -m batch_reconcile.check_ids anthropic examples/anthropic/requests.jsonl
```

Both checks require unique, nonblank UTF-8 strings and at least one row.
[Anthropic](https://platform.claude.com/docs/en/api/messages/batches/create)
allows 1–64 ASCII letters, digits, underscores or hyphens and up to 100,000 requests.
[OpenAI](https://developers.openai.com/api/reference/resources/batches/methods/create)
allows up to 50,000 requests. The Anthropic character rule applies only to Anthropic.
The checker never trims, rewrites or prints an ID.

Exit 0 means the ID and row checks passed. Exit 1 reports counts and the first
20 findings. A row can have multiple findings. Reading stops on the first excess
row (`stopped_at_limit`). File or JSON errors exit 2. This does not check payloads,
file size, model limits or acceptance by the provider. Auditing saved results
still uses the original IDs, including historical formats.

## Limit a retry export

```sh
python -m batch_reconcile openai examples/openai/requests.jsonl examples/openai/output.jsonl examples/openai/errors.jsonl --manifest examples/openai/batch.json --retry-limit 0
```

Expect exit 1, one candidate, `retry_limit` in `retry_blockers` and zero written lines. Set the limit to the largest number of expired requests you are willing to review. If more qualify, the entire export is withheld. Combining `--retry-limit 10` with `--retry NEW.jsonl` never selects just the first ten of a larger set. Without `--retry` the command only previews the decision. The API keyword is `retry_limit`. The default has no cap. This is a request count, not a price estimate.

## Audit your own files

```text
python -m batch_reconcile PROVIDER REQUESTS RESULTS [RESULTS ...] [--manifest BATCH.json] [--details] [--retry-limit N] [--retry NEW.jsonl]
```

Use immutable exports from **one finished batch**, including all output
and error files. The program cannot prove batch identity if two batches reused
the same IDs. Keep the source files unchanged during the audit.

- `openai` takes the original JSONL submission with `custom_id`, `method: POST`,
  a `/v1/` URL and a `body` object. Supply the downloaded output and separate
  error file when available. Multiple result shards are allowed.
- `anthropic` takes one member of the original `requests` array per JSONL line,
  including `custom_id` and the `params` object. Pass the downloaded result JSONL.
  An exported retry file has the same per-line format. To submit it manually,
  collect its objects into a new `requests` array.
- Use UTF-8 without a BOM. Each line must be a JSON object with a nonblank string
  ID. Matching is exact and case-sensitive. Blank lines, duplicate JSON keys,
  invalid JSON constants and malformed request envelopes stop the audit.
  An empty results file represents zero receipts.
- `--manifest` accepts the provider's batch metadata object. OpenAI checks
  `request_counts.total` and `completed`, plus exact `failed` for completed batches.
  For expired or canceled batches the failed count only has to fit the remaining
  total. An explicit expiry requires `status: expired` when metadata is supplied.
  Anthropic checks `processing_status: ended` and all five counts.
  Provider totals can count a truncated or refused response as completed.
- `--details` gives non-success groups with request line numbers and result
  locations. `file: 2` refers to the second results argument, regardless of name.
  Reports omit paths, IDs, prompts, error messages and model outputs.

## Reading the JSON in CI

| Field | Meaning |
| --- | --- |
| `ok` | Every request has one recognized success and no blocking discrepancy |
| `outcomes` | Counts per request line. Absent categories are zero |
| `duplicate_request_ids`, `duplicate_result_ids` | Number of distinct repeated IDs on each side |
| `unexpected_result_rows` | Result lines whose ID was never requested |
| `manifest` | `not_provided`, `matched`, `mismatch`, `validation_failed` or `not_terminal` |
| `retry_candidates`, `retry_written` | Unique expired requests before global checks, and lines actually exported |
| `retry_blockers` | Reasons the entire export was withheld |

A repeated request takes precedence over a repeated result, then a missing result.
Each repeated input line counts toward `duplicate_request`. Extra receipts
do not increase request totals. The separate duplicate counters preserve overlaps.

| Exit | Meaning |
| --- | --- |
| 0 | Clean audit, JSON on stdout |
| 1 | Audit finished with findings, JSON on stdout. An export may have succeeded |
| 2 | Invalid input, usage or file operation. See stderr |

### What counts as a success?

The tool checks delivery and common stop signals. It flags `truncated`,
`refused`, `filtered`, `incomplete`, `failed`, `canceled` and `expired` separately.
An OpenAI status code of zero, an unknown format or an unfamiliar stop reason
can yield `unverified`. Checks cover Chat Completions choices, Responses output,
nonempty embedding or moderation arrays, and Anthropic message stop reasons.
A tool call can count as delivered. Validate generated JSON, content, tool
execution and business rules separately. The tool has no billing information.

### Why such a small retry file?

Only OpenAI `response: null` with `error.code: batch_expired`, or Anthropic
`result.type: expired`, are eligible. Timeouts, 429s, server errors and canceled
requests require manual review. A missing result might already have been billed.
Any duplicate, unexpected, missing or unverified record, or inconsistent
metadata, blocks the **entire** export. No candidates means no new file.

Export preserves request order and original bytes except line endings (LF).
The reader verifies the request file on a second pass before linking the staged
file to its destination. It never replaces an existing path. Export requires a
filesystem supporting hard links. Keep the directory private. The retry file and
any temporary file left by an interrupted process contain original requests.

## Python API

```python
from batch_reconcile import AuditError, reconcile

try:
    report = reconcile(
        "examples/openai/requests.jsonl",
        ["examples/openai/output.jsonl", "examples/openai/errors.jsonl"],
        provider="openai",
        details=True,
    )
except AuditError as exc:
    raise SystemExit(str(exc))

assert report["outcomes"] == {"expired": 1, "success": 1, "truncated": 1}
assert report["retry_written"] == 0
```

The optional `manifest=` and `retry=` arguments take paths. Reports are JSON-compatible
dictionaries. Audit findings return normally. File and format errors raise `AuditError`.

## Reproduce the checks

```sh
python -m unittest discover -v
python -m benchmarks.smoke
```

The smoke test generates 50,000 synthetic requests and reversed receipts in a
temporary directory, verifies all 394 selected rows and reports traced Python
allocations and elapsed time. Allow about 80 MB of temporary storage. JSONL
is read one line at a time. Memory grows with ID lengths, line references,
the largest record and optional findings. Run only on trusted, size-bounded exports.

Independent project. See the [contribution guide](CONTRIBUTING.md) for safe fixtures and open questions.
