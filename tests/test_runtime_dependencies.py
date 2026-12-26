import importlib.util
import sys
import json
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace
from dataclasses import replace

import pytest

from runtime.dependencies.manifest import (
    SOURCE_GLOBAL,
    SOURCE_LOCAL,
    DependencyComponent,
    DependencyPackage,
    RuntimeDependencyManifest,
    default_runtime_dependency_manifest,
)
from runtime.dependencies.artifacts import (
    PYTHON_312_ARTIFACT_SHA256,
    PYTHON_312_ARTIFACT_SIZE_BYTES,
    artifact_requirements_for_component,
)
from runtime.dependencies.artifacts import RuntimeArtifactRequirement, RuntimeArtifactSpec
from runtime.dependencies.installer import (
    RuntimeDependencyInstaller,
    RuntimeDependencyInstallTarget,
    sha256_file,
)
from runtime.dependencies.install_log import RuntimeDependencyInstallLog
from runtime.dependencies.probes import ProbeResult, probe_python_environment
from runtime.dependencies.service import (
    RuntimeDependencyService,
    RuntimeDependencyServiceError,
)
from runtime.dependencies.state_store import (
    RuntimeDependencyComponentState,
    RuntimeDependencySnapshot,
    RuntimeDependencyStateError,
    RuntimeDependencyStateStore,
)
from runtime.dependencies.subscriptions import RuntimeDependencySubscriptionHub
from settings_core.stores import get_nested
from settings_modules.settings_registry import (
    build_settings_registry,
    provider_defaults,
)
from screph_process import platform_support
from runtime.pack_catalog import WINDOWS_CPYTHON_312_CPU_TARGET
from runtime.pack_metadata import ARCHIVE_FORMAT, PACK_FORMAT, pack_envelope, target_path_segment
from runtime.pack_target import InterpreterObservation
from runtime.dependencies.install_operation import RuntimeDependencyInstallOperation
from runtime.dependencies.install_process import InstallProcessError
from runtime.dependencies.install_locks import SourceHashLock
from runtime.dependencies.cli import _component_to_dict
from runtime.dependencies.external_pack_download import (
    RuntimeExternalPackDownloadError,
    download_external_pack_archive,
)


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def test_linux_ml_allows_existing_selected_python_without_enabling_managed_install(tmp_path, monkeypatch):
    monkeypatch.setattr(platform_support, "current_platform", lambda: "linux")
    manifest = default_runtime_dependency_manifest()
    component = manifest.component("ml.runtime")
    assert component.available_sources("linux") == (SOURCE_GLOBAL, "custom", "skip")
    assert component.available_sources("windows") == (SOURCE_LOCAL, SOURCE_GLOBAL, "custom", "install_global", "skip")
    assert component.available_sources("macos") == ("skip",)
    assert component.managed_platforms == ("windows",)
    selected = tmp_path / "selected-python"
    selected.write_text("selected interpreter fixture", encoding="utf-8")
    service = RuntimeDependencyService(
        manifest=manifest,
        settings_manager=_FakeSettingsManager({"runtime_dependencies.components": {
            "ml.runtime": {"enabled": True, "selected_source": "custom", "custom_path": str(selected)},
        }}),
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
    )
    assert service.python_command_for_component("ml.runtime") == [str(selected)]


@pytest.mark.parametrize("host", ["linux", "macos"])
def test_portable_dependency_sources_keep_ids_without_windows_payloads(
    tmp_path, monkeypatch, host,
):
    monkeypatch.setattr(platform_support, "current_platform", lambda: host)
    manifest = default_runtime_dependency_manifest()
    defaults = manifest.default_component_settings()
    assert set(defaults) == set(manifest.by_id())
    assert defaults["python.automation"]["selected_source"] == "skip"
    assert defaults["codex.runtime"]["selected_source"] == "skip"
    assert defaults["ml.runtime"]["selected_source"] == "skip"

    ocr = _component_to_dict(manifest.component("ocr.runtime"))
    assert ocr["allowed_sources"] == [SOURCE_GLOBAL, "custom", "skip"]
    assert ocr["local_path_parts"] == []
    assert ocr["known_global_paths"] == []
    assert ocr["requirement"]["managed_assets"] == []
    python = _component_to_dict(manifest.component("python.automation"))
    assert python["requirement"]["artifacts"] == []

    service = RuntimeDependencyService(
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
    )
    monkeypatch.setattr(
        service, "_global_python_commands",
        lambda: pytest.fail("skip defaults must not discover global Python"),
    )
    monkeypatch.setattr(
        service, "_probe_global",
        lambda *args, **kwargs: pytest.fail("skip defaults must not probe global runtimes"),
    )
    snapshot = service.refresh_status(save=False)
    by_id = {component.id: component for component in snapshot.components}
    assert by_id["python.automation"].local_status == "unavailable"
    assert by_id["python.automation"].local_path == ""
    assert by_id["codex.runtime"].status == "skipped"
    assert by_id["ml.runtime"].status == "skipped"
    service.state_store.save(snapshot)
    loaded = service.load_snapshot()
    assert next(item for item in loaded.components if item.id == "cv.runtime").available_sources == (
        SOURCE_GLOBAL, "custom", "skip"
    )


def test_portable_saved_windows_local_source_is_explicitly_unavailable_before_install(
    tmp_path, monkeypatch,
):
    manifest = default_runtime_dependency_manifest()
    windows_policy = manifest.default_component_settings()
    monkeypatch.setattr(platform_support, "current_platform", lambda: "linux")
    service = RuntimeDependencyService(
        settings_manager=_FakeSettingsManager({
            "runtime_dependencies.components": windows_policy,
        }),
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
    )
    snapshot = service.refresh_status(save=False)
    python = next(item for item in snapshot.components if item.id == "python.automation")
    assert python.status == "unavailable"
    assert python.local_path == ""
    assert "linux" in python.last_error
    with pytest.raises(RuntimeDependencyServiceError, match="unavailable on linux"):
        service.python_command_for_component("python.automation")
    installer = RuntimeDependencyInstaller(
        manifest=manifest,
        log=RuntimeDependencyInstallLog(tmp_path / "install.log"),
    )
    with pytest.raises(Exception, match="unavailable on linux"):
        installer.build_targets(snapshot)
    target = RuntimeDependencyInstallTarget(
        component_id="python.automation",
        title="Python runtime",
        status="missing",
        requirement=artifact_requirements_for_component(
            manifest.component("python.automation")
        ),
    )
    assert installer.validate_target_payloads((target,))[0]["code"] == "local_platform_unsupported"
    result = installer.install_targets(
        (target,),
        component_states={python.id: python},
    )
    assert result.code == "local_platform_unsupported"
    assert not (tmp_path / "deps").exists()
    with pytest.raises(RuntimeExternalPackDownloadError, match="unavailable on linux"):
        download_external_pack_archive(
            archive_url="https://example.invalid/windows-pack.zip",
            download_dir=tmp_path / "downloads",
        )
    assert not (tmp_path / "downloads").exists()


def test_portable_custom_python_and_global_executable_resolution(tmp_path, monkeypatch):
    monkeypatch.setattr(platform_support, "current_platform", lambda: "macos")
    executable = tmp_path / "ffmpeg"
    executable.write_text("fixture", encoding="utf-8")
    settings = _FakeSettingsManager()
    service = RuntimeDependencyService(
        settings_manager=settings,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
    )
    service.set_component_custom_path("python.automation", sys.executable)
    assert service.python_command_for_component("python.automation") == [sys.executable]
    seen = {}

    def fake_candidates(names, *, known_paths):
        seen["names"] = tuple(names)
        seen["known_paths"] = tuple(known_paths)
        return [executable]

    monkeypatch.setattr(
        "runtime.dependencies.service.detect_global_executable_candidates",
        fake_candidates,
    )
    monkeypatch.setattr(
        "runtime.dependencies.service.probe_executable_command",
        lambda path, **kwargs: ProbeResult(status="valid", path=str(path)),
    )
    service.set_component_source("video.runtime", SOURCE_GLOBAL)
    assert service.executable_path_for_component("video.runtime") == str(executable)
    assert seen == {"names": ("ffmpeg",), "known_paths": ()}
    with pytest.raises(RuntimeDependencyServiceError, match="unavailable on macos"):
        service.set_component_source("video.runtime", SOURCE_LOCAL)


def test_python_environment_probe_does_not_import_from_current_directory(
    tmp_path,
    monkeypatch,
):
    (tmp_path / "checkout_only_probe.py").write_text(
        "VALUE = 'not installed'\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    result = probe_python_environment(
        (sys.executable,),
        required_imports=("checkout_only_probe",),
        timeout_sec=30,
    )

    assert result.status == "broken"
    assert "checkout_only_probe" in result.error


def _single_component_manifest(
    *,
    local_path_parts=("missing", "python.exe"),
) -> RuntimeDependencyManifest:
    return RuntimeDependencyManifest(
        (
            DependencyComponent(
                id="script.runtime",
                title="Script runtime",
                group="automation",
                feature_gate="generated_scripts",
                estimated_local_size_mb=260,
                local_path_parts=tuple(local_path_parts),
                probe_kind="python",
                required_imports=(),
            ),
        )
    )


def test_runtime_dependency_provider_is_registered_with_local_defaults():
    registry = build_settings_registry()

    assert registry.get("runtime_dependencies.default_install_root") is not None
    assert registry.get("runtime_dependencies.components") is not None
    assert (
        registry.get("runtime_dependencies.ml_runtime_pack_download_url")
        is not None
    )
    assert (
        registry.get(
            "runtime_dependencies.ml_runtime_pack_download_url"
        )
        .default_value()
        .endswith(f"/runtime-dependencies/ml.runtime/{target_path_segment(WINDOWS_CPYTHON_312_CPU_TARGET)}/latest/publication.json")
    )
    assert (
        registry.get("runtime_dependencies.ml_runtime_pack_expected_signer_thumbprint")
        is not None
    )
    assert (
        registry.get("runtime_dependencies.ml_runtime_pack_require_trusted_chain")
        is not None
    )
    assert (
        registry.get(
            "runtime_dependencies.ml_runtime_pack_expected_signer_thumbprint"
        ).default_value()
        == "703BC43561DEE8F86BC5A23FD24FC56CE3806451"
    )
    assert (
        registry.get(
            "runtime_dependencies.ml_runtime_pack_require_trusted_chain"
        ).default_value()
        is False
    )

    defaults = provider_defaults(registry)
    components = get_nested(defaults, "runtime_dependencies.components")

    assert components["python.automation"]["selected_source"] == SOURCE_LOCAL
    assert components["python.automation"]["use_detected_global"] is False
    assert components["ml.runtime"]["external_payload_path"] == ""
    assert components["ml.runtime"]["enabled"] is True
    assert components["ml.runtime"]["selected_source"] == SOURCE_LOCAL
    assert components["ml.runtime"]["package_overrides"]["torch"]["enabled"] is True
    assert (
        components["ml.runtime"]["package_overrides"]["transformers"]["enabled"]
        is True
    )


