import pytest
import requests

from auth.chat.api import SupportChatApiError, SupportChatHttpClient, get_default_verify_ssl
from auth.chat.helper_process import SupportChatHelperRunner
from auth.chat.ipc_protocol import SupportChatRequest


class _RecordingSession:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def request(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return _Response()


class _Response:
    status_code = 200
    headers = {}

    def iter_content(self, **_kwargs):
        yield b'{"messages": []}'

    def close(self):
        pass


def test_local_dev_chat_pins_project_certificate(monkeypatch, tmp_path):
    cert_path = tmp_path / "localhost.cert.pem"
    cert_path.write_text("test certificate", encoding="ascii")
    monkeypatch.setenv("SCREPH_MODE", "development")
    monkeypatch.setattr("utils.dev_server_launcher.get_dev_server_cert_path", lambda: cert_path)

    session = _RecordingSession()
    client = SupportChatHttpClient(base_url="https://127.0.0.1:8000", session=session)
    client.fetch_thread({"mode": "guest", "guest_token": "guest-key"})

    assert session.calls[0]["verify"] == str(cert_path)
    assert get_default_verify_ssl("https://127.0.0.1:8000") == str(cert_path)


@pytest.mark.parametrize("mode,url", [
    ("production", "https://127.0.0.1:8000"),
    ("development", "https://screph.com"),
    ("development", "https://127.0.0.1:8001"),
    ("development", "https://localhost:8000"),
])
def test_other_chat_origins_use_normal_ca_verification(monkeypatch, tmp_path, mode, url):
    cert_path = tmp_path / "localhost.cert.pem"
    cert_path.write_text("test certificate", encoding="ascii")
    monkeypatch.setenv("SCREPH_MODE", mode)
    monkeypatch.setattr("utils.dev_server_launcher.get_dev_server_cert_path", lambda: cert_path)
    assert get_default_verify_ssl(url) is True


def test_missing_dev_certificate_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_MODE", "development")
    monkeypatch.setattr(
        "utils.dev_server_launcher.get_dev_server_cert_path",
        lambda: tmp_path / "missing.pem",
    )
    assert get_default_verify_ssl("https://127.0.0.1:8000") is True


def test_helper_recomputes_tls_policy_instead_of_trusting_ipc(monkeypatch, tmp_path):
    cert_path = tmp_path / "localhost.cert.pem"
    cert_path.write_text("test certificate", encoding="ascii")
    monkeypatch.setenv("SCREPH_MODE", "development")
    monkeypatch.setattr("utils.dev_server_launcher.get_dev_server_cert_path", lambda: cert_path)
    recorded = {}

    class FakeClient:
        def __init__(self, **kwargs):
            recorded.update(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def fetch_thread(self, _auth):
            return {"messages": []}

    monkeypatch.setattr("auth.chat.helper_process.SupportChatHttpClient", FakeClient)
    request = SupportChatRequest(
        "request-1", "chat.fetch",
        {"base_url": "https://127.0.0.1:8000", "verify_ssl": False,
         "auth": {"mode": "guest", "guest_token": "guest-key"}},
    )
    assert SupportChatHelperRunner()._dispatch(request) == {"thread": {"messages": []}}
    assert "verify_ssl" not in recorded


def test_tls_certificate_failure_is_typed_and_not_retried(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_MODE", "development")
    monkeypatch.setattr("utils.dev_server_launcher.get_dev_server_cert_path", lambda: tmp_path / "missing.pem")
    session = _RecordingSession(requests.exceptions.SSLError("certificate verify failed"))
    client = SupportChatHttpClient(base_url="https://127.0.0.1:8000", session=session)

    with pytest.raises(SupportChatApiError) as error:
        client.fetch_thread({"mode": "guest", "guest_token": "guest-key"})

    assert error.value.code == "tls_verification_failed"
    assert len(session.calls) == 1
    assert session.calls[0]["verify"] is True


def test_chat_rejects_disabled_tls_verification():
    with pytest.raises(SupportChatApiError) as error:
        SupportChatHttpClient(base_url="https://screph.com", verify_ssl=False)
    assert error.value.code == "invalid_tls_verification"
