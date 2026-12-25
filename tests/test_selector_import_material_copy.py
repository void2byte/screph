from hashlib import sha256
from threading import Barrier, Lock

import pytest

from project_core.storage import ArtifactStore, AtomicStoreSourceChangedError, AtomicStoreRootChangedError
from screen_selector.selector.persistence.project_merge.preservation import _copy_materials


def material_set(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    materials = {}
    for index in range(40):
        data = (str(index) * 1024).encode()
        ref = f"image-{index}.bin"
        (root / ref).write_bytes(data)
        materials[ref] = sha256(data).hexdigest()
    return root, materials, ArtifactStore(tmp_path / "destination")


def test_import_copy_overlaps_bounded_writes_and_preserves_independent_bytes(tmp_path, monkeypatch):
    root, materials, target = material_set(tmp_path)
    original = ArtifactStore.write_file
    gate, mutex = Barrier(8, timeout=10), Lock()
    active = peak = entered = 0

    def write(store, *args, **kwargs):
        nonlocal active, peak, entered
        with mutex:
            active += 1
            peak = max(peak, active)
            entered += 1
            first = entered <= 8
        try:
            if first:
                gate.wait()
            return original(store, *args, **kwargs)
        finally:
            with mutex:
                active -= 1

    monkeypatch.setattr(ArtifactStore, "write_file", write)
    _copy_materials(root, materials, target, None)
    assert peak == 8 and active == 0
    for ref, digest in materials.items():
        assert target.current_digest(ref) == "sha256:" + digest
    (root / "image-0.bin").write_bytes(b"changed source")
    assert target.current_digest("image-0.bin") == "sha256:" + materials["image-0.bin"]


@pytest.mark.parametrize("cancel", [False, True])
def test_copy_failure_or_cancellation_drains_workers_before_return(tmp_path, monkeypatch, cancel):
    root, materials, target = material_set(tmp_path)
    original = ArtifactStore.write_file
    mutex = Lock()
    active = started = finished = 0

    def write(store, *args, **kwargs):
        nonlocal active, started, finished
        with mutex:
            active += 1
            started += 1
        try:
            if not cancel and args[0] == "image-0.bin":
                raise OSError("injected copy failure")
            return original(store, *args, **kwargs)
        finally:
            with mutex:
                active -= 1
                finished += 1

    def check():
        if cancel and finished:
            raise RuntimeError("superseded")

    monkeypatch.setattr(ArtifactStore, "write_file", write)
    with pytest.raises((RuntimeError, OSError), match="superseded|injected"):
        _copy_materials(root, materials, target, check)
    assert active == 0 and started == finished and started <= 8


def test_parallel_copy_rejects_changed_material(tmp_path):
    root, materials, target = material_set(tmp_path)
    (root / "image-0.bin").write_bytes(b"corrupted")
    with pytest.raises(AtomicStoreSourceChangedError, match="source digest does not match"):
        _copy_materials(root, materials, target, None)
    assert not target.has_artifact("image-0.bin")


def test_workers_keep_original_root_authority(tmp_path, monkeypatch):
    import screen_selector.selector.persistence.project_merge.preservation as module
    root, materials, target = material_set(tmp_path)
    executor = module.ThreadPoolExecutor

    def replace_root(**kwargs):
        target.root_dir.rename(tmp_path / "original-target")
        target.root_dir.mkdir()
        return executor(**kwargs)

    monkeypatch.setattr(module, "ThreadPoolExecutor", replace_root)
    with pytest.raises(AtomicStoreRootChangedError, match="root|identity|changed"):
        _copy_materials(root, materials, target, None)
    assert not list(target.root_dir.rglob("image-*.bin"))