def test_state_store_roundtrips_snapshot_and_rejects_corrupt_state(tmp_path):
    path = tmp_path / "state.json"
    store = RuntimeDependencyStateStore(path)
    snapshot = RuntimeDependencySnapshot(
        schema_version=1,
        last_probe_at="2026-05-17T00:00:00+00:00",
        components=(
            RuntimeDependencyComponentState(
                id="script.runtime",
                title="Script runtime",
                group="automation",
                feature_gate="generated_scripts",
                selected_source=SOURCE_LOCAL,
                effective_source=SOURCE_LOCAL,
                status="missing",
                local_status="missing",
                global_status="valid",
                detected_global_path=sys.executable,
                estimated_local_size_mb=260,
                estimated_saved_mb_if_global=260,
            ),
        ),
    )

    store.save(snapshot)
    loaded = store.load()

    assert loaded.last_probe_at == snapshot.last_probe_at
    assert loaded.components[0].id == "script.runtime"
    assert loaded.components[0].global_status == "valid"

    path.write_text("[not an object]", encoding="utf-8")
    with pytest.raises(RuntimeDependencyStateError):
        store.load()

    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "components": {
                    "ml.runtime": {
                        "id": "ml.runtime",
                        "title": "ML dependencies",
                        "selected_source": SOURCE_LOCAL,
                        "effective_source": SOURCE_LOCAL,
                        "status": "unknown",
                        "local_status": "unknown",
                        "global_status": "unknown",
                        "package_overrides": {"torch": True},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeDependencyStateError):
        store.load()


def test_service_keeps_local_default_even_when_global_python_is_valid(tmp_path):
    manifest = _single_component_manifest()
    service = RuntimeDependencyService(
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=[(sys.executable,)],
    )

    snapshot = service.refresh_status(save=False)
    component = snapshot.components[0]

    assert component.selected_source == SOURCE_LOCAL
    assert component.status == "missing"
    assert component.local_status == "missing"
    assert component.global_status == "valid"
    assert component.estimated_saved_mb_if_global == 260


def test_service_detects_global_executable_but_keeps_local_default(tmp_path):
    global_tool = tmp_path / "GlobalTools" / "tool.exe"
    global_tool.parent.mkdir()
    global_tool.write_text("tool", encoding="utf-8")
    manifest = RuntimeDependencyManifest(
        (
            DependencyComponent(
                id="external.tool",
                title="External tool",
                group="tools",
                feature_gate="tool_feature",
                estimated_local_size_mb=42,
                local_path_parts=("deps", "tools", "tool.exe"),
                probe_kind="executable",
                global_executable_names=("tool.exe",),
                known_global_paths=(str(global_tool),),
            ),
        )
    )
    service = RuntimeDependencyService(
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=[],
    )

    snapshot = service.refresh_status(save=False)
    component = snapshot.components[0]

    assert component.selected_source == SOURCE_LOCAL
    assert component.status == "missing"
    assert component.local_status == "missing"
    assert component.global_status == "valid"
    assert component.detected_global_path == str(global_tool)
    assert component.estimated_saved_mb_if_global == 42


def test_default_manifest_includes_video_runtime_dependency():
    component = default_runtime_dependency_manifest().component("video.runtime")
    requirement = artifact_requirements_for_component(component)

    assert component.probe_kind == "executable"
    assert component.estimated_local_size_mb == 84
    assert component.local_path_parts == (
        "deps",
        "video",
        "ffmpeg",
        "bin",
        "ffmpeg.exe",
    )
    assert "ffmpeg.exe" in component.global_executable_names
    assert requirement.managed_assets[0].id == "ffmpeg.video.win64.essentials"


def test_service_treats_missing_managed_asset_as_local_dependency_gap(
    tmp_path,
    monkeypatch,
):
    def fake_probe_python_environment(*_args, **_kwargs):
        return ProbeResult(status="valid", path="python.exe")

    monkeypatch.setattr(
        "runtime.dependencies.service.probe_python_environment",
        fake_probe_python_environment,
    )
    monkeypatch.setattr(
        "runtime.dependencies.service.get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.assets.get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    local_python = (
        tmp_path / "deps" / "venvs" / "automation-py312" / "Scripts" / "python.exe"
    )
    local_python.parent.mkdir(parents=True)
    local_python.write_text("python", encoding="utf-8")
    manifest = RuntimeDependencyManifest(
        (
            DependencyComponent(
                id="voice.local",
                title="Local voice runtime",
                group="voice",
                feature_gate="local_voice_annotation",
                estimated_local_size_mb=90,
                local_path_parts=(
                    "deps",
                    "venvs",
                    "automation-py312",
                    "Scripts",
                    "python.exe",
                ),
                probe_kind="python",
                required_imports=("vosk",),
            ),
        )
    )
    service = RuntimeDependencyService(
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=[],
    )

    component = service.refresh_status(save=False).components[0]

    assert component.status == "missing"
    assert component.local_status == "missing"
    assert "Managed asset missing" in component.last_error


def test_service_returns_executable_only_after_explicit_global_selection(tmp_path):
    global_tool = tmp_path / "GlobalTools" / "tool.exe"
    global_tool.parent.mkdir()
    global_tool.write_text("tool", encoding="utf-8")
    manifest = RuntimeDependencyManifest(
        (
            DependencyComponent(
                id="external.tool",
                title="External tool",
                group="tools",
                feature_gate="tool_feature",
                estimated_local_size_mb=42,
                local_path_parts=("deps", "tools", "tool.exe"),
                probe_kind="executable",
                global_executable_names=("tool.exe",),
                known_global_paths=(str(global_tool),),
            ),
        )
    )
    settings = _FakeSettingsManager(
        {"runtime_dependencies.components": manifest.default_component_settings()}
    )
    service = RuntimeDependencyService(
        settings_manager=settings,
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=[],
    )

    with pytest.raises(RuntimeDependencyServiceError):
        service.executable_path_for_component("external.tool")

    service.set_component_source("external.tool", SOURCE_GLOBAL)

    assert service.executable_path_for_component("external.tool") == str(global_tool)


def test_service_uses_global_only_after_explicit_source_selection(tmp_path):
    manifest = _single_component_manifest()
    settings = _FakeSettingsManager(
        {
            "runtime_dependencies.components": (
                manifest.default_component_settings()
            )
        }
    )
    service = RuntimeDependencyService(
        settings_manager=settings,
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=[(sys.executable,)],
    )

    service.set_component_source("script.runtime", SOURCE_GLOBAL)
    snapshot = service.refresh_status(save=False)

    assert snapshot.components[0].selected_source == SOURCE_GLOBAL
    assert snapshot.components[0].status == "valid"
    assert service.python_command_for_component("script.runtime") == [sys.executable]


@pytest.mark.parametrize("probe_timeout", [15, 60])
def test_ml_package_overrides_change_probe_imports_and_size(tmp_path, monkeypatch, probe_timeout):
    ml_component = default_runtime_dependency_manifest().component("ml.runtime")
    manifest = RuntimeDependencyManifest((ml_component,))
    local_python = (
        tmp_path / "deps" / "venvs" / "ml-py312" / "Scripts" / "python.exe"
    )
    local_python.parent.mkdir(parents=True)
    local_python.write_text("python", encoding="utf-8")
    captured_imports = []
    captured_timeouts = []

    def fake_get_runtime_file(*parts):
        return tmp_path.joinpath(*parts)

    def fake_probe_python_environment(_command, *, required_imports=(), timeout_sec=15):
        captured_imports.append(tuple(required_imports))
        captured_timeouts.append(timeout_sec)
        return ProbeResult(status="valid", path=str(local_python))

    monkeypatch.setattr(
        "runtime.dependencies.service.get_runtime_file",
        fake_get_runtime_file,
    )
    monkeypatch.setattr(
        "runtime.dependencies.service.probe_python_environment",
        fake_probe_python_environment,
    )
    settings = _FakeSettingsManager(
        {
            "runtime_dependencies.components": {
                "ml.runtime": {
                    "selected_source": SOURCE_LOCAL,
                    "package_overrides": {
                        "torch": {"enabled": False},
                        "torchvision": {"enabled": False},
                    },
                }
            }
        }
    )
    service = RuntimeDependencyService(
        settings_manager=settings,
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=[],
    )

    arguments = {} if probe_timeout == 15 else {"python_probe_timeout_sec": probe_timeout}
    component = service.refresh_status(save=False, **arguments).components[0]

    assert component.status == "valid"
    assert captured_timeouts and set(captured_timeouts) == {probe_timeout}
    assert "torch" not in captured_imports[-1]
    assert "torchvision" not in captured_imports[-1]
    assert "ultralytics" in captured_imports[-1]
    assert component.estimated_local_size_mb < ml_component.estimated_local_size_mb
    assert component.package_overrides["torch"]["enabled"] is False


@pytest.mark.parametrize("timeout", [0, 61, True, 15.5])
def test_runtime_refresh_rejects_unbounded_python_probe_timeout(timeout):
    service = RuntimeDependencyService()
    with pytest.raises(ValueError, match="from 1 to 60"):
        service.refresh_status(save=False, python_probe_timeout_sec=timeout)


def test_all_ml_packages_disabled_skip_component_and_install_target(
    tmp_path,
    monkeypatch,
):
    ml_component = default_runtime_dependency_manifest().component("ml.runtime")
    manifest = RuntimeDependencyManifest((ml_component,))
    package_overrides = {
        package.id: {"enabled": False} for package in ml_component.packages
    }
    local_python = (
        tmp_path / "deps" / "venvs" / "ml-py312" / "Scripts" / "python.exe"
    )
    local_python.parent.mkdir(parents=True)
    local_python.write_text("python", encoding="utf-8")

    monkeypatch.setattr(
        "runtime.dependencies.service.get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.service.probe_python_environment",
        lambda *_args, **_kwargs: ProbeResult(status="valid", path=str(local_python)),
    )
    settings = _FakeSettingsManager(
        {
            "runtime_dependencies.components": {
                "ml.runtime": {
                    "selected_source": SOURCE_LOCAL,
                    "package_overrides": package_overrides,
                }
            }
        }
    )
    service = RuntimeDependencyService(
        settings_manager=settings,
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=[],
    )

    snapshot = service.refresh_status(save=False)
    targets = RuntimeDependencyInstaller(manifest=manifest).build_targets(snapshot)

    assert snapshot.components[0].status == "skipped"
    assert snapshot.components[0].estimated_local_size_mb == 0
    assert targets == ()


def test_repair_targets_include_valid_local_components():
    manifest = _single_component_manifest()
    state = RuntimeDependencyComponentState(
        id="script.runtime",
        title="Script runtime",
        group="automation",
        feature_gate="generated_scripts",
        selected_source=SOURCE_LOCAL,
        effective_source=SOURCE_LOCAL,
        status="valid",
        local_status="valid",
        global_status="missing",
        path="C:/ScrephData/venvs/automation-py312/Scripts/python.exe",
    )
    snapshot = RuntimeDependencySnapshot(components=(state,))
    installer = RuntimeDependencyInstaller(manifest=manifest)

    default_targets = installer.build_targets(snapshot)
    repair_targets = installer.build_targets(snapshot, include_valid=True)

    assert default_targets == ()
    assert [target.component_id for target in repair_targets] == ["script.runtime"]


def test_remove_refuses_partial_shared_venv():
    venv_python = (
        "C:/ScrephData/deps/venvs/automation-py312/Scripts/python.exe"
    )
    manifest = RuntimeDependencyManifest(
        (
            DependencyComponent(
                id="script.runtime",
                title="Script runtime",
                group="automation",
                feature_gate="generated_scripts",
                estimated_local_size_mb=1,
                local_path_parts=(
                    "deps",
                    "venvs",
                    "automation-py312",
                    "Scripts",
                    "python.exe",
                ),
                required_imports=("numpy",),
            ),
            DependencyComponent(
                id="cv.runtime",
                title="CV runtime",
                group="cv",
                feature_gate="cv_analysis",
                estimated_local_size_mb=1,
                local_path_parts=(
                    "deps",
                    "venvs",
                    "automation-py312",
                    "Scripts",
                    "python.exe",
                ),
                required_imports=("cv2",),
            ),
        )
    )
    snapshot = RuntimeDependencySnapshot(
        components=(
            RuntimeDependencyComponentState(
                id="script.runtime",
                title="Script runtime",
                group="automation",
                feature_gate="generated_scripts",
                selected_source=SOURCE_LOCAL,
                effective_source=SOURCE_LOCAL,
                status="valid",
                local_status="valid",
                global_status="missing",
                path=venv_python,
                local_path=venv_python,
            ),
            RuntimeDependencyComponentState(
                id="cv.runtime",
                title="CV runtime",
                group="cv",
                feature_gate="cv_analysis",
                selected_source=SOURCE_LOCAL,
                effective_source=SOURCE_LOCAL,
                status="valid",
                local_status="valid",
                global_status="missing",
                path=venv_python,
                local_path=venv_python,
            ),
        )
    )
    installer = RuntimeDependencyInstaller(manifest=manifest)

    targets = installer.build_remove_targets(
        snapshot,
        selected_component_ids=("script.runtime",),
    )
    issues = installer.validate_remove_targets(targets, snapshot=snapshot)

    assert issues[0]["code"] == "local_remove_shared_group_requires_all_components"
    assert "cv.runtime" in issues[0]["message"]


def test_remove_shared_venv_when_all_group_components_selected(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_data_dir",
        lambda: tmp_path,
    )
    venv_python = (
        tmp_path / "deps" / "venvs" / "automation-py312" / "Scripts" / "python.exe"
    )
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("python", encoding="utf-8")
    (venv_python.parents[1] / "pyvenv.cfg").write_text("venv", encoding="utf-8")
    manifest = RuntimeDependencyManifest(
        (
            DependencyComponent(
                id="script.runtime",
                title="Script runtime",
                group="automation",
                feature_gate="generated_scripts",
                estimated_local_size_mb=1,
                local_path_parts=(
                    "deps",
                    "venvs",
                    "automation-py312",
                    "Scripts",
                    "python.exe",
                ),
                required_imports=("numpy",),
            ),
            DependencyComponent(
                id="cv.runtime",
                title="CV runtime",
                group="cv",
                feature_gate="cv_analysis",
                estimated_local_size_mb=1,
                local_path_parts=(
                    "deps",
                    "venvs",
                    "automation-py312",
                    "Scripts",
                    "python.exe",
                ),
                required_imports=("cv2",),
            ),
        )
    )
    snapshot = RuntimeDependencySnapshot(
        components=(
            RuntimeDependencyComponentState(
                id="script.runtime",
                title="Script runtime",
                group="automation",
                feature_gate="generated_scripts",
                selected_source=SOURCE_LOCAL,
                effective_source=SOURCE_LOCAL,
                status="valid",
                local_status="valid",
                global_status="missing",
                path=str(venv_python),
                local_path=str(venv_python),
            ),
            RuntimeDependencyComponentState(
                id="cv.runtime",
                title="CV runtime",
                group="cv",
                feature_gate="cv_analysis",
                selected_source=SOURCE_LOCAL,
                effective_source=SOURCE_LOCAL,
                status="valid",
                local_status="valid",
                global_status="missing",
                path=str(venv_python),
                local_path=str(venv_python),
            ),
        )
    )
    installer = RuntimeDependencyInstaller(
        manifest=manifest,
        log=RuntimeDependencyInstallLog(tmp_path / "remove.log"),
    )
    targets = installer.build_remove_targets(
        snapshot,
        selected_component_ids=("script.runtime", "cv.runtime"),
    )

    result = installer.remove_targets(targets, snapshot=snapshot)

    assert result.ok is True
    assert result.code == "removed"
    assert not venv_python.parents[1].exists()


def test_service_rejects_invalid_policy_instead_of_falling_back(tmp_path):
    manifest = _single_component_manifest()
    settings = _FakeSettingsManager(
        {
            "runtime_dependencies.components": {
                "script.runtime": {"selected_source": "surprise"}
            }
        }
    )
    service = RuntimeDependencyService(
        settings_manager=settings,
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=[(sys.executable,)],
    )

    with pytest.raises(RuntimeDependencyServiceError):
        service.refresh_status(save=False)


def test_service_notifies_subscribers_after_refresh(tmp_path):
    manifest = _single_component_manifest()
    hub = RuntimeDependencySubscriptionHub()
    received = []
    subscription = hub.subscribe(received.append)
    service = RuntimeDependencyService(
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=[(sys.executable,)],
        subscription_hub=hub,
    )

    try:
        snapshot = service.refresh_status(save=False)
    finally:
        subscription.unsubscribe()

    assert received == [snapshot]
    assert received[0].components[0].id == "script.runtime"


def test_service_can_refresh_without_notifying_cross_thread_ui_subscribers(
    tmp_path,
):
    manifest = _single_component_manifest()
    hub = RuntimeDependencySubscriptionHub()
    received = []
    subscription = hub.subscribe(received.append)
    service = RuntimeDependencyService(
        manifest=manifest,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=[(sys.executable,)],
        subscription_hub=hub,
    )

    try:
        snapshot = service.refresh_status(save=False, notify=False)
    finally:
        subscription.unsubscribe()

    assert snapshot.components[0].id == "script.runtime"
    assert received == []


def test_codegen_runtime_root_moves_under_screph_data(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    from ide_interaction.codegen.agent_core.runtime_paths import codegen_temp_root

    assert codegen_temp_root() == tmp_path / "runtime" / "codegen"
    assert (tmp_path / "runtime" / "codegen").is_dir()


def _run_dependency_cli(*args, tmp_path):
    completed = subprocess.run(
        [sys.executable, "-m", "runtime.dependencies.cli", *args],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=90,
    )
    payload = json.loads(completed.stdout)
    return completed, payload


def test_component_scoped_cli_install_keeps_managed_python_state(monkeypatch):
    from runtime.dependencies import cli as dependency_cli

    manifest = default_runtime_dependency_manifest()
    python_component = manifest.component("python.automation")
    ml_component = manifest.component("ml.runtime")
    python_state = RuntimeDependencyComponentState(
        id=python_component.id,
        title=python_component.title,
        group=python_component.group,
        feature_gate=python_component.feature_gate,
        selected_source=SOURCE_GLOBAL,
        effective_source=SOURCE_GLOBAL,
        status="valid",
        local_status="missing",
        global_status="valid",
        path=sys.executable,
        detected_global_path=sys.executable,
    )
    ml_state = RuntimeDependencyComponentState(
        id=ml_component.id,
        title=ml_component.title,
        group=ml_component.group,
        feature_gate=ml_component.feature_gate,
        selected_source=SOURCE_LOCAL,
        effective_source=SOURCE_LOCAL,
        status="missing",
        local_status="missing",
        global_status="unknown",
        path="managed-ml-python.exe",
        local_path="managed-ml-python.exe",
    )
    snapshot = RuntimeDependencySnapshot(components=(python_state, ml_state))
    ml_target = RuntimeDependencyInstallTarget(
        component_id=ml_component.id,
        title=ml_component.title,
        status="missing",
        requirement=artifact_requirements_for_component(ml_component),
    )
    unrelated_target = RuntimeDependencyInstallTarget(
        component_id=python_component.id,
        title=python_component.title,
        status="missing",
        requirement=artifact_requirements_for_component(python_component),
    )
    captured = {}

    class FakeService:
        def __init__(self):
            self.manifest = manifest

        def refresh_status(self, *, save):
            captured.setdefault("refresh_save", []).append(save)
            return snapshot

    class FakeResult:
        ok = True

        def to_dict(self):
            return {"ok": True, "code": "installed"}

    class FakeInstaller:
        def __init__(self, *, manifest):
            assert manifest is FakeServiceInstance.manifest

        def build_targets(self, _snapshot, *, include_valid):
            assert _snapshot is snapshot
            assert include_valid is False
            return (unrelated_target, ml_target)

        def validate_target_payloads(self, targets):
            captured["validated_targets"] = tuple(targets)
            return ()

        def install_group_summary(self, targets):
            return ()

        def install_targets(self, targets, *, component_states):
            captured["installed_targets"] = tuple(targets)
            captured["component_states"] = dict(component_states)
            return FakeResult()

    FakeServiceInstance = FakeService()

    def fake_service_for_args(_args, *, filter_components=True):
        captured["filter_components"] = filter_components
        return FakeServiceInstance

    monkeypatch.setattr(dependency_cli, "_service_for_args", fake_service_for_args)
    monkeypatch.setattr(dependency_cli, "RuntimeDependencyInstaller", FakeInstaller)

    exit_code, payload = dependency_cli._install(
        SimpleNamespace(component=["ml.runtime"], repair=False, dry_run=False)
    )

    assert exit_code == 0
    assert payload["ok"] is True
    assert captured["filter_components"] is False
    assert [target.component_id for target in captured["installed_targets"]] == [
        "ml.runtime"
    ]
    assert set(captured["component_states"]) == {
        "python.automation",
        "ml.runtime",
    }


def test_dependency_cli_check_and_install_refuse_hidden_fallback(tmp_path):
    config_dir = tmp_path / "config"
    state_path = tmp_path / "state.json"

    completed, payload = _run_dependency_cli(
        "check",
        "--component",
        "python.automation",
        "--config-dir",
        str(config_dir),
        "--state-path",
        str(state_path),
        "--no-save",
        tmp_path=tmp_path,
    )
    assert completed.returncode == 0
    assert payload["ok"] is True
    assert payload["requirements_satisfied"] is False
    component = payload["snapshot"]["components"]["python.automation"]
    assert component["selected_source"] == SOURCE_LOCAL
    assert component["local_status"] == "missing"
    assert component["global_status"] == "valid"

    completed, payload = _run_dependency_cli(
        "install",
        "--component",
        "python.automation",
        "--config-dir",
        str(config_dir),
        "--state-path",
        str(state_path),
        tmp_path=tmp_path,
    )
    assert completed.returncode != 0
    assert payload["ok"] is False
    assert payload["code"] == "local_artifacts_missing"
    assert payload["plan"]["component_ids"] == ["python.automation"]
    assert payload["plan"]["install_groups"][0]["group"] == "python.automation"
    assert payload["plan"]["payload_ready"] is False
    assert payload["plan"]["payload_issues"][0]["code"] == "local_artifacts_missing"
    assert payload["errors"][0]["component_id"] == "python.automation"
    assert Path(payload["log_path"]).is_file()


def test_dependency_cli_remove_requires_explicit_component(tmp_path):
    completed, payload = _run_dependency_cli(
        "remove",
        "--config-dir",
        str(tmp_path / "config"),
        "--state-path",
        str(tmp_path / "state.json"),
        "--dry-run",
        tmp_path=tmp_path,
    )

    assert completed.returncode == 1
    assert payload["ok"] is False
    assert payload["action"] == "remove"
    assert "requires at least one --component" in payload["error"]


def _write_test_lock(root: Path, component_id: str) -> None:
    lock = root / "dependencies" / "locks" / f"{component_id}.lock.txt"
    lock.parent.mkdir(parents=True)
    lock.write_text(f"demo-pkg==1.0.0 --hash=sha256:{'a' * 64}\n", encoding="utf-8")


def test_package_install_reports_missing_wheelhouse_before_python_runtime(
    tmp_path,
    monkeypatch,
):
    _write_test_lock(tmp_path, "script.runtime")
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_data_dir", lambda: tmp_path
    )
    managed_python = str(tmp_path / "venv" / "Scripts" / "python.exe")
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    target = RuntimeDependencyInstallTarget(
        component_id="script.runtime",
        title="Automation script runtime",
        status="missing",
        target_path=managed_python,
        requirement=RuntimeArtifactRequirement(
            component_id="script.runtime",
            pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
            wheelhouse_path_parts=("dependencies", "wheelhouse", "script.runtime"),
            lockfile_path_parts=(
                "dependencies",
                "locks",
                "script.runtime.lock.txt",
            ),
        ),
    )
    component_states = {
        "script.runtime": RuntimeDependencyComponentState(
            id="script.runtime",
            title="Automation script runtime",
            group="automation",
            feature_gate="generated_scripts",
            selected_source=SOURCE_LOCAL,
            effective_source=SOURCE_LOCAL,
            status="missing",
            local_status="missing",
            global_status="missing",
            path=managed_python,
            local_path=managed_python,
        )
    }

    payload_issues = installer.validate_target_payloads((target,))
    result = installer.install_targets((target,), component_states=component_states)

    assert payload_issues[0]["code"] == "local_wheelhouse_missing"
    assert result.ok is False
    assert result.code == "local_wheelhouse_missing"
    assert result.errors[0]["component_id"] == "script.runtime"
    assert "Wheelhouse is not packaged" in result.errors[0]["message"]


@pytest.mark.parametrize(
    ("lock_bytes", "detail"),
    [
        (b"demo-pkg==1.0.0\n", "line 1: missing_hash"),
        (b"", "line 0: empty_lock"),
        (b"demo-pkg==1.0.0 # \xff\n", "not_utf8"),
    ],
)
def test_package_install_preflight_rejects_invalid_hash_lock(
    tmp_path, monkeypatch, lock_bytes, detail
):
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    wheelhouse = tmp_path / "dependencies" / "wheelhouse" / "script.runtime"
    lock_dir = tmp_path / "dependencies" / "locks"
    wheelhouse.mkdir(parents=True)
    lock_dir.mkdir(parents=True)
    _write_test_wheel(wheelhouse / "demo_pkg-1.0.0-py3-none-any.whl")
    (lock_dir / "script.runtime.lock.txt").write_bytes(lock_bytes)
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    target = RuntimeDependencyInstallTarget(
        component_id="script.runtime",
        title="Automation script runtime",
        status="missing",
        requirement=RuntimeArtifactRequirement(
            component_id="script.runtime",
            pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
            wheelhouse_path_parts=("dependencies", "wheelhouse", "script.runtime"),
            lockfile_path_parts=(
                "dependencies",
                "locks",
                "script.runtime.lock.txt",
            ),
        ),
    )

    payload_issues = installer.validate_target_payloads((target,))

    assert payload_issues[0]["code"] == "local_lockfile_invalid"
    assert "Lock file is invalid" in payload_issues[0]["message"]
    assert detail in payload_issues[0]["message"]


def test_install_plan_groups_components_by_managed_venv(tmp_path):
    service = RuntimeDependencyService(
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
        global_python_candidates=[],
    )
    snapshot = service.refresh_status(save=False)
    installer = RuntimeDependencyInstaller(manifest=service.manifest)

    targets = installer.build_targets(snapshot)
    groups = {
        item["group"]: item for item in installer.install_group_summary(targets)
    }

    assert "venv:automation-py312" in groups
    assert {"script.runtime", "cv.runtime", "voice.local"} <= set(
        groups["venv:automation-py312"]["component_ids"]
    )
    assert "venv:ml-py312" in groups
    assert groups["venv:ml-py312"]["component_ids"] == ["ml.runtime"]
    assert "venv:codegen-py312" in groups
    assert groups["venv:codegen-py312"]["component_ids"] == ["codegen.runtime"]


def test_install_preflight_rejects_conflicting_pins_in_same_group(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    for component_id in ("script.runtime", "cv.runtime"):
        (tmp_path / "dependencies" / "wheelhouse" / component_id).mkdir(
            parents=True,
        )
    lock_dir = tmp_path / "dependencies" / "locks"
    lock_dir.mkdir(parents=True)
    (lock_dir / "script.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    (lock_dir / "cv.runtime.lock.txt").write_text(
        "demo-pkg==2.0.0 --hash=sha256:" + ("b" * 64) + "\n",
        encoding="utf-8",
    )
    _write_test_wheel(tmp_path / "dependencies" / "wheelhouse" / "script.runtime" / "demo_pkg-1.0.0-py3-none-any.whl")
    _write_test_wheel(tmp_path / "dependencies" / "wheelhouse" / "cv.runtime" / "demo_pkg-2.0.0-py3-none-any.whl")
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    targets = (
        RuntimeDependencyInstallTarget(
            component_id="script.runtime",
            title="Automation script runtime",
            status="missing",
            install_group="venv:automation-py312",
            requirement=RuntimeArtifactRequirement(
                component_id="script.runtime",
                pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
                wheelhouse_path_parts=("dependencies", "wheelhouse", "script.runtime"),
                lockfile_path_parts=(
                    "dependencies",
                    "locks",
                    "script.runtime.lock.txt",
                ),
            ),
        ),
        RuntimeDependencyInstallTarget(
            component_id="cv.runtime",
            title="OpenCV/CV runtime",
            status="missing",
            install_group="venv:automation-py312",
            requirement=RuntimeArtifactRequirement(
                component_id="cv.runtime",
                pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
                wheelhouse_path_parts=("dependencies", "wheelhouse", "cv.runtime"),
                lockfile_path_parts=(
                    "dependencies",
                    "locks",
                    "cv.runtime.lock.txt",
                ),
            ),
        ),
    )

    payload_issues = installer.validate_target_payloads(targets)

    assert payload_issues[0]["code"] == "local_lockfile_conflict"
    assert "demo-pkg" in payload_issues[0]["message"]
    assert "venv:automation-py312" in payload_issues[0]["message"]


def _fixture_observation():
    return InterpreterObservation(tuple({
        "implementation_name": "cpython", "implementation_version": "3.12.10", "os_name": "nt",
        "platform_machine": "AMD64", "platform_python_implementation": "CPython", "platform_release": "11",
        "platform_system": "Windows", "platform_version": "10.0.26100", "python_full_version": "3.12.10",
        "python_version": "3.12", "sys_platform": "win32",
    }.items()), 64, False, False, "", "cp312-win_amd64", "cpython-312", None, None)


def _fake_interpreter_observation(monkeypatch):
    monkeypatch.setattr(RuntimeDependencyInstallOperation, "observe", lambda self, *args, **kwargs: _fixture_observation())


def _write_test_wheel(path: Path, *, name=None, version=None, requires=()):
    if name is None:
        from packaging.utils import parse_wheel_filename
        name, parsed, _build, _tags = parse_wheel_filename(path.name)
        version = str(parsed)
    dist_info = f"{name.replace('-', '_')}-{version}.dist-info"
    metadata = [
        "Metadata-Version: 2.1",
        f"Name: {name}",
        f"Version: {version}",
    ]
    metadata.extend(f"Requires-Dist: {requirement}" for requirement in requires)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{dist_info}/METADATA", "\n".join(metadata) + "\n")
        archive.writestr(f"{dist_info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")


def test_package_subset_observed_closure_rejects_disabled_required_package(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    wheelhouse = tmp_path / "dependencies" / "wheelhouse" / "ml.runtime"
    lock_dir = tmp_path / "dependencies" / "locks"
    wheelhouse.mkdir(parents=True)
    lock_dir.mkdir(parents=True)
    _write_test_wheel(
        wheelhouse / "demo_a-1.0.0-py3-none-any.whl",
        name="demo-a",
        version="1.0.0",
    )
    _write_test_wheel(
        wheelhouse / "demo_b-1.0.0-py3-none-any.whl",
        name="demo-b",
        version="1.0.0",
        requires=("demo-a==1.0.0",),
    )
    (lock_dir / "ml.runtime.lock.txt").write_text(
        "demo-a==1.0.0 --hash=sha256:" + ("a" * 64) + "\n"
        "demo-b==1.0.0 --hash=sha256:" + ("b" * 64) + "\n",
        encoding="utf-8",
    )
    component = DependencyComponent(
        id="ml.runtime",
        title="ML dependencies",
        group="ml",
        feature_gate="ml_analysis",
        estimated_local_size_mb=3,
        local_path_parts=("venv", "Scripts", "python.exe"),
        required_imports=("demo_a", "demo_b"),
        packages=(
            DependencyPackage(
                id="demo_a",
                title="Demo A",
                root_requirement="demo-a",
                import_names=("demo_a",),
                estimated_local_size_mb=1,
            ),
            DependencyPackage(
                id="demo_b",
                title="Demo B",
                root_requirement="demo-b",
                import_names=("demo_b",),
                estimated_local_size_mb=1,
            ),
        ),
    )
    installer = RuntimeDependencyInstaller(
        manifest=RuntimeDependencyManifest((component,)),
        log=RuntimeDependencyInstallLog(tmp_path / "install.log"),
    )
    target = RuntimeDependencyInstallTarget(
        component_id="ml.runtime",
        title="ML dependencies",
        status="missing",
        install_group="venv:automation-py312",
        enabled_package_ids=("demo_b",),
        package_overrides={
            "demo_a": {"enabled": False},
            "demo_b": {"enabled": True},
        },
        requirement=RuntimeArtifactRequirement(
            component_id="ml.runtime",
            pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
            wheelhouse_path_parts=("dependencies", "wheelhouse", "ml.runtime"),
            lockfile_path_parts=("dependencies", "locks", "ml.runtime.lock.txt"),
        ),
    )

    assert installer.validate_target_payloads((target,)) == ()
    with pytest.raises(Exception, match="Disabled ML package.*demo-a"):
        installer._filtered_lock_text_for_target(target, wheelhouse=wheelhouse,
                  lockfile=SourceHashLock.capture(lock_dir / "ml.runtime.lock.txt"), observation=_fixture_observation())


def test_package_subset_filters_hash_lock_to_enabled_dependency_closure(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    wheelhouse = tmp_path / "dependencies" / "wheelhouse" / "ml.runtime"
    lock_dir = tmp_path / "dependencies" / "locks"
    wheelhouse.mkdir(parents=True)
    lock_dir.mkdir(parents=True)
    _write_test_wheel(
        wheelhouse / "demo_a-1.0.0-py3-none-any.whl",
        name="demo-a",
        version="1.0.0",
    )
    _write_test_wheel(
        wheelhouse / "demo_b-1.0.0-py3-none-any.whl",
        name="demo-b",
        version="1.0.0",
    )
    (lock_dir / "ml.runtime.lock.txt").write_text(
        "demo-a==1.0.0 --hash=sha256:" + ("a" * 64) + "\n"
        "demo-b==1.0.0 --hash=sha256:" + ("b" * 64) + "\n",
        encoding="utf-8",
    )
    component = DependencyComponent(
        id="ml.runtime",
        title="ML dependencies",
        group="ml",
        feature_gate="ml_analysis",
        estimated_local_size_mb=2,
        local_path_parts=("venv", "Scripts", "python.exe"),
        packages=(
            DependencyPackage(
                id="demo_a",
                title="Demo A",
                root_requirement="demo-a",
                import_names=("demo_a",),
                estimated_local_size_mb=1,
            ),
            DependencyPackage(
                id="demo_b",
                title="Demo B",
                root_requirement="demo-b",
                import_names=("demo_b",),
                estimated_local_size_mb=1,
            ),
        ),
    )
    installer = RuntimeDependencyInstaller(
        manifest=RuntimeDependencyManifest((component,)),
        log=RuntimeDependencyInstallLog(tmp_path / "install.log"),
    )
    target = RuntimeDependencyInstallTarget(
        component_id="ml.runtime",
        title="ML dependencies",
        status="missing",
        install_group="venv:automation-py312",
        enabled_package_ids=("demo_b",),
        package_overrides={
            "demo_a": {"enabled": False},
            "demo_b": {"enabled": True},
        },
        requirement=RuntimeArtifactRequirement(
            component_id="ml.runtime",
            pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
            wheelhouse_path_parts=("dependencies", "wheelhouse", "ml.runtime"),
            lockfile_path_parts=("dependencies", "locks", "ml.runtime.lock.txt"),
        ),
    )

    filtered = installer._filtered_lock_text_for_target(
        target,
        wheelhouse=wheelhouse,
        lockfile=SourceHashLock.capture(lock_dir / "ml.runtime.lock.txt"),
        observation=_fixture_observation(),
    )

    assert "demo-b==1.0.0" in filtered
    assert "demo-a==1.0.0" not in filtered


def test_package_subset_keeps_required_first_party_worker_closure(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    wheelhouse = tmp_path / "dependencies" / "wheelhouse" / "ml.runtime"
    lock_dir = tmp_path / "dependencies" / "locks"
    wheelhouse.mkdir(parents=True)
    lock_dir.mkdir(parents=True)
    _write_test_wheel(
        wheelhouse / "demo_a-1.0.0-py3-none-any.whl",
        name="demo-a",
        version="1.0.0",
    )
    _write_test_wheel(
        wheelhouse / "demo_b-1.0.0-py3-none-any.whl",
        name="demo-b",
        version="1.0.0",
    )
    _write_test_wheel(
        wheelhouse / "jsonschema-4.26.0-py3-none-any.whl",
        name="jsonschema",
        version="4.26.0",
    )
    _write_test_wheel(
        wheelhouse / "screph_ml_workers-1.0.0-py3-none-any.whl",
        name="screph-ml-workers",
        version="1.0.0",
        requires=("jsonschema==4.26.0",),
    )
    (lock_dir / "ml.runtime.lock.txt").write_text(
        "demo-a==1.0.0 --hash=sha256:" + ("a" * 64) + "\n"
        "demo-b==1.0.0 --hash=sha256:" + ("b" * 64) + "\n"
        "jsonschema==4.26.0 --hash=sha256:" + ("c" * 64) + "\n"
        "screph-ml-workers==1.0.0 --hash=sha256:" + ("d" * 64) + "\n",
        encoding="utf-8",
    )
    component = DependencyComponent(
        id="ml.runtime",
        title="ML dependencies",
        group="ml",
        feature_gate="ml_analysis",
        estimated_local_size_mb=2,
        local_path_parts=("venv", "Scripts", "python.exe"),
        required_root_requirements=("screph-ml-workers",),
        packages=(
            DependencyPackage(
                id="demo_a",
                title="Demo A",
                root_requirement="demo-a",
                import_names=("demo_a",),
                estimated_local_size_mb=1,
            ),
            DependencyPackage(
                id="demo_b",
                title="Demo B",
                root_requirement="demo-b",
                import_names=("demo_b",),
                estimated_local_size_mb=1,
            ),
        ),
    )
    installer = RuntimeDependencyInstaller(
        manifest=RuntimeDependencyManifest((component,)),
        log=RuntimeDependencyInstallLog(tmp_path / "install.log"),
    )
    target = RuntimeDependencyInstallTarget(
        component_id="ml.runtime",
        title="ML dependencies",
        status="missing",
        enabled_package_ids=("demo_b",),
        package_overrides={
            "demo_a": {"enabled": False},
            "demo_b": {"enabled": True},
        },
        requirement=RuntimeArtifactRequirement(
            component_id="ml.runtime",
            pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
            wheelhouse_path_parts=("dependencies", "wheelhouse", "ml.runtime"),
            lockfile_path_parts=("dependencies", "locks", "ml.runtime.lock.txt"),
        ),
    )

    filtered = installer._filtered_lock_text_for_target(
        target,
        wheelhouse=wheelhouse,
        lockfile=SourceHashLock.capture(lock_dir / "ml.runtime.lock.txt"),
        observation=_fixture_observation(),
    )

    assert "demo-b==1.0.0" in filtered
    assert "screph-ml-workers==1.0.0" in filtered
    assert "jsonschema==4.26.0" in filtered
    assert "demo-a==1.0.0" not in filtered


def test_ml_runtime_requires_explicit_external_payload_path(tmp_path, monkeypatch):
    _write_test_lock(tmp_path, "ml.runtime")
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    ml_component = default_runtime_dependency_manifest().component("ml.runtime")
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    target = RuntimeDependencyInstallTarget(
        component_id="ml.runtime",
        title="ML dependencies",
        status="missing",
        requirement=artifact_requirements_for_component(ml_component),
    )

    issues = installer.validate_target_payloads((target,))

    assert issues[0]["code"] == "local_external_payload_required"
    assert "External runtime payload path is required" in issues[0]["message"]


def _write_external_ml_pack_zip(
    tmp_path: Path,
    lock_path: Path,
) -> tuple[Path, Path]:
    pack_root = tmp_path / "packs" / "ml.runtime"
    external_wheelhouse = pack_root / "dependencies" / "wheelhouse" / "ml.runtime"
    external_locks = pack_root / "dependencies" / "locks"
    external_wheelhouse.mkdir(parents=True)
    external_locks.mkdir(parents=True)
    wheel_path = external_wheelhouse / "demo_pkg-1.0.0-py3-none-any.whl"
    _write_test_wheel(wheel_path)
    (external_locks / "ml.runtime.lock.txt").write_text(
        lock_path.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    manifest_path = pack_root / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                **pack_envelope(PACK_FORMAT, WINDOWS_CPYTHON_312_CPU_TARGET),
                "component_id": "ml.runtime",
                "wheel_count": 1,
                "wheelhouse_size_bytes": wheel_path.stat().st_size,
                "lock_filename": "ml.runtime.lock.txt",
                "lock_sha256": sha256_file(lock_path),
                "sbom": _external_pack_sbom("ml.runtime", wheel_path),
            }
        ),
        encoding="utf-8",
    )

    archive_path = tmp_path / "Screph-ML-Runtime-Pack-ml.runtime.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(pack_root.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(pack_root).as_posix())

    archive_manifest = {
        **pack_envelope(ARCHIVE_FORMAT, WINDOWS_CPYTHON_312_CPU_TARGET),
        "component_id": "ml.runtime",
        "archive_filename": archive_path.name,
        "archive_size_bytes": archive_path.stat().st_size,
        "archive_sha256": sha256_file(archive_path),
        "unpacked_manifest_filename": "manifest.json",
        "unpacked_manifest_sha256": sha256_file(manifest_path),
        "lock_sha256": sha256_file(lock_path),
        "wheel_count": 1,
        "wheelhouse_size_bytes": wheel_path.stat().st_size,
        "sbom_package_count": 1,
        "sbom_wheelhouse_size_bytes": wheel_path.stat().st_size,
    }
    Path(f"{archive_path}.manifest.json").write_text(
        json.dumps(archive_manifest),
        encoding="utf-8",
    )
    Path(f"{archive_path}.sha256").write_text(
        f"{archive_manifest['archive_sha256']}  {archive_path.name}\n",
        encoding="utf-8",
    )
    return pack_root, archive_path


def _external_pack_sbom(component_id: str, wheel_path: Path) -> dict[str, object]:
    return {
        "schema_version": 1,
        "component_id": component_id,
        "format": "screph-runtime-dependency-pack-sbom",
        "package_count": 1,
        "wheelhouse_size_bytes": wheel_path.stat().st_size,
        "packages": [
            {
                "name": "demo-pkg",
                "version": "1.0.0",
                "wheel_filename": wheel_path.name,
                "size_bytes": wheel_path.stat().st_size,
                "sha256": sha256_file(wheel_path),
                "license_name": "UNKNOWN",
                "license_expression": "",
                "license_classifiers": [],
            }
        ],
    }


def test_ml_runtime_external_payload_zip_is_extracted_to_runtime_root(
    tmp_path,
    monkeypatch,
):
    resource_root = tmp_path / "resources"
    runtime_root = tmp_path / "runtime_root"
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: resource_root.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_file",
        lambda *parts: runtime_root.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_data_dir",
        lambda: runtime_root,
    )
    lock_dir = resource_root / "dependencies" / "locks"
    lock_dir.mkdir(parents=True)
    lock_path = lock_dir / "ml.runtime.lock.txt"
    lock_path.write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    _, archive_path = _write_external_ml_pack_zip(tmp_path, lock_path)
    ml_component = default_runtime_dependency_manifest().component("ml.runtime")
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    target = RuntimeDependencyInstallTarget(
        component_id="ml.runtime",
        title="ML dependencies",
        status="missing",
        requirement=artifact_requirements_for_component(ml_component),
        external_payload_path=str(archive_path),
    )

    issues = installer.validate_target_payloads((target,))

    assert issues == ()
    extracted_root = (
        runtime_root
        / "runtime"
        / "dependencies"
        / "external_packs"
        / "ml.runtime"
        / target_path_segment(WINDOWS_CPYTHON_312_CPU_TARGET)
        / sha256_file(archive_path)[:16]
    )
    assert (
        extracted_root
        / "dependencies"
        / "wheelhouse"
        / "ml.runtime"
        / "demo_pkg-1.0.0-py3-none-any.whl"
    ).is_file()


def test_source_checkout_external_ml_pack_uses_canonical_source_lock(
    tmp_path,
    monkeypatch,
):
    project_root = tmp_path / "screph"
    packaged_lock = (
        project_root / "dependencies" / "locks" / "ml.runtime.lock.txt"
    )
    source_lock = (
        project_root
        / "requirements"
        / "runtime"
        / "dependencies"
        / "ml.runtime.lock.txt"
    )
    source_lock.parent.mkdir(parents=True)
    source_lock.write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_project_root",
        lambda: project_root,
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: project_root.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.is_packaged_runtime",
        lambda **_kwargs: False,
    )
    component = default_runtime_dependency_manifest().component("ml.runtime")
    target = RuntimeDependencyInstallTarget(
        component_id="ml.runtime",
        title="ML dependencies",
        status="missing",
        requirement=artifact_requirements_for_component(component),
        external_payload_path=str(tmp_path / "pack.zip"),
    )

    assert not packaged_lock.exists()
    assert RuntimeDependencyInstaller._packaged_lockfile_path(target) == source_lock


def test_ml_runtime_external_payload_zip_sha_mismatch_is_blocked(
    tmp_path,
    monkeypatch,
):
    resource_root = tmp_path / "resources"
    runtime_root = tmp_path / "runtime_root"
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: resource_root.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_file",
        lambda *parts: runtime_root.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_data_dir",
        lambda: runtime_root,
    )
    lock_dir = resource_root / "dependencies" / "locks"
    lock_dir.mkdir(parents=True)
    lock_path = lock_dir / "ml.runtime.lock.txt"
    lock_path.write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    _, archive_path = _write_external_ml_pack_zip(tmp_path, lock_path)
    Path(f"{archive_path}.sha256").write_text(
        ("0" * 64) + f"  {archive_path.name}\n",
        encoding="utf-8",
    )
    ml_component = default_runtime_dependency_manifest().component("ml.runtime")
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    target = RuntimeDependencyInstallTarget(
        component_id="ml.runtime",
        title="ML dependencies",
        status="missing",
        requirement=artifact_requirements_for_component(ml_component),
        external_payload_path=str(archive_path),
    )

    issues = installer.validate_target_payloads((target,))

    assert issues[0]["code"] == "local_external_payload_manifest_invalid"
    assert "sha256 sidecar mismatch" in issues[0]["message"]


