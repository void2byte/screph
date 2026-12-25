"""Local runtime dependency installation actions."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import threading
import uuid
import zipfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from pathlib import PurePosixPath, PureWindowsPath
from typing import Mapping, Sequence

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

from utils.app_paths import (
    get_project_root,
    get_resource_file,
    get_runtime_data_dir,
    get_runtime_file,
)
from utils.runtime_detection import is_packaged_runtime
from screph_process import platform_support
from runtime.pack_metadata import ARCHIVE_FORMAT, PACK_FORMAT, read_archive_pack_manifest, read_pack_document, read_pack_document_bytes, read_pack_target, target_path_segment
from runtime.pack_target import InterpreterObservation, NativePackTarget, PackTargetError, validate_interpreter_target

from .artifacts import (
    RuntimeArtifactRequirement,
    RuntimeArtifactSpec,
    artifact_requirements_for_component,
)
from .assets import RuntimeManagedAssetSpec
from .hash_locks import (
    hash_lock_pins_from_file,
    hash_lock_pins_from_text,
    iter_logical_requirement_lines,
    validate_hash_lock_file,
    validate_hash_lock_text,
)
from .install_log import RuntimeDependencyInstallLog
from .manifest import (
    SOURCE_LOCAL,
    DependencyComponent,
    RuntimeDependencyManifest,
    default_runtime_dependency_manifest,
)
from .install_operation import RuntimeDependencyInstallOperation
from .install_process import InstallProcessError
from .install_destination import ManagedPythonInstallDestination
from .install_locks import SourceHashLock, InstallHashLockSnapshot
from .native_evidence import read_native_audit_archive, read_native_audit_report, verify_native_audit_binding
from .pack_wheels import ComputeBuildObservation, validate_wheel_collection
from .wheel_closure import validate_wheel_dependency_closure
from .state_store import RuntimeDependencyComponentState, RuntimeDependencySnapshot


_RUNTIME_PYTHON_DEV_DIRECTORY_NAMES = frozenset(
    {
        "__pycache__",
        "test",
        "tests",
        "_tests",
        "guardrail_benchmarks",
    }
)
_RUNTIME_PYTHON_DEV_DIRECTORY_PATHS = (
    ("googleapiclient", "discovery_cache", "documents"),
)
_RUNTIME_PYTHON_CACHE_SUFFIXES = frozenset({".pyc", ".pyo"})
_EXTERNAL_PAYLOAD_CACHE_KEY_LENGTH = 16
_ML_WORKER_RUNTIME_PROBES = (
    (
        "training_experiments.classification_worker",
        "screph.classification-runtime-probe.v1",
        "mobilenet_v3_small",
    ),
    (
        "training_experiments.detection_worker",
        "screph.detection-runtime-probe.v1",
        "fasterrcnn_mobilenet_v3_large_320_fpn",
    ),
    (
        "training_experiments.segmentation_worker",
        "screph.segmentation-runtime-probe.v1",
        "maskrcnn_resnet50_fpn",
    ),
    (
        "training_experiments.ultralytics_detection_worker",
        "screph.ultralytics-detection-runtime-probe.v1",
        "yolo11n",
    ),
    (
        "training_experiments.ultralytics_segmentation_worker",
        "screph.ultralytics-segmentation-runtime-probe.v1",
        "yolo11n-seg",
    ),
)
_ML_WORKER_CPU_SMOKE = (
    "training_experiments.classification_worker",
    "screph.classification-base-preparation.v1",
    "mobilenet_v3_small",
)


class RuntimeDependencyInstallError(RuntimeError):
    pass


@dataclass(frozen=True)
class RuntimeDependencyInstallTarget:
    component_id: str
    title: str
    status: str
    requirement: RuntimeArtifactRequirement
    target_path: str = ""
    install_group: str = ""
    enabled_package_ids: tuple[str, ...] = ()
    package_overrides: dict[str, dict[str, object]] = field(default_factory=dict)
    external_payload_path: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "component_id": self.component_id,
            "title": self.title,
            "status": self.status,
            "target_path": self.target_path,
            "install_group": self.install_group,
            "enabled_package_ids": list(self.enabled_package_ids),
            "package_overrides": self.package_overrides,
            "external_payload_path": self.external_payload_path,
            "requirement": self.requirement.to_dict(),
        }


@dataclass(frozen=True)
class RuntimeDependencyInstallResult:
    ok: bool
    code: str
    message: str
    log_path: str
    targets: tuple[RuntimeDependencyInstallTarget, ...] = field(default_factory=tuple)
    errors: tuple[dict[str, object], ...] = field(default_factory=tuple)
    refreshed_snapshot: RuntimeDependencySnapshot | None = None

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "ok": self.ok,
            "code": self.code,
            "message": self.message,
            "log_path": self.log_path,
            "targets": [target.to_dict() for target in self.targets],
            "errors": list(self.errors),
        }
        if self.refreshed_snapshot is not None:
            payload["snapshot"] = self.refreshed_snapshot.to_dict()
        return payload


@dataclass(frozen=True)
class _LockRequirementLine:
    name: str
    version: str
    line_number: int
    text: str


class RuntimeDependencyInstaller:
    def __init__(
        self,
        *,
        manifest: RuntimeDependencyManifest | None = None,
        log: RuntimeDependencyInstallLog | None = None,
    ) -> None:
        self.manifest = manifest or default_runtime_dependency_manifest()
        self.log = log or RuntimeDependencyInstallLog()
        self._operation = None
        self._operation_admission = threading.Lock()
        self._compute_bindings: dict[str, tuple[ComputeBuildObservation, Version | None]] = {}

    def build_targets(
        self,
        snapshot: RuntimeDependencySnapshot,
        *,
        include_valid: bool = False,
    ) -> tuple[RuntimeDependencyInstallTarget, ...]:
        known_components = self.manifest.by_id()
        targets: list[RuntimeDependencyInstallTarget] = []
        for state in snapshot.components:
            if (
                not state.enabled
                or state.selected_source != SOURCE_LOCAL
                or (state.status == "valid" and not include_valid)
            ):
                continue
            component = known_components.get(state.id)
            if component is None:
                raise RuntimeDependencyInstallError(
                    f"Unknown runtime dependency component in snapshot: {state.id}"
                )
            self._require_managed_install_platform(component)
            enabled_package_ids = self._enabled_package_ids_for_state(component, state)
            if component.packages and not enabled_package_ids:
                continue
            targets.append(
                RuntimeDependencyInstallTarget(
                    component_id=state.id,
                    title=state.title,
                    status=state.status,
                    requirement=artifact_requirements_for_component(component),
                    target_path=state.path,
                    install_group=self._install_group_for_state(state),
                    enabled_package_ids=enabled_package_ids,
                    package_overrides={
                        str(key): dict(value)
                        for key, value in state.package_overrides.items()
                    },
                    external_payload_path=state.external_payload_path,
                )
            )
        return tuple(targets)

    def build_remove_targets(
        self,
        snapshot: RuntimeDependencySnapshot,
        *,
        selected_component_ids: Sequence[str],
    ) -> tuple[RuntimeDependencyInstallTarget, ...]:
        selected_ids = {
            str(component_id).strip()
            for component_id in selected_component_ids
            if str(component_id).strip()
        }
        if not selected_ids:
            return ()
        known_components = self.manifest.by_id()
        targets: list[RuntimeDependencyInstallTarget] = []
        for state in snapshot.components:
            if state.id not in selected_ids:
                continue
            component = known_components.get(state.id)
            if component is None:
                raise RuntimeDependencyInstallError(
                    f"Unknown runtime dependency component in snapshot: {state.id}"
                )
            local_path = self._local_path_for_state(component, state)
            targets.append(
                RuntimeDependencyInstallTarget(
                    component_id=state.id,
                    title=state.title,
                    status=state.local_status,
                    requirement=artifact_requirements_for_component(component),
                    target_path=str(local_path),
                    install_group=self._install_group_for_path(local_path),
                    enabled_package_ids=self._enabled_package_ids_for_state(
                        component,
                        state,
                    ),
                    package_overrides={
                        str(key): dict(value)
                        for key, value in state.package_overrides.items()
                    },
                    external_payload_path=state.external_payload_path,
                )
            )
        return tuple(targets)

    def _enabled_package_ids_for_state(
        self,
        component: DependencyComponent,
        state: RuntimeDependencyComponentState,
    ) -> tuple[str, ...]:
        if not component.packages:
            return ()
        enabled: list[str] = []
        for package in component.packages:
            policy = state.package_overrides.get(package.id, {})
            if bool(policy.get("enabled", package.default_checked)):
                enabled.append(package.id)
        return tuple(enabled)

    def _install_group_for_state(
        self,
        state: RuntimeDependencyComponentState,
    ) -> str:
        path_value = state.local_path or state.path
        return self._install_group_for_path(Path(path_value))

    def _install_group_for_path(self, path: Path) -> str:
        if not path:
            return ""
        path_text = os.fspath(path)
        if not path_text:
            return ""
        parts = path.parts
        if path.name == "python.exe" and "runtimes" in parts:
            return "python.automation"
        if "venvs" in parts:
            index = parts.index("venvs")
            if index + 1 < len(parts):
                return f"venv:{parts[index + 1]}"
        if path_text:
            return f"path:{path.parent}"
        return ""

    def _local_path_for_state(
        self,
        component: DependencyComponent,
        state: RuntimeDependencyComponentState,
    ) -> Path:
        raw_local_path = str(state.local_path or "").strip()
        if raw_local_path:
            return Path(raw_local_path).expanduser()
        if component.local_path_parts:
            return get_runtime_file(*component.local_path_parts)
        if state.selected_source == SOURCE_LOCAL and state.path:
            return Path(state.path).expanduser()
        return get_runtime_file("deps", component.id.replace(".", "_"))

    def install_targets(
        self,
        targets: Sequence[RuntimeDependencyInstallTarget],
        *,
        component_states: Mapping[str, RuntimeDependencyComponentState],
    ) -> RuntimeDependencyInstallResult:
        operation = self.create_install_operation(targets, component_states=component_states)
        outcome = operation.run()
        if outcome.cleanup_complete is not True:
            # The raised exception retains the original operation for callers
            # that explicitly retry; this is not a terminal install receipt.
            error = InstallProcessError("install_cleanup_pending")
            error.operation = operation
            raise error
        return outcome.result

    def create_install_operation(self, targets, *, component_states):
        return RuntimeDependencyInstallOperation(self, targets, component_states)

    def _operation_failure(self, targets, error):
        code = getattr(error, "primary_error_code", None) or self._error_code_for_exception(error)
        if code == "install_cleanup_pending":
            code = "install_interrupted"
        return RuntimeDependencyInstallResult(
            ok=False, code=code, message=str(error), log_path=str(self.log.path),
            targets=tuple(targets), errors=({"component_id": "", "code": code, "message": str(error)},))

    def _install_targets_owned(self, targets, *, component_states):
        ordered_targets = self._ordered_targets(targets)
        mutable_states = dict(component_states)
        runtime_root = get_runtime_data_dir()
        # Reject the entire plan before payload preflight can extract a cache.
        # Independent validate_target_payloads remains a cache inspection API.
        for target in ordered_targets:
            if target.requirement.wheelhouse_path_parts:
                component = self.manifest.component(target.component_id)
                self._operation.python_destinations[target.component_id] = ManagedPythonInstallDestination.admit(
                    runtime_root=runtime_root, target_path=target.target_path,
                    state=mutable_states[target.component_id],
                    default_local_path=get_runtime_file(*component.local_path_parts))
        if ordered_targets:
            self._operation.acquire_destination(runtime_root, current_root=get_runtime_data_dir)
            for destination in self._operation.python_destinations.values():
                destination.revalidate()
        self.log.write("Starting Screph runtime dependency install")
        self.log.write(f"Targets: {[target.component_id for target in ordered_targets]}")
        self._operation.revalidate_destination()
        # Only this retained, admitted owner may acquire optional payload bytes.
        # Previews/status never call acquisition; corrupt inputs still fail the
        # ordinary preflight instead of being replaced by a network fallback.
        from .pinned_acquisition import (
            acquire_target_payload, acquisition_preview_issues, supports_acquisition,
        )
        acquired_targets = []
        for target in ordered_targets:
            if supports_acquisition(target.component_id):
                issues = self.validate_target_payloads((target,))
                if issues and not acquisition_preview_issues(target, issues):
                    self.log.write(f"[{target.component_id}] acquiring pinned optional payload")
                    target = acquire_target_payload(target, operation=self._operation)
            acquired_targets.append(target)
        ordered_targets = tuple(acquired_targets)
        payload_issues = self.validate_target_payloads(ordered_targets)
        if payload_issues:
            for issue in payload_issues:
                self.log.write(
                    f"PAYLOAD ERROR {issue.get('component_id')}: "
                    f"{issue.get('code')}: {issue.get('message')}"
                )
            return RuntimeDependencyInstallResult(
                ok=False,
                code=str(payload_issues[0]["code"]),
                message=(
                    "Runtime dependency installation payload is not ready. "
                    "See log_path for the full operation log."
                ),
                log_path=str(self.log.path),
                targets=ordered_targets,
                errors=tuple(payload_issues),
            )
        errors: list[dict[str, object]] = []
        for target in ordered_targets:
            try:
                self._operation.revalidate_destination()
                self._install_target(target, component_states=mutable_states)
                self._operation.checkpoint()
                self._smoke_test_target(target, component_states=mutable_states)
                self._operation.checkpoint()
                self._mark_target_installed(target, component_states=mutable_states)
            except Exception as exc:
                if getattr(exc, "code", None) == "install_cleanup_pending":
                    raise
                error = {
                    "component_id": target.component_id,
                    "code": self._error_code_for_exception(exc),
                    "message": str(exc),
                }
                errors.append(error)
                self.log.write(
                    f"ERROR {target.component_id}: {type(exc).__name__}: {exc}"
                )
                if getattr(exc, "code", None) == "install_cancelled":
                    break

        if errors:
            return RuntimeDependencyInstallResult(
                ok=False,
                code=str(errors[0]["code"]),
                message=(
                    "Runtime dependency installation failed. See log_path for "
                    "the full operation log."
                ),
                log_path=str(self.log.path),
                targets=ordered_targets,
                errors=tuple(errors),
                refreshed_snapshot=RuntimeDependencySnapshot(components=tuple(mutable_states.values())),
            )
        return RuntimeDependencyInstallResult(
            ok=True,
            code="installed",
            message="Runtime dependency installation completed.",
            log_path=str(self.log.path),
            targets=ordered_targets,
            refreshed_snapshot=RuntimeDependencySnapshot(components=tuple(mutable_states.values())),
        )

    def validate_remove_targets(
        self,
        targets: Sequence[RuntimeDependencyInstallTarget],
        *,
        snapshot: RuntimeDependencySnapshot,
    ) -> tuple[dict[str, object], ...]:
        issues: list[dict[str, object]] = []
        target_ids = {target.component_id for target in targets}
        known_components = self.manifest.by_id()
        grouped_targets: dict[str, list[RuntimeDependencyInstallTarget]] = {}
        for target in targets:
            group = target.install_group or target.component_id
            grouped_targets.setdefault(group, []).append(target)

        for group, group_targets in grouped_targets.items():
            if not group.startswith("venv:"):
                continue
            active_members: list[str] = []
            for state in snapshot.components:
                component = known_components.get(state.id)
                if component is None:
                    continue
                state_local_path = self._local_path_for_state(component, state)
                if self._install_group_for_path(state_local_path) != group:
                    continue
                if state.local_status != "valid":
                    continue
                active_members.append(state.id)
            missing_members = sorted(
                component_id
                for component_id in active_members
                if component_id not in target_ids
            )
            if missing_members:
                issues.append(
                    {
                        "component_id": group,
                        "code": "local_remove_shared_group_requires_all_components",
                        "message": (
                            f"Shared local install group {group} cannot be "
                            "removed partially. Also select: "
                            + ", ".join(missing_members)
                        ),
                    }
                )

        for target in targets:
            try:
                paths = self._remove_paths_for_target(target)
                if not paths:
                    raise RuntimeDependencyInstallError(
                        f"No local removable paths are configured for "
                        f"{target.component_id}"
                    )
            except Exception as exc:
                issues.append(
                    {
                        "component_id": target.component_id,
                        "code": self._error_code_for_exception(exc),
                        "message": str(exc),
                    }
                )
        return tuple(issues)

    def remove_targets(
        self,
        targets: Sequence[RuntimeDependencyInstallTarget],
        *,
        snapshot: RuntimeDependencySnapshot,
    ) -> RuntimeDependencyInstallResult:
        operation = self.create_remove_operation(targets, snapshot=snapshot)
        outcome = operation.run()
        if outcome.cleanup_complete is not True:
            error = InstallProcessError("install_cleanup_pending")
            error.operation = operation
            raise error
        return outcome.result

    def create_remove_operation(self, targets, *, snapshot):
        return RuntimeDependencyInstallOperation(
            self, targets, {state.id: state for state in snapshot.components},
            action="remove", snapshot=snapshot)

    def _remove_targets_owned(self, targets, *, snapshot):
        ordered_targets = self._ordered_targets(targets)
        remove_issues = self.validate_remove_targets(
            ordered_targets,
            snapshot=snapshot,
        )
        if remove_issues:
            for issue in remove_issues:
                self.log.write(
                    f"REMOVE ERROR {issue.get('component_id')}: "
                    f"{issue.get('code')}: {issue.get('message')}"
                )
            return RuntimeDependencyInstallResult(
                ok=False,
                code=str(remove_issues[0]["code"]),
                message=(
                    "Runtime dependency removal is blocked. See log_path for "
                    "the full operation log."
                ),
                log_path=str(self.log.path),
                targets=ordered_targets,
                errors=tuple(remove_issues),
            )

        if ordered_targets:
            self._operation.acquire_destination(get_runtime_data_dir(), current_root=get_runtime_data_dir)
        self.log.write("Starting Screph runtime dependency remove")
        self.log.write(f"Targets: {[target.component_id for target in ordered_targets]}")

        errors: list[dict[str, object]] = []
        removed_roots: list[Path] = []
        for target in ordered_targets:
            try:
                self._operation.revalidate_destination()
                if target.component_id == "codex.runtime":
                    from llm.core.chatgpt import release_idle_chatgpt_runtimes
                    from .codex import remove
                    release_idle_chatgpt_runtimes()
                    self._operation.revalidate_destination()
                    remove()
                    continue
                for path in self._remove_paths_for_target(target):
                    if self._path_is_inside_any(path, removed_roots):
                        continue
                    self._assert_runtime_owned_path(path)
                    if not path.exists():
                        self.log.write(
                            f"[{target.component_id}] remove skipped missing {path}"
                        )
                        continue
                    self.log.write(f"[{target.component_id}] removing {path}")
                    self._operation.revalidate_destination()
                    self._remove_path(path)
                    removed_roots.append(path.resolve(strict=False))
                    self._operation.checkpoint()
            except Exception as exc:
                error = {
                    "component_id": target.component_id,
                    "code": self._error_code_for_exception(exc),
                    "message": str(exc),
                }
                errors.append(error)
                self.log.write(
                    f"ERROR {target.component_id}: {type(exc).__name__}: {exc}"
                )
                if getattr(exc, "code", None) == "install_cancelled":
                    break

        if errors:
            return RuntimeDependencyInstallResult(
                ok=False,
                code=str(errors[0]["code"]),
                message=(
                    "Runtime dependency removal failed. See log_path for "
                    "the full operation log."
                ),
                log_path=str(self.log.path),
                targets=ordered_targets,
                errors=tuple(errors),
            )
        return RuntimeDependencyInstallResult(
            ok=True,
            code="removed",
            message="Runtime dependency removal completed.",
            log_path=str(self.log.path),
            targets=ordered_targets,
        )

    def _ordered_targets(
        self,
        targets: Sequence[RuntimeDependencyInstallTarget],
    ) -> tuple[RuntimeDependencyInstallTarget, ...]:
        return tuple(
            sorted(
                targets,
                key=lambda target: 0
                if target.component_id == "python.automation"
                else 1,
            )
        )

    def validate_target_payloads(
        self,
        targets: Sequence[RuntimeDependencyInstallTarget],
    ) -> tuple[dict[str, object], ...]:
        issues: list[dict[str, object]] = []
        for target in targets:
            issues.extend(self._target_payload_issues(target))
        issues.extend(self._validate_install_group_lock_conflicts(targets))
        return tuple(issues)

    def _target_payload_issues(
        self,
        target: RuntimeDependencyInstallTarget,
    ) -> tuple[dict[str, object], ...]:
        component = self.manifest.by_id().get(target.component_id)
        if component is None:
            return ({
                "component_id": target.component_id,
                "code": "local_component_unknown",
                "message": f"Unknown runtime dependency component: {target.component_id}",
            },)
        if platform_support.current_platform() not in component.managed_platforms:
            return ({
                "component_id": target.component_id,
                "code": "local_platform_unsupported",
                "message": self._unsupported_platform_message(component),
            },)
        if target.component_id == "codex.runtime":
            # This pinned upstream artifact is downloaded on explicit installation.
            return ()
        issues: list[dict[str, object]] = []
        checks: list[tuple[str, object]] = []
        if target.component_id == "python.automation":
            checks.append(("artifact", self._single_artifact(target)))
        if target.requirement.wheelhouse_path_parts:
            checks.append(("wheelhouse", target))
        for managed_asset in target.requirement.managed_assets:
            checks.append(("managed_asset", managed_asset))

        if not checks:
            exc = RuntimeDependencyInstallError(
                f"No local installer is configured for {target.component_id}"
            )
            return (
                {
                    "component_id": target.component_id,
                    "code": self._error_code_for_exception(exc),
                    "message": str(exc),
                },
            )

        for check_kind, subject in checks:
            try:
                if check_kind == "artifact":
                    verify_artifact(subject)  # type: ignore[arg-type]
                elif check_kind == "wheelhouse":
                    wheelhouse, lockfile = self._python_package_payload_paths(
                        subject,  # type: ignore[arg-type]
                    )
                    validate_wheel_collection(tuple(sorted(wheelhouse.glob("*.whl"))), self._required_pack_target(target))
                    filtered_text = self._filtered_lock_text_for_target(
                        subject,  # type: ignore[arg-type]
                        wheelhouse=wheelhouse,
                        lockfile=lockfile,
                    )
                    self._validate_filtered_lock_text(
                        subject,  # type: ignore[arg-type]
                        filtered_text,
                    )
                elif check_kind == "managed_asset":
                    self._verify_managed_asset_payload(subject)  # type: ignore[arg-type]
            except Exception as exc:
                issues.append(
                    {
                        "component_id": target.component_id,
                        "code": self._error_code_for_exception(exc),
                        "message": str(exc),
                    }
                )
        return tuple(issues)

    def install_group_summary(
        self,
        targets: Sequence[RuntimeDependencyInstallTarget],
    ) -> tuple[dict[str, object], ...]:
        grouped: dict[str, list[RuntimeDependencyInstallTarget]] = {}
        for target in targets:
            group = target.install_group or target.component_id
            grouped.setdefault(group, []).append(target)
        return tuple(
            {
                "group": group,
                "component_ids": [target.component_id for target in grouped_targets],
                "target_paths": sorted(
                    {
                        target.target_path
                        for target in grouped_targets
                        if target.target_path
                    }
                ),
            }
            for group, grouped_targets in grouped.items()
        )

    def _validate_install_group_lock_conflicts(
        self,
        targets: Sequence[RuntimeDependencyInstallTarget],
    ) -> tuple[dict[str, object], ...]:
        issues: list[dict[str, object]] = []
        grouped: dict[str, list[RuntimeDependencyInstallTarget]] = {}
        for target in targets:
            if not target.requirement.lockfile_path_parts:
                continue
            grouped.setdefault(
                target.install_group or target.component_id,
                [],
            ).append(target)

        for group, grouped_targets in grouped.items():
            package_versions: dict[str, dict[str, list[str]]] = {}
            for target in grouped_targets:
                try:
                    pins = self._hash_lock_pins_for_target(target)
                except Exception:
                    continue
                for pin in pins:
                    versions = package_versions.setdefault(pin.name, {})
                    versions.setdefault(pin.version, []).append(target.component_id)
            for package_name, versions in package_versions.items():
                if len(versions) <= 1:
                    continue
                details = "; ".join(
                    f"{version}: {', '.join(component_ids)}"
                    for version, component_ids in sorted(versions.items())
                )
                issues.append(
                    {
                        "component_id": group,
                        "code": "local_lockfile_conflict",
                        "message": (
                            f"Install group {group} has conflicting pins for "
                            f"{package_name}: {details}"
                        ),
                    }
                )
        return tuple(issues)

    def _install_target(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        component_states: Mapping[str, RuntimeDependencyComponentState],
    ) -> None:
        component_id = target.component_id
        component = self.manifest.by_id().get(component_id)
        if component is None:
            raise RuntimeDependencyInstallError(
                f"Unknown runtime dependency component: {component_id}"
            )
        self._require_managed_install_platform(component)
        if component_id == "codex.runtime":
            from llm.core.chatgpt import release_idle_chatgpt_runtimes
            from .codex import install
            release_idle_chatgpt_runtimes()
            self._operation.revalidate_destination()
            install()
            return
        if component_id == "python.automation":
            self._install_python_runtime(target, component_states[component_id])
            return
        installed_anything = False
        if target.requirement.wheelhouse_path_parts:
            self._install_python_packages(target, component_states)
            installed_anything = True
        if target.requirement.managed_assets:
            self._install_managed_assets(target)
            installed_anything = True
        if installed_anything:
            return
        raise RuntimeDependencyInstallError(
            f"No local installer is configured for {component_id}"
        )

    def _unsupported_platform_message(self, component: DependencyComponent) -> str:
        return (
            f"Managed installation for {component.id} is unavailable on "
            f"{platform_support.current_platform()}"
        )

    def _require_managed_install_platform(self, component: DependencyComponent) -> None:
        if platform_support.current_platform() not in component.managed_platforms:
            raise RuntimeDependencyInstallError(
                self._unsupported_platform_message(component)
            )

    def _smoke_test_target(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        component_states: Mapping[str, RuntimeDependencyComponentState],
    ) -> None:
        if target.component_id == "codex.runtime":
            from .codex import managed_executable, probe
            probe(managed_executable())
            return
        component = self.manifest.by_id().get(target.component_id)
        if component is None:
            raise RuntimeDependencyInstallError(
                f"Unknown runtime dependency component for smoke test: "
                f"{target.component_id}"
            )

        if target.component_id == "python.automation":
            state = component_states.get(target.component_id)
            if state is None:
                raise RuntimeDependencyInstallError(
                    "Python runtime state is missing for post-install smoke test."
                )
            self._smoke_test_python_environment(
                target,
                command=(str(Path(state.local_path or state.path)),),
                required_imports=(),
            )

        if target.requirement.wheelhouse_path_parts:
            state = component_states.get(target.component_id)
            if state is None:
                raise RuntimeDependencyInstallError(
                    f"Runtime dependency state is missing for post-install "
                    f"smoke test: {target.component_id}"
                )
            self._smoke_test_python_environment(
                target,
                command=(str(Path(state.local_path or state.path)),),
                required_imports=self._required_imports_for_target(
                    component,
                    target,
                ),
            )
            self._smoke_test_installed_build(
                target, python_exe=Path(state.local_path or state.path))
            if target.component_id == "ml.runtime" and {
                "torch",
                "torchvision",
            }.issubset(set(target.enabled_package_ids)):
                self._smoke_test_ml_worker_commands(
                    target,
                    python_exe=Path(state.local_path or state.path),
                )

        if component.probe_kind == "executable":
            executable_path = Path(target.target_path).expanduser()
            self._run([str(executable_path), *component.probe_args],
                      component_id=target.component_id, timeout=30)

        self._smoke_test_managed_assets(target)

    def _smoke_test_installed_build(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        python_exe: Path,
    ) -> None:
        binding = self._compute_bindings.get(target.component_id)
        if binding is None:
            return
        build, vision_version = binding
        vision_import = "import torchvision\n" if vision_version is not None else ""
        vision_value = "str(torchvision.__version__)" if vision_version is not None else "None"
        script = (
            "import json, torch\n"
            f"{vision_import}"
            "payload = {\n"
            "  'format': 'screph.installed-compute-build.v2',\n"
            "  'torch_version': str(torch.__version__),\n"
            f"  'torchvision_version': {vision_value},\n"
            "  'cuda_version': torch.version.cuda,\n"
            "  'hip': getattr(torch.version, 'hip', None),\n"
            "  'xpu': getattr(torch.version, 'xpu', None),\n"
            "}\n"
            "print(json.dumps(payload, allow_nan=False, separators=(',', ':')))\n"
        )
        result = self._run(
            [str(python_exe), "-I", "-c", script],
            component_id=target.component_id, timeout=60, max_stdout_bytes=32768)
        try:
            payload = read_pack_document_bytes(result.stdout)
            fields = {"format", "torch_version", "torchvision_version", "cuda_version", "hip", "xpu"}
            if (set(payload) != fields
                    or payload["format"] != "screph.installed-compute-build.v2"
                    or type(payload["torch_version"]) is not str
                    or Version(payload["torch_version"]) != build.version
                    or (vision_version is None and payload["torchvision_version"] is not None)
                    or (vision_version is not None and (type(payload["torchvision_version"]) is not str
                        or Version(payload["torchvision_version"]) != vision_version))):
                raise ValueError("Installed compute versions do not match admitted wheels")
            expected_cuda = None if build.cuda is None else ".".join(str(part) for part in build.cuda)
            if (payload["cuda_version"] != expected_cuda
                    or payload["hip"] != build.hip or payload["xpu"] != build.xpu):
                raise ValueError("Installed compute build does not match admitted wheels")
        except (ValueError, TypeError, AttributeError) as error:
            raise InstallProcessError("installed_compute_build_mismatch") from error

    def _smoke_test_ml_worker_commands(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        python_exe: Path,
    ) -> None:
        smoke_root = get_runtime_file("runtime", "dependencies", "worker_smoke")
        self._assert_runtime_owned_path(smoke_root)
        smoke_root.mkdir(parents=True, exist_ok=True)
        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment["PYTHONUNBUFFERED"] = "1"
        working_directory = Path(tempfile.mkdtemp(prefix="ml-workers-", dir=smoke_root))
        self._operation.retain_path(working_directory)
        try:
            for index, (module, spec_format, architecture) in enumerate(
                _ML_WORKER_RUNTIME_PROBES
            ):
                spec_path = working_directory / f"probe-{index}.json"
                spec_path.write_text(
                    json.dumps(
                        {
                            "format": spec_format,
                            "architecture": architecture,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    encoding="utf-8",
                )
                self._run(
                    [
                        str(python_exe),
                        "-m",
                        module,
                        "--spec",
                        str(spec_path),
                    ],
                    component_id=target.component_id,
                    cwd=working_directory,
                    environment=environment,
                )

            module, spec_format, architecture = _ML_WORKER_CPU_SMOKE
            output_directory = working_directory / "cpu-base-preparation"
            output_directory.mkdir()
            spec_path = working_directory / "cpu-base-preparation.json"
            spec_path.write_text(
                json.dumps(
                    {
                        "format": spec_format,
                        "output_dir": str(output_directory),
                        "architecture": architecture,
                        "pretrained": False,
                        "class_count": 2,
                        "image_size": 64,
                        "seed": 7,
                        "requested_device": "cpu",
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                encoding="utf-8",
            )
            self._run(
                [
                    str(python_exe),
                    "-m",
                    module,
                    "--spec",
                    str(spec_path),
                ],
                component_id=target.component_id,
                cwd=working_directory,
                environment=environment,
            )
            checkpoint_path = output_directory / "base-model.pt"
            if not checkpoint_path.is_file() or checkpoint_path.stat().st_size <= 0:
                raise RuntimeDependencyInstallError(
                    f"Post-install smoke failed for {target.component_id}: "
                    "classification CPU base preparation did not create a checkpoint"
                )
            self.log.write(
                f"[{target.component_id}] classification CPU smoke checkpoint: "
                f"{checkpoint_path.stat().st_size} bytes"
            )

        finally:
            self._operation.release_path(working_directory)

    def _smoke_test_python_environment(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        command: Sequence[str],
        required_imports: Sequence[str],
    ) -> None:
        # Actual import smoke uses the same retained owner as venv/pip.
        script = "import importlib\nfor name in " + repr(tuple(required_imports)) + ":\n    importlib.import_module(name)\n"
        self._run([*command, "-I", "-c", script], component_id=target.component_id, timeout=300)

    def _required_imports_for_target(
        self,
        component: DependencyComponent,
        target: RuntimeDependencyInstallTarget,
    ) -> tuple[str, ...]:
        if not component.packages:
            return component.required_imports
        enabled_package_ids = set(target.enabled_package_ids)
        imports: list[str] = list(component.required_imports)
        for package in component.packages:
            if package.id not in enabled_package_ids:
                continue
            imports.extend(package.import_names)
        return tuple(imports)

    def _smoke_test_managed_assets(
        self,
        target: RuntimeDependencyInstallTarget,
    ) -> None:
        for spec in target.requirement.managed_assets:
            installed_path = spec.resolve_target()
            if spec.kind == "file":
                if not installed_path.is_file():
                    raise RuntimeDependencyInstallError(
                        f"Post-install smoke failed for {target.component_id}: "
                        f"managed asset file is missing for {spec.id}: "
                        f"{installed_path}"
                    )
                continue
            if not installed_path.exists():
                raise RuntimeDependencyInstallError(
                    f"Post-install smoke failed for {target.component_id}: "
                    f"managed asset target is missing for {spec.id}: "
                    f"{installed_path}"
                )
            self._require_managed_asset_files(spec, installed_path)

    def _remove_paths_for_target(
        self,
        target: RuntimeDependencyInstallTarget,
    ) -> tuple[Path, ...]:
        if target.component_id == "codex.runtime":
            from .codex import runtime_root
            return self._dedupe_removal_paths((runtime_root(),))
        paths: list[Path] = []
        target_path = Path(target.target_path).expanduser()
        if target.component_id == "python.automation":
            if target_path.name.lower() == "python.exe":
                paths.append(target_path.parent)
            else:
                paths.append(target_path)
        elif target.requirement.wheelhouse_path_parts:
            paths.append(self._venv_root_for_python(target_path))
        for managed_asset in target.requirement.managed_assets:
            paths.append(managed_asset.resolve_target())
        if target.requirement.external_payload_required:
            paths.append(
                get_runtime_file(
                    "runtime",
                    "dependencies",
                    "external_packs",
                    target.component_id,
                )
            )
        return self._dedupe_removal_paths(paths)

    def _venv_root_for_python(self, python_path: Path) -> Path:
        parts = python_path.parts
        if "venvs" in parts:
            index = parts.index("venvs")
            if index + 1 < len(parts):
                return Path(*parts[: index + 2])
        if python_path.name.lower() == "python.exe":
            try:
                return python_path.parents[1]
            except IndexError as exc:
                raise RuntimeDependencyInstallError(
                    f"Cannot resolve venv root for Python path: {python_path}"
                ) from exc
        return python_path

    def _dedupe_removal_paths(self, paths: Sequence[Path]) -> tuple[Path, ...]:
        deduped: list[Path] = []
        for path in paths:
            resolved = path.resolve(strict=False)
            self._assert_runtime_owned_path(resolved)
            skip = False
            for index, existing in enumerate(tuple(deduped)):
                existing_resolved = existing.resolve(strict=False)
                if self._path_is_inside(resolved, existing_resolved):
                    skip = True
                    break
                if self._path_is_inside(existing_resolved, resolved):
                    deduped[index] = resolved
                    skip = True
                    break
            if not skip:
                deduped.append(resolved)
        return tuple(deduped)

    def _path_is_inside_any(self, path: Path, roots: Sequence[Path]) -> bool:
        return any(self._path_is_inside(path, root) for root in roots)

    def _path_is_inside(self, path: Path, root: Path) -> bool:
        candidate = path.resolve(strict=False)
        resolved_root = root.resolve(strict=False)
        if candidate == resolved_root:
            return True
        try:
            candidate.relative_to(resolved_root)
        except ValueError:
            return False
        return True

    def _mark_target_installed(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        component_states: dict[str, RuntimeDependencyComponentState],
    ) -> None:
        state = component_states.get(target.component_id)
        if state is None:
            return
        component_states[target.component_id] = replace(
            state,
            status="valid",
            local_status="valid",
            installed_by_screph=True,
        )

    def _validate_target_payload(
        self,
        target: RuntimeDependencyInstallTarget,
    ) -> None:
        if target.component_id == "python.automation":
            verify_artifact(self._single_artifact(target))
            return
        validated_anything = False
        if target.requirement.wheelhouse_path_parts:
            wheelhouse, lockfile = self._python_package_payload_paths(target)
            filtered_text = self._filtered_lock_text_for_target(
                target,
                wheelhouse=wheelhouse,
                lockfile=lockfile,
            )
            self._validate_filtered_lock_text(target, filtered_text)
            validated_anything = True
        for managed_asset in target.requirement.managed_assets:
            self._verify_managed_asset_payload(managed_asset)
            validated_anything = True
        if validated_anything:
            return
        raise RuntimeDependencyInstallError(
            f"No local installer is configured for {target.component_id}"
        )

    def _install_python_runtime(
        self,
        target: RuntimeDependencyInstallTarget,
        component_state: RuntimeDependencyComponentState,
    ) -> None:
        artifact = self._single_artifact(target)
        artifact_path = verify_artifact(artifact)
        python_exe = Path(component_state.path)
        target_dir = python_exe.parent
        if artifact_path.suffix.lower() != ".zip":
            raise RuntimeDependencyInstallError(
                "Python runtime artifact must be a managed zip archive, not a "
                f"system installer: {artifact_path}"
            )
        self._install_python_runtime_zip(
            artifact_path,
            target_dir=target_dir,
            component_id=target.component_id,
            pack_target=self._required_pack_target(target),
        )

    def _install_python_runtime_zip(
        self,
        archive_path: Path,
        *,
        target_dir: Path,
        component_id: str,
        pack_target: NativePackTarget,
    ) -> None:
        self._assert_runtime_owned_path(target_dir)
        tmp_dir = self._new_staging_directory(target_dir)
        try:
            self.log.write(
                f"[{component_id}] extracting Python runtime {archive_path} -> {target_dir}"
            )
            with zipfile.ZipFile(archive_path) as archive:
                self._validate_zip_members_safe(
                    archive,
                    tmp_dir,
                    archive_label="Python runtime archive",
                )
                archive.extractall(tmp_dir)
            if not (tmp_dir / "python.exe").is_file():
                raise RuntimeDependencyInstallError(
                    "Python runtime archive did not contain python.exe"
                )
            if not (tmp_dir / "Lib" / "venv" / "__init__.py").is_file():
                raise RuntimeDependencyInstallError(
                    "Python runtime archive did not contain Lib\\venv"
                )
            if not (tmp_dir / "Lib" / "ensurepip" / "__init__.py").is_file():
                raise RuntimeDependencyInstallError(
                    "Python runtime archive did not contain Lib\\ensurepip"
                )
            observation = self._operation.observe((str(tmp_dir / "python.exe"),), cwd=tmp_dir)
            validate_interpreter_target(pack_target, observation)
            self._operation.checkpoint()
            self._publish_directory(tmp_dir, target_dir)
        except zipfile.BadZipFile as exc:
            raise RuntimeDependencyInstallError(
                f"Python runtime archive is invalid: {archive_path}: {exc}"
            ) from exc
        finally:
            self._operation.release_path(tmp_dir)

    def _install_python_packages(
        self,
        target: RuntimeDependencyInstallTarget,
        component_states: Mapping[str, RuntimeDependencyComponentState],
    ) -> None:
        destination = self._operation.python_destinations[target.component_id]
        destination.revalidate()
        self._compute_bindings.pop(target.component_id, None)
        wheelhouse, lockfile = self._python_package_payload_paths(target)
        python_state = component_states.get("python.automation")
        if (python_state is None or not python_state.enabled
                or python_state.selected_source == "skip" or not python_state.path
                or not Path(python_state.path).is_absolute()):
            raise RuntimeDependencyInstallError(
                "Managed Python runtime must be installed before Python packages."
            )
        python_exe = Path(python_state.path)
        if not python_exe.is_file():
            raise RuntimeDependencyInstallError(
                "Managed Python runtime must be installed before Python packages."
            )

        pack_target = self._required_pack_target(target)
        destination.revalidate()
        observation = self._operation.observe((str(python_exe),), cwd=python_exe.parent)
        validate_interpreter_target(pack_target, observation)
        wheels = validate_wheel_collection(tuple(sorted(wheelhouse.glob("*.whl"))), pack_target)
        effective_lockfile = self._effective_python_lockfile_path(
            target, wheelhouse=wheelhouse, lockfile=lockfile, observation=observation)
        selected_lines = self._lock_requirement_lines(effective_lockfile.content.decode('utf-8'))
        if "torch" in selected_lines:
            torch = self._wheel_path_for_lock_line(
                wheelhouse, selected_lines["torch"], target=target, wheels=wheels)
            vision = None
            if "torchvision" in selected_lines:
                vision = self._wheel_path_for_lock_line(
                    wheelhouse, selected_lines["torchvision"], target=target, wheels=wheels).version
            if torch.compute_build is None:
                raise InstallProcessError("wheel_compute_unproven")
            self._compute_bindings[target.component_id] = (torch.compute_build, vision)

        venv_python = destination.executable
        venv_root = destination.root
        # Keep the selected command and destination independent of desktop
        # Python/pip overrides. os.devnull disables pip's config files, including
        # the selected venv's site config; OS environment remains available.
        environment = {key: value for key, value in os.environ.items()
                       if not key.upper().startswith("PIP_")
                       and key.upper() not in {"PYTHONHOME", "PYTHONPATH"}}
        environment["PIP_CONFIG_FILE"] = os.devnull
        def verify_install_context():
            destination.revalidate()
            effective_lockfile.verify()
        verify_install_context()
        self._run(
            [
                str(python_exe),
                "-I",
                "-m",
                "venv",
                str(venv_root),
            ],
            component_id=target.component_id,
            environment=environment,
            before_dispatch=verify_install_context,
        )
        destination.revalidate()
        venv_observation = self._operation.observe((str(venv_python),), cwd=venv_python.parent)
        validate_interpreter_target(pack_target, venv_observation)
        if venv_observation != observation:
            raise InstallProcessError("interpreter_venv_mismatch")
        pip_args = [
            str(venv_python),
            "-I",
            "-m",
            "pip",
            "install",
            "--no-compile",
            "--no-index",
            "--find-links",
            str(wheelhouse),
            "--require-hashes",
            "-r",
            str(effective_lockfile.path),
        ]
        if target.status in {"broken", "valid"}:
            pip_args.insert(6, "--force-reinstall")
        verify_install_context()
        self._run(
            pip_args,
            component_id=target.component_id,
            environment=environment,
            before_dispatch=verify_install_context,
        )
        destination.revalidate()
        self._prune_installed_python_payload(
            venv_root,
            component_id=target.component_id,
        )

    def _prune_installed_python_payload(
        self,
        venv_root: Path,
        *,
        component_id: str,
    ) -> None:
        """Remove confirmed non-runtime payload from a managed environment."""

        self._assert_runtime_owned_path(venv_root)
        site_packages = venv_root / "Lib" / "site-packages"
        if not site_packages.is_dir():
            return

        removed_directories = 0
        removed_cache_files = 0
        for relative_parts in _RUNTIME_PYTHON_DEV_DIRECTORY_PATHS:
            path = site_packages.joinpath(*relative_parts)
            if path.is_dir():
                self._remove_path(path)
                removed_directories += 1

        for current_root, directory_names, file_names in os.walk(site_packages):
            current_path = Path(current_root)
            for directory_name in tuple(directory_names):
                if directory_name not in _RUNTIME_PYTHON_DEV_DIRECTORY_NAMES:
                    continue
                path = current_path / directory_name
                self._remove_path(path)
                directory_names.remove(directory_name)
                removed_directories += 1
            for file_name in file_names:
                path = current_path / file_name
                if path.suffix.lower() not in _RUNTIME_PYTHON_CACHE_SUFFIXES:
                    continue
                self._assert_runtime_owned_path(path)
                path.unlink()
                removed_cache_files += 1

        if removed_directories or removed_cache_files:
            self.log.write(
                f"[{component_id}] pruned managed Python payload: "
                f"directories={removed_directories}, "
                f"cache_files={removed_cache_files}"
            )

    def _python_package_payload_paths(
        self,
        target: RuntimeDependencyInstallTarget,
    ) -> tuple[Path, SourceHashLock]:
        lockfile = self._packaged_lockfile_path(target)
        if not lockfile.is_file():
            raise RuntimeDependencyInstallError(
                f"Lock file is not packaged for {target.component_id}: {lockfile}"
            )
        # Name every wrong line before capture reduces the file to one opaque code.
        try:
            issue_text = "; ".join(
                f"line {issue.line_number}: {issue.code}"
                for issue in validate_hash_lock_file(lockfile)[:5]
            )
        except UnicodeError:
            issue_text = "not_utf8"
        if issue_text:
            raise RuntimeDependencyInstallError(
                f"Lock file is invalid for {target.component_id}: {lockfile}. "
                f"{issue_text}"
            )
        source_lock = SourceHashLock.capture(lockfile)
        wheelhouse = self._python_package_wheelhouse_path(target, lockfile=lockfile)
        if not wheelhouse.is_dir():
            if target.requirement.external_payload_required:
                raise RuntimeDependencyInstallError(
                    f"External runtime payload wheelhouse is missing for "
                    f"{target.component_id}: {wheelhouse}"
                )
            raise RuntimeDependencyInstallError(
                f"Wheelhouse is not packaged for {target.component_id}: "
                f"{wheelhouse}"
            )
        if not lockfile.is_file():
            raise RuntimeDependencyInstallError(
                f"Lock file is not packaged for {target.component_id}: {lockfile}"
            )
        source_lock.verify()
        return wheelhouse, source_lock

    @staticmethod
    def _packaged_lockfile_path(
        target: RuntimeDependencyInstallTarget,
    ) -> Path:
        relative_parts = target.requirement.lockfile_path_parts
        resource_lockfile = get_resource_file(*relative_parts)
        if resource_lockfile.is_file() or is_packaged_runtime(module_globals=globals()):
            return resource_lockfile

        project_root = get_project_root().resolve(strict=False)
        source_resource_path = project_root.joinpath(*relative_parts).resolve(
            strict=False
        )
        if (
            target.requirement.external_payload_required
            and resource_lockfile.resolve(strict=False) == source_resource_path
        ):
            return (
                project_root
                / "requirements"
                / "runtime"
                / "dependencies"
                / f"{target.component_id}.lock.txt"
            )
        return resource_lockfile

    def _python_package_wheelhouse_path(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        lockfile: Path,
    ) -> Path:
        if not target.requirement.external_payload_required:
            return get_resource_file(*target.requirement.wheelhouse_path_parts)
        return self._external_wheelhouse_path(target, bundled_lockfile=lockfile)

    def _external_wheelhouse_path(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        bundled_lockfile: Path,
    ) -> Path:
        raw_path = str(target.external_payload_path or "").strip()
        if not raw_path:
            raise RuntimeDependencyInstallError(
                f"External runtime payload path is required for {target.component_id}. "
                "Select the Screph ML runtime pack zip or unpacked directory, "
                "or disable the ML block."
            )
        payload_root = Path(os.path.expandvars(raw_path)).expanduser()
        if payload_root.is_file():
            payload_root = self._extract_external_payload_archive(
                target,
                archive_path=payload_root,
                bundled_lockfile=bundled_lockfile,
            )
        if not payload_root.is_dir():
            raise RuntimeDependencyInstallError(
                f"External runtime payload path does not exist for "
                f"{target.component_id}: {payload_root}"
            )

        wheelhouse_candidates = (
            payload_root / "dependencies" / "wheelhouse" / target.component_id,
            payload_root / "wheelhouse" / target.component_id,
            payload_root / target.component_id,
            payload_root,
        )
        wheelhouse = next(
            (
                candidate
                for candidate in wheelhouse_candidates
                if candidate.is_dir() and any(candidate.glob("*.whl"))
            ),
            None,
        )
        if wheelhouse is None:
            checked = ", ".join(str(candidate) for candidate in wheelhouse_candidates)
            raise RuntimeDependencyInstallError(
                f"External runtime payload has no wheelhouse for "
                f"{target.component_id}. Checked: {checked}"
            )

        self._validate_external_payload_manifest(
            target,
            payload_root=payload_root,
            bundled_lockfile=bundled_lockfile,
            wheelhouse=wheelhouse,
        )

        external_lock_candidates = (
            payload_root / "dependencies" / "locks" / f"{target.component_id}.lock.txt",
            payload_root / "locks" / f"{target.component_id}.lock.txt",
            payload_root / f"{target.component_id}.lock.txt",
        )
        external_lock = next(
            (candidate for candidate in external_lock_candidates if candidate.is_file()),
            None,
        )
        if external_lock is not None:
            bundled_text = bundled_lockfile.read_text(encoding="utf-8")
            external_text = external_lock.read_text(encoding="utf-8")
            if external_text != bundled_text:
                raise RuntimeDependencyInstallError(
                    f"External runtime payload lock does not match bundled lock for "
                    f"{target.component_id}: {external_lock}"
                )
        return wheelhouse

    def _extract_external_payload_archive(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        archive_path: Path,
        bundled_lockfile: Path,
    ) -> Path:
        archive_manifest = self._validate_external_payload_archive_sidecars(
            target,
            archive_path=archive_path,
            bundled_lockfile=bundled_lockfile,
        )
        archive_hash = str(archive_manifest.get("archive_sha256") or "").lower()
        archive_cache_key = archive_hash[:_EXTERNAL_PAYLOAD_CACHE_KEY_LENGTH]
        target_dir = get_runtime_file(
            "runtime",
            "dependencies",
            "external_packs",
            target.component_id,
            target_path_segment(self._required_pack_target(target)),
            archive_cache_key,
        )
        self._assert_runtime_owned_path(target_dir)
        if self._external_payload_archive_cache_is_ready(
            target,
            payload_root=target_dir,
            archive_manifest=archive_manifest,
        ):
            self.log.write(
                f"[{target.component_id}] reusing extracted external payload "
                f"{target_dir}"
            )
            return target_dir

        # Keep the temporary extraction root both unique and short. Wheel
        # filenames can otherwise cross Win32's legacy path limit before the
        # compact final cache directory is published.
        tmp_dir = self._new_staging_directory(target_dir)
        try:
            self.log.write(
                f"[{target.component_id}] extracting external payload "
                f"{archive_path} -> {target_dir}"
            )
            try:
                with zipfile.ZipFile(archive_path) as archive:
                    self._validate_zip_members_safe(
                        archive,
                        tmp_dir,
                        archive_label="External runtime payload archive",
                    )
                    archive.extractall(tmp_dir)
            except zipfile.BadZipFile as exc:
                raise RuntimeDependencyInstallError(
                    f"External runtime payload archive is invalid for "
                    f"{target.component_id}: {archive_path}: {exc}"
                ) from exc

            self._validate_extracted_external_payload_archive(
                target,
                payload_root=tmp_dir,
                archive_manifest=archive_manifest,
                bundled_lockfile=bundled_lockfile,
            )
            self._publish_directory(tmp_dir, target_dir)
        finally:
            if tmp_dir.exists():
                self._release_staging(tmp_dir)
        return target_dir

    def _validate_external_payload_archive_sidecars(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        archive_path: Path,
        bundled_lockfile: Path,
    ) -> Mapping[str, object]:
        manifest_path = Path(f"{archive_path}.manifest.json")
        sha_path = Path(f"{archive_path}.sha256")
        if not manifest_path.is_file():
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive sidecar is missing for "
                f"{target.component_id}: {manifest_path}"
            )
        if not sha_path.is_file():
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive sha256 sidecar is missing for "
                f"{target.component_id}: {sha_path}"
            )
        try:
            payload = read_pack_document(manifest_path)
        except Exception as exc:
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive manifest is invalid for "
                f"{target.component_id}: {manifest_path}: {exc}"
            ) from exc
        if not isinstance(payload, Mapping):
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive manifest root must be an "
                f"object for {target.component_id}: {manifest_path}"
            )
        if read_pack_target(payload, expected_format=ARCHIVE_FORMAT) != self._required_pack_target(target):
            raise PackTargetError("pack_target_mismatch")
        if str(payload.get("component_id") or "") != target.component_id:
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive manifest component mismatch "
                f"for {target.component_id}: {manifest_path}"
            )
        if (
            str(payload.get("format") or "")
            != "screph-runtime-dependency-external-pack-archive"
        ):
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive manifest format is unsupported "
                f"for {target.component_id}: {manifest_path}"
            )
        if str(payload.get("archive_filename") or "") != archive_path.name:
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive manifest filename mismatch "
                f"for {target.component_id}: {manifest_path}"
            )
        actual_size = archive_path.stat().st_size
        if int(payload.get("archive_size_bytes") or 0) != actual_size:
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive manifest size mismatch for "
                f"{target.component_id}: expected "
                f"{payload.get('archive_size_bytes')}, got {actual_size}"
            )
        actual_archive_hash = sha256_file(archive_path).lower()
        if str(payload.get("archive_sha256") or "").lower() != actual_archive_hash:
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive manifest hash mismatch for "
                f"{target.component_id}: {manifest_path}"
            )
        inner, inner_hash = read_archive_pack_manifest(archive_path)
        if (read_pack_target(inner, expected_format=PACK_FORMAT) != self._required_pack_target(target)
                or payload.get("unpacked_manifest_sha256") != inner_hash):
            raise PackTargetError("pack_target_mismatch")
        # Reject malformed/oversized evidence before extracting the archive.
        # Its SBOM is checked against the actual wheels after extraction.
        try:
            with zipfile.ZipFile(archive_path) as archive:
                verify_native_audit_binding(
                    inner, target=self._required_pack_target(target),
                    report_bytes=read_native_audit_archive(archive),
                )
        except (OSError, ValueError, zipfile.BadZipFile) as error:
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive manifest native audit is invalid for "
                f"{target.component_id}: {error}"
            ) from error
        expected_lock_hash = str(payload.get("lock_sha256") or "").strip().lower()
        actual_lock_hash = sha256_file(bundled_lockfile).lower()
        if expected_lock_hash != actual_lock_hash:
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive manifest lock hash does not "
                f"match bundled lock for {target.component_id}: {manifest_path}"
            )
        sha_text = sha_path.read_text(encoding="utf-8").strip().lower()
        sha_value = sha_text.split()[0] if sha_text else ""
        if sha_value != actual_archive_hash:
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive sha256 sidecar mismatch for "
                f"{target.component_id}: {sha_path}"
            )
        self._validate_external_payload_archive_entries(
            target,
            archive_path=archive_path,
            archive_manifest=payload,
        )
        return payload

    def _validate_external_payload_archive_entries(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        archive_path: Path,
        archive_manifest: Mapping[str, object],
    ) -> None:
        try:
            with zipfile.ZipFile(archive_path) as archive:
                names = {
                    member.filename.replace("\\", "/")
                    for member in archive.infolist()
                    if not member.is_dir()
                }
        except zipfile.BadZipFile as exc:
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive is invalid for "
                f"{target.component_id}: {archive_path}: {exc}"
            ) from exc
        required_names = {
            "manifest.json",
            f"dependencies/locks/{target.component_id}.lock.txt",
        }
        missing_names = sorted(name for name in required_names if name not in names)
        if missing_names:
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive is missing required entries for "
                f"{target.component_id}: {', '.join(missing_names)}"
            )
        wheel_prefix = f"dependencies/wheelhouse/{target.component_id}/"
        actual_wheel_count = sum(
            1
            for name in names
            if name.startswith(wheel_prefix) and name.endswith(".whl")
        )
        expected_wheel_count = int(archive_manifest.get("wheel_count") or 0)
        if actual_wheel_count != expected_wheel_count:
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive wheel count mismatch for "
                f"{target.component_id}: expected {expected_wheel_count}, "
                f"got {actual_wheel_count}"
            )
        if "sbom_package_count" in archive_manifest and actual_wheel_count != int(
            archive_manifest.get("sbom_package_count") or 0
        ):
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive SBOM package count mismatch "
                f"for {target.component_id}: expected "
                f"{archive_manifest.get('sbom_package_count')}, "
                f"got {actual_wheel_count}"
            )

    def _external_payload_archive_cache_is_ready(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        payload_root: Path,
        archive_manifest: Mapping[str, object],
    ) -> bool:
        manifest_path = payload_root / "manifest.json"
        if not manifest_path.is_file():
            return False
        expected_manifest_hash = str(
            archive_manifest.get("unpacked_manifest_sha256") or ""
        ).lower()
        if not expected_manifest_hash:
            return False
        if sha256_file(manifest_path).lower() != expected_manifest_hash:
            return False
        lock_path = (
            payload_root
            / "dependencies"
            / "locks"
            / f"{target.component_id}.lock.txt"
        )
        wheelhouse = (
            payload_root
            / "dependencies"
            / "wheelhouse"
            / target.component_id
        )
        if not lock_path.is_file() or not wheelhouse.is_dir():
            return False
        wheels = tuple(wheelhouse.glob("*.whl"))
        if len(wheels) != int(archive_manifest.get("wheel_count") or 0):
            return False
        expected_size = int(archive_manifest.get("wheelhouse_size_bytes") or 0)
        if (
            expected_size
            and sum(wheel.stat().st_size for wheel in wheels) != expected_size
        ):
            return False
        return True

    def _validate_extracted_external_payload_archive(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        payload_root: Path,
        archive_manifest: Mapping[str, object],
        bundled_lockfile: Path,
    ) -> None:
        if not self._external_payload_archive_cache_is_ready(
            target,
            payload_root=payload_root,
            archive_manifest=archive_manifest,
        ):
            raise RuntimeDependencyInstallError(
                f"External runtime payload archive extraction is incomplete for "
                f"{target.component_id}: {payload_root}"
            )
        self._validate_external_payload_manifest(
            target, payload_root=payload_root, bundled_lockfile=bundled_lockfile,
            wheelhouse=payload_root / "dependencies" / "wheelhouse" / target.component_id,
        )

    def _validate_external_payload_manifest(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        payload_root: Path,
        bundled_lockfile: Path,
        wheelhouse: Path,
    ) -> None:
        manifest_path = payload_root / "manifest.json"
        if not manifest_path.is_file():
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest is missing for "
                f"{target.component_id}: {manifest_path}"
            )
        try:
            payload = read_pack_document(manifest_path)
        except Exception as exc:
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest is invalid for "
                f"{target.component_id}: {manifest_path}: {exc}"
            ) from exc
        if not isinstance(payload, Mapping):
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest root must be an object for "
                f"{target.component_id}: {manifest_path}"
            )
        if read_pack_target(payload, expected_format=PACK_FORMAT) != self._required_pack_target(target):
            raise PackTargetError("pack_target_mismatch")
        if str(payload.get("component_id") or "") != target.component_id:
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest component mismatch for "
                f"{target.component_id}: {manifest_path}"
            )
        if str(payload.get("format") or "") != "screph-runtime-dependency-external-pack":
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest format is unsupported for "
                f"{target.component_id}: {manifest_path}"
            )
        expected_lock_hash = str(payload.get("lock_sha256") or "").strip().lower()
        actual_lock_hash = sha256_file(bundled_lockfile).lower()
        if expected_lock_hash != actual_lock_hash:
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest lock hash does not match "
                f"bundled lock for {target.component_id}: {manifest_path}"
            )
        expected_wheel_count = int(payload.get("wheel_count") or 0)
        actual_wheel_count = len(tuple(wheelhouse.glob("*.whl")))
        if expected_wheel_count != actual_wheel_count:
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest wheel count mismatch for "
                f"{target.component_id}: expected {expected_wheel_count}, "
                f"got {actual_wheel_count}"
            )
        self._validate_external_payload_manifest_sbom(
            target,
            payload=payload,
            wheelhouse=wheelhouse,
        )
        # The SBOM now describes verified wheel bytes. Recheck build evidence
        # for both fresh extraction and reuse, without importing build tools.
        try:
            verify_native_audit_binding(
                payload, target=self._required_pack_target(target),
                report_bytes=read_native_audit_report(payload_root),
            )
        except (OSError, ValueError) as error:
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest native audit is invalid for "
                f"{target.component_id}: {error}"
            ) from error

    def _validate_external_payload_manifest_sbom(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        payload: Mapping[str, object],
        wheelhouse: Path,
    ) -> None:
        sbom = payload.get("sbom")
        if not isinstance(sbom, Mapping):
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest SBOM is missing for "
                f"{target.component_id}"
            )
        if int(sbom.get("schema_version") or 0) != 1:
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest SBOM schema is unsupported "
                f"for {target.component_id}"
            )
        if str(sbom.get("component_id") or "") != target.component_id:
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest SBOM component mismatch "
                f"for {target.component_id}"
            )
        if str(sbom.get("format") or "") != "screph-runtime-dependency-pack-sbom":
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest SBOM format is unsupported "
                f"for {target.component_id}"
            )
        packages = sbom.get("packages")
        if not isinstance(packages, Sequence) or isinstance(packages, (str, bytes)):
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest SBOM packages must be an "
                f"array for {target.component_id}"
            )
        wheel_paths = {path.name: path for path in wheelhouse.glob("*.whl")}
        if int(sbom.get("package_count") or 0) != len(packages):
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest SBOM package count mismatch "
                f"for {target.component_id}"
            )
        if len(packages) != len(wheel_paths):
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest SBOM does not list every "
                f"wheel for {target.component_id}"
            )
        seen: set[str] = set()
        total_size = 0
        for package in packages:
            if not isinstance(package, Mapping):
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM package entry must "
                    f"be an object for {target.component_id}"
                )
            filename = str(package.get("wheel_filename") or "")
            if not filename or "/" in filename or "\\" in filename:
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM wheel filename is "
                    f"invalid for {target.component_id}: {filename}"
                )
            wheel_path = wheel_paths.get(filename)
            if wheel_path is None:
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM wheel is missing "
                    f"for {target.component_id}: {filename}"
                )
            if filename in seen:
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM duplicate wheel "
                    f"for {target.component_id}: {filename}"
                )
            seen.add(filename)
            size = wheel_path.stat().st_size
            total_size += size
            if int(package.get("size_bytes") or -1) != size:
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM size mismatch "
                    f"for {target.component_id}: {filename}"
                )
            if str(package.get("sha256") or "").lower() != sha256_file(wheel_path).lower():
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM hash mismatch "
                    f"for {target.component_id}: {filename}"
                )
            try:
                name, version, _build, _tags = parse_wheel_filename(filename)
            except Exception as exc:
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM wheel filename is "
                    f"unsupported for {target.component_id}: {filename}"
                ) from exc
            if canonicalize_name(str(package.get("name") or "")) != canonicalize_name(
                str(name)
            ):
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM name mismatch "
                    f"for {target.component_id}: {filename}"
                )
            if str(package.get("version") or "") != str(version):
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM version mismatch "
                    f"for {target.component_id}: {filename}"
                )
            if not str(package.get("license_name") or "").strip():
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM license is missing "
                    f"for {target.component_id}: {filename}"
                )
            if not isinstance(package.get("license_expression", ""), str):
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM license expression "
                    f"must be a string for {target.component_id}: {filename}"
                )
            classifiers = package.get("license_classifiers")
            if not isinstance(classifiers, Sequence) or isinstance(
                classifiers, (str, bytes)
            ):
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM license classifiers "
                    f"must be an array for {target.component_id}: {filename}"
                )
            if any(not isinstance(item, str) for item in classifiers):
                raise RuntimeDependencyInstallError(
                    f"External runtime payload manifest SBOM license classifiers "
                    f"must contain strings for {target.component_id}: {filename}"
                )
        if int(sbom.get("wheelhouse_size_bytes") or 0) != total_size:
            raise RuntimeDependencyInstallError(
                f"External runtime payload manifest SBOM wheelhouse size "
                f"mismatch for {target.component_id}"
            )

    def _hash_lock_pins_for_target(self, target: RuntimeDependencyInstallTarget):
        wheelhouse, lockfile = self._python_package_payload_paths(target)
        text = self._filtered_lock_text_for_target(
            target,
            wheelhouse=wheelhouse,
            lockfile=lockfile,
        )
        return hash_lock_pins_from_text(text)

    def _effective_python_lockfile_path(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        wheelhouse: Path,
        lockfile: SourceHashLock,
        observation: InterpreterObservation,
    ) -> InstallHashLockSnapshot:
        text = self._filtered_lock_text_for_target(
            target,
            wheelhouse=wheelhouse,
            lockfile=lockfile,
            observation=observation,
        )
        self._validate_filtered_lock_text(target, text)
        lock_dir = get_runtime_file("runtime", "dependencies", "install_locks")
        self._assert_runtime_owned_path(lock_dir)
        return InstallHashLockSnapshot.create(directory=lock_dir, content=text.encode('utf-8'),
                                              source=lockfile, operation=self._operation)

    def _validate_filtered_lock_text(
        self,
        target: RuntimeDependencyInstallTarget,
        text: str,
    ) -> None:
        issues = validate_hash_lock_text(text)
        if issues:
            raise RuntimeDependencyInstallError(
                f"Filtered lock file is invalid for {target.component_id}: "
                + "; ".join(issue.message for issue in issues[:5])
            )

    def _filtered_lock_text_for_target(
        self,
        target: RuntimeDependencyInstallTarget,
        *,
        wheelhouse: Path,
        lockfile: SourceHashLock,
        observation: InterpreterObservation | None = None,
    ) -> str:
        source_text = lockfile.text
        if observation is None:
            # Structural/download preflight has no selected interpreter and
            # must not substitute desktop markers. Actual closure is computed
            # after the isolated observation, before venv/pip mutation.
            return source_text
        component = self.manifest.component(target.component_id)
        lock_lines = self._lock_requirement_lines(source_text)
        closure = self._selected_package_closure(
            component,
            target,
            wheelhouse=wheelhouse,
            lock_lines=lock_lines,
            observation=observation,
        )
        if not self._uses_package_subset(target):
            return source_text
        lines = [
            "# Generated during Screph runtime dependency install.",
            f"# Component: {target.component_id}",
            "# Filtered from the bundled hash lock according to package settings.",
            "",
        ]
        for item in sorted(lock_lines.values(), key=lambda item: item.line_number):
            if item.name in closure:
                lines.append(item.text)
        return "\n".join(lines) + "\n"

    def _uses_package_subset(self, target: RuntimeDependencyInstallTarget) -> bool:
        component = self.manifest.by_id().get(target.component_id)
        if component is None or not component.packages:
            return False
        selected = set(target.enabled_package_ids)
        all_package_ids = {package.id for package in component.packages}
        return bool(selected) and selected != all_package_ids

    def _lock_requirement_lines(
        self,
        lock_text: str,
    ) -> dict[str, _LockRequirementLine]:
        lines: dict[str, _LockRequirementLine] = {}
        for line_number, logical_line in iter_logical_requirement_lines(lock_text):
            pins = hash_lock_pins_from_text(logical_line)
            if len(pins) != 1:
                continue
            pin = pins[0]
            lines[pin.name] = _LockRequirementLine(
                name=pin.name,
                version=pin.version,
                line_number=line_number,
                text=logical_line,
            )
        return lines

    def _selected_package_closure(
        self,
        component: DependencyComponent,
        target: RuntimeDependencyInstallTarget,
        *,
        wheelhouse: Path,
        lock_lines: Mapping[str, _LockRequirementLine],
        observation: InterpreterObservation,
    ) -> set[str]:
        packages_by_id = component.package_by_id()
        selected_ids = set(target.enabled_package_ids)
        all_ids = set(packages_by_id)
        disabled_ids = all_ids - selected_ids
        selected_roots = {
            packages_by_id[package_id].root_requirement
            for package_id in selected_ids
            if package_id in packages_by_id
        }
        selected_roots.update(component.required_root_requirements)
        if not self._uses_package_subset(target):
            # A complete lock still needs actual marker/constraint admission.
            # Every pinned root is selected, with extras propagated through the
            # same closure walker used for package subsets.
            selected_roots.update(f"{line.name}=={line.version}" for line in lock_lines.values())
        disabled_root_names = {
            canonicalize_name(Requirement(packages_by_id[package_id].root_requirement).name)
            for package_id in disabled_ids
            if package_id in packages_by_id
        }
        pack_target = self._required_pack_target(target)
        wheels = validate_wheel_collection(tuple(sorted(wheelhouse.glob("*.whl"))), pack_target)
        admitted = validate_wheel_dependency_closure(
            wheels, target=pack_target, observation=observation,
            root_requirements=tuple(sorted(selected_roots)),
        )
        for wheel in admitted:
            line = lock_lines.get(wheel.name)
            if line is None:
                raise InstallProcessError("wheel_dependency_missing")
            if str(wheel.version) != line.version:
                raise InstallProcessError("wheel_dependency_version_mismatch")
        closure = {wheel.name for wheel in admitted}
        blocked = sorted(closure & disabled_root_names)
        if blocked:
            raise RuntimeDependencyInstallError(
                "Disabled ML package is required by an enabled package for "
                f"{target.component_id}: {', '.join(blocked)}"
            )
        return closure

    def _wheel_path_for_lock_line(
        self,
        wheelhouse: Path,
        lock_line: _LockRequirementLine,
        *,
        target: RuntimeDependencyInstallTarget,
        wheels=None,
    ):
        if wheels is None:
            wheels = validate_wheel_collection(tuple(sorted(wheelhouse.glob("*.whl"))), self._required_pack_target(target))
        matches = [wheel for wheel in wheels if wheel.name == lock_line.name and str(wheel.version) == lock_line.version]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise PackTargetError("wheel_candidate_ambiguous")
        raise RuntimeDependencyInstallError(
            f"Wheelhouse is missing wheel for {lock_line.name}=={lock_line.version}"
        )

    @staticmethod
    def _required_pack_target(target):
        pack_target = target.requirement.pack_target
        if type(pack_target) is not NativePackTarget:
            raise PackTargetError("pack_target_required")
        return pack_target

    def _install_managed_assets(
        self,
        target: RuntimeDependencyInstallTarget,
    ) -> None:
        for managed_asset in target.requirement.managed_assets:
            self._install_managed_asset(managed_asset)

    def _install_managed_asset(
        self,
        spec: RuntimeManagedAssetSpec,
    ) -> None:
        archive_path = self._verify_managed_asset_payload(spec)
        target_dir = spec.resolve_target()
        if spec.kind == "file":
            self._install_file_asset(spec, archive_path, target_dir)
            return
        self._assert_runtime_owned_path(target_dir)
        tmp_dir = self._new_staging_directory(target_dir)
        try:
            if spec.kind != "zip":
                raise RuntimeDependencyInstallError(
                    f"Unsupported managed asset kind for {spec.id}: {spec.kind}"
                )
            self.log.write(
                f"[{spec.component_id}] extracting asset {archive_path} -> {target_dir}"
            )
            self._assert_runtime_owned_path(tmp_dir)
            with zipfile.ZipFile(archive_path) as archive:
                self._validate_zip_members_safe(archive, tmp_dir)
                archive.extractall(tmp_dir)
            payload_root = self._asset_payload_root(tmp_dir, spec)
            self._require_managed_asset_files(spec, payload_root)
            self._publish_directory(payload_root, target_dir)
        finally:
            if tmp_dir.exists():
                self._release_staging(tmp_dir)

    def _install_file_asset(
        self,
        spec: RuntimeManagedAssetSpec,
        archive_path: Path,
        target_path: Path,
    ) -> None:
        self._assert_runtime_owned_path(target_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        self.log.write(
            f"[{spec.component_id}] copying asset {archive_path} -> {target_path}"
        )
        self._assert_runtime_owned_path(target_path)
        descriptor, name = tempfile.mkstemp(prefix=".f-", dir=target_path.parent)
        temporary = Path(name)
        created = None

        def cleanup_owned_file(path):
            try:
                current = path.lstat()
            except FileNotFoundError:
                return
            if (created is None or not stat.S_ISREG(current.st_mode)
                    or (current.st_dev, current.st_ino) != (created.st_dev, created.st_ino)):
                raise InstallProcessError("install_staging_identity_changed")
            self._remove_path(path)

        if self._operation is not None:
            self._operation.retain_path(temporary, cleanup=cleanup_owned_file)
        try:
            digest = hashlib.sha256()
            copied = 0
            with os.fdopen(descriptor, "wb") as destination, archive_path.open("rb") as source:
                created = os.fstat(destination.fileno())
                while chunk := source.read(min(1024 * 1024, spec.size_bytes - copied + 1)):
                    copied += len(chunk)
                    if copied > spec.size_bytes:
                        raise RuntimeDependencyInstallError(f"Managed asset size mismatch while copying {spec.id}")
                    digest.update(chunk)
                    destination.write(chunk)
                destination.flush()
                os.fsync(destination.fileno())
            if copied != spec.size_bytes or digest.hexdigest() != spec.sha256.lower():
                raise RuntimeDependencyInstallError(f"Managed asset hash mismatch while copying {spec.id}")
            shutil.copystat(archive_path, temporary)
            self._assert_runtime_owned_path(target_path)
            os.replace(temporary, target_path)
        finally:
            if self._operation is not None:
                self._operation.release_path(temporary)
            else:
                cleanup_owned_file(temporary)

    def _new_staging_directory(self, target_dir: Path) -> Path:
        self._assert_runtime_owned_path(target_dir)
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        path = Path(tempfile.mkdtemp(prefix=".i-", dir=target_dir.parent))
        if self._operation is not None:
            self._operation.retain_path(path)
        return path

    def _release_staging(self, path):
        if self._operation is not None:
            self._operation.release_path(path)
        elif path.exists():
            self._remove_path(path)

    def _publish_directory(self, payload: Path, destination: Path) -> None:
        self._assert_runtime_owned_path(payload)
        self._assert_runtime_owned_path(destination)
        backup = destination.parent / f".b-{uuid.uuid4().hex}"
        had_previous = os.path.lexists(destination)
        if had_previous:
            destination.rename(backup)
        try:
            payload.rename(destination)
        except BaseException as exc:
            if had_previous:
                try:
                    backup.rename(destination)
                except OSError as rollback_error:
                    raise RuntimeDependencyInstallError(
                        f"Runtime publication failed; previous data remains at {backup}. "
                        f"Rollback failed: {rollback_error}"
                    ) from exc
            raise
        if had_previous:
            try:
                self._remove_path(backup)
            except OSError as exc:
                # A locked old file must not turn a completed publication into a retry.
                self.log.write(f"Installed {destination}; could not remove backup {backup}: {exc}")

    def _verify_managed_asset_payload(
        self,
        spec: RuntimeManagedAssetSpec,
    ) -> Path:
        if not spec.is_pinned:
            raise RuntimeDependencyInstallError(
                f"Managed asset is not pinned for {spec.component_id}: "
                f"{spec.id}. sha256 and size_bytes are required before local install."
            )
        if spec.kind not in {"file", "zip"}:
            raise RuntimeDependencyInstallError(
                f"Unsupported managed asset kind for {spec.id}: {spec.kind}"
            )
        archive_path = spec.resolve_archive()
        if not archive_path.is_file():
            raise RuntimeDependencyInstallError(
                f"Managed asset payload is not packaged for {spec.component_id}: "
                f"{archive_path}"
            )
        actual_size = archive_path.stat().st_size
        if actual_size != spec.size_bytes:
            raise RuntimeDependencyInstallError(
                f"Managed asset size mismatch for {archive_path}: "
                f"expected {spec.size_bytes}, got {actual_size}"
            )
        actual_hash = sha256_file(archive_path).lower()
        expected_hash = spec.sha256.lower()
        if actual_hash != expected_hash:
            raise RuntimeDependencyInstallError(
                f"Managed asset hash mismatch for {archive_path}: "
                f"expected {expected_hash}, got {actual_hash}"
            )
        return archive_path

    def _validate_zip_members_safe(
        self,
        archive: zipfile.ZipFile,
        destination_root: Path,
        *,
        archive_label: str = "Managed asset archive",
    ) -> None:
        root = destination_root.resolve(strict=False)
        seen: set[str] = set()
        for member in archive.infolist():
            candidate = self._safe_payload_relative_path(member.filename, archive_label)
            key = candidate.as_posix().casefold()
            member_type = stat.S_IFMT(member.external_attr >> 16)
            if key in seen or member_type not in {0, stat.S_IFREG, stat.S_IFDIR}:
                raise RuntimeDependencyInstallError(
                    f"{archive_label} contains unsafe path (duplicate or special file): {member.filename}"
                )
            seen.add(key)
            destination = (destination_root / candidate).resolve(strict=False)
            try:
                destination.relative_to(root)
            except ValueError as exc:
                raise RuntimeDependencyInstallError(
                    f"{archive_label} extracts outside target: {member.filename}"
                ) from exc

    @staticmethod
    def _safe_payload_relative_path(value: str, label: str) -> Path:
        parts = value.replace("\\", "/").rstrip("/").split("/")
        if any(
            not part or part in {".", ".."} or part.endswith((".", " "))
            or PureWindowsPath(part).is_reserved()
            or any(ord(char) < 32 or char in '<>:"|?*' for char in part)
            for part in parts
        ):
            raise RuntimeDependencyInstallError(f"{label} contains unsafe path: {value}")
        return Path(*parts)

    def _asset_payload_root(
        self,
        tmp_dir: Path,
        spec: RuntimeManagedAssetSpec,
    ) -> Path:
        if not spec.strip_single_root:
            return tmp_dir
        children = [child for child in tmp_dir.iterdir()]
        if len(children) == 1 and children[0].is_dir():
            return children[0]
        return tmp_dir

    def _require_managed_asset_files(
        self,
        spec: RuntimeManagedAssetSpec,
        root: Path,
    ) -> None:
        missing = []
        for relative_file in spec.required_files:
            relative = self._safe_payload_relative_path(relative_file, f"Managed asset {spec.id}")
            if not (root / relative).is_file():
                missing.append(relative_file)
        if missing:
            raise RuntimeDependencyInstallError(
                f"Managed asset required files are missing for {spec.id}: "
                + ", ".join(missing)
            )

    def _remove_path(self, path: Path) -> None:
        self._assert_runtime_owned_path(path)
        if path.is_dir():
            shutil.rmtree(path)
            return
        if path.exists():
            path.unlink()

    def _assert_runtime_owned_path(self, path: Path) -> None:
        if self._operation is not None:
            # File publication/removal shares the captured root authority with
            # native dispatch. Cleanup must still work after cancellation.
            self._operation.revalidate_destination(check_stop=False)
        runtime_root = get_runtime_data_dir().resolve(strict=False)
        candidate = path.resolve(strict=False)
        if candidate == runtime_root:
            raise RuntimeDependencyInstallError("Refusing to modify ScrephData runtime root itself")
        try:
            candidate.relative_to(runtime_root)
        except ValueError as exc:
            raise RuntimeDependencyInstallError(
                f"Refusing to modify path outside ScrephData runtime root: {candidate}"
            ) from exc

    def _run(
        self,
        args: Sequence[str],
        *,
        component_id: str,
        cwd: Path | None = None,
        environment: Mapping[str, str] | None = None,
        timeout: float = 900,
        max_stdout_bytes: int = 8 * 1024 * 1024,
        before_dispatch=None,
    ):
        self.log.write(f"[{component_id}] RUN: {args}")
        if self._operation is None:
            raise InstallProcessError("install_owner_required")
        completed = self._operation.command(list(args), cwd=cwd or get_project_root(), env=environment,
                                            timeout=timeout, max_stdout_bytes=max_stdout_bytes,
                                            before_dispatch=before_dispatch)
        self.log.write(f"[{component_id}] exit={completed.returncode}")
        if completed.stdout:
            self.log.write(f"[{component_id}] stdout:\n{completed.stdout[-4000:].decode('utf-8', errors='replace')}")
        if completed.stderr:
            self.log.write(f"[{component_id}] stderr:\n{completed.stderr[-4000:].decode('utf-8', errors='replace')}")
        if completed.returncode != 0:
            raise RuntimeDependencyInstallError(
                f"Command failed for {component_id} with exit code "
                f"{completed.returncode}"
            )
        return completed

    def _single_artifact(
        self,
        target: RuntimeDependencyInstallTarget,
    ) -> RuntimeArtifactSpec:
        if len(target.requirement.artifacts) != 1:
            raise RuntimeDependencyInstallError(
                f"Expected exactly one artifact for {target.component_id}"
            )
        return target.requirement.artifacts[0]

    def _error_code_for_exception(self, exc: Exception) -> str:
        if getattr(exc, "code", None):
            return exc.code
        message = str(exc)
        if "Artifact is not packaged" in message:
            return "local_artifacts_missing"
        if "Artifact hash mismatch" in message:
            return "local_artifacts_hash_mismatch"
        if "Managed asset is not pinned" in message:
            return "local_asset_unpinned"
        if (
            "Managed asset payload is not packaged" in message
            or "Managed asset archive is not packaged" in message
        ):
            return "local_asset_missing"
        if "Managed asset size mismatch" in message:
            return "local_asset_size_mismatch"
        if "Managed asset hash mismatch" in message:
            return "local_asset_hash_mismatch"
        if "Managed asset archive contains unsafe path" in message:
            return "local_asset_archive_unsafe"
        if "Managed asset archive extracts outside target" in message:
            return "local_asset_archive_unsafe"
        if "Managed asset required files are missing" in message:
            return "local_asset_required_files_missing"
        if "Unsupported managed asset kind" in message:
            return "local_asset_kind_unsupported"
        if "Post-install smoke failed" in message:
            return "local_post_install_smoke_failed"
        if "Refusing to modify path outside ScrephData runtime root" in message:
            return "local_asset_target_outside_runtime"
        if "Python runtime artifact must be a managed zip archive" in message:
            return "local_python_artifact_unsupported"
        if (
            "Python runtime archive contains unsafe path" in message
            or "Python runtime archive extracts outside target" in message
        ):
            return "local_python_artifact_unsafe"
        if (
            "Python runtime archive did not contain" in message
            or "Python runtime archive is invalid" in message
        ):
            return "local_python_artifact_invalid"
        if "Wheelhouse is not packaged" in message:
            return "local_wheelhouse_missing"
        if "Lock file is not packaged" in message:
            return "local_lockfile_missing"
        if "Lock file is invalid" in message:
            return "local_lockfile_invalid"
        if "External runtime payload path is required" in message:
            return "local_external_payload_required"
        if (
            "External runtime payload" in message
            and (
                "does not exist" in message
                or "has no wheelhouse" in message
                or "wheelhouse is missing" in message
                or "manifest is missing" in message
                or "archive sidecar is missing" in message
                or "archive sha256 sidecar is missing" in message
                or "archive is missing required entries" in message
            )
        ):
            return "local_external_payload_missing"
        if (
            "External runtime payload archive contains unsafe path" in message
            or "External runtime payload archive extracts outside target" in message
        ):
            return "local_external_payload_archive_unsafe"
        if "External runtime payload lock does not match bundled lock" in message:
            return "local_external_payload_lock_mismatch"
        if (
            "External runtime payload manifest" in message
            or "External runtime payload archive manifest" in message
            or "External runtime payload archive sha256 sidecar mismatch" in message
            or "External runtime payload archive wheel count mismatch" in message
            or "External runtime payload archive is invalid" in message
            or "External runtime payload archive extraction is incomplete" in message
        ):
            return "local_external_payload_manifest_invalid"
        if "Disabled ML package is required by an enabled package" in message:
            return "local_package_dependency_required"
        if "Package subset" in message or "Filtered lock file is invalid" in message:
            return "local_package_subset_invalid"
        if "Shared local install group" in message:
            return "local_remove_shared_group_requires_all_components"
        if "No local removable paths are configured" in message:
            return "local_remove_not_configured"
        if "Managed Python runtime must be installed" in message:
            return "managed_python_missing"
        return "local_install_failed"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_artifact(spec: RuntimeArtifactSpec) -> Path:
    path = spec.resolve()
    if not path.is_file():
        raise RuntimeDependencyInstallError(
            f"Artifact is not packaged: {path}"
        )
    actual_size = path.stat().st_size
    if spec.size_bytes > 0 and actual_size != spec.size_bytes:
        raise RuntimeDependencyInstallError(
            f"Artifact size mismatch for {path}: expected {spec.size_bytes}, "
            f"got {actual_size}"
        )
    actual_hash = sha256_file(path).lower()
    expected_hash = spec.sha256.lower()
    if actual_hash != expected_hash:
        raise RuntimeDependencyInstallError(
            f"Artifact hash mismatch for {path}: expected {expected_hash}, "
            f"got {actual_hash}"
        )
    return path
