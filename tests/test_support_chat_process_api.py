from pathlib import Path

import pytest
import requests

from auth.chat.api import (
    GUEST_TOKEN_HEADER,
    SupportChatApiError,
    SupportChatHttpClient,
    redact_sensitive,
    sanitize_thread_payload,
    validate_attachment_path,
)
from auth.chat.controller import _build_helper_environment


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


def test_redaction_removes_auth_and_guest_tokens():
    text = (
        "Authorization=Bearer abc.def "
        "https://example.test/?guest_token=secret&access_token=hidden"
    )

    redacted = redact_sensitive(text)

    assert "abc.def" not in redacted
    assert "secret" not in redacted
    assert "hidden" not in redacted


def test_thread_payload_drops_guest_token_echo():
    payload = sanitize_thread_payload(
        {"messages": [], "guest_token": "secret-guest-token"}
    )

    assert "guest_token" not in payload


def test_helper_environment_strips_secret_env(monkeypatch):
    monkeypatch.setenv("SCREPH_DEV_USER_TOKEN", "secret-token")
    monkeypatch.setenv("SCREPH_API_BASE_URL", "https://example.test")

    environment = _build_helper_environment()

    assert not environment.contains("SCREPH_DEV_USER_TOKEN")
    assert environment.value("SCREPH_API_BASE_URL") == "https://example.test"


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
