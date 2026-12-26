from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from screen_selector.cv.code_export import CVCodeError, create_verification, generate_bundle, materialize_bundle, materialize_code_files
from tests.test_cv_code_export import _single, _image


def test_working_copy_ownership_preserves_user_edits_and_empty_delivery_retires_only_unchanged(tmp_path):
    first = materialize_code_files({"cv_methods/a.py": b"first", "cv_methods/b.py": b"helper"}, tmp_path, "owner")
    a, b = Path(first["paths"]["cv_methods/a.py"]), Path(first["paths"]["cv_methods/b.py"])
    a.write_bytes(b"user changes")
    with pytest.raises(CVCodeError, match="changes or another owner"):
        materialize_code_files({"cv_methods/a.py": b"replacement"}, tmp_path, "owner")
    assert a.read_bytes() == b"user changes" and b.read_bytes() == b"helper"
    retired = materialize_code_files({}, workspace_root=tmp_path, owner_id="owner")
    assert retired["preserved_paths"] == [str(a)] and a.exists() and not b.exists()
    assert json.loads((tmp_path / retired["ownership_ref"]).read_bytes())["files"] == {}


def test_open_existing_owned_bundle_preserves_changes_but_verification_rejects_dirty_editor(tmp_path):
    import sys
    from ide_interaction.codegen.editor_documents import DocumentStore
    from ide_interaction.codegen.editor_documents.write_guards import EditorFileOperationError
    bundle = generate_bundle(_single("Edges"))
    result = materialize_bundle(bundle, tmp_path / "working")
    file = Path(result["paths"]["pipeline.py"])
    original = file.read_bytes()
    file.write_bytes(original + b"\n# saved user change\n")
    materialize_bundle(bundle, tmp_path / "working", preserve_edits=True)
    assert file.read_bytes() != original
    store = DocumentStore()
    store.open_document("unsaved new algorithm", file_path=file, clean=False)
    helper = Path(result["paths"]["algorithms/frame_operations.py"])
    store.open_document("unsaved helper", file_path=helper, clean=False)
    with pytest.raises(EditorFileOperationError, match="modified document"):
        materialize_code_files({}, tmp_path / "working", "cv-subject:" + bundle.subject_id)
    service = create_verification(_single("Edges"), bundle, {"input": _image()}, python_executable=sys.executable,
                                  work_directory=tmp_path, candidate_directory=tmp_path / "working")
    with pytest.raises(CVCodeError, match="modified document"):
        service.run()


def test_materializer_rejects_unsafe_windows_names_aliases_and_hardlinks(tmp_path):
    for names in (("../outside.py",), ("x:y.py",), ("NUL.py",), ("CON.txt",), ("a. /b.py",),
                  ("a.py.",), ("a.py", "A.py"), ("a.py", "a.py/b.py"), (".screph/x.py",)):
        with pytest.raises(CVCodeError):
            materialize_code_files({name: b"x" for name in names}, tmp_path, "owner")
    original = tmp_path / "original.py"
    linked = tmp_path / "linked.py"
    original.write_bytes(b"retained")
    os.link(original, linked)
    with pytest.raises(CVCodeError, match="hard links"):
        materialize_code_files({"linked.py": b"replace"}, tmp_path, "owner")
    assert original.read_bytes() == b"retained"


@pytest.mark.build_tooling
def test_source_assets_have_explicit_packaging_and_use_installed_resource_root(tmp_path, monkeypatch):
    import shutil
    import utils.app_paths as app_paths
    repo = Path(__file__).resolve().parents[1]
    names = ["vision/cv_algorithms/" + name + ".py" for name in ("preprocess", "frame_operations", "mask_ops", "color", "contours", "edges")]
    names += ["screen_selector/cv/code_export/portable_" + name + ".py" for name in ("runtime", "trace")]
    manifest = json.loads((repo / "scripts/nuitka_build_manifest.json").read_bytes())
    assets = {item["target"].replace("\\", "/"): item["source"].replace("\\", "/") for item in manifest["targets"]["main"]["data_files"]}
    expected = generate_bundle(_single())
    for name in names:
        assert assets[name] == name
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(repo / name, target)
    monkeypatch.setattr(app_paths, "get_install_root", lambda: tmp_path)
    packaged = generate_bundle(_single())
    assert packaged.ready and packaged.files == expected.files
    (tmp_path / "vision/cv_algorithms/frame_operations.py").unlink()
    missing = generate_bundle(_single())
    assert not missing.ready and missing.issues[0].code == "unavailable_source_asset"


def test_installed_native_assets_export_without_plaintext_sources(tmp_path, monkeypatch):
    import hashlib
    from runtime import native_payload
    from tests.test_cv_code_native_export import _native_cv_files
    import utils.app_paths as app_paths
    files = _native_cv_files()
    expected = generate_bundle(_single(), native_payload=files)
    root = tmp_path / 'private-runtime/cv-export'
    for name, data in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (root / 'native-payload.json').write_text(json.dumps({
        'schema': 'screph.native-payload.v1', 'group': 'cv-export', 'abi': 'cpython-312-x86_64-linux-gnu',
        'files': {name: {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in files.items()}}))
    monkeypatch.setattr(native_payload, 'get_resource_root', lambda: tmp_path)
    monkeypatch.setattr(native_payload, 'is_packaged_runtime', lambda **kwargs: True)
    def no_source(*args):
        raise AssertionError('Native installed export must not read plaintext implementation assets')
    monkeypatch.setattr(app_paths, 'get_resource_file', no_source)
    packaged = generate_bundle(_single())
    assert packaged.ready and packaged.files == expected.files
    (root / 'algorithms.cpython-312-x86_64-linux-gnu.so').unlink()
    missing = generate_bundle(_single())
    assert not missing.ready and 'native payload' in missing.issues[0].message
