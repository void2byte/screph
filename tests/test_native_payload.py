"""Filesystem integrity tests; synthetic ELF headers do not qualify execution."""

import hashlib
import json
from pathlib import Path
import struct

import pytest

from tests.link_support import symlink_or_skip

from runtime import native_payload


ABI = "cpython-312-x86_64-linux-gnu"
SUFFIX = "." + ABI + ".so"


def _elf(*, machine=62, kind=3, bits=2, endian=1):
    ident = b"\x7fELF" + bytes((bits, endian, 1, 0)) + bytes(8)
    return struct.pack("<16sHHIQQQIHHHHHH", ident, kind, machine, 1,
                       0, 0, 0, 0, 64, 56, 0, 64, 0, 0) + b"synthetic test fixture"


@pytest.fixture
def payload(tmp_path, monkeypatch):
    root = tmp_path / "resources"
    monkeypatch.setattr(native_payload, "get_resource_root", lambda: root)
    monkeypatch.setattr(native_payload, "is_packaged_runtime", lambda **kwargs: False)
    monkeypatch.setattr(native_payload.sys, "platform", "linux")
    base = root / "private-runtime/cv-worker"
    base.mkdir(parents=True)
    files = {name + SUFFIX: _elf() for name in ("code_worker", "wire", "process_limits")}

    def publish(members=None):
        members = files if members is None else members
        for name, data in members.items():
            path = base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        metadata = {
            "schema": "screph.native-payload.v1", "group": "cv-worker", "abi": ABI,
            "files": {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                      for name, data in members.items()},
        }
        (base / native_payload.MANIFEST).write_text(json.dumps(metadata), encoding="utf-8")
        return metadata

    publish()
    return root, base, files, publish


def _receipt(base, metadata):
    (base / native_payload.MANIFEST).write_text(json.dumps(metadata), encoding="utf-8")


def test_verified_files_and_staging_preserve_unrelated_caller_files(payload, tmp_path):
    _, base, files, _ = payload
    assert native_payload.payload_files("cv-worker") == files
    destination = tmp_path / "session/worker"
    destination.mkdir(parents=True)
    keep = destination / "input.json"
    keep.write_bytes(b"caller owned")
    assert native_payload.stage_payload("cv-worker", destination) == destination
    assert keep.read_bytes() == b"caller owned"
    assert all((destination / name).read_bytes() == data for name, data in files.items())
    assert not (destination / native_payload.MANIFEST).exists()


@pytest.mark.parametrize("platform,packaged,expect_error", [
    ("linux", True, True), ("linux", False, False),
    ("win32", True, False), ("win32", False, False),
])
def test_absent_payload_distinguishes_packaged_linux_from_source_and_windows(
    tmp_path, monkeypatch, platform, packaged, expect_error,
):
    monkeypatch.setattr(native_payload, "get_resource_root", lambda: tmp_path)
    monkeypatch.setattr(native_payload.sys, "platform", platform)
    monkeypatch.setattr(native_payload, "is_packaged_runtime", lambda **kwargs: packaged)
    if expect_error:
        with pytest.raises(native_payload.NativePayloadError, match="Missing"):
            native_payload.stage_payload("cv-worker", tmp_path / "destination")
    else:
        assert native_payload.stage_payload("cv-worker", tmp_path / "destination") is None
    assert not (tmp_path / "destination").exists()


def test_existing_group_without_receipt_is_invalid_even_in_development(payload):
    _, base, _, _ = payload
    (base / native_payload.MANIFEST).unlink()
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


@pytest.mark.parametrize("metadata", [None, [], "invalid", 42, True])
def test_non_object_receipt_is_normalized_to_payload_error(payload, metadata):
    _, base, _, _ = payload
    _receipt(base, metadata)
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


@pytest.mark.parametrize("field,value", [
    ("schema", "old"), ("group", "depth-worker"), ("abi", "cpython-311-x86_64-linux-gnu"),
    ("files", {}), ("files", []), ("files", None),
])
def test_invalid_receipt_contract_is_rejected(payload, field, value):
    _, base, _, publish = payload
    metadata = publish()
    metadata[field] = value
    _receipt(base, metadata)
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


@pytest.mark.parametrize("bad_name", [
    "../escape.so", "/absolute.so", "nested/../../escape.so", "nested//module.so",
    "nested/./module.so", "nested\\module.so", "C:module.so", "", ".", native_payload.MANIFEST,
])
def test_payload_member_paths_are_canonical_and_contained(payload, bad_name):
    _, base, _, publish = payload
    metadata = publish()
    metadata["files"][bad_name] = {"size": 1, "sha256": "0" * 64}
    _receipt(base, metadata)
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


@pytest.mark.parametrize("mutation", ["missing", "hash", "size", "unlisted"])
def test_payload_tampering_is_rejected(payload, mutation):
    _, base, files, _ = payload
    member = base / next(iter(files))
    if mutation == "missing":
        member.unlink()
    elif mutation == "hash":
        data = member.read_bytes()
        member.write_bytes(data[:-1] + bytes((data[-1] ^ 1,)))
    elif mutation == "size":
        member.write_bytes(member.read_bytes() + b"changed")
    else:
        (base / "unlisted.dat").write_bytes(b"unlisted")
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


@pytest.mark.parametrize("suffix", [".py", ".pyc", ".pyo", ".pyi"])
def test_source_and_bytecode_are_rejected_even_when_in_inventory(payload, suffix):
    _, _, files, publish = payload
    publish({**files, "implementation" + suffix: b"private implementation"})
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


