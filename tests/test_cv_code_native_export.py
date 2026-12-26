"""Native external exports retain exact dependencies without reopening Pro sources."""
from __future__ import annotations

import hashlib
import json
import struct
import sys

import pytest

from runtime import native_payload
from screen_selector.cv.code_export import CVCodeError, create_verification, generate_bundle, materialize_bundle
from screen_selector.cv.code_export.source_registry import NATIVE_EXTENSION_SUFFIX, _SOURCE_MODULES
from tests.test_cv_code_export import _image, _single


def _native_cv_files():
    sources = {f"vision/cv_algorithms/{name}.py": hashlib.sha256(name.encode()).hexdigest()
               for name in _SOURCE_MODULES}
    sources.update({f"screen_selector/cv/code_export/{name}.py": hashlib.sha256(name.encode()).hexdigest()
                    for name in ("portable_runtime", "portable_trace")})
    elf = struct.pack("<16sHHIQQQIHHHHHH", b"\x7fELF\x02\x01\x01" + bytes(9),
                      3, 62, 1, 0, 0, 0, 0, 64, 56, 0, 64, 0, 0)
    files = {name + NATIVE_EXTENSION_SUFFIX: elf + name.encode()
             for name in ("algorithms", "_runtime", "_trace")}
    files["provenance.json"] = json.dumps({"schema": "screph.native-export-provenance.v1", "sources": sources}).encode()
    return files


@pytest.fixture
def native_cv_payload(monkeypatch):
    files = _native_cv_files()
    monkeypatch.setattr(native_payload, "payload_files", lambda group: files if group == "cv-export" else None)
    return files


def test_native_cv_export_never_reads_plaintext_implementation(native_cv_payload, monkeypatch):
    import utils.app_paths
    def no_source(*args):
        raise AssertionError("Native export reopened an implementation source: " + repr(args))
    monkeypatch.setattr(utils.app_paths, "get_resource_file", no_source)
    bundle = generate_bundle(_single("Edges"))
    assert bundle.ready, bundle.issues
    assert all(bundle.files[name] == value for name, value in native_cv_payload.items())
    assert not any(name.startswith("algorithms/") or name in {"_runtime.py", "_trace.py"} for name in bundle.files)
    assert b"def run(image" in bundle.files["pipeline.py"]
    assert bundle.manifest["native_runtime"]["python"] == "3.12"
    records = {row["path"]: row for row in bundle.manifest["files"]}
    assert all(records[name]["role"] == "cv_dependencies" and records[name]["media_type"] == "application/octet-stream"
               for name in native_cv_payload if name.endswith(".so"))
    assert set(bundle.manifest["source_closure"]) == _SOURCE_MODULES
    for row in bundle.manifest["source_closure"].values():
        assert row["role"] == "native_dependency" and len(row["source_sha256"]) == 64


@pytest.mark.parametrize("problem", ["missing", "provenance", "oversized", "plaintext"])
def test_native_cv_export_rejects_incomplete_or_invalid_payload(native_cv_payload, problem, monkeypatch):
    if problem == "missing":
        native_cv_payload.pop("_trace" + NATIVE_EXTENSION_SUFFIX)
    elif problem == "provenance":
        native_cv_payload["provenance.json"] = b'{}'
    elif problem == "oversized":
        monkeypatch.setattr("screen_selector.cv.code_export.source_registry.MAX_NATIVE_DEPENDENCY_BYTES", 1)
    else:
        native_cv_payload["algorithms" + NATIVE_EXTENSION_SUFFIX] = b"private Python source"
    bundle = generate_bundle(_single("Edges"))
    assert not bundle.ready and not bundle.files
    assert bundle.issues[0].code in {"invalid_native_dependency", "native_dependency_limit"}


def test_missing_packed_cv_payload_never_falls_back_to_source(monkeypatch):
    def missing(group):
        raise native_payload.NativePayloadError("Missing native payload receipt: " + group)
    monkeypatch.setattr(native_payload, "payload_files", missing)
    bundle = generate_bundle(_single("Edges"))
    assert not bundle.ready and not bundle.files
    assert "Missing native payload receipt" in bundle.issues[0].message


