import dataclasses
import json
import zipfile

import pytest

from runtime.pack_catalog import WINDOWS_CPYTHON_312_CPU_TARGET, managed_pack_target
from runtime.pack_metadata import (
    ARCHIVE_FORMAT, PACK_FORMAT, PUBLICATION_FORMAT, pack_envelope,
    read_archive_pack_manifest, read_pack_document, read_pack_document_bytes,
    read_pack_target, target_path_segment, MAX_PACK_MANIFEST_BYTES,
)
from runtime.pack_target import PackTargetError
from utils.release_endpoints import (
    default_ml_runtime_pack_publication_url, runtime_dependency_archive_url,
    runtime_dependency_publication_manifest_url,
)


TARGET = WINDOWS_CPYTHON_312_CPU_TARGET


@pytest.mark.parametrize("format_name", [PACK_FORMAT, ARCHIVE_FORMAT, PUBLICATION_FORMAT])
def test_envelope_keeps_one_exact_target(format_name):
    payload = pack_envelope(format_name, TARGET)
    assert read_pack_target(payload, expected_format=format_name) == TARGET
    assert payload["target_key"] == "sha256:8f231c64cd9e708c5076bc3865a9ea2938ba50094eb1db9ea9a405bc3a092f26"


@pytest.mark.parametrize("field,value", [
    ("schema_version", 1), ("schema_version", True), ("schema_version", "2"),
    ("target_key", "sha256:" + "0" * 64), ("target", {}),
    ("format", ARCHIVE_FORMAT),
])
def test_envelope_does_not_admit_legacy_or_forged_identity(field, value):
    payload = pack_envelope(PACK_FORMAT, TARGET)
    payload[field] = value
    with pytest.raises(PackTargetError):
        read_pack_target(payload, expected_format=PACK_FORMAT)


def test_native_variants_have_separate_urls_and_filesystem_names():
    linux = dataclasses.replace(TARGET, platform="linux", glibc_minimum=(2, 28))
    targets = [TARGET, linux, dataclasses.replace(linux, glibc_minimum=(2, 31)),
               dataclasses.replace(TARGET, compute_kind="cuda", cuda_version=(12, 4))]
    segments = {target_path_segment(target) for target in targets}
    assert len(segments) == 4
    assert all(len(segment) == 71 and ":" not in segment for segment in segments)
    urls = {runtime_dependency_archive_url(target=target, version="1", filename="same.zip")
            for target in targets}
    pointers = {runtime_dependency_publication_manifest_url(target=target) for target in targets}
    assert len(urls) == len(pointers) == 4


def test_unqualified_linux_catalog_has_no_windows_default():
    assert managed_pack_target("ml.runtime", platform_name="linux") is None
    assert default_ml_runtime_pack_publication_url(platform_name="linux") == ""
    assert default_ml_runtime_pack_publication_url(platform_name="windows")


@pytest.mark.parametrize("version", ["../1", "1/2", "1\\2", "1?x", "1%2f2"])
def test_publication_identity_cannot_inject_path_segments(version):
    with pytest.raises(ValueError):
        runtime_dependency_archive_url(target=TARGET, version=version)


def test_archive_reads_inner_target_and_rejects_duplicate_json_or_zip_entries(tmp_path):
    path = tmp_path / "pack.zip"
    content = json.dumps(pack_envelope(PACK_FORMAT, TARGET)).encode()
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", content)
    payload, digest = read_archive_pack_manifest(path)
    assert read_pack_target(payload, expected_format=PACK_FORMAT) == TARGET
    assert len(digest) == 64
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", b'{"schema_version":2,"schema_version":2}')
    with pytest.raises(PackTargetError, match="duplicate"):
        read_archive_pack_manifest(path)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", content)
        with pytest.warns(UserWarning, match="Duplicate"):
            archive.writestr("manifest.json", content)
    with pytest.raises(PackTargetError, match="archive_manifest_invalid"):
        read_archive_pack_manifest(path)


@pytest.mark.parametrize("content", [b'{"n":NaN}', b'{"n":Infinity}', b'{"n":-Infinity}',
                                     b'{"nested":{"x":1,"x":2}}', b'[]', b'\xff'])
def test_metadata_json_rejects_ambiguous_or_nonstandard_values(content):
    with pytest.raises(PackTargetError):
        read_pack_document_bytes(content)


def test_metadata_file_is_bounded_before_json_decode(tmp_path, monkeypatch):
    path = tmp_path / "oversized.json"
    path.write_bytes(b" " * (MAX_PACK_MANIFEST_BYTES + 1))
    monkeypatch.setattr(json, "loads", lambda *a, **kw: pytest.fail("oversized JSON decoded"))
    with pytest.raises(PackTargetError, match="budget_exceeded"):
        read_pack_document(path)