def test_ml_runtime_external_payload_uses_bundled_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    lock_dir = tmp_path / "dependencies" / "locks"
    lock_dir.mkdir(parents=True)
    (lock_dir / "ml.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    external_pack = tmp_path / "packs" / "ml.runtime"
    external_wheelhouse = external_pack / "dependencies" / "wheelhouse" / "ml.runtime"
    external_locks = external_pack / "dependencies" / "locks"
    external_wheelhouse.mkdir(parents=True)
    external_locks.mkdir(parents=True)
    wheel_path = external_wheelhouse / "demo_pkg-1.0.0-py3-none-any.whl"
    _write_test_wheel(wheel_path)
    (external_locks / "ml.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    (external_pack / "manifest.json").write_text(
        json.dumps(
            {
                **pack_envelope(PACK_FORMAT, WINDOWS_CPYTHON_312_CPU_TARGET),
                "component_id": "ml.runtime",
                "wheel_count": 1,
                "lock_sha256": sha256_file(lock_dir / "ml.runtime.lock.txt"),
                "sbom": _external_pack_sbom("ml.runtime", wheel_path),
            }
        ),
        encoding="utf-8",
    )
    ml_component = default_runtime_dependency_manifest().component("ml.runtime")
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    target = RuntimeDependencyInstallTarget(
        component_id="ml.runtime",
        title="ML dependencies",
        status="missing",
        requirement=artifact_requirements_for_component(ml_component),
        external_payload_path=str(external_pack),
    )

    issues = installer.validate_target_payloads((target,))

    assert issues == ()


def test_ml_runtime_external_payload_missing_sbom_is_blocked(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    lock_dir = tmp_path / "dependencies" / "locks"
    lock_dir.mkdir(parents=True)
    (lock_dir / "ml.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    external_pack = tmp_path / "packs" / "ml.runtime"
    external_wheelhouse = external_pack / "dependencies" / "wheelhouse" / "ml.runtime"
    external_locks = external_pack / "dependencies" / "locks"
    external_wheelhouse.mkdir(parents=True)
    external_locks.mkdir(parents=True)
    _write_test_wheel(external_wheelhouse / "demo_pkg-1.0.0-py3-none-any.whl")
    (external_locks / "ml.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    (external_pack / "manifest.json").write_text(
        json.dumps(
            {
                **pack_envelope(PACK_FORMAT, WINDOWS_CPYTHON_312_CPU_TARGET),
                "component_id": "ml.runtime",
                "wheel_count": 1,
                "lock_sha256": sha256_file(lock_dir / "ml.runtime.lock.txt"),
            }
        ),
        encoding="utf-8",
    )
    ml_component = default_runtime_dependency_manifest().component("ml.runtime")
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    target = RuntimeDependencyInstallTarget(
        component_id="ml.runtime",
        title="ML dependencies",
        status="missing",
        requirement=artifact_requirements_for_component(ml_component),
        external_payload_path=str(external_pack),
    )

    issues = installer.validate_target_payloads((target,))

    assert issues[0]["code"] == "local_external_payload_manifest_invalid"
    assert "manifest SBOM is missing" in issues[0]["message"]


def test_ml_runtime_external_payload_lock_mismatch_is_blocked(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    lock_dir = tmp_path / "dependencies" / "locks"
    lock_dir.mkdir(parents=True)
    (lock_dir / "ml.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    external_pack = tmp_path / "packs" / "ml.runtime"
    external_wheelhouse = external_pack / "dependencies" / "wheelhouse" / "ml.runtime"
    external_locks = external_pack / "dependencies" / "locks"
    external_wheelhouse.mkdir(parents=True)
    external_locks.mkdir(parents=True)
    wheel_path = external_wheelhouse / "demo_pkg-1.0.0-py3-none-any.whl"
    _write_test_wheel(wheel_path)
    (external_locks / "ml.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("b" * 64) + "\n",
        encoding="utf-8",
    )
    (external_pack / "manifest.json").write_text(
        json.dumps(
            {
                **pack_envelope(PACK_FORMAT, WINDOWS_CPYTHON_312_CPU_TARGET),
                "component_id": "ml.runtime",
                "wheel_count": 1,
                "lock_sha256": sha256_file(lock_dir / "ml.runtime.lock.txt"),
                "sbom": _external_pack_sbom("ml.runtime", wheel_path),
            }
        ),
        encoding="utf-8",
    )
    ml_component = default_runtime_dependency_manifest().component("ml.runtime")
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    target = RuntimeDependencyInstallTarget(
        component_id="ml.runtime",
        title="ML dependencies",
        status="missing",
        requirement=artifact_requirements_for_component(ml_component),
        external_payload_path=str(external_pack),
    )

    issues = installer.validate_target_payloads((target,))

    assert issues[0]["code"] == "local_external_payload_lock_mismatch"
    assert "does not match bundled lock" in issues[0]["message"]


def test_ml_runtime_external_payload_manifest_mismatch_is_blocked(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    lock_dir = tmp_path / "dependencies" / "locks"
    lock_dir.mkdir(parents=True)
    (lock_dir / "ml.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    external_pack = tmp_path / "packs" / "ml.runtime"
    external_wheelhouse = external_pack / "dependencies" / "wheelhouse" / "ml.runtime"
    external_locks = external_pack / "dependencies" / "locks"
    external_wheelhouse.mkdir(parents=True)
    external_locks.mkdir(parents=True)
    wheel_path = external_wheelhouse / "demo_pkg-1.0.0-py3-none-any.whl"
    _write_test_wheel(wheel_path)
    (external_locks / "ml.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    (external_pack / "manifest.json").write_text(
        json.dumps(
            {
                **pack_envelope(PACK_FORMAT, WINDOWS_CPYTHON_312_CPU_TARGET),
                "component_id": "other.runtime",
                "wheel_count": 1,
                "lock_sha256": sha256_file(lock_dir / "ml.runtime.lock.txt"),
                "sbom": _external_pack_sbom("other.runtime", wheel_path),
            }
        ),
        encoding="utf-8",
    )
    ml_component = default_runtime_dependency_manifest().component("ml.runtime")
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    target = RuntimeDependencyInstallTarget(
        component_id="ml.runtime",
        title="ML dependencies",
        status="missing",
        requirement=artifact_requirements_for_component(ml_component),
        external_payload_path=str(external_pack),
    )

    issues = installer.validate_target_payloads((target,))

    assert issues[0]["code"] == "local_external_payload_manifest_invalid"
    assert "manifest component mismatch" in issues[0]["message"]


def test_installer_installs_python_first_and_reuses_state_for_packages(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.artifacts.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_data_dir",
        lambda: tmp_path,
    )
    wheelhouse = tmp_path / "dependencies" / "wheelhouse" / "script.runtime"
    lock_dir = tmp_path / "dependencies" / "locks"
    artifact_dir = tmp_path / "dependencies" / "artifacts"
    wheelhouse.mkdir(parents=True)
    lock_dir.mkdir(parents=True)
    artifact_dir.mkdir(parents=True)
    python_artifact_path = artifact_dir / "python.exe"
    python_artifact_path.write_bytes(b"python")
    _write_test_wheel(wheelhouse / "demo_pkg-1.0.0-py3-none-any.whl")
    (lock_dir / "script.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    calls = []

    def fake_install_python_runtime(self, target, component_state):
        calls.append(("python", component_state.status))
        path = Path(component_state.path)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"selected fixture")

    def fake_run(self, args, *, component_id, **_kwargs):
        calls.append((component_id, list(args)))

    def fake_smoke_test_target(self, target, *, component_states):
        calls.append(("smoke", target.component_id))

    monkeypatch.setattr(
        RuntimeDependencyInstaller,
        "_install_python_runtime",
        fake_install_python_runtime,
    )
    monkeypatch.setattr(RuntimeDependencyInstaller, "_run", fake_run)
    _fake_interpreter_observation(monkeypatch)
    monkeypatch.setattr(
        RuntimeDependencyInstaller,
        "_smoke_test_target",
        fake_smoke_test_target,
    )
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    python_target = RuntimeDependencyInstallTarget(
        component_id="python.automation",
        title="Python runtime",
        status="missing",
        requirement=RuntimeArtifactRequirement(
            component_id="python.automation",
            pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
            artifacts=(
                RuntimeArtifactSpec(
                    id="python-test",
                    filename="python.exe",
                    sha256=sha256_file(python_artifact_path),
                    size_bytes=0,
                    resource_path_parts=("dependencies", "artifacts", "python.exe"),
                ),
            ),
        ),
    )
    script_target = RuntimeDependencyInstallTarget(
        component_id="script.runtime",
        title="Automation script runtime",
        status="broken",
        requirement=RuntimeArtifactRequirement(
            component_id="script.runtime",
            pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
            wheelhouse_path_parts=("dependencies", "wheelhouse", "script.runtime"),
            lockfile_path_parts=(
                "dependencies",
                "locks",
                "script.runtime.lock.txt",
            ),
        ),
    )
    component_states = {
        "python.automation": RuntimeDependencyComponentState(
            id="python.automation",
            title="Python runtime",
            group="python",
            feature_gate="generated_scripts",
            selected_source=SOURCE_LOCAL,
            effective_source=SOURCE_LOCAL,
            status="missing",
            local_status="missing",
            global_status="missing",
            path=str(tmp_path / "python" / "python.exe"),
        ),
        "script.runtime": RuntimeDependencyComponentState(
            id="script.runtime",
            title="Automation script runtime",
            group="automation",
            feature_gate="generated_scripts",
            selected_source=SOURCE_LOCAL,
            effective_source=SOURCE_LOCAL,
            status="missing",
            local_status="missing",
            global_status="missing",
            path=str(tmp_path / "venv" / "Scripts" / "python.exe"),
        ),
    }

    script_target = replace(script_target, target_path=component_states['script.runtime'].path)
    component_states['script.runtime'] = replace(component_states['script.runtime'],
                                               local_path=component_states['script.runtime'].path)
    result = installer.install_targets(
        (script_target, python_target),
        component_states=component_states,
    )

    assert result.ok is True
    assert [target.component_id for target in result.targets] == [
        "python.automation",
        "script.runtime",
    ]
    assert calls[0] == ("python", "missing")
    assert calls[1] == ("smoke", "python.automation")
    assert calls[2][0] == "script.runtime"
    assert str(tmp_path / "python" / "python.exe") in calls[2][1]
    assert calls[3][0] == "script.runtime"
    assert "--no-compile" in calls[3][1]
    assert "--force-reinstall" in calls[3][1]
    assert calls[4] == ("smoke", "script.runtime")


def test_managed_python_payload_pruning_removes_only_confirmed_dev_content(
    tmp_path,
    monkeypatch,
):
    runtime_root = tmp_path / "ScrephData"
    venv_root = runtime_root / "deps" / "venvs" / "codegen-py312"
    site_packages = venv_root / "Lib" / "site-packages"
    removable_directories = (
        site_packages / "demo" / "tests",
        site_packages / "demo" / "_tests",
        site_packages / "demo" / "guardrail_benchmarks",
        site_packages / "demo" / "__pycache__",
        site_packages / "googleapiclient" / "discovery_cache" / "documents",
    )
    for directory in removable_directories:
        directory.mkdir(parents=True)
        (directory / "payload.txt").write_text("dev", encoding="utf-8")
    cache_file = site_packages / "demo" / "module.pyc"
    cache_file.write_bytes(b"cache")
    preserved_files = (
        site_packages / "numpy" / "testing" / "__init__.py",
        site_packages / "torch" / "testing" / "__init__.py",
        site_packages / "demo" / "test_runtime_api.py",
        site_packages / "googleapiclient" / "discovery.py",
        site_packages / "googleapiclient" / "discovery_cache" / "__init__.py",
    )
    for path in preserved_files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("runtime", encoding="utf-8")

    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_data_dir",
        lambda: runtime_root,
    )
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )

    installer._prune_installed_python_payload(
        venv_root,
        component_id="codegen.runtime",
    )

    assert all(not path.exists() for path in removable_directories)
    assert not cache_file.exists()
    assert all(path.is_file() for path in preserved_files)


def test_python_runtime_zip_is_extracted_without_system_installer(tmp_path, monkeypatch):
    runtime_root = tmp_path / "ScrephData"
    resource_root = tmp_path / "resources"
    archive_path = (
        resource_root
        / "dependencies"
        / "artifacts"
        / "python-3.12.10-managed-win64.zip"
    )
    archive_path.parent.mkdir(parents=True)
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("python.exe", "python")
        archive.writestr("Lib/venv/__init__.py", "")
        archive.writestr("Lib/ensurepip/__init__.py", "")

    monkeypatch.setattr(
        "runtime.dependencies.artifacts.get_resource_file",
        lambda *parts: resource_root.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_data_dir",
        lambda: runtime_root,
    )
    installer = RuntimeDependencyInstaller(
        log=RuntimeDependencyInstallLog(tmp_path / "install.log")
    )
    target = RuntimeDependencyInstallTarget(
        component_id="python.automation",
        title="Python runtime",
        status="missing",
        requirement=RuntimeArtifactRequirement(
            component_id="python.automation",
            pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
            artifacts=(
                RuntimeArtifactSpec(
                    id="python-test",
                    filename=archive_path.name,
                    sha256=sha256_file(archive_path),
                    size_bytes=archive_path.stat().st_size,
                    resource_path_parts=(
                        "dependencies",
                        "artifacts",
                        archive_path.name,
                    ),
                ),
            ),
        ),
    )
    state = RuntimeDependencyComponentState(
        id="python.automation",
        title="Python runtime",
        group="python",
        feature_gate="generated_scripts",
        selected_source=SOURCE_LOCAL,
        effective_source=SOURCE_LOCAL,
        status="missing",
        local_status="missing",
        global_status="missing",
        path=str(runtime_root / "deps" / "runtimes" / "python-3.12" / "python.exe"),
    )

    _fake_interpreter_observation(monkeypatch)
    monkeypatch.setattr(installer, "_smoke_test_target", lambda *args, **kwargs: None)
    assert installer.install_targets((target,), component_states={state.id: state}).ok

    target_root = runtime_root / "deps" / "runtimes" / "python-3.12"
    assert (target_root / "python.exe").read_text(encoding="utf-8") == "python"
    assert (target_root / "Lib" / "venv" / "__init__.py").is_file()
    assert "RUN:" not in (tmp_path / "install.log").read_text(encoding="utf-8")


def test_post_install_python_package_smoke_checks_required_imports(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_data_dir",
        lambda: tmp_path,
    )
    wheelhouse = tmp_path / "dependencies" / "wheelhouse" / "script.runtime"
    lock_dir = tmp_path / "dependencies" / "locks"
    wheelhouse.mkdir(parents=True)
    lock_dir.mkdir(parents=True)
    _write_test_wheel(wheelhouse / "demo_pkg-1.0.0-py3-none-any.whl")
    (lock_dir / "script.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    calls = []
    monkeypatch.setattr(RuntimeDependencyInstaller, "_run",
                        lambda self, args, **kwargs: calls.append((kwargs["component_id"], list(args), kwargs)))
    _fake_interpreter_observation(monkeypatch)
    manifest = RuntimeDependencyManifest(
        (
            DependencyComponent(
                id="script.runtime",
                title="Automation script runtime",
                group="automation",
                feature_gate="generated_scripts",
                estimated_local_size_mb=1,
                local_path_parts=(
                    "deps",
                    "venvs",
                    "automation-py312",
                    "Scripts",
                    "python.exe",
                ),
                required_imports=("demo_import",),
            ),
        )
    )
    installer = RuntimeDependencyInstaller(
        manifest=manifest,
        log=RuntimeDependencyInstallLog(tmp_path / "install.log"),
    )
    target = RuntimeDependencyInstallTarget(
        component_id="script.runtime",
        title="Automation script runtime",
        status="missing",
        requirement=RuntimeArtifactRequirement(
            component_id="script.runtime",
            pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
            wheelhouse_path_parts=("dependencies", "wheelhouse", "script.runtime"),
            lockfile_path_parts=("dependencies", "locks", "script.runtime.lock.txt"),
        ),
    )
    python_path = tmp_path / "python" / "python.exe"
    python_path.parent.mkdir()
    python_path.write_bytes(b"selected fixture")
    venv_python = tmp_path / "venv" / "Scripts" / "python.exe"
    component_states = {
        "python.automation": RuntimeDependencyComponentState(
            id="python.automation",
            title="Python runtime",
            group="python",
            feature_gate="generated_scripts",
            selected_source=SOURCE_LOCAL,
            effective_source=SOURCE_LOCAL,
            status="valid",
            local_status="valid",
            global_status="missing",
            path=str(python_path),
            local_path=str(python_path),
        ),
        "script.runtime": RuntimeDependencyComponentState(
            id="script.runtime",
            title="Automation script runtime",
            group="automation",
            feature_gate="generated_scripts",
            selected_source=SOURCE_LOCAL,
            effective_source=SOURCE_LOCAL,
            status="missing",
            local_status="missing",
            global_status="missing",
            path=str(venv_python),
            local_path=str(venv_python),
        ),
    }

    target = replace(target, target_path=component_states['script.runtime'].path)
    result = installer.install_targets((target,), component_states=component_states)

    assert result.ok is True
    assert calls
    assert all("--force-reinstall" not in args for _component_id, args, _kwargs in calls)
    assert calls[-1][1][:3] == [str(venv_python), "-I", "-c"]
    assert "demo_import" in calls[-1][1][-1] and calls[-1][2]["timeout"] == 300


def test_post_install_smoke_failure_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr("runtime.dependencies.installer.get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_resource_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    monkeypatch.setattr(
        "runtime.dependencies.installer.get_runtime_data_dir",
        lambda: tmp_path,
    )
    wheelhouse = tmp_path / "dependencies" / "wheelhouse" / "script.runtime"
    lock_dir = tmp_path / "dependencies" / "locks"
    wheelhouse.mkdir(parents=True)
    lock_dir.mkdir(parents=True)
    _write_test_wheel(wheelhouse / "demo_pkg-1.0.0-py3-none-any.whl")
    (lock_dir / "script.runtime.lock.txt").write_text(
        "demo-pkg==1.0.0 --hash=sha256:" + ("a" * 64) + "\n",
        encoding="utf-8",
    )
    def fail_smoke(self, args, **kwargs):
        if "-c" in args:
            raise RuntimeError("Post-install smoke failed: Missing imports: demo_import")
    monkeypatch.setattr(RuntimeDependencyInstaller, "_run", fail_smoke)
    _fake_interpreter_observation(monkeypatch)
    (tmp_path / "python.exe").write_bytes(b"selected fixture")
    manifest = RuntimeDependencyManifest(
        (
            DependencyComponent(
                id="script.runtime",
                title="Automation script runtime",
                group="automation",
                feature_gate="generated_scripts",
                estimated_local_size_mb=1,
                local_path_parts=("venv", "Scripts", "python.exe"),
                required_imports=("demo_import",),
            ),
        )
    )
    installer = RuntimeDependencyInstaller(
        manifest=manifest,
        log=RuntimeDependencyInstallLog(tmp_path / "install.log"),
    )
    target = RuntimeDependencyInstallTarget(
        component_id="script.runtime",
        title="Automation script runtime",
        status="missing",
        requirement=RuntimeArtifactRequirement(
            component_id="script.runtime",
            pack_target=WINDOWS_CPYTHON_312_CPU_TARGET,
            wheelhouse_path_parts=("dependencies", "wheelhouse", "script.runtime"),
            lockfile_path_parts=("dependencies", "locks", "script.runtime.lock.txt"),
        ),
    )
    component_states = {
        "python.automation": RuntimeDependencyComponentState(
            id="python.automation",
            title="Python runtime",
            group="python",
            feature_gate="generated_scripts",
            selected_source=SOURCE_LOCAL,
            effective_source=SOURCE_LOCAL,
            status="valid",
            local_status="valid",
            global_status="missing",
            path=str(tmp_path / "python.exe"),
        ),
        "script.runtime": RuntimeDependencyComponentState(
            id="script.runtime",
            title="Automation script runtime",
            group="automation",
            feature_gate="generated_scripts",
            selected_source=SOURCE_LOCAL,
            effective_source=SOURCE_LOCAL,
            status="missing",
            local_status="missing",
            global_status="missing",
            path=str(tmp_path / "venv" / "Scripts" / "python.exe"),
        ),
    }

    target = replace(target, target_path=component_states['script.runtime'].path)
    result = installer.install_targets((target,), component_states=component_states)

    assert result.ok is False
    assert result.code == "local_post_install_smoke_failed"
    assert "Post-install smoke failed" in result.errors[0]["message"]


@pytest.mark.build_tooling
def test_python_runtime_artifact_pin_matches_packaged_source(tmp_path):
    module_path = Path("scripts/prepare_runtime_dependency_payload.py").resolve()
    spec = importlib.util.spec_from_file_location(
        "prepare_runtime_dependency_payload_for_python_runtime",
        module_path,
    )
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    previous_module = sys.modules.get(spec.name)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        if previous_module is None:
            sys.modules.pop(spec.name, None)
        else:
            sys.modules[spec.name] = previous_module

    # A linked worktree has no .python of its own: use the base installation of
    # the running environment. The pinned size and digest stay the same.
    local_python = Path(".python").resolve()
    artifact = module.prepare_python_runtime_zip(
        source_root=local_python if local_python.is_dir() else Path(sys.base_prefix),
        output_root=tmp_path,
    )

    assert artifact.is_file()
    assert artifact.stat().st_size == PYTHON_312_ARTIFACT_SIZE_BYTES
    assert sha256_file(artifact) == PYTHON_312_ARTIFACT_SHA256


def test_dependency_cli_configure_persists_explicit_global_selection(tmp_path):
    config_dir = tmp_path / "config"
    state_path = tmp_path / "state.json"

    completed, payload = _run_dependency_cli(
        "configure",
        "--component",
        "python.automation",
        "--config-dir",
        str(config_dir),
        "--state-path",
        str(state_path),
        "--source",
        SOURCE_GLOBAL,
        tmp_path=tmp_path,
    )

    assert completed.returncode == 0
    assert payload["ok"] is True
    component = payload["snapshot"]["components"]["python.automation"]
    assert component["selected_source"] == SOURCE_GLOBAL
    assert component["status"] == "valid"


def test_dependency_cli_configure_persists_ml_package_selection(tmp_path):
    config_dir = tmp_path / "config"
    state_path = tmp_path / "state.json"

    completed, payload = _run_dependency_cli(
        "configure",
        "--component",
        "ml.runtime",
        "--config-dir",
        str(config_dir),
        "--state-path",
        str(state_path),
        "--package-enabled",
        "torch=false",
        "--package-enabled",
        "torchvision=false",
        tmp_path=tmp_path,
    )

    assert completed.returncode == 0
    assert payload["ok"] is True
    component = payload["snapshot"]["components"]["ml.runtime"]
    assert component["package_overrides"]["torch"]["enabled"] is False
    assert component["package_overrides"]["torchvision"]["enabled"] is False
    assert component["estimated_local_size_mb"] < 6500

    settings_path = config_dir / "settings_modules" / "settings.json"
    settings_payload = json.loads(settings_path.read_text(encoding="utf-8"))
    persisted_components = settings_payload["runtime_dependencies"]["components"]
    assert set(persisted_components) == set(
        default_runtime_dependency_manifest().by_id()
    )
    assert "settings.missing_defaults" not in completed.stderr

    completed, payload = _run_dependency_cli(
        "configure",
        "--component",
        "ml.runtime",
        "--config-dir",
        str(config_dir),
        "--state-path",
        str(state_path),
        "--download-url",
        "https://downloads.example.test/ml/latest/publication.json",
        "--expected-signer-thumbprint",
        "0123456789ABCDEF0123456789ABCDEF01234567",
        "--require-trusted-chain",
        "false",
        tmp_path=tmp_path,
    )

    assert completed.returncode == 0
    assert "settings.missing_defaults" not in completed.stderr
    settings_payload = json.loads(settings_path.read_text(encoding="utf-8"))
    runtime_settings = settings_payload["runtime_dependencies"]
    assert runtime_settings["ml_runtime_pack_download_url"].startswith(
        "https://downloads.example.test/"
    )
    assert runtime_settings["ml_runtime_pack_expected_signer_thumbprint"] == (
        "0123456789ABCDEF0123456789ABCDEF01234567"
    )
    assert runtime_settings["ml_runtime_pack_require_trusted_chain"] is False
    assert set(runtime_settings["components"]) == set(
        default_runtime_dependency_manifest().by_id()
    )


def test_dependency_cli_configure_persists_external_payload_path(tmp_path):
    config_dir = tmp_path / "config"
    state_path = tmp_path / "state.json"
    pack_path = tmp_path / "packs" / "ml.runtime"

    completed, payload = _run_dependency_cli(
        "configure",
        "--component",
        "ml.runtime",
        "--config-dir",
        str(config_dir),
        "--state-path",
        str(state_path),
        "--external-payload-path",
        str(pack_path),
        tmp_path=tmp_path,
    )

    assert completed.returncode == 0
    component = payload["snapshot"]["components"]["ml.runtime"]
    assert component["external_payload_path"] == str(pack_path)


def test_service_reports_downloaded_ml_pack_not_selected(tmp_path, monkeypatch):
    cache_dir = tmp_path / "downloads" / "ml_runtime"
    cache_dir.mkdir(parents=True)
    archive_path = cache_dir / "Screph-ML-Runtime-Pack-ml.runtime.zip"
    archive_path.write_bytes(b"pack")
    Path(f"{archive_path}.manifest.json").write_bytes(b"manifest")
    monkeypatch.setattr(
        "runtime.dependencies.external_pack_download.default_download_dir",
        lambda component_id: cache_dir,
    )
    service = RuntimeDependencyService(
        settings_manager=_FakeSettingsManager(
            {
                "runtime_dependencies.components": {
                    "ml.runtime": {
                        "selected_source": SOURCE_LOCAL,
                        "external_payload_path": "",
                    },
                },
            }
        ),
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
    )

    snapshot = service.load_snapshot()
    component = next(item for item in snapshot.components if item.id == "ml.runtime")

    assert component.external_payload_status == "downloaded_not_selected"
    assert component.downloaded_external_payload_path == str(archive_path.resolve())
    assert component.downloaded_external_payload_size_bytes == len(b"pack")
    assert component.downloaded_external_payload_count == 1
    assert component.to_dict()["external_payload_status"] == "downloaded_not_selected"


def test_service_reports_downloaded_ml_pack_as_active(tmp_path, monkeypatch):
    cache_dir = tmp_path / "downloads" / "ml_runtime"
    cache_dir.mkdir(parents=True)
    archive_path = cache_dir / "Screph-ML-Runtime-Pack-ml.runtime.zip"
    archive_path.write_bytes(b"pack")
    monkeypatch.setattr(
        "runtime.dependencies.external_pack_download.default_download_dir",
        lambda component_id: cache_dir,
    )
    service = RuntimeDependencyService(
        settings_manager=_FakeSettingsManager(
            {
                "runtime_dependencies.components": {
                    "ml.runtime": {
                        "selected_source": SOURCE_LOCAL,
                        "external_payload_path": str(archive_path),
                    },
                },
            }
        ),
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"),
    )

    snapshot = service.load_snapshot()
    component = next(item for item in snapshot.components if item.id == "ml.runtime")

    assert component.external_payload_status == "active_downloaded"
    assert component.downloaded_external_payload_path == str(archive_path.resolve())


def test_service_persists_ml_pack_download_canceled_state(tmp_path):
    state_store = RuntimeDependencyStateStore(tmp_path / "state.json")
    service = RuntimeDependencyService(
        settings_manager=_FakeSettingsManager({}),
        state_store=state_store,
    )

    snapshot = service.mark_component_external_payload_download_canceled(
        "ml.runtime",
        "user canceled download",
    )
    component = next(item for item in snapshot.components if item.id == "ml.runtime")
    persisted = next(
        item for item in state_store.load().components if item.id == "ml.runtime"
    )

    assert component.external_payload_status == "download_canceled"
    assert component.external_payload_error == "user canceled download"
    assert persisted.external_payload_status == "download_canceled"
    assert persisted.to_dict()["external_payload_status"] == "download_canceled"


def test_dependency_cli_configure_can_use_only_detected_globals(tmp_path):
    config_dir = tmp_path / "config"
    state_path = tmp_path / "state.json"

    completed, payload = _run_dependency_cli(
        "configure",
        "--component",
        "python.automation",
        "--config-dir",
        str(config_dir),
        "--state-path",
        str(state_path),
        "--use-detected-globals",
        tmp_path=tmp_path,
    )

    assert completed.returncode == 0
    component = payload["snapshot"]["components"]["python.automation"]
    assert component["global_status"] == "valid"
    assert component["selected_source"] == "custom"
    assert component["custom_path"] == component["detected_global_path"]
    assert "ml.runtime" in payload["snapshot"]["components"]


def test_codegen_dependency_settings_use_shared_manager_not_pip_or_winget():
    controller = Path(
        "ide_interaction/codegen/gui/settings_dependencies_controller.py"
    ).read_text(encoding="utf-8")
    ui = Path("ide_interaction/codegen/gui/ui_settings_tab.py").read_text(
        encoding="utf-8"
    )

    assert "RuntimeDependencyService" in controller
    assert "pip install" not in controller
    assert "winget" not in controller
    assert "shutil.which(\"python\")" not in controller
    assert "Runtime-зависимости" in ui


def test_main_dependency_tab_uses_shared_installer_core():
    tab = Path("gui/runtime_dependencies_tab.py").read_text(encoding="utf-8")

    assert "RuntimeDependencyInstaller" in tab
    assert "_install_local_dependencies" in tab
    assert "create_install_operation" in tab
    assert "QtJobController" in tab
    assert "resource=operation" in tab
    assert "Установить/починить локально" in tab
    assert "_remove_local_dependencies" in tab
    assert "Удалить локально" in tab
    assert "_show_runtime_dependency_diagnostics" in tab
    assert "effective_policy" in tab
    assert "last_snapshot" in tab
    assert "state_path" in tab
    assert "Диагностика" in tab
    assert "без отправки данных наружу" in tab
    assert "focus_component" in tab
    assert "set_component_package_enabled" in tab
    assert "set_component_external_payload_path" in tab
    assert "download_external_pack_archive" in tab
    assert "fetch_external_pack_publication_manifest" in tab
    assert "RuntimeExternalPackDownloadWorker" in tab
    assert "RuntimeExternalPackPublicationPreflightWorker" in tab
    assert "QThread" in tab
    assert "QApplication.processEvents" not in tab
    assert "cancellation_callback" in tab
    assert "SCREPH_ML_RUNTIME_PACK_URL" in tab
    assert "Скачать pack" in tab
    assert "Проверить публикацию" in tab
    assert "Открыть папку" in tab
    assert "Очистить скачанный pack" in tab
    assert "Использовать скачанный" in tab
    assert "_preflight_ml_pack_publication" in tab
    assert "publication.json проверен" in tab
    assert "Publication manifest URL" in tab
    assert "Archive URL" in tab
    assert "Required sidecars" in tab
    assert "Signature policy" in tab
    assert "_format_publication_sidecar_details" in tab
    assert "Estimated total disk usage" in tab
    assert "Скачанный pack не выбран" in tab
    assert "download_canceled" in tab
    assert "mark_component_external_payload_download_canceled" in tab
    assert "Последняя загрузка отменена" in tab
    assert "_use_downloaded_ml_pack" in tab
    assert "_can_use_downloaded_ml_pack" in tab
    assert "_component_estimated_install_size_bytes" in tab
    assert "_open_ml_pack_download_cache" in tab
    assert "_clear_downloaded_ml_pack" in tab
    assert "inspect_external_pack_download_cache" in tab
    assert "clear_external_pack_download_cache" in tab
    assert "latest_external_pack_archive_path" in tab
    assert "Политика подписи ML runtime pack неполная" in tab
    assert "_verify_external_payload" in tab
    assert "Проверить pack" in tab
    assert "manifest, lock, SHA-256 и SBOM" in tab
    assert "Offline pack" in tab
    assert 'self.tr("Пакеты зависимостей ML")' in tab


def test_vosk_dependency_settings_use_shared_runtime_manager():
    vosk_tab = Path(
        "voice_control/ui/settings_tabs/vosk_settings_tab.py"
    ).read_text(encoding="utf-8")
    settings_tab = Path("voice_control/ui/settings_tab.py").read_text(
        encoding="utf-8"
    )
    main_window = Path("gui/main_window.py").read_text(encoding="utf-8")

    assert "RuntimeDependencyService" in vosk_tab
    assert "runtime_dependencies_requested" in vosk_tab
    assert "voice.local" in vosk_tab
    assert "RuntimeDependencyServiceError" in vosk_tab
    assert "runtime_dependencies_requested" in settings_tab
    assert "open_runtime_dependencies_settings" in main_window


def test_cv_ocr_settings_use_shared_runtime_manager():
    cv_tab = Path("gui/cv_settings_tab.py").read_text(encoding="utf-8")
    main_window = Path("gui/main_window.py").read_text(encoding="utf-8")

    assert "RuntimeDependencyService" in cv_tab
    assert "ocr.runtime" in cv_tab
    assert "runtime_dependencies_requested" in cv_tab
    assert "executable_path_for_component" in cv_tab
    assert "open_runtime_dependencies_settings" in main_window
    assert "refresh_on_open" in main_window


def test_settings_and_cv_dependency_prompts_open_shared_manager_not_pip(monkeypatch):
    sources = {
        "vosk": Path("voice_control/ui/settings_tabs/vosk_settings_tab.py").read_text(
            encoding="utf-8"
        ),
        "punctuation": Path(
            "voice_control/ui/settings_tabs/vosk_settings/punctuation_group.py"
        ).read_text(encoding="utf-8"),
        "yolo_tab": Path("gui/yolo_models_tab.py").read_text(encoding="utf-8"),
        "sam_models_tab": Path("gui/cv_settings_tabs/models_tab.py").read_text(
            encoding="utf-8"
        ),
        "omniparser_tab": Path(
            "gui/cv_settings_tabs/omniparser_models_tab.py"
        ).read_text(encoding="utf-8"),
        "seg_yolo": Path("screen_selector/cv/methods/seg_yolo/method.py").read_text(
            encoding="utf-8"
        ),
        "text_ocr": Path("screen_selector/cv/methods/text_ocr/method.py").read_text(
            encoding="utf-8"
        ),
        "sam_base": Path("screen_selector/cv/methods/core/sam_base.py").read_text(
            encoding="utf-8"
        ),
        "omniparser_method": Path(
            "screen_selector/cv/methods/omniparser/method.py"
        ).read_text(encoding="utf-8"),
        "tray_app": Path("screen_selector/tray/app.py").read_text(encoding="utf-8"),
    }
    main_window = Path("gui/main_window.py").read_text(encoding="utf-8")

    for source in sources.values():
        assert "pip install" not in source
        assert "winget" not in source

    assert "def _request_runtime_dependencies_tab(self)" in sources["vosk"]
    assert 'self.runtime_dependencies_requested.emit("voice.local")' in sources["vosk"]
    assert "self.open_runtime_dependencies_button.clicked.connect(" in sources["vosk"]
    assert "self._request_runtime_dependencies_tab()" in sources["vosk"]
    assert "voice_settings.runtime_dependencies_requested.connect(" in main_window
    assert "self.open_runtime_dependencies_settings" in main_window
    assert "RuntimeDependencyService" in sources["yolo_tab"]
    assert "ml.runtime" in sources["yolo_tab"]
    assert "ml_runtime_open_button" in sources["yolo_tab"]
    assert "runtime_dependencies_requested = Signal(str)" in sources["yolo_tab"]
    assert "RuntimeDependencyService" in sources["sam_models_tab"]
    assert "ml.runtime" in sources["sam_models_tab"]
    assert "runtime_dependencies_requested = Signal(str)" in sources["sam_models_tab"]
    assert "RuntimeDependencyService" in sources["omniparser_tab"]
    assert "ml.runtime" in sources["omniparser_tab"]
    assert "runtime_dependencies_requested = Signal(str)" in sources["omniparser_tab"]
    cv_tab = Path("gui/cv_settings_tab.py").read_text(encoding="utf-8")
    assert "page.runtime_dependencies_requested.connect(self.runtime_dependencies_requested.emit)" in cv_tab
    assert "self.settings_subpage_created.emit(attr)" in cv_tab
    assert "self.yolo_models_tab.runtime_dependencies_requested.connect" in main_window
    from screen_selector.tray.menu import quick_action_labels
    from screen_selector.tray.routes import open_quick_route, route_availability

    opened = []
    tray = SimpleNamespace(
        route_status=route_availability(),
        show_runtime_dependencies_settings=lambda: opened.append("components"),
    )
    assert "components" in quick_action_labels()
    open_quick_route(tray, "components")
    assert opened == ["components"]
    assert "show_runtime_dependencies_settings" in sources["tray_app"]
    # The menu item opens the whole manager; a caller may ask for one component.
    from screen_selector.tray import app as tray_app

    requests = []
    window = SimpleNamespace(open_runtime_dependencies_settings=requests.append)
    monkeypatch.setattr(tray_app, "_show_and_activate_window", lambda _window: None)
    owner = SimpleNamespace(
        _cleanup_started=False, _shutdown_admitted=False, management_window=window
    )
    open_manager = tray_app.ScreenSelectorTrayApp.show_runtime_dependencies_settings
    open_manager(owner)
    open_manager(owner, "ml.runtime")
    assert requests == ["", "ml.runtime"]
    assert "open_runtime_dependency_settings_from_panel" in sources["seg_yolo"]
    assert "open_runtime_dependency_settings_from_panel" in sources["text_ocr"]
    assert "open_runtime_dependency_settings_from_panel" in sources["sam_base"]
    assert "open_runtime_dependency_settings_from_panel" in sources["omniparser_method"]
    assert "_is_omniparser_runtime_dependency_error" in sources["omniparser_method"]


def test_runtime_dependency_user_prompts_do_not_suggest_direct_pip_install():
    prompt_sources = [
        "voice_control/recognizers/vosk_recognizer.py",
        "voice_control/recognizers/vosk_streaming_recognizer.py",
        "screen_selector/selector/persistence/save_strategies.py",
        "screen_selector/cv/tools/export.py",
        "ide_interaction/window_commander/window_commander.py",
        "gui/search/data.py",
        "vision/sam/sam_inference.py",
        "vision/text_recognition.py",
        "vision/omniparser/download_worker.py",
        "vision/vision_modules/recognition/yolo_detector.py",
        "assets/agent_instructions/AGENT_INSTRUCTIONS.pyautogui.ru_RU.md",
        "automation_runtime/manager_gui/docs/automation_runtime_user_guide.md",
        "vision/cv_algorithms/OMNIPARSER.md",
        "vision/cv_algorithms/YOLO_SEGMENTATION.md",
    ]

    for source_path in prompt_sources:
        source = Path(source_path).read_text(encoding="utf-8")
        assert "pip install" not in source
        assert "winget" not in source


def test_codegen_final_code_launch_uses_script_runtime_not_shell_fallback(
    monkeypatch,
    tmp_path,
):
    script = tmp_path / "demo.py"
    script.write_text("print('ok')\n", encoding="utf-8")
    settings_manager = object()
    calls = {}

    class FakeRuntimeDependencyService:
        def __init__(self, *, settings_manager=None):
            calls["settings_manager"] = settings_manager

        def python_command_for_component(self, component_id):
            calls["component_id"] = component_id
            return [sys.executable]

    monkeypatch.setattr(
        "runtime.dependencies.RuntimeDependencyService",
        FakeRuntimeDependencyService,
    )

    from ide_interaction.codegen.runtime_launch import (
        build_python_final_code_launch_spec,
    )

    source = Path("ide_interaction/codegen/runtime_launch.py").read_text(
        encoding="utf-8"
    )
    assert "os.startfile" not in source
    assert '["python", str(path)]' not in source

    spec = build_python_final_code_launch_spec(
        script,
        settings_manager=settings_manager,
        environment_source={},
    )

    assert calls["settings_manager"] is settings_manager
    assert calls["component_id"] == "script.runtime"
    assert spec.executable == str(Path(sys.executable).resolve())
    assert spec.argv[-5:-3] == ("-u", "-c")
    assert spec.argv[-2:] == (str(script), spec.subject.subject_revision)
    assert spec.cwd == str(script.parent)
