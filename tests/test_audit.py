import json
import random
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from batch_reconcile import AuditError, reconcile


def request(cid):
    return {"custom_id": cid, "params": {"prompt": "private text"}}


def result(cid, kind="succeeded", stop="end_turn"):
    row = {"custom_id": cid, "result": {"type": kind}}
    if kind == "succeeded":
        row["result"]["message"] = {"stop_reason": stop, "content": "private reply"}
    return row


class Audit(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.write("requests", request("A"), request("B"))
        self.output = self.write("output", result("B"), result("A", "expired"))
        self.retry = self.root / "retry"
        self.meta = {
            "processing_status": "ended",
            "request_counts": {
                "succeeded": 1, "errored": 0, "processing": 0,
                "expired": 1, "canceled": 0,
            },
        }

    def write(self, name, *rows):
        path = self.root / name
        path.write_bytes(b"".join(json.dumps(r).encode() + b"\n" for r in rows))
        return path

    def audit(self, *extra, **kwargs):
        return reconcile(
            self.source, [self.output, *extra], provider="anthropic",
            retry=self.retry, details=True, **kwargs,
        )

    def test_reordered_files(self):
        self.write("output", result("B"))
        errors = self.write("errors", result("A", "expired"))
        report = self.audit(errors)
        self.assertFalse(report["ok"])
        self.assertEqual(report["outcomes"], {"expired": 1, "success": 1})
        self.assertEqual(report["retry_written"], 1)
        self.assertEqual(json.loads(self.retry.read_bytes()), request("A"))
        self.assertEqual(report["findings"], [{
            "request_lines": [1],
            "results": [{"file": 2, "line": 1, "status": "expired"}],
            "status": "expired",
        }])

    def test_crlf_and_escaped_unicode_ids_preserve_expired_bytes(self):
        row = json.dumps(request("ação"), ensure_ascii=False, indent=None).encode()
        self.source.write_bytes(row + b"\r\n" + json.dumps(request("B")).encode() + b"\r\n")
        self.output.write_bytes(json.dumps(result("B")).encode() + b"\r\n" +
                                json.dumps(result("ação", "expired"), ensure_ascii=True).encode())
        report = self.audit()
        self.assertEqual(report["retry_written"], 1)
        self.assertEqual(report["retry_blockers"], [])
        self.assertEqual(self.retry.read_bytes(), row + b"\n")

    def test_decoded_duplicate_ids_block_export(self):
        first = json.dumps(request("ação"), ensure_ascii=False).encode()
        second = json.dumps(request("ação"), ensure_ascii=True).encode()
        self.source.write_bytes(first + b"\r\n" + second)
        self.output.write_bytes(json.dumps(result("ação", "expired")).encode())
        report = self.audit()
        self.assertIn("duplicate_request", report["retry_blockers"])
        self.assertFalse(self.retry.exists())

    def test_retry_limit_never_exports_a_partial_selection(self):
        self.write("output", result("A", "expired"), result("B", "expired"))
        for limit in (0, 1):
            report = self.audit(retry_limit=limit)
            self.assertEqual(report["retry_candidates"], 2)
            self.assertEqual(report["retry_blockers"], ["retry_limit"])
            self.assertEqual(report["retry_written"], 0)
            self.assertFalse(self.retry.exists())
        report = self.audit(retry_limit=2)
        self.assertEqual(report["retry_blockers"], [])
        self.assertEqual(report["retry_written"], 2)
        self.assertEqual(self.retry.read_bytes(), self.source.read_bytes())

    def test_retry_limit_validates_input_and_keeps_other_blockers(self):
        for bad in (True, -1, 0.5, "2"):
            with self.assertRaises(AuditError):
                self.audit(retry_limit=bad)
        self.write("output", result("A", "expired"))
        report = self.audit(retry_limit=0)
        self.assertEqual(report["retry_blockers"], ["missing", "retry_limit"])
        self.assertFalse(self.retry.exists())

    def test_shuffled_many_preserves_original_order(self):
        ids = [f"test-{i}" for i in range(800)]
        self.write("requests", *(request(cid) for cid in ids))
        expired = ids[::11]
        receipts = [
            result(cid, "expired" if cid in expired else "succeeded") for cid in ids
        ]
        random.Random(91).shuffle(receipts)
        self.write("output", *receipts)
        report = self.audit()
        self.assertEqual(report["retry_written"], len(expired))
        saved = self.retry.read_bytes().splitlines()
        self.assertEqual([json.loads(line)["custom_id"] for line in saved], expired)

    def test_preserve_serialization_except_line_endings(self):
        raw = b'{ "custom_id":"A","params":{"value":1.23000} }'
        self.source.write_bytes(raw + b"\r\n" + json.dumps(request("B")).encode())
        self.audit()
        self.assertEqual(self.retry.read_bytes(), raw + b"\n")

    def test_no_payloads_ids_or_paths_in_report(self):
        self.write("requests", request("sensitive-id"))
        self.write("output", result("sensitive-id", stop="max_tokens"))
        report = json.dumps(self.audit())
        for secret in ["sensitive-id", "private text", "private reply", self.root.name]:
            self.assertNotIn(secret, report)
        self.assertFalse(self.retry.exists())

    def test_duplicate_requests_and_results(self):
        self.write("requests", request("A"), request("A"), request("B"))
        report = self.audit(self.write("other", result("B")))
        self.assertEqual(report["duplicate_request_ids"], 1)
        self.assertEqual(report["duplicate_result_ids"], 1)
        self.assertEqual(report["outcomes"], {
            "duplicate_request": 2, "duplicate_result": 1
        })
        self.assertEqual(report["findings"][0]["request_lines"], [1, 2])
        self.assertFalse(self.retry.exists())

    def test_success_elsewhere_prevents_retry(self):
        report = self.audit(self.write("second", result("A")))
        self.assertEqual(report["outcomes"]["duplicate_result"], 1)
        self.assertEqual(report["retry_candidates"], 0)
        self.assertFalse(self.retry.exists())

    def test_equal_totals_can_still_have_missing_and_extra_ids(self):
        self.write("output", result("A", "expired"), result("C"))
        report = self.audit()
        self.assertEqual(report["requests"], report["results"])
        self.assertEqual(report["outcomes"], {"missing": 1, "expired": 1})
        self.assertEqual(report["unexpected_result_rows"], 1)
        self.assertEqual(report["retry_candidates"], 1)
        self.assertEqual(report["retry_blockers"], ["unexpected", "missing"])
        self.assertFalse(self.retry.exists())

    def test_empty_results_are_missing(self):
        self.write("output")
        self.assertEqual(self.audit()["outcomes"], {"missing": 2})
        self.assertFalse(self.retry.exists())

    def test_unknown_result_blocks_entire_export(self):
        self.write("output", result("A", "expired"), result("B", "future"))
        self.assertEqual(self.audit()["retry_blockers"], ["unverified"])
        self.assertFalse(self.retry.exists())

    def test_no_retry_for_errored_canceled_or_truncated(self):
        self.write("requests", request("A"), request("B"), request("C"))
        self.write(
            "output", result("A", "errored"), result("B", "canceled"),
            result("C", stop="max_tokens"),
        )
        self.assertEqual(self.audit()["outcomes"], {
            "failed": 1, "canceled": 1, "truncated": 1,
        })
        self.assertFalse(self.retry.exists())

    def test_strict_json_and_safe_errors(self):
        for bad in [
            b"\n", b"\xff", b"[]", b"null", b"{}", b"{", b'{"custom_id":1}',
            b'{"custom_id":" "}', b'{"custom_id":"x","custom_id":"sensitive"}',
            b'{"custom_id":"sensitive","x":NaN}', b'{"custom_id":"\\ud800"}',
            b'{"custom_id":"x","field":{"k":0,"k":1}}',
        ]:
            self.output.write_bytes(json.dumps(result("B")).encode() + b"\n" + bad)
            with self.subTest(bad=bad), self.assertRaises(AuditError) as error:
                self.audit()
            self.assertIn("results[1] line 2", str(error.exception))
            self.assertNotIn("sensitive", str(error.exception))
            self.assertFalse(self.retry.exists())

    def test_request_file_cannot_be_empty_or_result_shaped(self):
        for rows in [[], [result("A")], [{"custom_id": "A", "params": "text"}]]:
            self.write("requests", *rows)
            with self.assertRaises(AuditError):
                self.audit()

    def test_api_misuse(self):
        for paths in ([], self.output, str(self.output)):
            with self.assertRaises(AuditError):
                reconcile(self.source, paths, provider="anthropic")
        with self.assertRaises(AuditError):
            reconcile(self.source, [self.output], provider="invalid")

    def test_manifest_uses_transport_counts_for_truncation(self):
        self.write("output", result("B", stop="max_tokens"), result("A", "expired"))
        report = self.audit(manifest=self.write("manifest", self.meta))
        self.assertEqual(report["manifest"], "matched")
        self.assertEqual(report["outcomes"]["truncated"], 1)
        self.assertEqual(report["retry_written"], 1)

    def test_manifest_mismatch_or_active_blocks_retry(self):
        for state, check in [("in_progress", "not_terminal"), ("ended", "mismatch")]:
            self.meta["processing_status"] = state
            self.meta["request_counts"]["expired"] = 0
            report = self.audit(manifest=self.write("manifest", self.meta))
            self.assertEqual(report["manifest"], check)
            self.assertFalse(self.retry.exists())

    def test_changed_request_file_never_published(self):
        def mutate():
            yield self.output
            self.write("requests", request("swapped"))

        with self.assertRaisesRegex(AuditError, "changed"):
            reconcile(self.source, mutate(), provider="anthropic", retry=self.retry)
        self.assertFalse(self.retry.exists())
        self.assertFalse(list(self.root.glob(".retry-*")))

    def test_never_overwrite(self):
        self.retry.write_bytes(b"keep")
        with self.assertRaisesRegex(AuditError, "exists"):
            self.audit()
        self.assertEqual(self.retry.read_bytes(), b"keep")
        self.assertFalse(list(self.root.glob(".retry-*")))

    def test_unsupported_link_fails_closed(self):
        with patch("batch_reconcile.audit.os.link", side_effect=OSError("private path")):
            with self.assertRaises(AuditError) as error:
                self.audit()
        self.assertNotIn("private", str(error.exception))
        self.assertFalse(self.retry.exists())
        self.assertFalse(list(self.root.glob(".retry-*")))
