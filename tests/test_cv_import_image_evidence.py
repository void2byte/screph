"""Request-scoped reuse must retain fresh source and target content authority."""

from copy import deepcopy
import os

import numpy as np
import pytest

from project_core.storage import ArtifactStore
from screen_selector.cv.image_artifacts.reader import ImageArtifactReader
from screen_selector.selector.persistence import cv_import_image_evidence as evidence
from screen_selector.selector.persistence.cv_spatial_import import import_coordinate_contract
from test_cv_image_artifacts import source, _crop


@pytest.fixture
def images(source, tmp_path):
    store, _, canonical, _ = source
    view, pixels = _crop(source)
    target = ArtifactStore(tmp_path / "target")
    return store, canonical, view, pixels, target


def test_equal_fresh_content_reuses_decode_and_copy(images, monkeypatch):
    store, canonical, view, pixels, target = images
    path = store.resolve_ref(view.artifact_ref)
    calls = {"decode": 0, "copy": 0}
    load, copy = evidence.load_qimage, evidence.copy_image_artifact

    def decode(*args, **kwargs):
        calls["decode"] += 1
        return load(*args, **kwargs)

    def copying(*args, **kwargs):
        calls["copy"] += 1
        return copy(*args, **kwargs)

    monkeypatch.setattr(evidence, "load_qimage", decode)
    monkeypatch.setattr(evidence, "copy_image_artifact", copying)
    owner = evidence.CVImportImageEvidence()
    for _ in range(2):
        assert owner.dimensions(path) == {"w": 180, "h": 150}
        record = owner.copy(path, target, producer="test", metadata={"role": "second"})
        assert record.metadata == {"role": "second"}
    assert calls == {"decode": 1, "copy": 1}
    np.testing.assert_array_equal(
        ImageArtifactReader().rgba(target.resolve_ref(record.artifact_ref), verify=True), pixels,
    )
    # A later request must make its own full decoded proof and publication check.
    later = evidence.CVImportImageEvidence()
    later.dimensions(path)
    later.copy(path, target, producer="test")
    assert calls == {"decode": 2, "copy": 2}


def _tamper_same_size_and_mtime(path):
    info = path.stat()
    data = bytearray(path.read_bytes())
    data[-8] ^= 1
    path.write_bytes(data)
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))


@pytest.mark.parametrize("part", ["canonical", "view"])
@pytest.mark.parametrize("operation", ["dimensions", "copy"])
def test_changed_source_or_dependency_cannot_reuse_evidence(images, part, operation):
    store, canonical, view, _, target = images
    owner = evidence.CVImportImageEvidence()
    path = store.resolve_ref(view.artifact_ref)
    owner.dimensions(path)
    owner.copy(path, target, producer="test")
    changed = store.resolve_ref(canonical.artifact_ref if part == "canonical" else view.artifact_ref)
    _tamper_same_size_and_mtime(changed)
    with pytest.raises(ValueError, match="SHA-256|filename"):
        if operation == "dimensions":
            owner.dimensions(path)
        else:
            owner.copy(path, target, producer="test")


@pytest.mark.parametrize("part", ["canonical", "view"])
def test_changed_target_dependency_cannot_pass_cached_readback(images, part):
    store, canonical, view, _, target = images
    owner = evidence.CVImportImageEvidence()
    path = store.resolve_ref(view.artifact_ref)
    owner.copy(path, target, producer="test")
    changed = target.resolve_ref(canonical.artifact_ref if part == "canonical" else view.artifact_ref)
    _tamper_same_size_and_mtime(changed)
    malicious = changed.read_bytes()
    with pytest.raises(ValueError, match="Immutable image object conflicts"):
        owner.copy(path, target, producer="test")
    assert changed.read_bytes() == malicious  # No-clobber remains mandatory.


def test_missing_target_dependency_is_republished_and_verified(images):
    store, canonical, view, pixels, target = images
    owner = evidence.CVImportImageEvidence()
    path = store.resolve_ref(view.artifact_ref)
    owner.copy(path, target, producer="test")
    target.resolve_ref(canonical.artifact_ref).unlink()
    owner.copy(path, target, producer="test")
    np.testing.assert_array_equal(
        ImageArtifactReader().rgba(target.resolve_ref(view.artifact_ref), verify=True), pixels,
    )


def test_source_change_during_reused_target_readback_is_rejected(images, monkeypatch):
    store, canonical, view, _, target = images
    owner = evidence.CVImportImageEvidence()
    path = store.resolve_ref(view.artifact_ref)
    owner.copy(path, target, producer="test")
    readback = target.current_digest
    changed = False

    def racing_readback(ref):
        nonlocal changed
        digest = readback(ref)
        if not changed:
            changed = True
            _tamper_same_size_and_mtime(store.resolve_ref(canonical.artifact_ref))
        return digest

    monkeypatch.setattr(target, "current_digest", racing_readback)
    with pytest.raises(ValueError, match="SHA-256|changed while copying"):
        owner.copy(path, target, producer="test")


@pytest.mark.parametrize("field,value", [
    ("canonical_source_size_px", {"w": 1, "h": 1}),
    ("canonical_source_sha256", "sha256:" + "0" * 64),
])
def test_each_later_coordinate_contract_is_checked(images, field, value):
    store, canonical, view, _, target = images
    owner = evidence.CVImportImageEvidence()
    record = owner.copy(store.resolve_ref(view.artifact_ref), target, producer="test")
    asset = {"sha256": record.content_sha256, "coordinate_contract": {
        "canonical_source_ref": canonical.artifact_ref,
        "canonical_source_size_px": {"w": 320, "h": 240},
        "canonical_source_sha256": canonical.content_sha256,
        "source_image_artifact_ref": view.artifact_ref,
    }}
    kwargs = dict(source_root=str(store.root_dir), target_store=target,
                  write_report=None, image_evidence=owner)
    assert import_coordinate_contract(asset, record, **kwargs) == asset["coordinate_contract"]
    changed = deepcopy(asset)
    changed["coordinate_contract"][field] = value
    with pytest.raises(ValueError, match="CV canonical source"):
        import_coordinate_contract(changed, record, **kwargs)
