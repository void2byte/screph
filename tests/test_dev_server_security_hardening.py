from utils import dev_server_launcher


def test_dev_server_health_check_uses_local_cert_when_available(monkeypatch, tmp_path):
    website_root = tmp_path / "WebSite"
    cert_path = website_root / "certs" / "localhost.cert.pem"
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    cert_path.write_text("dummy cert", encoding="utf-8")

    recorded: dict[str, object] = {}

    class _Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            recorded["closed"] = True

    monkeypatch.setattr(
        dev_server_launcher,
        "get_website_root",
        lambda project_root=None: website_root,
    )

    def fake_get(url, headers=None, timeout=None, verify=None, **kwargs):
        recorded.update(kwargs)
        recorded["url"] = url
        recorded["headers"] = headers
        recorded["timeout"] = timeout
        recorded["verify"] = verify
        return _Response()

    monkeypatch.setattr(dev_server_launcher.requests, "get", fake_get)

    assert dev_server_launcher._is_dev_server_running() is True
    assert recorded["url"] == "https://127.0.0.1:8000/api/v1/health/"
    assert recorded["timeout"] == 2
    assert recorded["verify"] == str(cert_path)
    assert recorded["stream"] is True
    assert recorded["allow_redirects"] is False
    assert recorded["closed"] is True


def test_dev_server_port_diagnostic_reports_plain_http(monkeypatch):
    recorded: dict[str, object] = {}

    class _Response:
        status_code = 404

        def __enter__(self):
            return self

        def __exit__(self, *args):
            recorded["closed"] = True

    def fake_get(url, headers=None, timeout=None, verify=None, **kwargs):
        recorded.update(kwargs)
        recorded["url"] = url
        recorded["headers"] = headers
        recorded["timeout"] = timeout
        recorded["verify"] = verify
        return _Response()

    monkeypatch.setattr(dev_server_launcher.requests, "get", fake_get)

    diagnostic = dev_server_launcher._diagnose_dev_server_port_protocol()

    assert recorded["url"] == "http://127.0.0.1:8000/api/v1/health/"
    assert recorded["timeout"] == 2
    assert "plain HTTP" in diagnostic
    assert "status 404" in diagnostic
    assert recorded["allow_redirects"] is False
    assert recorded["closed"] is True


def test_background_launcher_keeps_draining_after_readiness_returns(tmp_path, monkeypatch):
    import io
    import threading
    import time
    from types import SimpleNamespace

    launcher = tmp_path / "WebSite" / "local_dev" / "start_https.ps1"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("# fixture", encoding="utf-8")
    release_output = threading.Event()
    finished = threading.Event()

    class Output(io.BytesIO):
        def read1(self, count):
            assert release_output.wait(timeout=5)
            return super().read1(count)

    stream = Output(b'x' * (1024 * 1024) + b'last marker\n')
    process = SimpleNamespace(stdout=stream, returncode=None, poll=lambda: None,
                              wait=lambda: finished.set())
    calls = []

    def popen(command, **kwargs):
        calls.append(kwargs)
        return process

    probes = iter((False, True))
    monkeypatch.setattr(dev_server_launcher, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(dev_server_launcher, "_is_dev_server_running", lambda: next(probes))
    monkeypatch.setattr(dev_server_launcher, "get_dev_server_launch_mode", lambda: "background")
    monkeypatch.setattr(dev_server_launcher, "_build_server_env", lambda **kwargs: {})
    monkeypatch.setattr(dev_server_launcher.subprocess, "Popen", popen)
    monkeypatch.setattr(time, "sleep", lambda duration: None)
    try:
        assert dev_server_launcher.start_dev_server_if_needed() is True
        assert not finished.is_set()
    finally:
        release_output.set()
    assert finished.wait(timeout=5)
    assert stream.closed
    assert calls[0]["stderr"] == dev_server_launcher.subprocess.STDOUT


def test_background_launcher_output_retains_only_bounded_tail():
    import io
    from types import SimpleNamespace

    stream = io.BytesIO(b'x' * (1024 * 1024) + b'last marker\n')
    process = SimpleNamespace(stdout=stream, poll=lambda: 1, wait=lambda: 1)
    output = dev_server_launcher._LauncherOutput(process)
    tail = output.tail()
    assert tail.endswith("last marker\n")
    assert len(tail) <= 64 * 1024
    assert stream.closed
