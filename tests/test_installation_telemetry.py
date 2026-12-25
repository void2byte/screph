from __future__ import annotations

import json
import os
from types import SimpleNamespace
import uuid

import pytest

from utils import installation_telemetry as telemetry


@pytest.fixture
def sent(monkeypatch):
    payloads = []
    monkeypatch.setattr(telemetry, "_send_payload", payloads.append)
    monkeypatch.setattr(telemetry.sys, "argv", ["screph"])
    monkeypatch.setattr(telemetry, "current_platform", lambda: "windows")
    monkeypatch.delenv("SCREPH_TELEMETRY", raising=False)
    monkeypatch.delenv("SCREPH_MODE", raising=False)
    monkeypatch.setattr(telemetry, "_support_identity", telemetry._SUPPORT_IDENTITY_UNSET)
    monkeypatch.setattr(telemetry, "_read_existing_support_identity", lambda: None)
    return payloads


def _session_file(tmp_path):
    path = tmp_path / "installation-session.json"
    path.write_text(json.dumps({"schema": 1, "session_id": str(uuid.uuid4()),
                                "version": "1.2.3", "platform": "windows"}), encoding="utf-8")
    return path


@pytest.mark.parametrize("packaged,production,enabled,smoke", [
    (False, True, True, False), (True, False, True, False),
    (True, True, False, False), (True, True, True, True),
])
def test_source_development_optout_and_smoke_send_nothing(
    monkeypatch, sent, packaged, production, enabled, smoke,
):
    monkeypatch.setattr(telemetry, "is_packaged_runtime", lambda **_: packaged)
    monkeypatch.setattr(telemetry, "is_production", lambda: production)
    monkeypatch.setattr(telemetry, "is_telemetry_enabled", lambda: enabled)
    if smoke:
        monkeypatch.setattr(telemetry.sys, "argv", ["screph", "--packaged-app-contract-smoke"])
    telemetry.report_client_event("client_started")
    assert sent == []


def test_activity_has_transient_session_monotonic_duration_and_no_identity(monkeypatch, sent, tmp_path):
    monkeypatch.setattr(telemetry, "client_telemetry_enabled", lambda: True)
    monkeypatch.setattr(telemetry, "get_runtime_data_dir", lambda: tmp_path)
    monkeypatch.setattr(telemetry, "_PROCESS_STARTED", 100.0)
    monkeypatch.setattr(telemetry.time, "monotonic", lambda: 101.9)
    telemetry.report_client_event("client_started", version="1.2.3")
    telemetry.report_client_event("client_started", version="1.2.3")
    monkeypatch.setattr(telemetry.time, "monotonic", lambda: 401.1)
    telemetry.report_client_event("client_heartbeat", version="1.2.3")
    telemetry.report_client_event("update_check", version="1.2.3")
    assert sent[0]["event_id"] == sent[1]["event_id"]
    assert sent[0]["uptime_seconds"] == 0
    assert sent[2]["uptime_seconds"] == 301
    assert "uptime_seconds" not in sent[3]
    assert len({item["session_id"] for item in sent}) == 1
    assert set(sent[0]) == {"schema", "event_id", "session_id", "event", "version",
                            "platform", "uptime_seconds"}
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("initial", [None, "a" * 64])
def test_support_identity_choice_is_frozen_for_process_session(monkeypatch, sent, initial):
    reads = []

    def read():
        reads.append(True)
        return initial if len(reads) == 1 else "b" * 64

    monkeypatch.setattr(telemetry, "_read_existing_support_identity", read)
    monkeypatch.setattr(telemetry, "client_telemetry_enabled", lambda: True)
    telemetry.report_client_event("client_started", version="1")
    telemetry.report_client_event("client_heartbeat", version="1")
    telemetry.report_client_event("update_check", version="1")
    assert len(reads) == 1
    assert all(item.get("support_identity") == initial for item in sent)


