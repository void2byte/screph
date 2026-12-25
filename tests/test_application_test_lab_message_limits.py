"""Large result batches have a separate finite receive budget from commands."""
import pytest

from application_test_lab.contracts import (
    MAX_REQUEST_MESSAGE_BYTES, MAX_RESPONSE_MESSAGE_BYTES, decode_message, encode_message,
)


def test_large_report_is_accepted_only_with_response_budget():
    report = {"type": "event", "event": "run_completed", "report": {
        "results": [{"evidence": {"observations": "x" * (2 * MAX_REQUEST_MESSAGE_BYTES)}}]}}
    payload = encode_message(report).rstrip(b"\n")
    with pytest.raises(ValueError, match="exceeds 1 MiB"):
        decode_message(payload)
    decoded = decode_message(payload, max_bytes=MAX_RESPONSE_MESSAGE_BYTES)
    assert decoded["report"] == report["report"]


def test_response_budget_remains_bounded():
    with pytest.raises(ValueError, match="exceeds 16 MiB"):
        decode_message(b"x" * (MAX_RESPONSE_MESSAGE_BYTES + 1), max_bytes=MAX_RESPONSE_MESSAGE_BYTES)
