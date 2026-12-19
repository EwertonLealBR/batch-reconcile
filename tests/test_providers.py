from unittest import TestCase

from batch_reconcile.providers import Outcome, classify, request_shape


def response(body, status=200):
    return {"response": {"status_code": status, "body": body}, "error": None}


class OpenAI(TestCase):
    def test_transport_and_error_shapes(self):
        for status in (0, -1, True, None, "200", 100, 600):
            with self.subTest(status=status):
                self.assertEqual(
                    classify("openai", response({"data": [1]}, status)),
                    Outcome("unverified", "unknown"),
                )
        for status in (400, 403, 429, 500, 503):
            with self.subTest(status=status):
                self.assertEqual(
                    classify("openai", response({"error": {}}, status)),
                    Outcome("failed", "failed"),
                )
        self.assertEqual(
            classify("openai", response({"error": {"code": "bad_request"}})),
            Outcome("failed", "completed"),
        )

    def test_expiry_requires_explicit_null_response(self):
        row = {"error": {"code": "batch_expired"}}
        self.assertNotEqual(classify("openai", row).status, "expired")
        row["response"] = None
        self.assertEqual(classify("openai", row).status, "expired")
        row["response"] = {"status_code": 200, "body": {"data": [1]}}
        self.assertEqual(classify("openai", row).status, "unverified")

    def test_chat_checks_all_choices(self):
        for reason, expected in [
            ("length", "truncated"),
            ("content_filter", "filtered"),
            ("tool_calls", "success"),
            ("function_call", "success"),
            ("stop", "success"),
            ("other", "unverified"),
            (None, "unverified"),
        ]:
            choices = [{"finish_reason": "stop"}, {"finish_reason": reason}]
            with self.subTest(reason=reason):
                self.assertEqual(
                    classify("openai", response({"choices": choices})),
                    Outcome(expected, "completed"),
                )

    def test_refusals(self):
        for body in [
            {"choices": [{"message": {"refusal": "No"}, "finish_reason": "stop"}]},
            {"status": "completed", "output": [{"content": [{"type": "refusal"}]}]},
        ]:
            self.assertEqual(classify("openai", response(body)).status, "refused")

    def test_incomplete(self):
        for reason, expected in [
            ("max_output_tokens", "truncated"),
            ("content_filter", "filtered"),
            (None, "incomplete"),
        ]:
            body = {"status": "incomplete", "incomplete_details": {"reason": reason}}
            self.assertEqual(classify("openai", response(body)).status, expected)

    def test_unrecognized_shapes_need_review(self):
        for body in [
            {}, [], None, {"choices": []}, {"output": []}, {"data": []},
            {"choices": [None]}, {"output": [1], "status": "queued"},
            {"output": [None], "status": "completed"}, {"data": ["bad"]},
            {"results": [{}]}, {"results": [{"flagged": False}, None]},
        ]:
            self.assertEqual(classify("openai", response(body)).status, "unverified")

    def test_non_generation_endpoints(self):
        for body in ({"data": [{"embedding": [0.1]}]}, {"results": [{"flagged": False}]}):
            self.assertEqual(classify("openai", response(body)).status, "success")


class Anthropic(TestCase):
    def test_stop_reasons(self):
        for stop, expected in [
            ("end_turn", "success"),
            ("stop_sequence", "success"),
            ("tool_use", "success"),
            ("max_tokens", "truncated"),
            ("model_context_window_exceeded", "truncated"),
            ("refusal", "refused"),
            ("pause_turn", "incomplete"),
            (None, "unverified"),
            ("unknown", "unverified"),
        ]:
            with self.subTest(stop=stop):
                row = {"result": {"type": "succeeded", "message": {"stop_reason": stop}}}
                self.assertEqual(
                    classify("anthropic", row), Outcome(expected, "succeeded")
                )

    def test_result_kinds(self):
        for kind, expected in [
            ("errored", "failed"),
            ("canceled", "canceled"),
            ("expired", "expired"),
            ("succeeded", "unverified"),
            ("other", "unverified"),
        ]:
            self.assertEqual(
                classify("anthropic", {"result": {"type": kind}}).status, expected
            )

    def test_mixed_or_conflicting_result_envelopes(self):
        for row in [
            {"result": {"type": "expired", "message": {}}},
            {"result": {"type": "expired"}, "response": None},
            {"result": {"type": "succeeded", "error": {}, "message": {}}},
        ]:
            self.assertEqual(classify("anthropic", row).status, "unverified")
            self.assertEqual(classify("openai", row).status, "unverified")

    def test_request_envelopes_are_not_interchangeable(self):
        self.assertFalse(request_shape("openai", {"params": {}}))
        self.assertFalse(request_shape("anthropic", {"body": {}}))
        self.assertFalse(request_shape("anthropic", {"params": {}, "result": {}}))
