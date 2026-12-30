"""LAN recognition server: transport, admission, fallback policy, settings.

No real model, game or second PC: a fake engine behind the real listener on
the loopback address.
"""
import socket
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.methods.text_ocr import neural_runner, settings_access
from screen_selector.cv.methods.text_ocr.gui import TextOCRParams
from settings_core.stores import get_nested, set_nested
from settings_modules.agent_settings_coherence import mutation_metadata
from settings_modules.settings_registry import build_settings_registry
from vision import ocr_lan_client
from vision.ocr_lan_client import LanRecognizer
from screph_client import transport
from screph_client.contracts import (RecognitionConfigurationError, RecognitionError, allowed_clients,
                                     client_admitted, key_bytes, key_fingerprint, lan_address, server_host,
                                     sign)
from vision.ocr_lan_server import LanOCRServer, listen_addresses
from vision.ocr_neural import NeuralOCRConfigurationError, NeuralOCRExecution

KEY = b"k" * 48
BACKEND = "rapidocr_ppocrv6_small"
DIGESTS = ("a" * 64, "b" * 64)


class Engine:
    backends = (BACKEND,)
    execution = NeuralOCRExecution(6, "cpu")
    device = "cpu"

    def __init__(self):
        self.images = []

    def recognize(self, image, backend, timeout):
        self.images.append((image.copy(), backend, timeout))
        return ({"status": "ok", "lines": [{"text": "served"}], "device": "cpu",
                 "model_assets": [{"filename": "det.onnx", "sha256": DIGESTS[0]},
                                  {"filename": "rec.onnx", "sha256": DIGESTS[1]}]}, 1.0, 2.0)


@pytest.fixture
def served(monkeypatch):
    monkeypatch.setattr(ocr_lan_client, "expected_model_digests", lambda backend: DIGESTS)
    engine = Engine()
    port = _free_port()
    server = LanOCRServer("127.0.0.1", port, "127.0.0.1", KEY, engine)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    yield engine, port, server
    server.shutdown(); server.server_close(); thread.join(3)


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return port if port >= 1024 else 47631


def _local(image, **kwargs):
    return {"status": "ok", "lines": [{"text": "local"}], "device": "cpu", "model_assets": []}


IMAGE = np.arange(24 * 36, dtype=np.uint8).reshape(24, 36)


def test_round_trip_returns_the_worker_report_and_names_the_server(served):
    engine, port, server = served
    recognizer = LanRecognizer("127.0.0.1", port, KEY, fallback="error")
    try:
        report = recognizer.recognize(IMAGE, backend=BACKEND, command=["unused"], timeout_sec=12)
        assert report["lines"] == [{"text": "served"}]
        assert report["recognition_host"] == f"127.0.0.1:{port}" and "remote_fallback" not in report
        image, backend, timeout = engine.images[0]
        assert np.array_equal(image, IMAGE) and (backend, timeout) == (BACKEND, 12.0)
        assert recognizer.status()["threads"] == 6 and server.served == 1
    finally:
        recognizer.close()


@pytest.mark.parametrize("fault", ["key", "client", "backend", "model"])
def test_server_refusals_follow_the_operator_policy(served, monkeypatch, fault):
    engine, port, server = served
    key, backend = (b"x" * 48 if fault == "key" else KEY), ("unknown" if fault == "backend" else BACKEND)
    if fault == "client":
        server.clients = frozenset({"10.9.9.9"})
    if fault == "model":
        monkeypatch.setattr(ocr_lan_client, "expected_model_digests", lambda _: ("c" * 64, "d" * 64))
    refused = []
    server.on_refused = refused.append
    strict = LanRecognizer("127.0.0.1", port, key, fallback="error")
    with pytest.raises(RecognitionError):
        strict.recognize(IMAGE, backend=backend, command=None, local=_local)
    strict.close()
    # The server logs its own refusals; a model mismatch is the client's refusal.
    if fault == "model":
        assert refused == []
    else:
        assert refused[0]["client"] == "127.0.0.1" and refused[0]["path"] == "/recognize"
        assert refused[0]["status"] == {"key": 403, "client": 403, "backend": 400}[fault]
        assert refused[0]["error"] and KEY.decode() not in str(refused)
    now = [100.0]
    tolerant = LanRecognizer("127.0.0.1", port, key, fallback="local", clock=lambda: now[0])
    served_before = len(engine.images)
    report = tolerant.recognize(IMAGE, backend=backend, command=None, local=_local)
    assert report["recognition_host"] == "local" and report["remote_fallback"]
    assert report["lines"] == [{"text": "local"}]
    # A failed server is not asked again until the retry time passes.
    attempts = len(engine.images)
    tolerant.recognize(IMAGE, backend=backend, command=None, local=_local)
    assert len(engine.images) == attempts
    assert attempts - served_before <= 1  # Only the model check runs after a served request.
    tolerant.close()


