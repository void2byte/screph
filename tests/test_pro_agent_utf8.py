"""Real stdio subprocess tests; no GUI, model, network or process termination."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import subprocess
import sys

import pytest

from optional_features import pro_agent


SERVER = "ide_interaction.codegen.pro_agent_server"
TEXTS = ("ASCII request", "Сохранить проект Ёж", "保存项目并检查简体中文")
DIAGNOSTIC = "Ошибка записи — 无法保存"


@pytest.fixture(autouse=True)
def isolated_process_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "isolated-config"))
    # The IPC contract must not depend on inherited Python/console preferences.
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    monkeypatch.setenv("PYTHONUTF8", "0")
    monkeypatch.setenv("SCREPH_PRO_AGENT_TIMEOUT_MS", "15000")


def _command(monkeypatch, *args: str) -> None:
    monkeypatch.setenv("SCREPH_PRO_AGENT_COMMAND", json.dumps([sys.executable, *args]))


def _script(monkeypatch, tmp_path: Path, source: str) -> None:
    path = tmp_path / "agent.py"
    path.write_text(source, encoding="utf-8")
    _command(monkeypatch, "-X", "utf8=0", str(path))


@pytest.mark.parametrize("text", TEXTS, ids=("ascii", "ru", "zh"))
def test_client_round_trip_uses_child_only_utf8(monkeypatch, tmp_path, text):
    # Deliberately uses normal Python text streams like an explicit user command.
    _script(monkeypatch, tmp_path, '''
import json, sys
request = json.loads(sys.stdin.read())
sys.stdout.write(json.dumps({"result": {
    "echo": request["params"], "stdin_encoding": sys.stdin.encoding,
    "stdout_encoding": sys.stdout.encoding,
}}, ensure_ascii=False))
''')
    before = dict(os.environ)
    params = {"text": text, "path": str(tmp_path / text / "文件.json")}
    result = pro_agent.invoke_pro_agent("echo", params)
    assert result["echo"] == params
    assert result["stdin_encoding"].lower() == "utf-8"
    assert result["stdout_encoding"].lower() == "utf-8"
    assert dict(os.environ) == before


@pytest.mark.parametrize("text", TEXTS[1:], ids=("ru", "zh"))
def test_server_stdout_and_input_ignore_inherited_codepage(text):
    request = {"jsonrpc": "2.0", "id": text, "method": text, "params": {}}
    completed = subprocess.run(
        [sys.executable, "-X", "utf8=0", "-m", SERVER],
        input=json.dumps(request, ensure_ascii=False).encode("utf-8"),
        capture_output=True, check=False, timeout=20,
    )
    assert completed.returncode == 0, completed.stderr
    response = json.loads(completed.stdout.decode("utf-8"))
    assert response["id"] == text
    assert response["error"] == {"code": 4040, "message": f"unknown method: {text}"}
    assert text.encode("utf-8") in completed.stdout


@pytest.mark.parametrize("text", TEXTS[1:], ids=("ru", "zh"))
def test_real_client_and_server_preserve_success_and_error(monkeypatch, text):
    _command(monkeypatch, "-X", "utf8=0", "-m", SERVER)
    # The isolated registry is empty: no GUI launch, shutdown file or OS signal.
    result = pro_agent.invoke_pro_agent("codegen.request_shutdown", {"reason": text})
    assert result["reason"] == text
    assert result["target_count"] == 0
    with pytest.raises(pro_agent.ProAgentError) as caught:
        pro_agent.invoke_pro_agent(text)
    assert f"error 4040: unknown method: {text}" in str(caught.value)


@pytest.mark.parametrize("text", TEXTS[1:], ids=("ru", "zh"))
def test_server_handler_error_writes_utf8_diagnostics(text):
    # Test-only failing handler; production main/dispatcher/logger are unchanged.
    source = """
from ide_interaction.codegen import pro_agent_server as server

def fail(params):
    raise RuntimeError(params["text"])

