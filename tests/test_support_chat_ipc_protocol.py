from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from auth.chat.helper_process import SupportChatHelperRunner
from auth.chat.ipc_protocol import (
    PROTOCOL_VERSION,
    SupportChatProtocolError,
    SupportChatRequest,
    SupportChatResponse,
)


def test_support_chat_request_roundtrip_is_versioned_and_typed():
    request = SupportChatRequest(
        "req-1",
        "chat.fetch",
        {"auth": {"mode": "guest", "guest_token": "secret"}},
    )

    wire = request.to_wire()
    restored = SupportChatRequest.from_wire(wire)

    assert wire["protocol"] == PROTOCOL_VERSION
    assert restored == request
    assert "op" not in wire


def test_support_chat_protocol_rejects_unversioned_request():
    with pytest.raises(SupportChatProtocolError) as error:
        SupportChatRequest.from_wire(
            {"id": "req-1", "operation": "chat.fetch", "payload": {}}
        )

    assert error.value.code == "ipc_protocol_unsupported"


def test_support_chat_response_requires_typed_status_payload():
    response = SupportChatResponse("req-1", "ok", result={"thread": {}})

    assert SupportChatResponse.from_wire(response.to_wire()) == response
    with pytest.raises(SupportChatProtocolError, match="status"):
        SupportChatResponse.from_wire(
            {"protocol": PROTOCOL_VERSION, "id": "req-1", "ok": True}
        )


def test_helper_negotiates_protocol_capabilities(capsys):
    runner = SupportChatHelperRunner()
    request = SupportChatRequest("req-1", "protocol.describe", {})

    assert runner._handle_line(json.dumps(request.to_wire())) is True

    response = SupportChatResponse.from_wire(json.loads(capsys.readouterr().out))
    assert response.status == "ok"
    assert response.result["protocol"] == PROTOCOL_VERSION
    assert "chat.send" in response.result["capabilities"]


def test_helper_returns_versioned_error_for_unknown_operation(capsys):
    runner = SupportChatHelperRunner()
    request = SupportChatRequest("req-1", "unknown", {})

    assert runner._handle_line(json.dumps(request.to_wire())) is True

    response = SupportChatResponse.from_wire(json.loads(capsys.readouterr().out))
    assert response.status == "error"
    assert response.error["code"] == "ipc_unknown_operation"


def test_source_helper_handshake_starts_without_gui_or_ml_bootstrap():
    root = Path(__file__).resolve().parents[1]
    requests = (
        SupportChatRequest("describe", "protocol.describe", {}),
        SupportChatRequest("shutdown", "chat.shutdown", {}),
    )
    result = subprocess.run(
        [sys.executable, "-u", "-X", "importtime", str(root / "main.py"),
         "--support-chat-helper"],
        input="".join(json.dumps(request.to_wire()) + "\n" for request in requests),
        text=True,
        capture_output=True,
        cwd=root,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert result.returncode == 0, result.stderr[-2000:]
    responses = [
        SupportChatResponse.from_wire(json.loads(line))
        for line in result.stdout.splitlines()
    ]
    assert [response.request_id for response in responses] == ["describe", "shutdown"]
    assert responses[0].status == "ok"
    assert responses[0].result["protocol"] == PROTOCOL_VERSION
    assert responses[1].result == {"shutdown": True}
    assert "auth.chat.widget" not in result.stderr
    assert "PySide6.QtWidgets" not in result.stderr
    assert "utils.ml_cache_environment" not in result.stderr