@pytest.mark.parametrize("data", [
    b"not ELF", b"\x7fELF", _elf(machine=183), _elf(kind=2), _elf(bits=1), _elf(endian=2),
])
def test_native_modules_require_elf64_x86_64_shared_object(payload, data):
    _, _, files, publish = payload
    publish({**files, "code_worker" + SUFFIX: data})
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


def test_group_must_include_its_required_modules(payload):
    _, base, files, publish = payload
    (base / ("code_worker" + SUFFIX)).unlink()
    publish({name: data for name, data in files.items() if not name.startswith("code_worker.")})
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


@pytest.mark.parametrize("target", ["receipt", "member", "group", "private-runtime", "unlisted-directory"])
def test_source_symlinks_are_rejected(payload, tmp_path, target):
    root, base, files, _ = payload
    if target == "receipt":
        path = base / native_payload.MANIFEST
    elif target == "member":
        path = base / next(iter(files))
    elif target == "group":
        path = base
    elif target == "private-runtime":
        path = root / "private-runtime"
    else:
        outside = tmp_path / "outside"
        outside.mkdir()
        symlink_or_skip((base / "unlisted-link"), outside, target_is_directory=True)
        with pytest.raises(native_payload.NativePayloadError):
            native_payload.payload_files("cv-worker")
        return
    moved = tmp_path / "moved"
    path.rename(moved)
    symlink_or_skip(path, moved, target_is_directory=moved.is_dir())
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


def test_dangling_group_symlink_does_not_reenable_development_source_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(native_payload, "get_resource_root", lambda: tmp_path)
    monkeypatch.setattr(native_payload, "is_packaged_runtime", lambda **kwargs: False)
    (tmp_path / "private-runtime").mkdir()
    symlink_or_skip((tmp_path / "private-runtime/cv-worker"), tmp_path / "missing", target_is_directory=True)
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


@pytest.mark.parametrize("collision", ["file", "symlink", "parent-file"])
def test_staging_validates_all_targets_before_copying(payload, tmp_path, collision):
    _, _, files, publish = payload
    destination = tmp_path / "destination"
    destination.mkdir()
    if collision == "parent-file":
        publish({**files, "assets/image.dat": b"image fixture"})
        existing = destination / "assets"
        existing.write_bytes(b"caller file")
    else:
        existing = destination / ("wire" + SUFFIX)
        if collision == "file":
            existing.write_bytes(b"caller file")
        else:
            outside = tmp_path / "outside"
            outside.write_bytes(b"caller file")
            symlink_or_skip(existing, outside)
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.stage_payload("cv-worker", destination)
    assert existing.read_bytes() == b"caller file"
    assert not (destination / ("code_worker" + SUFFIX)).exists()


@pytest.mark.parametrize("ancestor", [False, True])
def test_staging_rejects_destination_symlinks(payload, tmp_path, ancestor):
    actual = tmp_path / "actual"
    actual.mkdir()
    link = tmp_path / "link"
    symlink_or_skip(link, actual, target_is_directory=True)
    destination = link / "worker" if ancestor else link
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.stage_payload("cv-worker", destination)
    assert not list(actual.rglob("*.so"))


def test_staging_io_failure_has_stable_payload_error(payload, tmp_path, monkeypatch):
    original = Path.open

    def fail_write(path, mode="r", *args, **kwargs):
        if mode == "xb":
            raise OSError("synthetic disk failure")
        return original(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_write)
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.stage_payload("cv-worker", tmp_path / "destination")


@pytest.mark.parametrize("size", [True, -1, 1.5, "64", native_payload.MAX_PAYLOAD_BYTES + 1])
def test_invalid_inventory_sizes_are_rejected(payload, size):
    _, base, files, publish = payload
    metadata = publish()
    metadata["files"][next(iter(files))]["size"] = size
    _receipt(base, metadata)
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


@pytest.mark.parametrize("raw", [b"{", b"\xff", pytest.param(b" " * (1024 * 1024 + 1), id="oversized")])
def test_malformed_or_oversized_receipt_is_rejected(payload, raw):
    _, base, _, _ = payload
    (base / native_payload.MANIFEST).write_bytes(raw)
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


@pytest.mark.parametrize("row", [None, [], "invalid", {}, {"size": 64}])
def test_malformed_member_record_has_stable_error(payload, row):
    _, base, files, publish = payload
    metadata = publish()
    metadata["files"][next(iter(files))] = row
    _receipt(base, metadata)
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


def test_total_payload_size_is_bounded_before_staging(payload, tmp_path, monkeypatch):
    _, _, files, _ = payload
    monkeypatch.setattr(native_payload, "MAX_PAYLOAD_BYTES", len(next(iter(files.values()))) * 2)
    destination = tmp_path / "destination"
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.stage_payload("cv-worker", destination)
    assert not destination.exists()


def test_receipt_inventory_count_is_bounded(payload):
    _, base, _, publish = payload
    metadata = publish()
    metadata["files"].update({f"extra-{index}.dat": {"size": 0, "sha256": "0" * 64} for index in range(513)})
    _receipt(base, metadata)
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("cv-worker")


def test_unknown_group_fails_before_resource_lookup(monkeypatch):
    monkeypatch.setattr(native_payload, "get_resource_root", lambda: pytest.fail("unknown group read resources"))
    with pytest.raises(native_payload.NativePayloadError):
        native_payload.payload_files("unregistered")
