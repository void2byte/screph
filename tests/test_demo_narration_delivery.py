import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from application_test_lab import narration_delivery as delivery
from application_test_lab.narration import text_key


@pytest.fixture(autouse=True)
def application(qapp):
    pass


def source(tmp_path, text="Учебная реплика", *, locale="ru-RU"):
    remote = tmp_path / "remote"
    remote.mkdir()
    audio = b"pre-generated audio"
    (remote / "voice.mp3").write_bytes(audio)
    entry = dict(text=text, file="voice.mp3", sha256=hashlib.sha256(audio).hexdigest(), size=len(audio))
    manifest = json.dumps(dict(format="screph.demo-narration.v1", locale=locale,
                               clips={text_key(text): entry})).encode()
    resources = tmp_path / "resources"
    resources.mkdir()
    manifest_name, descriptor_name = delivery.metadata_filenames(locale)
    (resources / manifest_name).write_bytes(manifest)
    (resources / descriptor_name).write_text(json.dumps(dict(
        format="screph.demo-narration.delivery.v1", locale=locale,
        manifest_sha256=hashlib.sha256(manifest).hexdigest(), base_url=remote.as_uri())))
    return resources, remote, entry


def prepare(tmp_path, resources, **kwargs):
    return delivery.prepare_narration(resource_root=resources, asset_root=tmp_path / "absent",
                                     destination=tmp_path / "cache", texts=["Учебная реплика"],
                                     allow_file_url=True, **kwargs)


def test_download_verified_cache_reused_offline_and_corruption_repaired(tmp_path):
    resources, remote, entry = source(tmp_path)
    progress = []
    prepare(tmp_path, resources, progress=lambda done, total: progress.append((done, total)))
    cache = delivery.cached_path(entry, tmp_path / "cache")
    assert cache.read_bytes() == (remote / "voice.mp3").read_bytes()
    assert progress == [(0, 1), (1, 1)]
    (remote / "voice.mp3").rename(remote / "offline.mp3")
    prepare(tmp_path, resources)
    cache.write_bytes(b"bad cache")
    (remote / "offline.mp3").rename(remote / "voice.mp3")
    prepare(tmp_path, resources)
    assert delivery.verified(cache, entry)
    assert not list(cache.parent.glob("*.partial"))


def test_english_delivery_downloads_own_pins_and_reuses_shared_cache(tmp_path, monkeypatch):
    from application_test_lab import narration
    text = "Prepared English speech."
    resources, remote, entry = source(tmp_path, text, locale="en-US")
    cache = tmp_path / "cache"
    delivery.prepare_narration(resource_root=resources, asset_root=tmp_path / "absent",
                               destination=cache, texts=[text], locale="en-US", allow_file_url=True)
    monkeypatch.setenv(delivery.CACHE_ENV, str(cache))
    monkeypatch.setattr(narration, "asset_root", lambda _locale: tmp_path / "absent")
    original = delivery.delivery_catalog
    monkeypatch.setattr(delivery, "delivery_catalog", lambda *_args, **options: original(resources, **options))
    remote.joinpath("voice.mp3").unlink()
    assert narration.narration_asset(text, locale="en-US") == delivery.cached_path(entry, cache)
    delivery.prepare_narration(resource_root=resources, asset_root=tmp_path / "absent",
                               destination=cache, texts=[text], locale="en-US", allow_file_url=True)
    assert not (resources / "narration_delivery.json").exists()
    descriptor = resources / "narration_delivery.en-US.json"
    document = json.loads(descriptor.read_text())
    document["base_url"] = ""
    descriptor.write_text(json.dumps(document))
    with pytest.raises(RuntimeError, match="No narration download source is configured.*en-US"):
        delivery.prepare_narration(resource_root=resources, asset_root=tmp_path / "absent",
                                   destination=tmp_path / "empty-cache", texts=[text], locale="en-US")
    document["locale"] = "ru-RU"
    descriptor.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="descriptor"):
        original(resources, locale="en-US")


