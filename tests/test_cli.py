import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase

from batch_reconcile import reconcile

ROOT = Path(__file__).resolve().parents[1]
OPENAI = ROOT / "examples/openai"
ANTHROPIC = ROOT / "examples/anthropic"


class CommandLine(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.retry = self.folder / "retry.jsonl"

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "batch_reconcile", *args],
            cwd=ROOT, capture_output=True, text=True, timeout=15,
        )

    def test_clean_example(self):
        run = self.run_cli(
            "anthropic", ANTHROPIC / "requests.jsonl", ANTHROPIC / "results.jsonl",
            "--manifest", ANTHROPIC / "batch.json", "--retry", self.retry,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["outcomes"], {"success": 2})
        self.assertNotIn("findings", report)
        self.assertFalse(self.retry.exists())

    def test_preview_and_cap_retry_export(self):
        args = ("openai", OPENAI / "requests.jsonl", OPENAI / "output.jsonl",
                OPENAI / "errors.jsonl", "--manifest", OPENAI / "batch.json")
        for export in ((), ("--retry", self.retry)):
            run = self.run_cli(*args, "--retry-limit", "0", *export)
            self.assertEqual(run.returncode, 1, run.stderr)
            self.assertEqual(json.loads(run.stdout)["retry_blockers"], ["retry_limit"])
            self.assertFalse(self.retry.exists())
        self.assertEqual(self.run_cli(*args, "--retry-limit", "-1").returncode, 2)

    def test_export_example(self):
        run = self.run_cli(
            "openai", OPENAI / "requests.jsonl",
            OPENAI / "output.jsonl", OPENAI / "errors.jsonl",
            "--manifest", OPENAI / "batch.json", "--details", "--retry", self.retry,
        )
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertFalse(run.stderr)
        self.assertNotIn("sample-", run.stdout)
        report = json.loads(run.stdout)
        self.assertEqual(report["outcomes"], {
            "success": 1, "truncated": 1, "expired": 1
        })
        self.assertEqual(report["manifest"], "matched")
        self.assertEqual(report["retry_written"], 1)
        self.assertEqual(json.loads(self.retry.read_bytes())["custom_id"], "sample-b")

    def test_missing_error_file(self):
        run = self.run_cli("openai", OPENAI / "requests.jsonl", OPENAI / "output.jsonl")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertEqual(json.loads(run.stdout)["retry_blockers"], ["missing"])

    def test_missing_file_errors_are_redacted(self):
        run = self.run_cli(
            "openai", OPENAI / "requests.jsonl", self.folder / "private-name.jsonl",
        )
        self.assertEqual(run.returncode, 2)
        self.assertFalse(run.stdout)
        self.assertNotIn("private-name", run.stderr)
        self.assertNotIn("Traceback", run.stderr)

    def test_no_abbreviated_retry_flag(self):
        run = self.run_cli(
            "openai", OPENAI / "requests.jsonl",
            OPENAI / "output.jsonl", OPENAI / "errors.jsonl",
            "--ret", self.retry,
        )
        self.assertEqual(run.returncode, 2)
        self.assertFalse(self.retry.exists())

    def test_inconsistent_manifest_prevents_export(self):
        for status, completed, failed, expected in [
            ("completed", 2, 1, "mismatch"),
            ("expired", 1, 1, "mismatch"),
            ("expired", 2, 2, "mismatch"),
            ("expired", 2, True, "mismatch"),
            ("finalizing", 2, 1, "not_terminal"),
            ("failed", 2, 1, "validation_failed"),
        ]:
            meta = {
                "status": status,
                "request_counts": {"total": 3, "completed": completed, "failed": failed},
            }
            manifest = self.folder / "batch.json"
            manifest.write_text(json.dumps(meta), encoding="utf-8")
            with self.subTest(meta=meta):
                report = reconcile(
                    OPENAI / "requests.jsonl",
                    [OPENAI / "output.jsonl", OPENAI / "errors.jsonl"],
                    provider="openai", manifest=manifest, retry=self.retry,
                )
                self.assertEqual(report["manifest"], expected)
                self.assertEqual(report["retry_blockers"], ["manifest"])
                self.assertFalse(self.retry.exists())

    def test_fully_completed_manifest(self):
        requests = self.folder / "requests.jsonl"
        requests.write_bytes(
            (OPENAI / "requests.jsonl").read_bytes().splitlines()[0] + b"\n"
        )
        output = self.folder / "output.jsonl"
        output.write_bytes(
            (OPENAI / "output.jsonl").read_bytes().splitlines()[1] + b"\n"
        )
        manifest = self.folder / "batch.json"
        manifest.write_text(json.dumps({
            "status": "completed",
            "request_counts": {"total": 1, "completed": 1, "failed": 0},
        }), encoding="utf-8")
        report = reconcile(requests, [output], provider="openai", manifest=manifest)
        self.assertTrue(report["ok"])
        self.assertEqual(report["manifest"], "matched")
