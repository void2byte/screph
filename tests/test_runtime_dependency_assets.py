import zipfile
from pathlib import Path

from runtime.dependencies.assets import (
    RuntimeManagedAssetLockError,
    RuntimeManagedAssetSpec,
    load_managed_asset_pins,
    managed_asset_specs_for_component,
)
from runtime.dependencies.artifacts import RuntimeArtifactRequirement
from runtime.dependencies.installer import (
    RuntimeDependencyInstaller,
    RuntimeDependencyInstallTarget,
    sha256_file,
)
from runtime.dependencies.install_log import RuntimeDependencyInstallLog
from runtime.dependencies.manifest import SOURCE_LOCAL
from runtime.dependencies.state_store import RuntimeDependencyComponentState


def test_managed_asset_catalog_covers_ocr_and_default_vosk_model():
    ocr_assets = managed_asset_specs_for_component(
        "ocr.runtime",
        apply_locks=False,
    )
    voice_assets = managed_asset_specs_for_component(
        "voice.local",
        apply_locks=False,
    )
    video_assets = managed_asset_specs_for_component(
        "video.runtime",
        apply_locks=False,
    )

    ocr_by_id = {asset.id: asset for asset in ocr_assets}
    assert set(ocr_by_id) == {
        "tesseract.ocr.win64.portable",
        "tesseract.ocr.tessdata.eng.fast",
        "tesseract.ocr.tessdata.rus.fast",
    }
    assert ocr_by_id["tesseract.ocr.win64.portable"].kind == "zip"
    assert ocr_by_id["tesseract.ocr.win64.portable"].filename.endswith(
        "-portable.zip"
    )
    assert ocr_by_id["tesseract.ocr.win64.portable"].target_path_parts == (
        "deps",
        "ocr",
        "tesseract",
    )
    assert "tesseract.exe" in ocr_by_id[
        "tesseract.ocr.win64.portable"
    ].required_files
    assert ocr_by_id["tesseract.ocr.tessdata.eng.fast"].kind == "file"
    assert ocr_by_id["tesseract.ocr.tessdata.rus.fast"].kind == "file"
    assert all(asset.is_pinned is False for asset in ocr_assets)

    assert voice_assets[0].id == "vosk.model.small.ru.0.22"
    assert voice_assets[0].target_path_parts == (
        "model",
        "vosk-model-small-ru-0.22",
    )
    assert "vosk-model-small-ru-0.22.zip" in voice_assets[0].source_url
    assert voice_assets[0].is_pinned is False

    assert video_assets[0].id == "ffmpeg.video.win64.essentials"
    assert video_assets[0].kind == "zip"
    assert video_assets[0].target_path_parts == ("deps", "video", "ffmpeg")
    assert "bin/ffmpeg.exe" in video_assets[0].required_files
    assert video_assets[0].is_pinned is False


def test_asset_payload_preflight_refuses_unpinned_assets_before_missing_archive():
    installer = RuntimeDependencyInstaller()
    target = RuntimeDependencyInstallTarget(
        component_id="ocr.runtime",
        title="Tesseract OCR runtime",
        status="missing",
        requirement=RuntimeArtifactRequirement(
            component_id="ocr.runtime",
            managed_assets=managed_asset_specs_for_component(
                "ocr.runtime",
                apply_locks=False,
            ),
        ),
    )

    issues = installer.validate_target_payloads((target,))

    assert issues[0]["code"] == "local_asset_unpinned"
    assert "Managed asset is not pinned" in issues[0]["message"]


def test_managed_asset_catalog_applies_generated_asset_lock(tmp_path):
    lock_path = tmp_path / "assets.lock.json"
    lock_path.write_text(
        """
{
  "schema_version": 1,
  "assets": {
    "vosk.model.small.ru.0.22": {
      "component_id": "voice.local",
      "filename": "vosk-model-small-ru-0.22.zip",
      "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "size_bytes": 42
    }
  }
}
""".strip(),
        encoding="utf-8",
    )

    asset = managed_asset_specs_for_component(
        "voice.local",
        asset_lock_path=lock_path,
    )[0]

    assert asset.is_pinned is True
    assert asset.sha256 == "a" * 64
    assert asset.size_bytes == 42
    assert load_managed_asset_pins(lock_path)[asset.id].size_bytes == 42


def test_managed_asset_lock_rejects_mismatched_filename(tmp_path):
    lock_path = tmp_path / "assets.lock.json"
    lock_path.write_text(
        """
{
  "schema_version": 1,
  "assets": {
    "vosk.model.small.ru.0.22": {
      "component_id": "voice.local",
      "filename": "surprise.zip",
      "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "size_bytes": 42
    }
  }
}
""".strip(),
        encoding="utf-8",
    )

    try:
        managed_asset_specs_for_component(
            "voice.local",
            asset_lock_path=lock_path,
        )
    except RuntimeManagedAssetLockError as exc:
        assert "filename mismatch" in str(exc)
    else:
        raise AssertionError("mismatched managed asset filename should fail")