def test_native_candidate_snapshot_rejects_modified_or_missing_binary(native_cv_payload, tmp_path):
    subject = _single("Edges")
    bundle = generate_bundle(subject)
    root = tmp_path / "candidate"
    materialize_bundle(bundle, root)
    service = create_verification(subject, bundle, {"input": _image()}, python_executable=sys.executable,
                                  work_directory=tmp_path, candidate_directory=root)
    assert service._snapshot_candidate() == dict(bundle.files)
    binary = root / ("algorithms" + NATIVE_EXTENSION_SUFFIX)
    binary.write_bytes(binary.read_bytes() + b"modified")
    with pytest.raises(CVCodeError, match="native dependency differs"):
        service._snapshot_candidate()
    binary.unlink()
    with pytest.raises(CVCodeError, match="missing"):
        service._snapshot_candidate()


def test_native_guard_reports_incompatible_selected_runtime(native_cv_payload, monkeypatch):
    import sysconfig
    bundle = generate_bundle(_single("Edges"))
    monkeypatch.setattr(sysconfig, "get_config_var", lambda name: "incompatible")
    with pytest.raises(RuntimeError, match="requires CPython 3.12 / Linux x86_64"):
        exec(bundle.files["__init__.py"], {})


def test_native_delivery_roundtrip_preserves_binary_type_and_hash(native_cv_payload, tmp_path, monkeypatch):
    from tests.test_cv_code_document_delivery import _project
    from screen_selector.selector.persistence.cv_code_delivery import load_cv_project_delivery
    project, delivery = _project(tmp_path, monkeypatch)
    loaded = load_cv_project_delivery(project)
    assert loaded.read_source_files() == delivery.read_source_files()
    binaries = [row for row in loaded.files if row.target_ref.endswith(".so")]
    assert len(binaries) == 3
    assert all(row.media_type == "application/octet-stream" and row.semantic_role == "cv_dependencies" for row in binaries)


def test_explicit_native_export_payload_does_not_read_installed_payload(native_cv_payload, monkeypatch):
    def installed(group):
        raise AssertionError("Explicit staged fixture must not resolve the installed payload")
    monkeypatch.setattr(native_payload, "payload_files", installed)
    bundle = generate_bundle(_single("Edges"), native_payload=native_cv_payload)
    assert bundle.ready, bundle.issues
    assert bundle.files["algorithms" + NATIVE_EXTENSION_SUFFIX] == native_cv_payload["algorithms" + NATIVE_EXTENSION_SUFFIX]


def test_inspector_displays_native_identity_instead_of_decoding_binary(native_cv_payload):
    from types import SimpleNamespace
    from screen_selector.cv.code_export.panel_ui import CVCodeInspector
    bundle = generate_bundle(_single("Edges"))
    displayed = []
    inspector = SimpleNamespace(bundle=bundle, report=None, tr=lambda value: value,
                                source=SimpleNamespace(setPlainText=displayed.append))
    name = "algorithms" + NATIVE_EXTENSION_SUFFIX
    CVCodeInspector._show_file(inspector, name)
    assert name in displayed[0] and hashlib.sha256(bundle.files[name]).hexdigest() in displayed[0]
    assert "\ufffd" not in displayed[0]


def test_native_handoff_preserves_required_binary_closure(native_cv_payload, tmp_path, monkeypatch):
    from tests.test_cv_code_document_delivery import _project
    from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    project, _delivery = _project(tmp_path, monkeypatch)
    prepared = prepare_agent_handoff(workspace=tmp_path, canonical_project_path=project,
        adapter_profile_id="generic_manual_bundle", objective="Use supplied native CV implementation",
        control_store=ControlStore(tmp_path / "handoff.sqlite3"))
    native = [row for row in prepared.bundle.transport["resources"] if row["semantic_role"] == "cv_dependencies"]
    assert len(native) == 3
    assert all(row["necessity"] == "required" and row["availability"] == "on_demand"
               and row["media_type"] == "application/octet-stream" for row in native)
    assert {path.read_bytes() for path in prepared.bundle.resource_paths("cv_dependencies")} == {
        data for name, data in native_cv_payload.items() if name.endswith(".so")}