def test_a_private_client_network_admits_a_virtual_machine_whose_address_changes(served):
    # Hyper-V's Default Switch gives its VMs a new 172.16/12 address when it picks a new subnet.
    assert allowed_clients("192.168.1.20, 172.16.0.0/12") == ("192.168.1.20", "172.16.0.0/12")
    clients = allowed_clients("192.168.1.20,172.16.0.0/12")
    assert client_admitted("172.20.10.30", clients) and client_admitted("192.168.1.20", clients)
    assert not client_admitted("192.168.1.44", clients) and not client_admitted("not-an-ip", clients)
    for wide_or_public in ("10.0.0.0/7", "8.8.8.0/24", "172.20.10.30/20", "0.0.0.0/0"):
        with pytest.raises(RecognitionConfigurationError):
            allowed_clients(wide_or_public)
    engine, port, server = served
    server.clients = frozenset({"127.0.0.0/30"})
    recognizer = LanRecognizer("127.0.0.1", port, KEY, fallback="error")
    try:
        assert recognizer.recognize(IMAGE, backend=BACKEND, command=None)["lines"] == [{"text": "served"}]
    finally:
        recognizer.close()


def test_a_virtual_machine_reaches_the_server_by_name_at_the_switch_address(served, monkeypatch):
    # The switch's NAT does not pass VM packets to the LAN address: the server also listens on its
    # own address inside an allowed client network, and the VM finds it by the switch's host name.
    local = ["192.168.1.10", "172.20.0.1", "192.168.200.1", "127.0.0.1", "bogus"]
    assert listen_addresses("192.168.1.10", "192.168.1.20,172.16.0.0/12", local) == ("192.168.1.10", "172.20.0.1")
    assert listen_addresses("192.168.1.10", "192.168.1.20", local) == ("192.168.1.10",)
    assert listen_addresses("192.168.1.10", "192.168.1.0/24", local) == ("192.168.1.10",)
    assert server_host(" Desktop-AB1CD2E.mshome.net. ") == "desktop-ab1cd2e.mshome.net"
    assert server_host("192.168.1.10") == "192.168.1.10"
    for wrong in ("", "0.0.0.0", "bad_name", "-x.net", "a..b", "10.0.0.256", "http://x"):
        with pytest.raises(RecognitionConfigurationError):
            server_host(wrong)
    engine, port, server = served
    recognizer = LanRecognizer("localhost", port, KEY, fallback="error")
    try:
        assert recognizer.recognize(IMAGE, backend=BACKEND, command=None)["lines"] == [{"text": "served"}]
        assert recognizer.endpoint == f"localhost:{port}"
    finally:
        recognizer.close()
    # A name that resolves outside private ranges is not connected to.
    monkeypatch.setattr(transport.socket, "getaddrinfo",
                        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))])
    strict = LanRecognizer("public.example", port, KEY, fallback="error")
    try:
        with pytest.raises(RecognitionError, match="no private IPv4"):
            strict.recognize(IMAGE, backend=BACKEND, command=None)
    finally:
        strict.close()


def test_clock_difference_is_corrected_without_recognizing_twice(served):
    engine, port, _ = served
    recognizer = LanRecognizer("127.0.0.1", port, KEY, fallback="error")
    recognizer._channel._clock_offset = -5000.0  # The other PC's clock is far behind.
    try:
        assert recognizer.recognize(IMAGE, backend=BACKEND, command=None)["lines"] == [{"text": "served"}]
        assert len(engine.images) == 1 and abs(recognizer._channel._clock_offset) < 60
    finally:
        recognizer.close()


def test_unreachable_server_recognizes_locally_or_fails_by_policy():
    port = _free_port()
    now = [50.0]
    tolerant = LanRecognizer("127.0.0.1", port, KEY, fallback="local", clock=lambda: now[0])
    report = tolerant.recognize(IMAGE, backend=BACKEND, command=None, local=_local)
    assert report["recognition_host"] == "local" and "remote_fallback" in report
    now[0] += ocr_lan_client.RETRY_AFTER_S + 1  # The server is tried again later.
    assert tolerant.recognize(IMAGE, backend=BACKEND, command=None, local=_local)["remote_fallback"]
    with pytest.raises(RecognitionError, match="unavailable"):
        LanRecognizer("127.0.0.1", port, KEY, fallback="error").recognize(
            IMAGE, backend=BACKEND, command=None, local=_local)