def test_asset_payload_preflight_reports_missing_pinned_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "runtime.dependencies.assets.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    spec = RuntimeManagedAssetSpec(
        id="demo.asset",
        component_id="voice.local",
        title="Demo asset",
        kind="zip",
        filename="demo.zip",
        sha256="a" * 64,
        size_bytes=123,
        resource_path_parts=("dependencies", "artifacts", "demo.zip"),
        target_path_parts=("model", "demo"),
        required_files=("file.txt",),
    )
    installer = RuntimeDependencyInstaller()
    target = RuntimeDependencyInstallTarget(
        component_id="voice.local",
        title="Local voice runtime",
        status="missing",
        requirement=RuntimeArtifactRequirement(
            component_id="voice.local",
            managed_assets=(spec,),
        ),
    )

    issues = installer.validate_target_payloads((target,))

    assert issues[0]["code"] == "local_asset_missing"
    assert "Managed asset payload is not packaged" in issues[0]["message"]


def test_installer_extracts_verified_zip_asset_to_runtime_target(tmp_path, monkeypatch):
    resource_root = tmp_path / "resources"
    runtime_root = tmp_path / "ScrephData"
    archive_path = resource_root / "dependencies" / "artifacts" / "demo.zip"
    archive_path.parent.mkdir(parents=True)
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("demo-root/file.txt", "payload")

    monkeypatch.setattr(
        "runtime.dependencies.assets.get_resource_file",
        lambda *parts: resource_root.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.assets.get_runtime_file",
        lambda *parts: runtime_root.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_data_dir",
        lambda: runtime_root,
    )
    spec = RuntimeManagedAssetSpec(
        id="demo.asset",
        component_id="voice.local",
        title="Demo asset",
        kind="zip",
        filename="demo.zip",
        sha256=sha256_file(archive_path),
        size_bytes=archive_path.stat().st_size,
        resource_path_parts=("dependencies", "artifacts", "demo.zip"),
        target_path_parts=("model", "demo"),
        required_files=("file.txt",),
    )
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    target = RuntimeDependencyInstallTarget(
        component_id="voice.local",
        title="Local voice runtime",
        status="missing",
        requirement=RuntimeArtifactRequirement(
            component_id="voice.local",
            managed_assets=(spec,),
        ),
    )
    states = {
        "voice.local": RuntimeDependencyComponentState(
            id="voice.local",
            title="Local voice runtime",
            group="voice",
            feature_gate="local_voice_annotation",
            selected_source=SOURCE_LOCAL,
            effective_source=SOURCE_LOCAL,
            status="missing",
            local_status="missing",
            global_status="missing",
            path=str(runtime_root / "deps" / "venvs" / "automation-py312"),
        )
    }

    result = installer.install_targets((target,), component_states=states)

    assert result.ok is True
    assert (runtime_root / "model" / "demo" / "file.txt").read_text(
        encoding="utf-8"
    ) == "payload"


def test_installer_copies_verified_file_asset_to_runtime_target(tmp_path, monkeypatch):
    resource_root = tmp_path / "resources"
    runtime_root = tmp_path / "ScrephData"
    source_path = resource_root / "dependencies" / "artifacts" / "demo.dat"
    source_path.parent.mkdir(parents=True)
    source_path.write_text("payload", encoding="utf-8")
    monkeypatch.setattr(
        "runtime.dependencies.assets.get_resource_file",
        lambda *parts: resource_root.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.assets.get_runtime_file",
        lambda *parts: runtime_root.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_data_dir",
        lambda: runtime_root,
    )
    spec = RuntimeManagedAssetSpec(
        id="demo.file",
        component_id="ocr.runtime",
        title="Demo file",
        kind="file",
        filename="demo.dat",
        sha256=sha256_file(source_path),
        size_bytes=source_path.stat().st_size,
        resource_path_parts=("dependencies", "artifacts", "demo.dat"),
        target_path_parts=("deps", "ocr", "tesseract", "tessdata", "demo.dat"),
    )
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )

    installer._install_managed_asset(spec)

    assert (
        runtime_root / "deps" / "ocr" / "tesseract" / "tessdata" / "demo.dat"
    ).read_text(encoding="utf-8") == "payload"


def test_installer_refuses_runtime_nsis_asset_execution(tmp_path, monkeypatch):
    resource_root = tmp_path / "resources"
    installer_path = resource_root / "dependencies" / "artifacts" / "setup.exe"
    installer_path.parent.mkdir(parents=True)
    installer_path.write_bytes(b"setup")
    monkeypatch.setattr(
        "runtime.dependencies.assets.get_resource_file",
        lambda *parts: resource_root.joinpath(*parts),
    )
    spec = RuntimeManagedAssetSpec(
        id="demo.nsis",
        component_id="ocr.runtime",
        title="Demo NSIS installer",
        kind="nsis_installer",
        filename="setup.exe",
        sha256=sha256_file(installer_path),
        size_bytes=installer_path.stat().st_size,
        resource_path_parts=("dependencies", "artifacts", "setup.exe"),
        target_path_parts=("deps", "ocr", "tesseract"),
        required_files=("tesseract.exe",),
    )
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )

    issues = installer.validate_target_payloads(
        (
            RuntimeDependencyInstallTarget(
                component_id="ocr.runtime",
                title="Tesseract OCR runtime",
                status="missing",
                requirement=RuntimeArtifactRequirement(
                    component_id="ocr.runtime",
                    managed_assets=(spec,),
                ),
            ),
        )
    )

    assert issues[0]["code"] == "local_asset_kind_unsupported"
    assert "Unsupported managed asset kind" in issues[0]["message"]
