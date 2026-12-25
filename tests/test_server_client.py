import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from utils import server_client
from runtime.pack_catalog import WINDOWS_CPYTHON_312_CPU_TARGET
from runtime.pack_metadata import target_path_segment
from screph_process import platform_support
from utils.release_endpoints import (
    DEFAULT_ML_RUNTIME_PACK_PUBLICATION_URL,
    runtime_dependency_archive_url,
    update_repository_url,
)


def test_server_client_builds_update_and_sidecar_urls():
    assert (
        server_client.join_url_path(
            "https://example.test/updates/windows/stable/",
            "Updates.xml",
        )
        == "https://example.test/updates/windows/stable/Updates.xml"
    )
    archive_url = (
        "https://example.test/runtime-dependencies/ml.runtime/1.0/ml-pack.zip"
    )
    assert server_client.append_url_suffix(archive_url, ".sha256").endswith(
        "/ml-pack.zip.sha256"
    )
    assert server_client.sibling_url(archive_url, "publication.json").endswith(
        "/publication.json"
    )


def test_release_endpoint_defaults_target_current_server():
    assert update_repository_url(channel="stable") == (
        "https://screph.com/updates/windows/stable"
    )
    assert DEFAULT_ML_RUNTIME_PACK_PUBLICATION_URL == (
        "https://screph.com/runtime-dependencies/ml.runtime/"
        f"{target_path_segment(WINDOWS_CPYTHON_312_CPU_TARGET)}/latest/publication.json"
        if platform_support.current_platform() == "windows" else ""
    )
    assert runtime_dependency_archive_url(
        target=WINDOWS_CPYTHON_312_CPU_TARGET,
        component_id="ml.runtime",
        version="2026.05.20",
        filename="Screph-ML-Runtime-Pack-ml.runtime.zip",
    ) == (
        "https://screph.com/runtime-dependencies/ml.runtime/"
        f"{target_path_segment(WINDOWS_CPYTHON_312_CPU_TARGET)}/2026.05.20/"
        "Screph-ML-Runtime-Pack-ml.runtime.zip"
    )


def test_server_client_rejects_plain_http():
    with pytest.raises(server_client.ServerClientError, match="must use https"):
        server_client.assert_supported_download_url(
            "http://example.test/Updates.xml",
            label="Updates.xml",
        )


def test_server_client_reads_file_url_with_size_limit(tmp_path):
    payload_path = tmp_path / "publication.json"
    payload_path.write_text(json.dumps({"ok": True}), encoding="utf-8")

    payload = server_client.fetch_url_bytes(
        url=payload_path.as_uri(),
        label="Publication manifest",
        max_bytes=128,
        allow_file_url=True,
    )

    assert json.loads(payload.decode("utf-8")) == {"ok": True}

    with pytest.raises(server_client.ServerClientError, match="too large"):
        server_client.fetch_url_bytes(
            url=payload_path.as_uri(),
            label="Publication manifest",
            max_bytes=2,
            allow_file_url=True,
        )


def test_server_client_download_file_url_reports_progress(tmp_path):
    source = tmp_path / "source.bin"
    destination = tmp_path / "downloaded.bin"
    source.write_bytes(b"abc")
    progress: list[tuple[str, int, int]] = []

    server_client.download_url_to_file(
        url=source.as_uri(),
        destination=destination,
        label="archive",
        allow_file_url=True,
        progress_callback=lambda label, done, total: progress.append(
            (label, done, total)
        ),
        chunk_size=2,
    )

    assert destination.read_bytes() == b"abc"
    assert progress[-1] == ("archive", 3, 3)


@pytest.mark.parametrize("failure", ["size", "canceled"])
def test_fetch_url_bytes_closes_stream_on_size_limit_or_cancellation(monkeypatch, failure):
    response = server_client.requests.Response()
    response.status_code = 200
    response.url = "https://example.test/publication.json"
    closed = []
    response.close = lambda: closed.append(True)
    checks = []

    def canceled():
        checks.append(True)
        return failure == "canceled" and len(checks) >= 3

    response.iter_content = lambda **kwargs: iter([b"abc", b"def", b"ghi"])
    monkeypatch.setattr(server_client, "_request_once", lambda *args, **kwargs: response)
    with pytest.raises(server_client.ServerClientError, match=failure):
        server_client.fetch_url_bytes(
            url=response.url, label="manifest", max_bytes=4 if failure == "size" else 128,
            cancellation_callback=canceled,
        )
    assert closed == [True]


def test_server_client_redirect_policy_blocks_cross_host():
    with pytest.raises(server_client.ServerClientError, match="different host"):
        server_client.assert_redirect_safe(
            "https://downloads.example.test/file.zip",
            "https://evil.example.test/file.zip",
        )


