"""Classify provider envelopes without retaining text from them."""

from typing import NamedTuple


class Outcome(NamedTuple):
    status: str
    # Provider accounting treats a truncated generation as a successful request.
    counter: str


def _objects(value: object) -> bool:
    return (
        isinstance(value, list) and bool(value)
        and all(isinstance(item, dict) and item for item in value)
    )


def _has_refusal(output: list) -> bool:
    for item in output:
        content = item.get("content")
        if isinstance(content, list) and any(
            isinstance(block, dict) and block.get("type") == "refusal"
            for block in content
        ):
            return True
    return False


def _generation(body: object) -> str:
    if not isinstance(body, dict) or not body:
        return "unverified"
    if body.get("error") is not None or body.get("status") == "failed":
        return "failed"

    if "choices" in body:
        choices = body["choices"]
        if not _objects(choices):
            return "unverified"
        reasons = [c.get("finish_reason") for c in choices]
        if "content_filter" in reasons:
            return "filtered"
        if any(
            isinstance(c.get("message"), dict) and c["message"].get("refusal")
            for c in choices
        ):
            return "refused"
        if "length" in reasons:
            return "truncated"
        if not all(r in ("stop", "tool_calls", "function_call") for r in reasons):
            return "unverified"
        return "success"

    if body.get("status") == "incomplete":
        details = body.get("incomplete_details")
        reason = details.get("reason") if isinstance(details, dict) else None
        if reason == "max_output_tokens":
            return "truncated"
        if reason == "content_filter":
            return "filtered"
        return "incomplete"
    if body.get("status") in ("cancelled", "canceled"):
        return "canceled"
    if "output" in body or body.get("object") == "response":
        output = body.get("output")
        if not _objects(output):
            return "unverified"
        if _has_refusal(output):
            return "refused"
        return "success" if body.get("status") == "completed" else "unverified"

    # Embeddings and moderations have no generation finish reason.
    for name in ("data", "results"):
        if _objects(body.get(name)):
            return "success"
    return "unverified"


def _openai(row: dict) -> Outcome:
    response, error = row.get("response"), row.get("error")
    if "result" in row or (response is not None and error is not None):
        return Outcome("unverified", "unknown")
    if isinstance(error, dict) and error:
        code = error.get("code")
        if code == "batch_expired" and "response" in row:
            return Outcome("expired", "failed")
        if code in ("batch_cancelled", "batch_canceled"):
            return Outcome("canceled", "failed")
        return Outcome("failed", "failed")
    if not isinstance(response, dict):
        return Outcome("unverified", "unknown")
    status = response.get("status_code")
    if type(status) is not int or not 200 <= status <= 599:
        return Outcome("unverified", "unknown")
    if status >= 300:
        return Outcome("failed", "failed")
    return Outcome(_generation(response.get("body")), "completed")


def _anthropic(row: dict) -> Outcome:
    result = row.get("result")
    if not isinstance(result, dict) or "response" in row or "error" in row:
        return Outcome("unverified", "unknown")
    kind = result.get("type")
    if kind in ("expired", "canceled"):
        if "message" in result or "error" in result:
            return Outcome("unverified", "unknown")
        return Outcome(kind, kind)
    if kind == "errored" and "message" not in result:
        return Outcome("failed", "errored")
    if kind != "succeeded" or "error" in result:
        return Outcome("unverified", "unknown")

    message = result.get("message")
    stop = message.get("stop_reason") if isinstance(message, dict) else None
    if stop in ("max_tokens", "model_context_window_exceeded"):
        return Outcome("truncated", "succeeded")
    if stop == "refusal":
        return Outcome("refused", "succeeded")
    if stop == "pause_turn":
        return Outcome("incomplete", "succeeded")
    if stop in ("end_turn", "tool_use", "stop_sequence"):
        return Outcome("success", "succeeded")
    return Outcome("unverified", "succeeded")


def classify(provider: str, row: dict) -> Outcome:
    return _openai(row) if provider == "openai" else _anthropic(row)


def request_shape(provider: str, row: dict) -> bool:
    """Check the outer request format, not model, endpoint or token limits."""
    if "response" in row or "result" in row or "error" in row:
        return False
    if provider == "anthropic":
        return isinstance(row.get("params"), dict) and "body" not in row
    return (
        row.get("method") == "POST"
        and isinstance(row.get("url"), str)
        and row["url"].startswith("/v1/")
        and isinstance(row.get("body"), dict)
        and "params" not in row
    )