server.METHOD_HANDLERS["test.raise"] = fail
raise SystemExit(server.main())
"""
    request = {"id": "error", "method": "test.raise", "params": {"text": text}}
    completed = subprocess.run(
        [sys.executable, "-X", "utf8=0", "-c", source],
        input=json.dumps(request, ensure_ascii=False).encode("utf-8"),
        capture_output=True, check=False, timeout=20,
    )
    assert completed.returncode == 0, completed.stderr
    response = json.loads(completed.stdout.decode("utf-8"))
    assert response["error"] == {"code": 5000, "message": text}
    assert f"RuntimeError: {text}" in completed.stderr.decode("utf-8")


def test_server_rejects_invalid_utf8_before_dispatch():
    completed = subprocess.run(
        [sys.executable, "-X", "utf8=0", "-m", SERVER],
        input=b'{"method":"initialize","params":{"client":"\xff"}}',
        capture_output=True, check=False, timeout=20,
    )
    assert completed.returncode == 0, completed.stderr
    response = json.loads(completed.stdout.decode("utf-8"))
    assert response["error"]["code"] == 4002
    assert "invalid UTF-8 request" in response["error"]["message"]
    assert "result" not in response


@pytest.mark.parametrize("invalid_bytes", (b"", b"\xff\x81"), ids=("utf8", "bad-bytes"))
def test_nonzero_exit_preserves_stderr_and_returncode(monkeypatch, tmp_path, invalid_bytes):
    data = DIAGNOSTIC.encode("utf-8") + invalid_bytes
    _script(monkeypatch, tmp_path, f'''
import sys
sys.stdin.buffer.read()
sys.stderr.buffer.write({data!r})
sys.stderr.buffer.flush()
raise SystemExit(17)
''')
    with pytest.raises(pro_agent.ProAgentError) as caught:
        pro_agent.invoke_pro_agent("test")
    message = str(caught.value)
    assert "exited with code 17" in message
    assert DIAGNOSTIC in message
    if invalid_bytes:
        assert "stderr is not UTF-8" in message
        assert r"\xff\x81" in message
    assert "no stderr" not in message


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [(b'{"result":{"text":"\xff"}}', "stdout is not valid UTF-8"),
     (b"not JSON", "did not contain valid JSON"),
     (b"", "empty response")],
    ids=("invalid-utf8", "invalid-json", "empty"),
)
def test_invalid_response_keeps_diagnostic_and_never_succeeds(
    monkeypatch, tmp_path, stdout, expected
):
    _script(monkeypatch, tmp_path, f'''
import sys
sys.stdin.buffer.read()
sys.stdout.buffer.write({stdout!r})
sys.stderr.buffer.write({DIAGNOSTIC.encode('utf-8')!r})
''')
    with pytest.raises(pro_agent.ProAgentError) as caught:
        pro_agent.invoke_pro_agent("test")
    assert expected in str(caught.value)
    assert DIAGNOSTIC in str(caught.value)


def test_json_rpc_error_retains_unicode_and_stderr(monkeypatch, tmp_path):
    payload = {"error": {"code": 5000, "message": TEXTS[1] + TEXTS[2]}}
    _script(monkeypatch, tmp_path, f'''
import sys
sys.stdin.buffer.read()
sys.stdout.buffer.write({json.dumps(payload, ensure_ascii=False).encode('utf-8')!r})
sys.stderr.buffer.write({DIAGNOSTIC.encode('utf-8')!r})
''')
    with pytest.raises(pro_agent.ProAgentError) as caught:
        pro_agent.invoke_pro_agent("test")
    assert "error 5000" in str(caught.value)
    assert payload["error"]["message"] in str(caught.value)
    assert DIAGNOSTIC in str(caught.value)


def test_success_keeps_escaped_json_compatibility_and_logs_stderr(monkeypatch, tmp_path, caplog):
    result = {"text": TEXTS[1] + TEXTS[2]}
    data = DIAGNOSTIC.encode("utf-8") + b"\xff"
    _script(monkeypatch, tmp_path, f'''
import sys
sys.stdin.buffer.read()
sys.stdout.buffer.write({json.dumps({'result': result}, ensure_ascii=True).encode('ascii')!r})
sys.stderr.buffer.write({data!r})
''')
    with caplog.at_level(logging.WARNING, logger="optional_features.pro_agent"):
        assert pro_agent.invoke_pro_agent("test") == result
    assert DIAGNOSTIC in caplog.text
    assert "stderr is not UTF-8" in caplog.text
    assert r"\xff" in caplog.text


def test_timeout_preserves_partial_stderr(monkeypatch, tmp_path):
    _script(monkeypatch, tmp_path, f'''
import sys, time
sys.stdin.buffer.read()
sys.stderr.buffer.write({DIAGNOSTIC.encode('utf-8')!r})
sys.stderr.buffer.flush()
time.sleep(30)
''')
    # Plain stdlib child; allow startup before the requested timeout expires.
    monkeypatch.setenv("SCREPH_PRO_AGENT_TIMEOUT_MS", "3000")
    with pytest.raises(pro_agent.ProAgentError) as caught:
        pro_agent.invoke_pro_agent("test")
    assert "timed out" in str(caught.value)
    assert DIAGNOSTIC in str(caught.value)