@pytest.mark.parametrize("final_url,allowed", [
    ("https://release-assets.githubusercontent.com/package", True),
    ("https://evil.example.test/package", False),
    ("https://release-assets.githubusercontent.com.evil.test/package", False),
    ("http://release-assets.githubusercontent.com/package", False),
])
def test_download_redirect_allowlist_preserves_transport_checks(tmp_path, monkeypatch, final_url, allowed):
    response = SimpleNamespace(url=final_url, status_code=200, headers={"Content-Length": "3"},
                               raise_for_status=lambda: None, iter_content=lambda **kwargs: iter([b"abc"]))
    monkeypatch.setattr(server_client, "_request_once", lambda *args, **kwargs: nullcontext(response))
    target = tmp_path / "package"
    expected = nullcontext() if allowed else pytest.raises(server_client.ServerClientError)
    with expected:
        server_client.download_url_to_file(
            url="https://github.com/openai/codex/releases/download/version/package",
            destination=target, label="Codex",
            allowed_redirect_hosts=("release-assets.githubusercontent.com",),
        )
    assert target.read_bytes() == b"abc" if allowed else not target.exists()


def _response(url, *, code=200, headers=None, chunks=()):
    response = server_client.requests.Response()
    response.url = url
    response.status_code = code
    response.headers.update(headers or {})
    response.iter_content = lambda **_kwargs: iter(chunks)
    response.close = lambda: None
    return response


def test_disallowed_redirect_is_rejected_before_contacting_its_destination(monkeypatch):
    contacted = []
    url = "https://example.test/feed"

    def request(_method, current, **_kwargs):
        contacted.append(current)
        return _response(current, code=302, headers={"Location": "https://different.test/feed"})

    monkeypatch.setattr(server_client, "_request_once", request)
    with pytest.raises(server_client.ServerClientError, match="different host"):
        server_client.fetch_url_bytes(url=url, label="feed", max_bytes=8)
    assert contacted == [url]


def test_redirect_handling_never_reads_the_intermediate_body():
    class Body:
        def read(self, *_args, **_kwargs):
            raise AssertionError("Redirect body must not be read")

        def close(self):
            pass

    class Adapter(server_client.requests.adapters.BaseAdapter):
        def send(self, request, **_kwargs):
            response = server_client.requests.Response()
            response.url = request.url
            response.status_code = 302
            response.headers["Location"] = "/next"
            response.raw = Body()
            return response

        def close(self):
            pass

    with server_client.NoRedirectSession() as session:
        session.trust_env = False
        session.mount("https://", Adapter())
        with session.get("https://example.test/feed", stream=True, allow_redirects=False) as response:
            assert response.status_code == 302
            assert response.next is None


@pytest.mark.parametrize("failure", ["too_large", "truncated", "bad_length", "canceled"])
def test_failed_download_removes_only_its_new_file(tmp_path, monkeypatch, failure):
    url = "https://example.test/archive"
    headers = {"Content-Length": "8"} if failure == "truncated" else {}
    if failure == "bad_length":
        headers["Content-Length"] = "-5"
    response = _response(url, headers=headers, chunks=[b"abc", b"def"])
    monkeypatch.setattr(server_client, "_request_once", lambda *_args, **_kwargs: response)
    target = tmp_path / "output"
    progressed = []
    with pytest.raises(server_client.ServerClientError):
        server_client.download_url_to_file(
            url=url, destination=target, label="archive",
            max_bytes=4 if failure == "too_large" else 16,
            cancellation_callback=lambda: failure == "canceled" and bool(progressed),
            progress_callback=lambda *_: progressed.append(True),
        )
    assert not target.exists()
    target.write_bytes(b"previous")
    with pytest.raises(server_client.ServerClientError, match="already exists"):
        server_client.download_url_to_file(url=url, destination=target, label="archive")
    assert target.read_bytes() == b"previous"


def test_file_url_decodes_literal_percent_names_once_and_disallows_remote_hosts(tmp_path):
    source = tmp_path / "literal%20name.bin"
    source.write_bytes(b"payload")
    assert server_client.fetch_url_bytes(
        url=source.as_uri(), label="file", max_bytes=8, allow_file_url=True,
    ) == b"payload"
    with pytest.raises(server_client.ServerClientError, match="local computer"):
        server_client.fetch_url_bytes(
            url="file://remote-server/share/data", label="file", max_bytes=8, allow_file_url=True,
        )
    with pytest.raises(server_client.ServerClientError, match="size limit"):
        server_client.fetch_url_bytes(url=source.as_uri(), label="file", max_bytes=-2, allow_file_url=True)


def test_compressed_http_response_uses_decoded_size_limit_and_closes_head(monkeypatch, tmp_path):
    url = "https://example.test/file"
    response = _response(url, headers={"Content-Length": "3", "Content-Encoding": "gzip"}, chunks=[b"abcdef"])
    closed = []
    response.close = lambda: closed.append(True)
    monkeypatch.setattr(server_client, "_request_once", lambda *_args, **_kwargs: response)
    assert server_client.fetch_url_bytes(url=url, label="file", max_bytes=8) == b"abcdef"
    assert server_client.content_length_report(url=url) == {"available": True, "value": 3}
    assert len(closed) == 2