def test_listener_needs_exact_addresses_clients_and_a_key():
    engine = Engine()
    for bind, clients, key in (("0.0.0.0", "127.0.0.1", KEY), ("127.0.0.1", "", KEY),
                               ("127.0.0.1", "127.0.0.1", b"short"), ("not-an-ip", "127.0.0.1", KEY)):
        with pytest.raises(RecognitionConfigurationError):
            LanOCRServer(bind, _free_port(), clients, key, engine)
    assert allowed_clients(" 192.168.1.20 ,192.168.1.50,192.168.1.20") == ("192.168.1.20", "192.168.1.50")
    assert lan_address(" 192.168.1.10 ") == "192.168.1.10"
    with pytest.raises(RecognitionConfigurationError):
        key_bytes("too short")
    # A line that was still in the clipboard is not taken for the key.
    with pytest.raises(RecognitionConfigurationError, match="not the shared key"):
        key_bytes("cls; & \"$HOME\\project\\python.exe\" -c \"import json; print('host=', d['host'])\"")
    generated = "Ab3_-" * 13
    assert key_bytes(f" {generated}\n") == generated.encode()
    assert key_fingerprint(generated.encode()) == key_fingerprint(key_bytes(generated))
    assert len(key_fingerprint(KEY)) == 8 and key_fingerprint(KEY) != key_fingerprint(b"x" * 48)
    assert sign(KEY, "/recognize", "1.5", "2,3", b"abc") == sign(KEY, "/recognize", "1.5", "2,3", b"abc")
    assert sign(KEY, "/recognize", "1.5", "2,3", b"abc") != sign(KEY, "/status", "1.5", "2,3", b"abc")


class _Settings:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = get_nested(self.values, key, default)
        return expected_type(value) if expected_type is not None and value is not None else value


def _panel(**remote):
    values = {}
    for key, value in remote.items():
        set_nested(values, "cv.ocr.remote." + key, value)
    return SimpleNamespace(mw=SimpleNamespace(settings_manager=_Settings(values)))


def test_remote_selection_is_read_from_settings_on_every_call(monkeypatch):
    monkeypatch.setattr("vision.ocr_lan_contracts.read_shared_key", lambda: KEY)
    assert settings_access.neural_ocr_remote_for_panel(_panel()) is None
    assert settings_access.neural_ocr_remote_for_panel(_panel(enabled=False, host="192.168.1.10")) is None
    chosen = settings_access.neural_ocr_remote_for_panel(
        _panel(enabled=True, host="192.168.1.10", port=47700, fallback="error"))
    assert (chosen.host, chosen.port, chosen.fallback) == ("192.168.1.10", 47700, "error")
    same = settings_access.neural_ocr_remote_for_panel(
        _panel(enabled=True, host="192.168.1.10", port=47700, fallback="error"))
    assert same is chosen  # The connection and its backoff survive between recognitions.


def test_unconfigured_connection_follows_the_same_policy(monkeypatch):
    def missing():
        raise RecognitionConfigurationError("The shared key is not set on this computer")
    monkeypatch.setattr("vision.ocr_lan_contracts.read_shared_key", missing)
    reported = []
    monkeypatch.setattr(settings_access, "BOUNDARY", SimpleNamespace(
        report_missing_backend_once=lambda **kwargs: reported.append(kwargs["key"])))
    assert settings_access.neural_ocr_remote_for_panel(
        _panel(enabled=True, host="192.168.1.10", fallback="local")) is None
    assert reported == ["text_ocr.remote_not_configured"]
    with pytest.raises(NeuralOCRConfigurationError, match="not configured"):
        settings_access.neural_ocr_remote_for_panel(_panel(enabled=True, host="192.168.1.10", fallback="error"))


def _report(**extra):
    return {"lines": [], "rapidocr_version": "3.10.0", "onnxruntime_version": "test",
            "model_assets": [{"filename": "det.onnx", "sha256": "a" * 64},
                             {"filename": "rec.onnx", "sha256": "b" * 64}],
            "device": "cpu", "elapsed_ms": 2, "inference_ms": 1, **extra}