def test_bad_download_and_cancel_never_publish_partial_clip(tmp_path, monkeypatch):
    resources, remote, entry = source(tmp_path)
    (remote / "voice.mp3").write_bytes(b"wrong audio")
    with pytest.raises(ValueError, match="integrity"):
        prepare(tmp_path, resources)
    assert not list((tmp_path / "cache").iterdir())
    cancelled = threading.Event()

    def interrupted(**kwargs):
        kwargs["destination"].write_bytes(b"unfinished")
        cancelled.set()
        raise RuntimeError("cancelled")

    monkeypatch.setattr(delivery, "download_narration", interrupted)
    with pytest.raises(RuntimeError, match="cancelled"):
        prepare(tmp_path, resources, cancelled=cancelled.is_set)
    assert not list((tmp_path / "cache").iterdir())


def test_manifest_pinning_missing_text_and_origin_validation(tmp_path):
    resources, _remote, _entry = source(tmp_path)
    descriptor_path = resources / "narration_delivery.json"
    descriptor = json.loads(descriptor_path.read_text())
    descriptor["base_url"] = "https://example.org/audio?token=secret"
    descriptor_path.write_text(json.dumps(descriptor))
    with pytest.raises(ValueError, match="query"):
        prepare(tmp_path, resources)
    descriptor["base_url"] = ""
    descriptor_path.write_text(json.dumps(descriptor))
    with pytest.raises(RuntimeError, match="No narration download source is configured"):
        prepare(tmp_path, resources)
    descriptor["manifest_sha256"] = "0" * 64
    descriptor_path.write_text(json.dumps(descriptor))
    with pytest.raises(ValueError, match="manifest integrity"):
        prepare(tmp_path, resources)


def test_explicit_asset_root_stays_offline_without_delivery_descriptor(tmp_path):
    from application_test_lab.narration import narration_asset
    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"local")
    (tmp_path / "manifest.json").write_text(json.dumps(dict(clips={text_key("Речь"): dict(
        text="Речь", file=audio.name, sha256=hashlib.sha256(audio.read_bytes()).hexdigest())})))
    assert narration_asset("Речь", tmp_path) == audio.resolve()
    delivery.prepare_narration(resource_root=tmp_path / "no-descriptor", asset_root=tmp_path,
                               destination=tmp_path / "unused-cache", texts=["Речь"])
    assert not (tmp_path / "unused-cache").exists()


def test_english_local_manifest_preflight_and_content_addressed_filename(tmp_path, monkeypatch):
    from application_test_lab.narration import narration_asset
    text = "Prepared English speech."
    audio = b"local English audio"
    digest = hashlib.sha256(audio).hexdigest()
    clip = tmp_path / f"{text_key(text)}.{digest}.wav"
    clip.write_bytes(audio)
    manifest = dict(format="screph.demo-narration.v1", locale="en-US", clips={text_key(text): dict(
        text=text, file=clip.name, sha256=digest, size=len(audio))})
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    delivery.prepare_narration(resource_root=tmp_path, asset_root=tmp_path, texts=[text], locale="en-US")
    assert narration_asset(text, tmp_path, locale="en-US") == clip.resolve()
    with pytest.raises(RuntimeError, match="delivery is not configured.*en-US"):
        delivery.prepare_narration(resource_root=tmp_path, asset_root=tmp_path, texts=["Missing English."], locale="en-US")
    manifest["locale"] = "ru-RU"
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RuntimeError, match="delivery is not configured.*en-US"):
        delivery.prepare_narration(resource_root=tmp_path, asset_root=tmp_path, texts=[text], locale="en-US")


@pytest.mark.parametrize("malformed", [[], {"clips": []}, {}])
def test_malformed_local_manifest_does_not_block_verified_delivery(tmp_path, monkeypatch, malformed):
    from application_test_lab import narration
    resources, _remote, entry = source(tmp_path)
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "manifest.json").write_text(json.dumps(malformed))
    delivery.prepare_narration(resource_root=resources, asset_root=assets,
                               destination=tmp_path / "cache", texts=["Учебная реплика"], allow_file_url=True)
    monkeypatch.setattr(narration, "ASSET_ROOT", assets)
    monkeypatch.setenv(delivery.CACHE_ENV, str(tmp_path / "cache"))
    original = delivery.delivery_catalog
    monkeypatch.setattr(delivery, "delivery_catalog", lambda **options: original(resources, **options))
    assert narration.narration_asset("Учебная реплика") == delivery.cached_path(entry, tmp_path / "cache")


