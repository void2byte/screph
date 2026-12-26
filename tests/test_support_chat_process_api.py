import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from auth.chat.api import (
    GUEST_TOKEN_HEADER,
    SupportChatApiError,
    SupportChatHttpClient,
    sanitize_thread_payload,
    validate_attachment_path,
)
from auth.chat.controller import SupportChatController, _build_helper_environment


class _FakeResponse:
    ok = True
    status_code = 200

    def __init__(self, status=200, content=b'{"messages": []}'):
        self.status_code = status
        self.content = content
        self.headers = {}
        self.closed = False

    def json(self):
        return {"messages": []}

    def iter_content(self, **_kwargs):
        yield self.content

    def close(self):
        self.closed = True


class _RecordingSession:
    def __init__(self):
        self.calls = []

    def request(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeResponse()


class _FailingSession:
    def __init__(self, exc: Exception):
        self.exc = exc
        self.calls = []

    def request(self, **kwargs):
        self.calls.append(kwargs)
        raise self.exc


def test_guest_fetch_uses_header_not_query():
    session = _RecordingSession()
    client = SupportChatHttpClient(
        base_url="https://screph.com",
        verify_ssl=True,
        session=session,
    )

    client.fetch_thread({"mode": "guest", "guest_token": "secret-guest-token"})

    [call] = session.calls
    assert call["url"] == "https://screph.com/api/user_management/guest/support-chat/"
    assert "params" not in call
    assert "guest_token" not in call["url"]
    assert call["headers"][GUEST_TOKEN_HEADER] == "secret-guest-token"


def test_guest_message_can_be_sent_without_account_credentials():
    session = _RecordingSession()
    client = SupportChatHttpClient(base_url="https://screph.com", session=session)

    client.send_message(
        {"mode": "guest", "guest_token": "guest-session-key"},
        "Report from an unregistered user",
        idempotency_key="guest-message-1",
    )

    [call] = session.calls
    assert call["method"] == "POST"
    assert call["url"].endswith("/guest/support-chat/")
    assert call["headers"][GUEST_TOKEN_HEADER] == "guest-session-key"
    assert "Authorization" not in call["headers"]
    assert call["json"]["body"] == "Report from an unregistered user"
    assert call["headers"]["Idempotency-Key"] == "guest-message-1"


def test_profile_fetch_uses_single_bearer_scheme():
    session = _RecordingSession()
    client = SupportChatHttpClient(
        base_url="https://screph.com",
        verify_ssl=True,
        session=session,
    )

    client.fetch_thread({"mode": "profile", "access_token": "access-token"})

    [call] = session.calls
    assert call["headers"]["Authorization"] == "Bearer access-token"


def test_local_https_protocol_mismatch_fails_without_retries():
    session = _FailingSession(
        requests.exceptions.SSLError(
            "[SSL: WRONG_VERSION_NUMBER] wrong version number"
        )
    )
    client = SupportChatHttpClient(
        base_url="https://127.0.0.1:8000",
        verify_ssl=True,
        session=session,
    )

    with pytest.raises(SupportChatApiError) as exc_info:
        client.fetch_thread({"mode": "guest", "guest_token": "secret-guest-token"})

    assert len(session.calls) == 1
    assert exc_info.value.code == "local_dev_https_protocol_mismatch"
    assert "Local API is not serving HTTPS" in str(exc_info.value)


def test_attachment_validation_rejects_non_image(tmp_path: Path):
    bad_file = tmp_path / "diagnostic.txt"
    bad_file.write_text("not an image", encoding="utf-8")

    with pytest.raises(SupportChatApiError) as exc_info:
        validate_attachment_path(str(bad_file))

    assert exc_info.value.code == "attachment_type_not_allowed"


def test_local_diagnostics_keep_literal_text():
    text = "parser: Token expression in /project/access_token=identifier/model.py"
    error = SupportChatApiError("local", code="diagnostic", debug_detail=text)
    assert SupportChatApiError.from_ipc_error(error.to_ipc_error()).debug_detail == text


def test_controller_keeps_detail_in_result_and_logs_operation_status_only(caplog):
    results = []
    controller = SimpleNamespace(
        _polling_enabled=False,
        _pending={},
        error_occurred=SimpleNamespace(emit=lambda op, result: results.append((op, result))),
        _set_busy=lambda value: None,
    )
    error = SupportChatApiError(
        "message text", code="diagnostic", status_code=400, debug_detail="token=identifier"
    )
    SupportChatController._handle_operation_error(controller, "chat.fetch", error)
    assert results == [("chat.fetch", error.to_ipc_error())]
    assert "op=chat.fetch code=diagnostic status=400" in caplog.text
    assert "message text" not in caplog.text
    assert "token=identifier" not in caplog.text


@pytest.mark.parametrize("exception, code", [
    (requests.ConnectionError, "network_error"),
    (requests.Timeout, "timeout"),
    (requests.exceptions.SSLError, "tls_verification_failed"),
])
def test_request_failure_reports_type_without_request_data(monkeypatch, caplog, exception, code):
    monkeypatch.setattr("auth.chat.api._sleep_before_retry", lambda _attempt: None)
    session = _FailingSession(exception("opaque-marker Authorization: Bearer synthetic-auth"))
    client = SupportChatHttpClient(base_url="https://screph.com", session=session)
    with pytest.raises(SupportChatApiError) as failure:
        client.fetch_thread({"mode": "profile", "access_token": "synthetic-auth"})

    record = failure.value.to_ipc_error()
    assert record["code"] == code
    assert record["debug_detail"] == exception.__name__
    assert exception.__name__ in caplog.text
    assert failure.value.__cause__ is None
    for marker in ("opaque-marker", "synthetic-auth", "Authorization"):
        assert marker not in str(record) + caplog.text


def test_helper_crash_reports_only_command_error_type(monkeypatch, capsys, caplog):
    from auth.chat.helper_process import SupportChatHelperRunner
    from auth.chat.ipc_protocol import SupportChatRequest

    def fail(request):
        raise RuntimeError(f"opaque-marker {request.payload}")

    runner = SupportChatHelperRunner()
    monkeypatch.setattr(runner, "_dispatch", fail)
    request = SupportChatRequest("one", "chat.fetch", {"auth": {"guest_token": "synthetic-auth"}})
    assert runner._handle_line(json.dumps(request.to_wire()))
    response = capsys.readouterr().out
    error = json.loads(response)["error"]
    assert error["code"] == "helper_command_crashed"
    assert error["debug_detail"] == "RuntimeError"
    assert "RuntimeError" in caplog.text
    for marker in ("opaque-marker", "synthetic-auth"):
        assert marker not in response + caplog.text


def test_thread_payload_drops_guest_token_echo():
    message = {"body": "parser: Token identifier, access_token=example"}
    payload = sanitize_thread_payload(
        {"messages": [message.copy()], "guest_token": "secret-guest-token"}
    )

    assert "guest_token" not in payload
    assert payload["messages"] == [message]


def test_token_storage_failure_is_reported_by_type():
    def fail(_origin):
        raise RuntimeError("opaque-storage-value")

    controller = SimpleNamespace(
        _test_guest_token=None,
        auth_manager=SimpleNamespace(get_access_token_for_origin=fail),
        base_url="https://screph.com",
    )
    with pytest.raises(SupportChatApiError) as failure:
        SupportChatController._build_auth_context(controller)
    error = failure.value.to_ipc_error()
    assert error["code"] == "auth_token_read_failed"
    assert error["debug_detail"] == "RuntimeError"
    assert "opaque-storage-value" not in str(error)


def test_helper_environment_passes_only_launch_and_transport_settings(monkeypatch):
    settings = {
        "SCREPH_API_BASE_URL": "https://example.test",
        "SCREPH_MODE": "development",
        "SCREPH_WEBSITE_ROOT": "/website",
        "SystemRoot": "Windows",
        "PATH": "/bin/token=identifier:/usr/bin",
        "LD_LIBRARY_PATH": "/lib",
        "LC_ALL": "ru_RU.UTF-8",
        "QT_PLUGIN_PATH": "/qt/plugins",
        "HTTPS_PROXY": "http://proxy.test",
        "REQUESTS_CA_BUNDLE": "/etc/ca.pem",
    }
    source = {
        **settings,
        "SCREPH_DEV_USER_TOKEN": "secret-token",
        "UNRELATED": "opaque-value",
    }
    monkeypatch.setattr("auth.chat.controller.os", SimpleNamespace(environ=source))

    environment = _build_helper_environment()

    assert not environment.contains("SCREPH_DEV_USER_TOKEN")
    assert not environment.contains("UNRELATED")
    for name, value in settings.items():
        assert environment.value(name) == value


@pytest.mark.parametrize("url", [
    "https://foreign.test/image", "//foreign.test/image", "http://example.test/image",
    "https://example.test:8443/image", "https://token@example.test/image",
])
def test_attachment_auth_never_leaves_api_origin(url):
    session = _RecordingSession()
    client = SupportChatHttpClient(base_url="https://screph.com", session=session)
    with pytest.raises(SupportChatApiError, match="API"):
        client.download_attachment({"mode": "guest", "guest_token": "secret"}, url)
    assert session.calls == []


def test_retry_closes_previous_response_and_redirect_is_not_followed(monkeypatch):
    monkeypatch.setattr("auth.chat.api._sleep_before_retry", lambda _attempt: None)
    first, second = _FakeResponse(503), _FakeResponse(307)
    responses = iter([first, second])
    session = _RecordingSession()
    def request(**kwargs):
        session.calls.append(kwargs)
        if len(session.calls) == 2:
            assert first.closed
        return next(responses)
    session.request = request
    client = SupportChatHttpClient(base_url="https://screph.com", session=session)
    with pytest.raises(SupportChatApiError) as error:
        client.fetch_thread({"mode": "guest", "guest_token": "secret"})
    assert error.value.code == "redirect_rejected"
    assert second.closed
    assert all(call["allow_redirects"] is False and call["stream"] is True for call in session.calls)


@pytest.mark.parametrize("operation", ["fetch", "preview", "send"])
def test_chat_responses_are_bounded_and_owned(monkeypatch, tmp_path, operation):
    from auth.chat import api
    monkeypatch.setattr(api, "MAX_JSON_RESPONSE_BYTES", 32)
    monkeypatch.setattr(api, "MAX_PREVIEW_DOWNLOAD_BYTES", 32)
    response = _FakeResponse(content=b"x" * 33)
    session = _RecordingSession()
    session.request = lambda **_kwargs: response
    client = SupportChatHttpClient(base_url="https://screph.com", session=session)
    auth = {"mode": "guest", "guest_token": "secret"}
    with pytest.raises(SupportChatApiError):
        if operation == "preview":
            client.download_attachment(auth, "/attachment/1")
        elif operation == "send":
            client.send_message(auth, "test")
        else:
            client.fetch_thread(auth)
    assert response.closed


def test_attachment_snapshot_is_sent_once_and_mutation_is_rejected(monkeypatch, tmp_path):
    from auth.chat import api
    attachment = tmp_path / "image.png"
    content = b"\x89PNG\r\n\x1a\nimage"
    attachment.write_bytes(content)
    session = _RecordingSession()
    client = SupportChatHttpClient(base_url="https://screph.com", session=session)
    auth = {"mode": "guest", "guest_token": "secret"}
    client.send_message(auth, file_path=str(attachment), idempotency_key="stable")
    assert session.calls[0]["files"]["image"][1] == content
    assert session.calls[0]["headers"]["Idempotency-Key"] == "stable"
    validate = api.validate_attachment_path
    def change(path):
        result = validate(path)
        attachment.write_bytes(content + b"changed")
        return result
    monkeypatch.setattr(api, "validate_attachment_path", change)
    with pytest.raises(SupportChatApiError) as error:
        client.send_message(auth, file_path=str(attachment))
    assert error.value.code == "attachment_changed"
    assert len(session.calls) == 1