def test_stalled_keyring_does_not_retain_qt_job_or_later_change_session_identity(monkeypatch, sent):
    import threading

    entered, release, completed = threading.Event(), threading.Event(), threading.Event()
    reads = []

    def read():
        reads.append(True)
        entered.set()
        release.wait(timeout=2)
        completed.set()
        return "a" * 64

    monkeypatch.setattr(telemetry, "_read_existing_support_identity", read)
    monkeypatch.setattr(telemetry, "_SUPPORT_IDENTITY_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(telemetry, "client_telemetry_enabled", lambda: True)
    try:
        telemetry.report_client_event("client_started", version="1")
        assert entered.is_set() and len(sent) == 1
        assert "support_identity" not in sent[0]
    finally:
        release.set()
        assert completed.wait(timeout=2)
    telemetry.report_client_event("client_heartbeat", version="1")
    assert len(reads) == 1
    assert "support_identity" not in sent[1]


@pytest.mark.parametrize("value", ["false", "0", "no", "off"])
def test_production_environment_preserves_explicit_telemetry_optout(value):
    from utils.runtime_mode import setup_environment_mode

    env = {"SCREPH_TELEMETRY": value}
    setup_environment_mode("prod", environ=env)
    assert env["SCREPH_TELEMETRY"] == "false"


def test_production_environment_enables_default_but_development_disables():
    from utils.runtime_mode import setup_environment_mode

    env = {}
    setup_environment_mode("prod", environ=env)
    assert env["SCREPH_TELEMETRY"] == "true"
    setup_environment_mode("dev", environ=env)
    assert env["SCREPH_TELEMETRY"] == "false"


@pytest.mark.parametrize("secret", [None, "invalid", "f" * 32, "backend_error"])
def test_existing_guest_analytics_identity_is_readonly_and_domain_separated(secret):
    import hashlib
    from auth.chat.guest_identity import GuestIdentityStore
    from auth.chat.server_route import REMOTE_ORIGIN
    from utils.secret_types import SecretReadResult

    reads = []

    class Storage:
        def read_secret(self, key):
            reads.append(key)
            if secret == "backend_error":
                return SecretReadResult.backend_error("unavailable")
            return SecretReadResult.found(secret) if secret else SecretReadResult.missing()

        def set_secret(self, *args):
            pytest.fail("Analytics must never create or modify a support guest key")

    store = GuestIdentityStore(Storage())
    result = store.existing_analytics_identity(REMOTE_ORIGIN)
    assert reads == ["remote"]
    if secret == "f" * 32:
        assert result == hashlib.sha256(b"screph-installation-analytics-v1\0" + secret.encode("ascii")).hexdigest()
        assert result != secret
    else:
        assert result is None


def test_transport_uses_fixed_tls_origin_two_second_timeout_and_never_follows_redirect(monkeypatch):
    calls = []

    class Connection:
        def __init__(self, host, **kwargs):
            calls.append((host, kwargs))

        def request(self, *args, **kwargs):
            calls.append((args, kwargs))

        def getresponse(self):
            return SimpleNamespace(status=302, headers={"Location": "https://other.example"})

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(telemetry.http.client, "HTTPSConnection", Connection)
    telemetry._send_payload({"schema": 1})
    assert calls[0] == ("screph.com", {"timeout": 2.0})
    assert calls[1][0] == ("POST", "/api/v1/installation-events/")
    assert calls[2] == "closed" and len(calls) == 3


def test_transport_failure_is_suppressed(monkeypatch):
    def unavailable(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(telemetry.http.client, "HTTPSConnection", unavailable)
    telemetry._send_payload({"schema": 1})


def test_native_network_stall_has_bounded_wait_and_no_additional_workers(monkeypatch):
    import threading
    import time

    entered, release, closed = threading.Event(), threading.Event(), threading.Event()
    connections = []

    class Connection:
        def __init__(self, *args, **kwargs):
            connections.append(True)

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            entered.set()
            release.wait(timeout=3)

        def close(self):
            closed.set()

    monkeypatch.setattr(telemetry.http.client, "HTTPSConnection", Connection)
    monkeypatch.setattr(telemetry, "HTTP_TIMEOUT_SECONDS", 0.05)
    try:
        started = time.monotonic()
        telemetry._send_payload({"schema": 1})
        assert time.monotonic() - started < 0.5
        assert entered.wait(timeout=1)
        telemetry._send_payload({"schema": 1})
        assert len(connections) == 1
    finally:
        release.set()
        assert closed.wait(timeout=2)
        # close() precedes release of the global slot in the daemon's finally.
        assert telemetry._http_slot.acquire(timeout=2)
        telemetry._http_slot.release()


@pytest.mark.parametrize("reason", ["no_marker", "stale", "wrong_path", "corrupt", "optout", "dev", "smoke"])
def test_installer_requires_explicit_valid_fresh_session(monkeypatch, tmp_path, sent, reason):
    path = _session_file(tmp_path)
    monkeypatch.setenv(telemetry.INSTALLER_SESSION_ENV, str(path))
    if reason == "no_marker":
        monkeypatch.delenv(telemetry.INSTALLER_SESSION_ENV)
    elif reason == "stale":
        os.utime(path, (0, 0))
    elif reason == "wrong_path":
        monkeypatch.setenv(telemetry.INSTALLER_SESSION_ENV, str(tmp_path / "another.json"))
    elif reason == "corrupt":
        path.write_text("{}", encoding="utf-8")
    elif reason == "optout":
        monkeypatch.setenv("SCREPH_TELEMETRY", "0")
    elif reason == "dev":
        monkeypatch.setenv("SCREPH_MODE", "development")
    else:
        monkeypatch.setattr(telemetry.sys, "argv", ["screph", "--some-smoke"])
    assert telemetry.PackageDownloadTelemetry.for_installer(
        config_dir=str(tmp_path), package_id="ml.runtime", archive_url="https://screph.com/runtime-dependencies/publication.json",
    ) is None
    assert sent == []


@pytest.mark.parametrize("verified,status", [(True, "completed"), (False, "aborted")])
def test_archive_progress_excludes_sidecars_and_has_verified_terminal_event(
    monkeypatch, tmp_path, sent, verified, status,
):
    path = _session_file(tmp_path)
    monkeypatch.setenv(telemetry.INSTALLER_SESSION_ENV, str(path))
    observer = telemetry.PackageDownloadTelemetry.for_installer(
        config_dir=str(tmp_path), package_id="ml.runtime", archive_url="https://screph.com/runtime-dependencies/publication.json",
    )
    assert observer is not None
    observer.progress("manifest", 500, 500)
    observer.progress("signature", 200, 200)
    observer.progress("archive", 10, 1000)
    observer.progress("archive", 12, 1000)
    observer.progress("archive", 1000, 1000)
    assert not any(item["status"] == "completed" for item in sent)
    observer.finish(verified=verified)
    assert [item["status"] for item in sent][-1] == status
    assert all(item["file_size"] == 1000 for item in sent)
    assert all(item["purpose"] == "dependency" for item in sent)
    assert len({item["transfer_id"] for item in sent}) == 1
    assert all("client_id" not in item for item in sent)


def test_download_without_archive_progress_never_reports_cached_or_sidecar_transfer(sent):
    observer = telemetry.PackageDownloadTelemetry(
        {"session_id": str(uuid.uuid4()), "version": "1", "platform": "windows"}, "ml.runtime",
    )
    observer.progress("manifest", 100, 100)
    observer.finish(verified=True)
    assert sent == []


def test_progress_is_bounded_when_network_is_slow(monkeypatch, sent):
    import threading

    entered, release = threading.Event(), threading.Event()

    def block(payload):
        entered.set()
        release.wait(timeout=3)
        sent.append(payload)

    monkeypatch.setattr(telemetry, "_send_payload", block)
    observer = telemetry.PackageDownloadTelemetry(
        {"session_id": str(uuid.uuid4()), "version": "1", "platform": "windows"}, "ml.runtime",
    )
    try:
        observer.progress("archive", 0, 1000)
        assert entered.wait(timeout=2)
        for received in range(1, 1001):
            observer.progress("archive", received, 1000)
        assert len(observer._pending) <= 2
    finally:
        release.set()
        observer.finish(verified=True)
    assert sent[-1]["status"] == "completed"


@pytest.mark.parametrize("url", ["file:///local", "https://example.com/", "http://screph.com/",
                                 "https://screph.com.evil/", "https://user@screph.com/", "https://screph.com:444/"])
def test_nonofficial_release_url_is_rejected(url):
    assert not telemetry.is_official_release_url(url)


@pytest.mark.parametrize("url,offline,expected", [
    ("https://screph.com/updates/windows/stable", False, 1),
    ("https://screph.com/updates/windows/stable", True, 0),
    ("https://custom.example/updates", False, 0),
    ("file:///tmp/updates", False, 0),
])
def test_update_check_reports_once_only_after_official_repository_response(
    monkeypatch, url, offline, expected,
):
    from utils import update_service

    calls = []
    monkeypatch.setattr(update_service, "current_platform", lambda: "windows")
    monkeypatch.setattr(update_service, "get_update_manager_state", lambda: update_service.UpdateManagerState(
        version="1.2.3", channel="stable", update_repository_url=url, maintenance_tool_path=None,
    ))
    monkeypatch.setattr(update_service, "get_installed_package_versions", lambda: {})
    monkeypatch.setattr(update_service, "report_client_event", lambda *args, **kwargs: calls.append((args, kwargs)))

    def fetch(*args):
        if offline:
            raise update_service.ServerClientError("offline")
        return b"<Updates/>"

    monkeypatch.setattr(update_service, "_fetch_updates_xml_payload", fetch)
    update_service.check_for_updates()
    assert len(calls) == expected


@pytest.mark.parametrize("fails", [False, True])
def test_installer_cli_completes_transfer_only_after_verified_download_returns(monkeypatch, tmp_path, fails):
    from runtime.dependencies import cli

    calls = []

    class Observer:
        def progress(self, *args):
            pass

        def finish(self, *, verified):
            calls.append(("finished", verified))

    observer = Observer()
    monkeypatch.setattr(cli.PackageDownloadTelemetry, "for_installer", lambda **_: observer)
    snapshot = SimpleNamespace(to_dict=lambda: {})
    service = SimpleNamespace(
        manifest=SimpleNamespace(by_id=lambda: {"ml.runtime": object()}),
        load_ml_runtime_pack_download_url=lambda: "https://screph.com/publication.json",
        load_ml_runtime_pack_expected_signer_thumbprint=lambda: "ABC",
        load_ml_runtime_pack_require_trusted_chain=lambda: True,
        refresh_status=lambda **_: snapshot,
    )
    monkeypatch.setattr(cli, "_service_for_args", lambda *args, **kwargs: service)

    def download(**kwargs):
        assert kwargs["progress_callback"] == observer.progress
        assert calls == []
        calls.append("download_returning")
        if fails:
            raise ValueError("signature invalid")
        return SimpleNamespace(
            archive_path=tmp_path / "ml.zip", manifest_path=tmp_path / "manifest",
            sha256_path=tmp_path / "sha256", signature_path=tmp_path / "signature",
            signature_metadata_path=tmp_path / "signature.json", signature_payload={},
        )

    monkeypatch.setattr(cli, "download_external_pack_archive", download)
    args = SimpleNamespace(component=["ml.runtime"], no_save=True)
    if fails:
        with pytest.raises(ValueError, match="signature invalid"):
            cli._download(args)
    else:
        code, payload = cli._download(args)
        assert code == 0 and payload["ok"]
    assert calls == ["download_returning", ("finished", not fails)]
