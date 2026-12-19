"""Exercise the real JSONL reader and exporter without downloading a dataset."""

import json
import tempfile
import time
import tracemalloc
from pathlib import Path

from batch_reconcile import reconcile

ROWS = 50_000
PERIOD = 127


def generate(requests: Path, output: Path) -> None:
    with requests.open("w", encoding="utf-8", newline="\n") as inputs:
        for i in range(ROWS):
            row = {
                "custom_id": str(i),
                "method": "POST",
                "url": "/v1/responses",
                "body": {"model": "example-model", "input": "x" * 1024},
            }
            inputs.write(json.dumps(row) + "\n")
    with output.open("w", encoding="utf-8", newline="\n") as results:
        for i in reversed(range(ROWS)):
            if i % PERIOD:
                row = {
                    "custom_id": str(i),
                    "response": {
                        "status_code": 200,
                        "body": {
                            "status": "completed",
                            "output": [{"type": "message", "content": [
                                {"type": "output_text", "text": "y" * 256}
                            ]}],
                        },
                    },
                    "error": None,
                }
            else:
                row = {
                    "custom_id": str(i), "response": None,
                    "error": {"code": "batch_expired"},
                }
            results.write(json.dumps(row) + "\n")


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        requests = root / "requests.jsonl"
        output = root / "output.jsonl"
        retry = root / "retry.jsonl"
        generate(requests, output)
        tracemalloc.start()
        start = time.perf_counter()
        report = reconcile(requests, [output], provider="openai", retry=retry)
        elapsed = time.perf_counter() - start
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        with retry.open("rb") as rows:
            exported = [int(json.loads(row)["custom_id"]) for row in rows]
        expected = list(range(0, ROWS, PERIOD))
        if exported != expected or report["retry_written"] != len(expected):
            raise RuntimeError("wrong export contents or ordering")
        if report["outcomes"] != {"expired": len(expected), "success": ROWS - len(expected)}:
            raise RuntimeError("unexpected outcome counts")
        print(json.dumps({
            "requests": ROWS,
            "input_bytes": requests.stat().st_size + output.stat().st_size,
            "verified_retry_rows": len(expected),
            "audit_seconds_with_tracing": round(elapsed, 3),
            "peak_traced_bytes": peak,
        }, indent=2))


if __name__ == "__main__":
    main()
