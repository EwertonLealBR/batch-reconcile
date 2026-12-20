import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase

from batch_reconcile import AuditError
from batch_reconcile.check_ids import check_ids


class CheckIds(TestCase):
    def test_provider_boundaries(self):
        ids = ["a", "A", "A0_-" * 16, "_", "-"]
        self.assertTrue(check_ids("anthropic", iter(ids))["ok"])
        bad = ["a.b", "x" * 65, "ok\n", " x", "é", "０", "a/b", "x\r"]
        report = check_ids("anthropic", bad)
        self.assertEqual(report["counts"], {"anthropic_format": len(bad)})
        self.assertEqual([e["line"] for e in report["examples"]], list(range(1, 9)))
        self.assertTrue(check_ids("openai", ["a.b", "x" * 65, "é"])["ok"])

    def test_same_value_and_format_are_independent(self):
        report = check_ids("anthropic", ["a.b", "A", "a.b", "a.b"])
        self.assertEqual(report["counts"], {"anthropic_format": 3, "duplicate": 2})
        self.assertEqual([e["first_line"] for e in report["examples"]
                          if e["reason"] == "duplicate"], [1, 1])
        self.assertNotIn("a.b", json.dumps(report))

    def test_missing_bad_types_and_surrogates(self):
        for provider in ("openai", "anthropic"):
            report = check_ids(provider, [None, True, 1, {}, [], "", "\t", "\ud800"])
            self.assertFalse(report["ok"])
            self.assertEqual(report["counts"], {"invalid_id": 8})

    def test_usage_errors(self):
        for provider, values in (("unknown", []), ("openai", "abc"), ("anthropic", b"x")):
            with self.assertRaises(AuditError):
                check_ids(provider, values)

    def test_empty_and_capped_examples(self):
        self.assertEqual(check_ids("openai", [])["counts"], {"empty": 1})
        report = check_ids("anthropic", ["x"] * 100)
        self.assertEqual(report["counts"], {"duplicate": 99})
        self.assertEqual(len(report["examples"]), 20)
        self.assertEqual(report["examples"][-1]["line"], 21)

    def test_request_limits_and_early_stop(self):
        for provider, limit in (("openai", 50_000), ("anthropic", 100_000)):
            def ids(count):
                yield from map(str, range(count))
                if count > limit:
                    self.fail("should stop at first excess row")

            self.assertTrue(check_ids(provider, ids(limit))["ok"])
            report = check_ids(provider, ids(limit + 1))
            self.assertFalse(report["ok"])
            self.assertEqual(report["counts"], {"too_many": 1})
            self.assertEqual(report["lines_read"], limit + 1)
            self.assertTrue(report["stopped_at_limit"])

    def cli(self, data, *args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "batch_reconcile.check_ids", "anthropic", *args],
            cwd=Path(__file__).resolve().parents[1], input=data, capture_output=True, timeout=15,
        )

    def test_decodes_json_once_and_keeps_input_private(self):
        data = (b'{"custom_id":"secret","params":{"prompt":"private"}}\r\n'
                b'{"custom_id":"secr\\u0065t"}\r\n{"custom_id":"x\\n"}\r\n{}')
        result = self.cli(data, "-")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(json.loads(result.stdout)["counts"],
                         {"duplicate": 1, "anthropic_format": 1, "invalid_id": 1})
        self.assertNotIn(b"secret", result.stdout)
        self.assertNotIn(b"private", result.stdout)

    def test_bad_file_and_bad_json(self):
        for data in (b'{}\n\n', b'{"custom_id":"secret","custom_id":"secret"}', b'\xff', b'[]'):
            result = self.cli(data, "-")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(result.stdout, b"")
            self.assertNotIn(b"secret", result.stderr)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "secret.jsonl"
            result = self.cli(b"", path)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b"secret", result.stderr)
            path.write_bytes(b'{"custom_id":"A_b-1"}')
            result = self.cli(b"", path)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["ok"])
            self.assertEqual(path.read_bytes(), b'{"custom_id":"A_b-1"}')
            self.assertEqual(list(path.parent.iterdir()), [path])
