import os
from pathlib import Path
import stat
import zipfile

import pytest

from runtime.dependencies.assets import RuntimeManagedAssetSpec
from runtime.dependencies.installer import RuntimeDependencyInstallError, RuntimeDependencyInstaller, sha256_file
from runtime.dependencies.install_log import RuntimeDependencyInstallLog
from runtime.dependencies.install_operation import RuntimeDependencyInstallOperation
from runtime.pack_catalog import WINDOWS_CPYTHON_312_CPU_TARGET
from test_pack_interpreter import observation


@pytest.fixture
def installer(tmp_path, monkeypatch):
    root = tmp_path / "runtime"
    root.mkdir()
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_data_dir", lambda: root)
    monkeypatch.setattr("runtime.dependencies.assets.get_runtime_file", lambda *parts: root.joinpath(*parts))
    monkeypatch.setattr("runtime.dependencies.assets.get_resource_file", lambda *parts: tmp_path.joinpath(*parts))
    return RuntimeDependencyInstaller(log=RuntimeDependencyInstallLog(tmp_path / "install.log"))


@pytest.mark.parametrize("kind", ["python", "asset"])
@pytest.mark.parametrize("fail_publication", [False, True])
def test_runtime_directory_publication_preserves_previous_data_on_failure(
    tmp_path, monkeypatch, installer, kind, fail_publication,
):
    archive_path = tmp_path / "payload.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        if kind == "python":
            for name in ("python.exe", "Lib/venv/__init__.py", "Lib/ensurepip/__init__.py"):
                archive.writestr(name, "new payload")
        else:
            archive.writestr("package/file.txt", "new payload")
    destination = tmp_path / "runtime" / "component"
    destination.mkdir()
    (destination / "previous.txt").write_text("working runtime", encoding="utf-8")
    old_staging = destination.parent / ".component.install_tmp"
    old_staging.mkdir()
    (old_staging / "other-job.txt").write_text("owned by another operation", encoding="utf-8")
    rename = Path.rename

    def move(path, target):
        if fail_publication and Path(target) == destination and not path.name.startswith(".b-"):
            raise PermissionError("publication failed")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", move)
    spec = RuntimeManagedAssetSpec(
        "fixture", "voice.local", "Fixture", "zip", archive_path.name,
        sha256_file(archive_path), archive_path.stat().st_size,
        (archive_path.name,), ("component",), required_files=("file.txt",),
    )

    def install():
        if kind == "python":
            # Publication/rollback fixture; selected-interpreter execution has
            # its separate native and admission tests.
            operation = RuntimeDependencyInstallOperation(installer, (), {})
            monkeypatch.setattr(operation, "observe", lambda *a, **kw: observation())
            installer._operation = operation
            installer._install_python_runtime_zip(
                archive_path, target_dir=destination, component_id="fixture",
                pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
            )
        else:
            installer._install_managed_asset(spec)

    if fail_publication:
        with pytest.raises(PermissionError, match="publication failed"):
            install()
        assert (destination / "previous.txt").read_text("utf-8") == "working runtime"
    else:
        install()
        assert not (destination / "previous.txt").exists()
        expected = "python.exe" if kind == "python" else "file.txt"
        assert (destination / expected).read_text("utf-8") == "new payload"
    assert (old_staging / "other-job.txt").read_text("utf-8") == "owned by another operation"
    assert not list(destination.parent.glob(".i-*"))
    assert not list(destination.parent.glob(".b-*"))


@pytest.mark.parametrize("failure", ["changed_source", "replace_error"])
def test_file_asset_publication_does_not_destroy_the_previous_file(tmp_path, monkeypatch, installer, failure):
    source = tmp_path / "data.bin"
    source.write_bytes(b"new data")
    destination = tmp_path / "runtime" / "data.bin"
    destination.write_bytes(b"previous")
    spec = RuntimeManagedAssetSpec(
        "fixture", "ocr.runtime", "Fixture", "file", source.name,
        sha256_file(source), source.stat().st_size, (source.name,), ("data.bin",),
    )
    if failure == "changed_source":
        source.write_bytes(b"different payload")
    else:
        def fail_replace(*_):
            raise PermissionError("destination is locked")
        monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises((RuntimeDependencyInstallError, PermissionError)):
        installer._install_file_asset(spec, source, destination)
    assert destination.read_bytes() == b"previous"
    assert not list(destination.parent.glob(".f-*"))


@pytest.mark.parametrize("members", [
    ["../escape.txt"], ["/absolute.txt"], ["C:drive.txt"], ["file:stream"],
    ["nested/trailing."], ["CON.txt"], ["same.txt", "SAME.txt"], ["symlink"],
])
def test_zip_preflight_rejects_paths_with_ambiguous_windows_extraction(tmp_path, installer, members):
    path = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name in members:
            member = zipfile.ZipInfo(name)
            if name == "symlink":
                member.create_system = 3
                member.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(member, "payload")
    destination = tmp_path / "runtime" / "staging"
    destination.mkdir()
    with zipfile.ZipFile(path) as archive, pytest.raises(RuntimeDependencyInstallError, match="unsafe path"):
        installer._validate_zip_members_safe(archive, destination)
    assert not list(destination.iterdir())


def test_runtime_root_cannot_be_removed_as_a_component(tmp_path, installer):
    root = tmp_path / "runtime"
    (root / "keep.txt").write_text("user data", encoding="utf-8")
    with pytest.raises(RuntimeDependencyInstallError, match="runtime root itself"):
        installer._remove_path(root)
    assert (root / "keep.txt").read_text("utf-8") == "user data"
