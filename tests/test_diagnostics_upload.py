import json

import pytest

from utils import diagnostics_upload as module
from utils.diagnostics_upload import upload_diagnostics_bundle


class _FakeResponse:
    def __init__(self, status_code=201, payload=None):
        self.status_code = status_code
        self._payload = {} if payload is None else payload
        self.ok = 200 <= status_code < 300
        self.text = json.dumps(self._payload, ensure_ascii=False)
        self.headers = {}
        self.closed = False

    def json(self):
        return self._payload

    def iter_content(self, **_kwargs):
        yield self.text.encode("utf-8")

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


def test_upload_diagnostics_bundle_posts_zip(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_MODE", "development")
    monkeypatch.setenv("SCREPH_AUTH_ALLOW_INSECURE_LOOPBACK", "true")
    monkeypatch.setenv("SCREPH_API_BASE_URL", "https://127.0.0.1:8000")

    bundle_path = tmp_path / "diagnostics.zip"
    bundle_path.write_bytes(b"PK\x03\x04diagnostics")
    captured = {}

    def fake_post(_self, url, data, files, headers, timeout, verify, allow_redirects, stream):
        assert allow_redirects is False and stream is True
        captured["url"] = url
        captured["data"] = data
        captured["headers"] = headers
        captured["timeout"] = timeout
        captured["verify"] = verify
        file_name, file_obj, content_type = files["bundle"]
        captured["file_name"] = file_name
        captured["file_bytes"] = file_obj
        captured["content_type"] = content_type
        return _FakeResponse(
            201,
            {
                "ok": True,
                "message": "Diagnostics report uploaded",
                "report_id": 42,
            },
        )

    monkeypatch.setattr(module.NoRedirectSession, "post", fake_post)

    result = upload_diagnostics_bundle(
        "test-token",
        bundle_path=bundle_path,
        note="crash after language switch",
        client_version="1.2.3",
        metadata={"custom_tag": "lang-switch"},
    )

    metadata = json.loads(captured["data"]["metadata"])

    assert result.ok is True
    assert result.report_id == 42
    assert captured["url"].endswith("/api/v1/diagnostics-reports/")
    assert captured["headers"]["Authorization"] == "Token test-token"
    assert captured["data"]["note"] == "crash after language switch"
    assert captured["data"]["client_version"] == "1.2.3"
    assert captured["verify"] is False
    assert captured["file_name"] == "diagnostics.zip"
    assert captured["file_bytes"] == b"PK\x03\x04diagnostics"
    assert captured["content_type"] == "application/zip"
    assert metadata["custom_tag"] == "lang-switch"


@pytest.mark.parametrize("token", ["", "  "])
def test_upload_diagnostics_bundle_accepts_guest(monkeypatch, tmp_path, token):
    bundle_path = tmp_path / "diagnostics.zip"
    bundle_path.write_bytes(b"PK\x03\x04diagnostics")
    calls = []

    def fake_post(_self, url, **kwargs):
        calls.append((url, kwargs))
        return _FakeResponse(201, {"ok": True, "report_id": 43})

    monkeypatch.setattr(module.NoRedirectSession, "post", fake_post)
    result = upload_diagnostics_bundle(token, bundle_path=bundle_path, base_url="https://example.test")

    assert result.ok and result.report_id == 43
    [(_, request)] = calls
    assert "Authorization" not in request["headers"]
    assert "X-Guest-Chat-Key" not in request["headers"]
    assert request["files"]["bundle"][1] == bundle_path.read_bytes()


def test_invalid_account_token_is_not_retried_as_guest(monkeypatch, tmp_path):
    bundle_path = tmp_path / "diagnostics.zip"
    bundle_path.write_bytes(b"PKdata")
    calls = []

    def fake_post(_self, url, **kwargs):
        calls.append(kwargs)
        return _FakeResponse(401, {"detail": "Invalid token"})

    monkeypatch.setattr(module.NoRedirectSession, "post", fake_post)
    result = upload_diagnostics_bundle("expired-token", bundle_path=bundle_path, base_url="https://example.test")

    assert not result.ok and result.status_code == 401
    assert len(calls) == 1
    assert calls[0]["headers"]["Authorization"] == "Token expired-token"


@pytest.mark.parametrize("status,payload", [(200, []), (200, {}), (200, {"ok": True, "report_id": True}), (307, {})])
def test_upload_requires_server_confirmation_and_closes_response(monkeypatch, tmp_path, status, payload):
    monkeypatch.delenv("SCREPH_AUTH_ALLOW_INSECURE_LOOPBACK", raising=False)
    bundle = tmp_path / "report.zip"
    bundle.write_bytes(b"zip")
    response = _FakeResponse(status, payload)
    if status == 307:
        response.iter_content = lambda **_kwargs: pytest.fail("Redirect body was read")
    monkeypatch.setattr(module.NoRedirectSession, "post", lambda *_args, **_kwargs: response)
    result = upload_diagnostics_bundle("token", bundle_path=bundle, base_url="https://example.test")
    assert not result.ok and result.status_code == status
    assert response.closed


@pytest.mark.parametrize("failure", ["oversize", "directory", "metadata", "http"])
@pytest.mark.parametrize("token", ["token", ""])
def test_invalid_diagnostics_input_fails_before_network(monkeypatch, tmp_path, failure, token):
    monkeypatch.delenv("SCREPH_AUTH_ALLOW_INSECURE_LOOPBACK", raising=False)
    monkeypatch.setattr(module.NoRedirectSession, "post", lambda *_args, **_kwargs: pytest.fail("Unexpected upload"))
    bundle = tmp_path / "report.zip"
    if failure == "directory":
        bundle.mkdir()
    else:
        with bundle.open("wb") as handle:
            handle.truncate(module.MAX_BUNDLE_SIZE_BYTES + 1 if failure == "oversize" else 3)
    result = upload_diagnostics_bundle(
        token, bundle_path=bundle,
        base_url="http://example.test" if failure == "http" else "https://example.test",
        metadata={"bad": object()} if failure == "metadata" else {},
    )
    assert not result.ok
