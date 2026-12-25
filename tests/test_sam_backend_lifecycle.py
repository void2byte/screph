"""Deterministic SAM leases and artifact integrity; no weights, downloads or inference SDK."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import threading

import pytest

from vision.sam import sam_inference as sam
from vision.sam import lifecycle


class Settings:
    def __init__(self, root):
        self.values = {"sam.models_dir": str(root)}
        self.writes = []

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.writes.append((key, value))
        self.values[key] = value


class Backend(sam.SAMBackend):
    loaded = []
    closed = []
    hook = None

    def _load_model(self, checkpoint):
        type(self).loaded.append(self)
        if type(self).hook:
            type(self).hook()
        self._model = checkpoint.read()

    def segment_auto(self, image):
        self._require_lease()
        return self._model

    def segment_with_point(self, image, point, *, multimask=True):
        return self.segment_auto(image)

    def close(self):
        type(self).closed.append(self)
        super().close()


@pytest.fixture
def runtime(monkeypatch):
    assert sam.clear_backend_cache()
    Backend.loaded, Backend.closed, Backend.hook = [], [], None
    monkeypatch.setattr(sam, "MobileSAMBackend", Backend)
    monkeypatch.setattr(sam, "FastSAMBackend", Backend)
    monkeypatch.setattr(sam, "_runtime_identity", lambda device, name: (device, ("test-runtime", device, name)))
    yield
    assert sam.clear_backend_cache()


def request(tmp_path, name="fast_sam", content=b"checkpoint-A", settings=None):
    settings = settings or Settings(tmp_path)
    path = tmp_path / ("FastSAM-s.pt" if name == "fast_sam" else "mobile_sam.pt")
    path.write_bytes(content)
    return lifecycle.snapshot_sam_request(name, settings_manager=settings, device="cpu")


def use(snapshot, cancelled=None):
    with sam.acquire_backend(request=snapshot, cancelled=cancelled) as backend:
        return backend, backend.segment_auto(None), backend.provenance


def off_thread(function, *args):
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(function, *args).result(10)


def test_concurrent_requests_load_once_and_never_mutate_torch_load(runtime, tmp_path):
    import torch
    original = torch.load
    safe_globals = list(torch.serialization.get_safe_globals())
    snapshot = request(tmp_path)
    entered, release = threading.Event(), threading.Event()
    Backend.hook = lambda: (entered.set(), release.wait(5))
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(use, snapshot) for _ in range(6)]
        try:
            assert entered.wait(3)
            assert len(Backend.loaded) == 1
            assert not sam.clear_backend_cache()  # A borrowed model cannot be destroyed.
        finally:
            release.set()
        results = [future.result(10) for future in futures]
    assert len({id(result[0]) for result in results}) == 1
    assert len(Backend.loaded) == 1
    assert all(result[1] == b"checkpoint-A" for result in results)
    assert torch.load is original
    assert torch.serialization.get_safe_globals() == safe_globals
    with pytest.raises(RuntimeError, match="active acquire_backend"):
        results[0][0].segment_auto(None)


def test_frozen_settings_owner_device_and_checkpoint_replacement(runtime, tmp_path):
    owner = Settings(tmp_path)
    first = request(tmp_path, settings=owner)
    a, _, provenance_a = off_thread(use, first)
    other_owner = Settings(tmp_path)
    other = lifecycle.snapshot_sam_request("fast_sam", settings_manager=other_owner, device="cpu")
    b, _, _ = off_thread(use, other)
    assert b is not a
    assert a.request.settings_owner is owner and b.request.settings_owner is other_owner
    initial_stat = first.checkpoint.stat()
    first.checkpoint.write_bytes(b"checkpoint-B")  # Same byte length and restored mtime.
    os.utime(first.checkpoint, ns=(initial_stat.st_atime_ns, initial_stat.st_mtime_ns))
    c, value, provenance_c = off_thread(use, first)
    assert c is not a and value == b"checkpoint-B"
    assert provenance_a["sha256"] != provenance_c["sha256"]
    assert provenance_c["trust"] == "operator-managed-unpinned"
    assert len(sam._BACKEND_CACHE) == 2 and not a._loaded
    destination = tmp_path / "alternative.pt"
    destination.write_bytes(b"another-checkpoint")
    owner.values["sam.fast.checkpoint"] = str(destination)
    assert not lifecycle.request_still_current(first)
    new = lifecycle.snapshot_sam_request("fast_sam", settings_manager=owner, device="cpu")
    d, value, _ = off_thread(use, new)
    assert value == b"another-checkpoint" and d.request is new
    auto = lifecycle.snapshot_sam_request("fast_sam", settings_manager=owner, device="auto")
    assert off_thread(use, auto)[0] is not d
    assert not owner.writes and not other_owner.writes


def test_gui_snapshot_never_hashes_or_loads_and_acquisition_fails_before_io(runtime, qt_application, tmp_path, monkeypatch):
    settings = Settings(tmp_path)
    monkeypatch.setattr(sam, "inspect_sam_artifact", lambda *_args: pytest.fail("GUI hashed weights"))
    snapshot = lifecycle.snapshot_sam_request("mobile_sam", settings_manager=settings)
    assert not snapshot.checkpoint.exists()
    assert not settings.writes
    with pytest.raises(RuntimeError, match="outside the GUI thread"):
        with sam.acquire_backend(request=snapshot):
            pytest.fail("GUI acquired a model")


def test_required_pin_checked_before_deserialization_and_snapshot_is_immutable(runtime, tmp_path, monkeypatch):
    snapshot = request(tmp_path, "mobile_sam")
    pin = hashlib.sha256(b"checkpoint-A").hexdigest()
    monkeypatch.setattr(lifecycle, "_artifact_policy", lambda _name: (pin, "fixture@revision", "manifest-sha256"))
    valid_backend = off_thread(use, snapshot)[0]
    verified = lifecycle.inspect_sam_artifact(snapshot)
    with lifecycle.verified_checkpoint_stream(verified) as stream:
        snapshot.checkpoint.write_bytes(b"checkpoint-B")
        assert stream.read() == b"checkpoint-A"
    with pytest.raises(lifecycle.SAMArtifactChanged):
        with lifecycle.verified_checkpoint_stream(verified):
            pytest.fail("changed checkpoint reached deserializer")
    with pytest.raises(ValueError, match="SHA256 mismatch"):
        off_thread(use, snapshot)
    assert Backend.loaded == [valid_backend]  # Cached A was not served after corruption.


def test_cancel_during_native_load_discards_model_and_waiting_acquisition(runtime, tmp_path):
    snapshot = request(tmp_path)
    entered, release, cancelled = threading.Event(), threading.Event(), threading.Event()
    Backend.hook = lambda: (entered.set(), release.wait(5))
    with ThreadPoolExecutor(max_workers=2) as pool:
        loading = pool.submit(use, snapshot, cancelled.is_set)
        try:
            assert entered.wait(3)
            waiting_cancelled = threading.Event()
            waiting = pool.submit(use, snapshot, waiting_cancelled.is_set)
            waiting_cancelled.set()
            with pytest.raises(lifecycle.SAMCancelled):
                waiting.result(3)
            cancelled.set()
            assert not loading.done()
        finally:
            release.set()
        with pytest.raises(lifecycle.SAMCancelled):
            loading.result(5)
    assert not sam._BACKEND_CACHE
    assert len(Backend.loaded) == 1 and not Backend.loaded[0]._loaded


def test_fastsam_legacy_loader_is_explicitly_blocked_without_global_overrides(tmp_path, monkeypatch):
    import torch
    original = torch.load
    safe_globals = list(torch.serialization.get_safe_globals())
    snapshot = request(tmp_path)
    monkeypatch.setattr(sam, "_runtime_identity", lambda *_args: ("cpu", ("test",)))
    assert sam.clear_backend_cache()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(use, snapshot) for _ in range(2)]
        for future in futures:
            with pytest.raises(RuntimeError, match="FastSAM loading is blocked"):
                future.result(5)
    assert torch.load is original
    assert torch.serialization.get_safe_globals() == safe_globals
    assert not sam._BACKEND_CACHE


def test_mobile_loader_uses_checkpoint_none_and_restricted_state_without_global_changes(tmp_path, monkeypatch):
    import io
    import pickle
    import sys
    import types
    import torch
    snapshot = request(tmp_path, "mobile_sam")
    calls = []

    class Architecture:
        def load_state_dict(self, state):
            calls.append(state)
        def to(self, device):
            assert device == "cpu"
        def eval(self):
            pass

    def build(*, checkpoint):
        assert checkpoint is None
        return Architecture()

    sdk = types.ModuleType("mobile_sam")
    sdk.sam_model_registry = {"vit_t": build}
    sdk.SamPredictor = sdk.SamAutomaticMaskGenerator = lambda model: model
    monkeypatch.setitem(sys.modules, "mobile_sam", sdk)
    original = torch.load
    data = io.BytesIO()
    torch.save({"sentinel": torch.tensor([7])}, data)
    data.seek(0)
    backend = sam.MobileSAMBackend(snapshot, None, "cpu", ())
    backend._load_model(data)
    assert calls[0]["sentinel"].item() == 7
    assert torch.load is original
    # A full Python object is not accepted as an arbitrary trusted model.
    rejected = io.BytesIO()
    torch.save(lifecycle.SAMCancelled("synthetic object"), rejected)
    rejected.seek(0)
    with pytest.raises(pickle.UnpicklingError):
        backend._load_model(rejected)
    assert torch.load is original and len(calls) == 1


def test_runtime_change_and_non_reentrant_lease(runtime, tmp_path, monkeypatch):
    snapshot = request(tmp_path)
    first = off_thread(use, snapshot)[0]
    monkeypatch.setattr(sam, "_runtime_identity", lambda *_args: ("cpu", ("new-runtime",)))
    second = off_thread(use, snapshot)[0]
    assert second is not first

    def nested():
        with sam.acquire_backend(request=snapshot):
            with pytest.raises(RuntimeError, match="not reentrant"):
                with sam.acquire_backend(request=snapshot):
                    pass
    off_thread(nested)


def test_preload_and_detached_cv_snapshots_reuse_the_same_settings_origin(runtime, tmp_path):
    from types import SimpleNamespace
    from screen_selector.cv.async_ops.processing import FrozenSettingsSnapshot
    from screen_selector.cv.methods.core.model_preloader import _snapshot_request
    from screen_selector.cv.methods.core.sam_base import BaseSAMCVMethod
    from screen_selector.cv.panel.context_adapters import MainPanelSettingsPort

    settings = Settings(tmp_path)
    settings.values["sam.fast.checkpoint"] = str(tmp_path / "FastSAM-s.pt")
    request(tmp_path, settings=settings)
    payload = {"sam": {"models_dir": str(tmp_path), "fast": {"checkpoint": settings.values["sam.fast.checkpoint"]}}}
    settings.get_all_settings = lambda: payload
    gui_panel = SimpleNamespace(context_ports=SimpleNamespace(settings=MainPanelSettingsPort(settings)))
    gui_request = _snapshot_request(gui_panel, "SAM-Fast")
    initial = off_thread(use, gui_request)[0]

    class Method(BaseSAMCVMethod):
        backend_name = "fast_sam"

    def worker():
        # These are real per-job snapshot ports, not the live SettingsManager.
        frozen = FrozenSettingsSnapshot(payload)
        panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=frozen),
                                sam_settings_owner_key=lifecycle.sam_settings_owner_key(settings),
                                sam_cancelled=lambda: False)
        with Method()._acquire_backend(panel) as model:
            return model
    assert off_thread(worker) is initial
    assert off_thread(worker) is initial
    assert len(Backend.loaded) == 1