@pytest.mark.parametrize("slow_headers", [False, True])
def test_qt_download_cancels_trickling_headers_and_body(qtbot, tmp_path, monkeypatch, slow_headers):
    from application_test_lab import narration_download as network
    from runtime.qt_jobs import QtJobController
    entered = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            entered.set()
            try:
                if slow_headers:
                    for byte in b"HTTP/1.1 200 OK\r\nContent-Length: 60\r\n\r\n":
                        self.wfile.write(bytes([byte]))
                        self.wfile.flush()
                        time.sleep(.05)
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", "60")
                    self.end_headers()
                for _ in range(60):
                    self.wfile.write(b"a")
                    self.wfile.flush()
                    time.sleep(.05)
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    # HTTP is deliberately limited to this synthetic localhost transport test.
    monkeypatch.setattr(network, "assert_supported_download_url", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(network, "assert_redirect_safe", lambda *_args, **_kwargs: None)
    jobs = QtJobController()
    results = []
    jobs.finished.connect(results.append)
    destination = tmp_path / "test.partial"

    def execute(_request, token):
        return network.download_narration(url=f"http://127.0.0.1:{server.server_port}/audio",
                                         destination=destination, max_bytes=60,
                                         cancellation_callback=lambda: token.is_cancelled)
    try:
        jobs.start("cancelable-speech", execute)
        qtbot.waitUntil(entered.is_set)
        started = time.monotonic()
        jobs.cancel()
        qtbot.waitUntil(lambda: not jobs.is_running, timeout=1500)
        assert time.monotonic() - started < 1
        assert results and not results[0].ok
    finally:
        jobs.shutdown()
        server.shutdown()
        server.server_close()
        thread.join(2)


def test_child_config_uses_parent_verified_audio_cache(tmp_path):
    resources, _remote, entry = source(tmp_path)
    prepare(tmp_path, resources)
    task_env = dict(os.environ, SCREPH_CONFIG_DIR=str(tmp_path / "child-config"))
    task_env[delivery.CACHE_ENV] = str(tmp_path / "cache")
    script = (
        "from pathlib import Path; from application_test_lab import narration; "
        "from application_test_lab import narration_delivery as d; "
        "narration.ASSET_ROOT=Path('nonexistent-bundled-audio'); "
        "root=Path(__import__('sys').argv[1]); "
        "original=d.delivery_catalog; d.delivery_catalog=lambda **options: original(root, **options); "
        "print(narration.narration_asset('Учебная реплика').read_bytes().hex())"
    )
    result = subprocess.run([sys.executable, "-c", script, str(resources)], env=task_env,
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == delivery.cached_path(entry, tmp_path / "cache").read_bytes().hex()


def test_preparation_owner_delete_cancels_worker_without_late_ui(qapp, qtbot, monkeypatch):
    from application_test_lab.narration_preparation import NarrationPreparation, _ProgressBridge
    from runtime.qt_jobs import _ACTIVE_JOBS
    entered, finish = threading.Event(), threading.Event()
    was_cancelled = []

    def slow(**kwargs):
        entered.set()
        assert finish.wait(5)
        try:
            kwargs["cancelled"]()
        except Exception:
            was_cancelled.append(True)
            raise
        kwargs["progress"](1, 1)

    monkeypatch.setattr("application_test_lab.narration_preparation.prepare_narration", slow)
    owner = QObject()
    prep = NarrationPreparation(owner)
    calls = []
    prep.finished.connect(calls.append)
    prep.start()
    qtbot.waitUntil(entered.is_set)
    owner.deleteLater()
    qtbot.wait(10)
    finish.set()
    qtbot.waitUntil(lambda: not _ACTIVE_JOBS)
    assert was_cancelled and not calls
    qtbot.waitUntil(lambda: not qapp.findChildren(_ProgressBridge))


@pytest.mark.parametrize("mode", ["redirect", "oversize"])
def test_qt_transport_rejects_redirect_before_following_and_oversized_body(qtbot, tmp_path, monkeypatch, mode):
    from application_test_lab import narration_download as network
    from runtime.qt_jobs import QtJobController
    from utils.server_client import ServerClientError
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            hits.append(self.path)
            if mode == "redirect":
                self.send_response(302)
                self.send_header("Location", "/forbidden")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header("Content-Length", "128")
                self.end_headers()
                self.wfile.write(b"x" * 128)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    monkeypatch.setattr(network, "assert_supported_download_url", lambda *_args, **_kwargs: None)

    def redirect_policy(_original, final):
        if final.endswith("/forbidden"):
            raise ServerClientError("rejected redirect")

    monkeypatch.setattr(network, "assert_redirect_safe", redirect_policy)
    jobs = QtJobController()
    results = []
    jobs.finished.connect(results.append)
    try:
        jobs.start("bounded-speech", lambda _request, _token: network.download_narration(
            url=f"http://127.0.0.1:{server.server_port}/audio", destination=tmp_path / "audio.partial",
            max_bytes=10, cancellation_callback=lambda: False))
        qtbot.waitUntil(lambda: bool(results), timeout=3000)
        assert not results[0].ok
        assert ("rejected redirect" if mode == "redirect" else "size limit") in results[0].error.message
        assert hits == ["/audio"]
        assert (tmp_path / "audio.partial").stat().st_size == 0
    finally:
        jobs.shutdown()
        server.shutdown()
        server.server_close()
        thread.join(2)


def test_controller_preparation_cancel_and_silent_plan(qapp, qtbot, tmp_path, monkeypatch):
    from application_test_lab.controller import LaunchSettings, TestLabController
    from application_test_lab.demonstrations import demo_plan
    from application_test_lab.narration_preparation import NarrationPreparation
    monkeypatch.setattr("application_test_lab.distribution.missing_demo_assets", lambda: ())
    entered, finish = threading.Event(), threading.Event()

    def delayed(**kwargs):
        from application_test_lab.narration_catalog import source_texts
        # Playback uses the default narration only. The full catalog includes optional jokes.
        expected = source_texts(("demo.canvas-project",), include_launch_notice=False, jokes_enabled=False)
        assert set(kwargs["texts"]) == set(expected.values())
        entered.set()
        assert finish.wait(5)
        kwargs["cancelled"]()
        return "cache"

    monkeypatch.setattr("application_test_lab.narration_preparation.prepare_narration", delayed)
    controller = TestLabController(LaunchSettings(tmp_path, tmp_path / "config", tmp_path / "workspace"),
                                   session_root=tmp_path)
    starts = []
    monkeypatch.setattr(controller, "launch", lambda: starts.append(True))
    controller.run(demo_plan(["demo.canvas-project"], {}))
    qtbot.waitUntil(entered.is_set)
    assert controller.is_running and starts == [] and controller.state == "preparing"
    controller.cancel()
    finish.set()
    qtbot.waitUntil(lambda: not controller._narration_preparation.busy)
    assert not starts and controller.report["status"] == "cancelled"
    controller.run(demo_plan(["demo.canvas-project"], {"narration_enabled": False}))
    assert starts == [True] and not controller._narration_preparation.busy
    controller.cancel()


@pytest.mark.parametrize("selection", ["en-US", "auto"])
def test_english_controller_preflight_failure_does_not_launch(qapp, qtbot, tmp_path, monkeypatch, selection):
    from application_test_lab.controller import LaunchSettings, TestLabController
    from application_test_lab.demonstrations import demo_plan
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.narration_locales import prepared_texts
    monkeypatch.setattr("application_test_lab.distribution.missing_demo_assets", lambda: ())
    monkeypatch.setattr("application_test_lab.narration_locales.current_narration_locale", lambda: "en-US")
    calls = []
    def unavailable(**options):
        calls.append(options)
        raise RuntimeError("English audio missing")
    monkeypatch.setattr("application_test_lab.narration_preparation.prepare_narration", unavailable)
    controller = TestLabController(LaunchSettings(tmp_path, tmp_path / "config", tmp_path / "workspace"),
                                   session_root=tmp_path)
    starts = []
    monkeypatch.setattr(controller, "launch", lambda: starts.append(True))
    controller.run(demo_plan(["demo.applied-learning"], {"narration_locale": selection}))
    qtbot.waitUntil(lambda: bool(controller.last_error))
    assert starts == [] and "English audio missing" in controller.last_error
    assert calls[0]["locale"] == "en-US"
    assert controller.plan.parameters["demo.applied-learning"]["narration_locale"] == "en-US"
    expected = source_texts(("demo.applied-learning",), include_launch_notice=False, jokes_enabled=False)
    assert set(calls[0]["texts"]) == set(prepared_texts(expected, "en-US").values())


def test_selected_old_route_prepares_without_unpublished_skill_clips(qtbot, tmp_path, monkeypatch):
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.narration_preparation import NarrationPreparation
    from application_test_lab.agent_skills_demo.content import INTRO_SPEECH
    from application_test_lab.demonstration_speech import russian_speech_text
    intro_speech = russian_speech_text(INTRO_SPEECH)
    old_texts = source_texts(("demo.canvas-project",), include_launch_notice=False, jokes_enabled=False)
    skill_texts = source_texts(("demo.agent-skills",), include_launch_notice=False, jokes_enabled=False)
    assert text_key(intro_speech) in skill_texts
    assert text_key(intro_speech) not in old_texts
    assert set(old_texts) <= set(source_texts())
    assert set(skill_texts) <= set(source_texts())

    assets = tmp_path / "local"
    assets.mkdir()
    audio = b"existing verified clip"
    (assets / "voice.mp3").write_bytes(audio)
    clips = {key: dict(text=text, file="voice.mp3", sha256=hashlib.sha256(audio).hexdigest())
             for key, text in old_texts.items()}
    (assets / "manifest.json").write_text(json.dumps({"clips": clips}), encoding="utf-8")
    resources, _remote, _entry = source(tmp_path)
    requested = []

    def prepare_selected(**kwargs):
        texts = tuple(kwargs.pop("texts"))
        requested.append(texts)
        return delivery.prepare_narration(resource_root=resources, asset_root=assets,
            destination=tmp_path / "cache", texts=texts, **kwargs)

    monkeypatch.setattr("application_test_lab.narration_preparation.prepare_narration", prepare_selected)
    preparation = NarrationPreparation()
    results = []
    preparation.finished.connect(results.append)
    preparation.start(("demo.canvas-project",), include_launch_notice=False)
    qtbot.waitUntil(lambda: len(results) == 1)
    assert results[0].ok
    assert set(requested[0]) == set(old_texts.values())
    assert text_key(intro_speech) not in {text_key(text) for text in requested[0]}
    preparation.start(("demo.agent-skills",), include_launch_notice=False)
    qtbot.waitUntil(lambda: len(results) == 2)
    assert not results[1].ok and "No prepared narration" in results[1].error.message
    assert set(requested[1]) == set(skill_texts.values())
    preparation.deleteLater()


def test_selected_catalog_union_preserves_complete_authoring_inventory():
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.demonstrations import DEMONSTRATIONS
    from application_test_lab.launch_notice_content import LAUNCH_NOTICE_SPEECH
    from application_test_lab.demonstration_speech import russian_speech_text
    union = {}
    for demo in DEMONSTRATIONS:
        union.update(source_texts((demo.scenario_id,)))
    assert union == source_texts()
    no_notice = source_texts(("demo.agent-skills",), include_launch_notice=False)
    with_notice = source_texts(("demo.agent-skills",))
    assert set(with_notice) - set(no_notice) == {text_key(russian_speech_text(text)) for text in LAUNCH_NOTICE_SPEECH}
    with pytest.raises(ValueError, match="Unknown narration scenarios"):
        source_texts(("unknown",))