@pytest.mark.parametrize("fallback", [None, "server down"])
def test_runner_sends_the_explicit_recognizer_as_the_local_path(monkeypatch, qapp, fallback):
    calls = []

    class Remote:
        def recognize(self, image, *, local, **kwargs):
            calls.append(("remote", kwargs["backend"]))
            if fallback is None:
                return _report(recognition_host="192.168.1.10:47631")
            return {**local(image, **kwargs), "recognition_host": "local", "remote_fallback": fallback}

    def game_bound(image, **kwargs):
        calls.append(("game-bound", kwargs["execution"]))
        return _report()

    monkeypatch.setattr(neural_runner, "neural_ocr_command_for_panel", lambda panel: ["selected-python"])
    monkeypatch.setattr(neural_runner, "neural_ocr_execution_for_panel", lambda panel: NeuralOCRExecution())
    monkeypatch.setattr(neural_runner, "neural_ocr_remote_for_panel", lambda panel: Remote())
    monkeypatch.setattr(neural_runner, "recognize_neural", lambda *a, **k: pytest.fail("local owner bypassed"))
    _, _, metrics, _ = neural_runner.run_neural_ocr(
        np.zeros((40, 60, 3), np.uint8), TextOCRParams(backend=BACKEND), None, recognizer=game_bound)
    if fallback is None:
        assert calls == [("remote", BACKEND)]
        assert metrics["ocr_recognition_host"] == "192.168.1.10:47631" and "ocr_remote_fallback" not in metrics
    else:
        assert calls == [("remote", BACKEND), ("game-bound", NeuralOCRExecution())]
        assert metrics["ocr_recognition_host"] == "local" and metrics["ocr_remote_fallback"] == "server down"


def test_registry_contract_and_agent_access():
    from vision.recognition_options import is_valid_reuse_value

    registry = build_settings_registry()
    defaults = {"cv.ocr.remote.enabled": False, "cv.ocr.remote.host": "", "cv.ocr.remote.port": 47631,
                "cv.ocr.remote.fallback": "local", "cv.ocr.server.bind_address": "",
                "cv.ocr.server.port": 47631, "cv.ocr.server.allowed_clients": "",
                "cv.ocr.server.projects": "", "cv.ocr.server.autostart": False,
                "cv.ocr.server.reuse_position": True, "cv.ocr.server.reuse_misses": True,
                "cv.ocr.server.reuse_text": True, "cv.ocr.server.send_tracked_crop": True,
                "cv.ocr.server.tracked_crop_percent": 25, "cv.ocr.server.reuse_ttl_s": 30,
                "cv.ocr.server.reuse_entries": 1024, "cv.ocr.server.reuse_mib": 8}
    for key, default in defaults.items():
        spec = registry.get(key)
        assert spec.default == default and 0 < len(spec.description) <= 256, key
    for name, upper in (("tracked_crop_percent", 100), ("reuse_ttl_s", 600),
                        ("reuse_entries", 16384), ("reuse_mib", 128)):
        spec = registry.get(f"cv.ocr.server.{name}")
        assert spec.validate(1) == 1 and spec.validate(upper) == upper
        for invalid in (0, upper + 1):
            with pytest.raises(ValueError, match="cv.ocr.server"):
                spec.validate(invalid)
        assert not is_valid_reuse_value(name, True)
    assert not is_valid_reuse_value("reuse_text", 1)
    assert registry.get("cv.ocr.remote.host").validate("192.168.1.10") == "192.168.1.10"
    # A virtual machine names the computer behind its virtual switch.
    assert registry.get("cv.ocr.remote.host").validate("laptop.mshome.net") == "laptop.mshome.net"
    assert registry.get("cv.ocr.server.allowed_clients").validate("192.168.1.20, 192.168.1.50")
    for key, invalid in (("cv.ocr.remote.host", "laptop_pc"), ("cv.ocr.remote.host", "0.0.0.0"),
                         ("cv.ocr.remote.port", 80), ("cv.ocr.remote.fallback", "cloud"),
                         ("cv.ocr.server.bind_address", "0.0.0.0"), ("cv.ocr.server.port", 70000),
                         ("cv.ocr.server.allowed_clients", "192.168.1.20;192.168.1.50"),
                         ("cv.ocr.server.projects", "relative/project.json"),
                         ("cv.ocr.server.projects", "bad name=C:/markup/project.json")):
        with pytest.raises(Exception, match="cv.ocr"):
            registry.get(key).validate(invalid)
    # Agents may point this computer at a server; who may reach this computer is the user's call.
    for key in ("cv.ocr.remote.enabled", "cv.ocr.remote.host", "cv.ocr.remote.port", "cv.ocr.remote.fallback"):
        assert mutation_metadata(key, registry) == {"editable": True}
    for key in ("cv.ocr.server.bind_address", "cv.ocr.server.port", "cv.ocr.server.allowed_clients",
                "cv.ocr.server.projects", "cv.ocr.server.autostart"):
        assert mutation_metadata(key, registry) == {
            "editable": False, "editability_reason": "network_exposure_requires_user"}
