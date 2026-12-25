"""Prepare project Python environments from explicit dependency metadata.

Shared immutable baselines and a package cache live outside project roots.
Project environments are created at their final owned paths. Publication of a
verified contract selects the active environment; old paths remain intact for
running processes and recovery. User dependency metadata is preserved.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
from dataclasses import asdict, dataclass, field, is_dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Any, Mapping, Sequence

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from project_core.locking import AdvisoryFileLock
from .project_location import environment_root_for_directory, safe_project_path

from screen_selector.selector.application.save_profile_service import (
    DEFAULT_PROJECT_PYTHON_VERSION,
    PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS,
)
from utils.project_localization import project_text, validate_project_language

PROJECT_PYTHON_ENVIRONMENT_SCHEMA_VERSION = "1.0.0"
PROJECT_PYTHON_ENVIRONMENT_SCHEMA_URI = (
    "https://screph.local/schemas/screph-project-python-environment-1.0.0.schema.json"
)
PROJECT_PYTHON_ENVIRONMENT_SEMANTIC_ROLE = "python_environment_contract"
PROJECT_ENVIRONMENT_CONTRACT_RELATIVE_PATH = Path(".screph") / "python-environment.json"

_MANAGED_MARKER = "# Managed by Screph project Python environment adapter."
_MAX_CONFIGURATION_BYTES = 2 * 1024 * 1024
_MAX_CONTRACT_BYTES = 256 * 1024
_MAX_PROFILE_MANIFEST_BYTES = 8 * 1024 * 1024
_WINDOWS_REPARSE_POINT = 0x0400

_SUPPORTED_MANAGERS = frozenset({"auto", "uv", "venv"})
_SUPPORTED_PROJECT_TARGETS = frozenset(
    {"internal", "screph_cv", "screph_automate", "pyautogui"}
)

from .project_dependency_catalog import (
    CV_REQUIREMENTS as _CV_REQUIREMENTS,
    SCRIPT_REQUIREMENTS as _SCRIPT_REQUIREMENTS,
    AUTOMATION_REQUIREMENTS as _SCREPH_AUTOMATION_RUNTIME_REQUIREMENTS,
    ML_REQUIREMENTS as _ML_REQUIREMENTS,
)


class ProjectPythonEnvironmentError(RuntimeError):
    """A project environment could not be prepared without unsafe mutation."""


@dataclass(frozen=True)
class ProjectPythonEnvironmentPreparation:
    status: str
    message: str
    manager: str = ""
    project_root: Path | None = None
    workspace_root: Path | None = None
    local_environment_path: Path | None = None
    shared_cache_path: Path | None = None
    contract_path: Path | None = None
    pyproject_path: Path | None = None
    requirements_path: Path | None = None
    lock_path: Path | None = None
    shared_profile_path: Path | None = None
    missing_components: tuple[dict[str, object], ...] = ()
    available_python_paths: tuple[str, ...] = ()
    diagnostics: tuple[dict[str, str], ...] = ()

    @property
    def ready(self) -> bool:
        return self.status == "ready"


@dataclass(frozen=True)
class LoadedProjectPythonEnvironment:
    project_root: Path
    contract_path: Path
    payload: dict[str, Any]

    @property
    def ready(self) -> bool:
        return self.payload.get("status") == "ready"

    @property
    def manager(self) -> str:
        manager = self.payload.get("manager")
        return str(manager.get("effective") or "") if isinstance(manager, dict) else ""

    @property
    def local_environment_ref(self) -> str:
        environment = self.payload.get("environment")
        if not isinstance(environment, dict):
            return ""
        return str(environment.get("local_ref") or "")


@dataclass(frozen=True)
class _EnvironmentProfile:
    enabled: bool = True
    manager: str = "auto"
    python_version: str = DEFAULT_PROJECT_PYTHON_VERSION
    missing_component_action: str = "ask"
    dependency_versions: dict[str, str] = field(
        default_factory=lambda: dict(PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS)
    )
    create_pyproject: bool = True
    create_requirements: bool = True
    sync_dependencies: bool = True
    allow_network: bool = True
    include_target_dependencies: bool = True
    include_ml_dependencies: bool = False
    setup_timeout_seconds: int = 900


@dataclass(frozen=True)
class _PythonProbe:
    executable: Path
    version: str
    major: int
    minor: int
    base_prefix: str
    source: str


@dataclass(frozen=True)
class _SharedRuntimeProfile:
    profile_id: str
    root: Path
    python: Path
    site_packages: Path
    python_source: str = ""
    external: bool = False


def prepare_project_python_environment(
    *,
    project_dir: Path | str,
    workspace_root: Path | str,
    project_name: str,
    project_target: str,
    profile: object,
    language_code: str,
    settings_manager: object | None = None,
    uv_executable: Path | str | None = None,
    bootstrap_python: Path | str | None = None,
    install_missing: bool | None = None,
    existing_runtime_python: Path | str | None = None,
) -> ProjectPythonEnvironmentPreparation:
    """Serialize preparation and record requested versus actually active state."""
    if project_target == "ros2":
        # Export never installs/probes an SDK or selects an existing project venv.
        validate_project_language(language_code)
        project_root = safe_project_path(project_dir)
        contract_path = project_root / PROJECT_ENVIRONMENT_CONTRACT_RELATIVE_PATH
        if contract_path.exists():
            with AdvisoryFileLock(project_root / ".screph-environment.lock", timeout_seconds=10):
                previous = _load_owned_contract_if_present(contract_path)
                if previous is not None:
                    _write_contract(contract_path, {
                        **previous, "status": "disabled",
                        "diagnostics": [
                            *(row for row in previous.get("diagnostics", []) if row.get("code") != "external_ros_environment"),
                            _diagnostic(
                            "external_ros_environment", "info",
                            "ROS 2 requires its external environment; the previous project environment is retained but inactive.",
                        )],
                    })
        return ProjectPythonEnvironmentPreparation(
            status="external",
            message="ROS 2: use the external ROS environment described in ROS_PACKAGE.md",
            manager="ros2",
            project_root=project_root,
            workspace_root=safe_project_path(workspace_root),
            contract_path=contract_path if contract_path.exists() else None,
        )
    kwargs = dict(locals())
    _normalize_profile(profile)
    project_root = safe_project_path(project_dir)
    project_root.mkdir(parents=True, exist_ok=True)
    with AdvisoryFileLock(
        project_root / ".screph-environment.lock", timeout_seconds=10
    ):
        contract_path = project_root / PROJECT_ENVIRONMENT_CONTRACT_RELATIVE_PATH
        operation_path = project_root / ".screph/environment-operation.json"
        try:
            profile = _normalize_profile(kwargs["profile"])
            requested = {
                "profile": asdict(profile),
                "target": kwargs["project_target"],
                "explicit_python": str(kwargs.get("bootstrap_python") or ""),
                "explicit_manager": str(kwargs.get("uv_executable") or ""),
                "existing_runtime_python": str(existing_runtime_python or ""),
                "baseline": list(_project_requirements(project_root, project_target, profile)),
            }
            previous = _load_owned_contract_if_present(contract_path)
            previous_operation = _load_environment_operation(operation_path)
            if (
                profile.enabled
                and previous
                and previous.get("status") == "ready"
                and previous_operation.get("status") == "ready"
                and previous_operation.get("requested") == requested
                and previous.get("integrity")
                == _dependency_file_integrity(project_root)
            ):
                local = project_root / _portable_relative_path(
                    previous["environment"]["local_ref"], field="environment.local_ref"
                )
                probe = _probe_python(
                    _resolve_local_environment_python(local),
                    source="project_environment",
                )
                if probe.version == profile.python_version:
                    shared = previous.get("shared_store", {})
                    if shared.get("kind") == "runtime_profile":
                        _validate_contract_shared_profile(project_root, shared)
                    return ProjectPythonEnvironmentPreparation(
                        status="ready",
                        message=project_text(
                            validate_project_language(kwargs["language_code"]),
                            "env_ready",
                        ),
                        project_root=project_root,
                        workspace_root=Path(kwargs["workspace_root"]),
                        contract_path=contract_path,
                        manager=previous["manager"]["effective"],
                        local_environment_path=local,
                    )
            operation = {
                "schema_version": "1.0.0",
                "operation_id": uuid.uuid4().hex,
                "status": "preparing",
                "requested": requested,
                "active": previous.get("environment") if previous else None,
            }
            _atomic_write(
                operation_path,
                (json.dumps(operation, ensure_ascii=False, indent=2) + "\n").encode(
                    "utf-8"
                ),
            )
            result = _prepare_project_python_environment_unlocked(**kwargs)
            from .project_job import cancel_token

            token = cancel_token.get()
            if token is not None and token.is_set():
                result = replace(
                    result,
                    status="cancelled",
                    message="Project preparation cancelled; previous environment retained",
                )
            if result.status in {"failed", "action_required", "cancelled"} and previous:
                preserved = {
                    **previous,
                    "status": "prepared",
                    "diagnostics": [
                        *previous.get("diagnostics", []),
                        _diagnostic(
                            "requested_environment_not_active",
                            "warning",
                            result.message,
                        ),
                    ],
                }
                _write_contract(contract_path, preserved)
            operation["status"] = result.status
            operation["message"] = result.message
            if result.status == "ready":
                operation["active"] = _read_contract(contract_path)["environment"]
            _atomic_write(
                operation_path,
                (json.dumps(operation, ensure_ascii=False, indent=2) + "\n").encode(
                    "utf-8"
                ),
            )
            return result
        except (OSError, ValueError, ProjectPythonEnvironmentError) as exc:
            failed_operation = {
                "schema_version": "1.0.0",
                "operation_id": uuid.uuid4().hex,
                "status": "failed",
                "message": str(exc),
            }
            _atomic_write(
                operation_path, (json.dumps(failed_operation) + "\n").encode("utf-8")
            )
            return ProjectPythonEnvironmentPreparation(
                status="failed",
                message=str(exc),
                project_root=project_root,
                contract_path=contract_path if contract_path.exists() else None,
                diagnostics=(
                    _diagnostic("environment_preparation_failed", "error", str(exc)),
                ),
            )


def _prepare_project_python_environment_unlocked(
    *,
    project_dir: Path | str,
    workspace_root: Path | str,
    project_name: str,
    project_target: str,
    profile: object,
    language_code: str,
    settings_manager: object | None = None,
    uv_executable: Path | str | None = None,
    bootstrap_python: Path | str | None = None,
    install_missing: bool | None = None,
    existing_runtime_python: Path | str | None = None,
) -> ProjectPythonEnvironmentPreparation:
    """Create dependency metadata and the project's isolated environment.

    Existing unowned dependency files and virtual environments are preserved.
    Setup failures are returned as an explicit result so a successful canonical
    project save is not reported as rolled back.
    """

    language = validate_project_language(language_code)
    normalized_profile = _normalize_profile(profile)
    project_root, workspace = _validated_roots(project_dir, workspace_root)
    target = str(project_target or "").strip()
    if target not in _SUPPORTED_PROJECT_TARGETS:
        raise ProjectPythonEnvironmentError(
            f"Unsupported project target for Python environment: {target!r}"
        )
    shared_runtime_root = _shared_runtime_root(project_root, workspace)
    shared_cache = shared_runtime_root / "uv-cache"
    contract_path = project_root / PROJECT_ENVIRONMENT_CONTRACT_RELATIVE_PATH
    pyproject_path = project_root / "pyproject.toml"
    requirements_path = project_root / "requirements.txt"
    lock_path = project_root / "uv.lock"
    local_environment = project_root / ".venv"
    diagnostics: list[dict[str, str]] = []
    dependencies = _project_requirements(project_root, target, normalized_profile)
    shared_profile: _SharedRuntimeProfile | None = None
    previous_contract: dict[str, Any] | None = None
    if not normalized_profile.enabled:
        previous_contract = None
        try:
            previous_contract = _load_owned_contract_if_present(contract_path)
        except Exception:
            # A malformed/user-owned contract is never overwritten by a setting
            # toggle; the caller still receives an explicit disabled result.
            previous_contract = None
        previous_environment = (
            previous_contract.get("environment")
            if isinstance(previous_contract, dict)
            else None
        )
        if (
            isinstance(previous_environment, dict)
            and previous_environment.get("managed_by_screph") is True
        ):
            payload = _build_contract_payload(
                status="disabled",
                requested_manager=normalized_profile.manager,
                effective_manager="",
                manager_version="",
                project_root=project_root,
                workspace=workspace,
                target=target,
                local_environment=local_environment,
                shared_cache=shared_cache,
                python_probe=None,
                dependencies=dependencies,
                project_dependencies=(),
                requirements_managed=False,
                storage_mode="unavailable",
                environment_managed=True,
                shared_profile=None,
                diagnostics=(
                    _diagnostic(
                        "environment_preparation_disabled",
                        "info",
                        project_text(
                            language,
                            "env_preparation_disabled_diagnostic",
                        ),
                    ),
                ),
            )
            _write_contract(contract_path, payload)
        return ProjectPythonEnvironmentPreparation(
            status="disabled",
            message=project_text(language, "env_preparation_disabled"),
            project_root=project_root,
            workspace_root=workspace,
            contract_path=contract_path if contract_path.exists() else None,
        )
    environment_owned = False
    environment_present_before = os.path.lexists(local_environment)

    try:
        previous_contract = _load_owned_contract_if_present(contract_path)
        previous_environment = (
            previous_contract.get("environment")
            if isinstance(previous_contract, dict)
            else None
        )
        environment_owned = bool(
            isinstance(previous_environment, dict)
            and previous_environment.get("managed_by_screph") is True
        )
        if environment_owned:
            local_environment = project_root / _portable_relative_path(
                previous_environment["local_ref"], field="environment.local_ref"
            )
            environment_present_before = os.path.lexists(local_environment)
        if environment_present_before and not environment_owned:
            dependencies = _project_requirements(project_root, target, normalized_profile)
            _prepare_dependency_files_without_environment(
                project_root=project_root,
                project_name=project_name,
                profile=normalized_profile,
                dependencies=dependencies,
                diagnostics=diagnostics,
                language_code=language,
            )
            diagnostics.append(
                _diagnostic(
                    "existing_environment_preserved",
                    "warning",
                    project_text(
                        language,
                        "env_existing_environment_diagnostic",
                    ),
                )
            )
            payload = _build_contract_payload(
                status="preserved",
                requested_manager=normalized_profile.manager,
                effective_manager="external",
                manager_version="",
                project_root=project_root,
                workspace=workspace,
                target=target,
                local_environment=local_environment,
                shared_cache=shared_cache,
                python_probe=None,
                dependencies=dependencies,
                project_dependencies=(),
                requirements_managed=False,
                storage_mode="external_environment_preserved",
                environment_managed=False,
                shared_profile=None,
                diagnostics=diagnostics,
            )
            _write_contract(contract_path, payload)
            return ProjectPythonEnvironmentPreparation(
                status="preserved",
                message=project_text(language, "env_existing_environment"),
                manager="external",
                project_root=project_root,
                workspace_root=workspace,
                local_environment_path=local_environment,
                shared_cache_path=shared_cache,
                contract_path=contract_path,
                pyproject_path=pyproject_path if pyproject_path.exists() else None,
                requirements_path=(
                    requirements_path if requirements_path.exists() else None
                ),
                lock_path=lock_path if lock_path.exists() else None,
                diagnostics=tuple(diagnostics),
            )

        should_install_missing = (
            bool(install_missing)
            if install_missing is not None
            else normalized_profile.missing_component_action == "install"
        )
        should_ask = (
            install_missing is not True
            and normalized_profile.missing_component_action == "ask"
        )

        uv_path, uv_version = _resolve_uv(
            requested_manager=normalized_profile.manager,
            explicit=uv_executable,
            settings_manager=settings_manager,
        )
        effective_manager = (
            "uv"
            if normalized_profile.manager == "uv" or uv_path is not None
            else "venv"
        )
        if effective_manager == "uv" and uv_path is None:
            # uv itself cannot be bootstrapped by the project adapter without
            # introducing another package-manager policy.  Surface the missing
            # tool to the GUI even for ``install`` so the user can select an
            # existing executable; ``fail`` remains a deliberate hard stop.
            if should_ask or should_install_missing:
                return _action_required_preparation(
                    project_root=project_root,
                    workspace=workspace,
                    shared_cache=shared_cache,
                    message=project_text(language, "env_uv_missing_action"),
                    missing_components=(
                        {
                            "id": "uv",
                            "title": "uv",
                            "kind": "tool",
                            "requested_version": "",
                            "installable": False,
                            "network_allowed": False,
                        },
                    ),
                    available_python_paths=(),
                )
            raise ProjectPythonEnvironmentError(
                project_text(language, "env_uv_missing_error")
            )

        installer_uv = uv_path
        if installer_uv is None:
            installer_uv, _installer_uv_version = _resolve_uv(
                requested_manager="auto",
                explicit=uv_executable,
                settings_manager=settings_manager,
            )

        selected_existing_runtime = existing_runtime_python
        if selected_existing_runtime is None:
            selected_existing_runtime = _external_runtime_python_from_contract(
                previous_contract,
                project_root=project_root,
            )
        bootstrap, available_python_paths = _resolve_bootstrap_python(
            settings_manager=settings_manager,
            explicit=bootstrap_python or selected_existing_runtime,
            target=target,
            requested_version=normalized_profile.python_version,
            uv_path=installer_uv,
            shared_runtime_root=shared_runtime_root,
        )
        if bootstrap is None and should_install_missing:
            if installer_uv is None:
                raise ProjectPythonEnvironmentError(
                    project_text(language, "env_python_install_unavailable")
                )
            bootstrap = _install_managed_python(
                uv_path=installer_uv,
                requested_version=normalized_profile.python_version,
                shared_runtime_root=shared_runtime_root,
                shared_cache=shared_cache,
                allow_network=normalized_profile.allow_network,
                timeout=normalized_profile.setup_timeout_seconds,
                language_code=language,
            )
        if bootstrap is None:
            if should_ask:
                return _action_required_preparation(
                    project_root=project_root,
                    workspace=workspace,
                    shared_cache=shared_cache,
                    message=project_text(
                        language,
                        "env_python_missing_action",
                    ).format(version=normalized_profile.python_version),
                    missing_components=(
                        {
                            "id": "python",
                            "title": "Python",
                            "kind": "python",
                            "requested_version": normalized_profile.python_version,
                            "installable": installer_uv is not None,
                            "network_allowed": normalized_profile.allow_network,
                        },
                    ),
                    available_python_paths=available_python_paths,
                )
            raise ProjectPythonEnvironmentError(
                project_text(language, "env_python_missing_error").format(
                    version=normalized_profile.python_version
                )
            )

        shared_runtime_root.mkdir(parents=True, exist_ok=True)
        if _is_link_like(shared_runtime_root):
            raise ProjectPythonEnvironmentError(
                f"Shared Python runtime root must not be a link: {shared_runtime_root}"
            )

        profile_id = _shared_profile_id(
            python_version=bootstrap.version,
            dependencies=dependencies,
            source_identity=(
                "external:"
                + str(Path(selected_existing_runtime).expanduser().absolute())
                if selected_existing_runtime is not None
                else "managed"
            ),
        )
        shared_profile_root = shared_runtime_root / "profiles" / profile_id
        shared_profile = (
            None
            if selected_existing_runtime is not None
            else _load_shared_runtime_profile(
                root=shared_profile_root,
                profile_id=profile_id,
                python_version=bootstrap.version,
                dependencies=dependencies,
            )
        )
        if (
            selected_existing_runtime is not None
            and normalized_profile.sync_dependencies
        ):
            existing_probe = _probe_python(
                Path(selected_existing_runtime),
                source="existing_runtime",
            )
            if existing_probe.version != normalized_profile.python_version:
                raise ProjectPythonEnvironmentError(
                    "Selected existing runtime Python does not match the requested version"
                )
            try:
                _assert_requirement_versions(existing_probe.executable, dependencies)
            except ProjectPythonEnvironmentError:
                if should_install_missing:
                    # The selected interpreter is only a bootstrap source in
                    # this branch.  Missing packages must never be installed
                    # into it; publish a normal managed profile instead.
                    selected_existing_runtime = None
                    profile_id = _shared_profile_id(
                        python_version=bootstrap.version,
                        dependencies=dependencies,
                        source_identity="managed",
                    )
                    shared_profile_root = shared_runtime_root / "profiles" / profile_id
                    shared_profile = None
                elif should_ask:
                    return _action_required_preparation(
                        project_root=project_root,
                        workspace=workspace,
                        shared_cache=shared_cache,
                        message=project_text(
                            language,
                            "env_existing_python_missing_packages",
                        ),
                        missing_components=_missing_dependency_components(
                            dependencies,
                            network_allowed=normalized_profile.allow_network,
                        ),
                        available_python_paths=(str(existing_probe.executable),),
                    )
                else:
                    raise
            else:
                shared_profile_root.parent.mkdir(parents=True, exist_ok=True)
                if _is_link_like(shared_profile_root.parent):
                    raise ProjectPythonEnvironmentError(
                        "Shared runtime profiles root must not be a link"
                    )
                with _exclusive_profile_lock(
                    shared_profile_root.parent / f".{profile_id}.install.lock",
                    timeout=normalized_profile.setup_timeout_seconds,
                ):
                    shared_profile = _prepare_external_runtime_profile(
                        root=shared_profile_root,
                        profile_id=profile_id,
                        python_probe=existing_probe,
                        dependencies=dependencies,
                        site_packages=_site_packages_for_python(
                            existing_probe.executable
                        ),
                    )
        if normalized_profile.sync_dependencies and shared_profile is None:
            if should_install_missing or not dependencies:
                shared_profile = _prepare_shared_runtime_profile(
                    root=shared_profile_root,
                    profile_id=profile_id,
                    bootstrap=bootstrap,
                    dependencies=dependencies,
                    effective_manager=effective_manager,
                    uv_path=installer_uv if effective_manager == "uv" else None,
                    shared_cache=shared_cache,
                    profile=normalized_profile,
                    language_code=language,
                )
            elif should_ask:
                missing = _missing_dependency_components(
                    dependencies,
                    network_allowed=normalized_profile.allow_network,
                )
                if not missing:
                    missing = (
                        {
                            "id": "shared-runtime-profile",
                            "title": project_text(
                                language,
                                "env_shared_profile_title",
                            ),
                            "kind": "runtime_profile",
                            "requested_version": bootstrap.version,
                            "installable": True,
                            "network_allowed": normalized_profile.allow_network,
                        },
                    )
                return _action_required_preparation(
                    project_root=project_root,
                    workspace=workspace,
                    shared_cache=shared_cache,
                    message=project_text(
                        language,
                        "env_shared_profile_missing_action",
                    ),
                    missing_components=missing,
                    available_python_paths=available_python_paths,
                )
            else:
                raise ProjectPythonEnvironmentError(
                    project_text(language, "env_shared_profile_missing_error")
                )

        project_dependencies, pyproject_owned = _prepare_pyproject(
            project_root=project_root,
            project_name=project_name,
            project_target=target,
            profile=normalized_profile,
            python_probe=bootstrap,
            diagnostics=diagnostics,
            explicit_dependencies=(),
            language_code=language,
        )
        pyproject_digest = _file_sha256(pyproject_path)
        compatibility_dependencies = _deduplicate_requirements(
            (*dependencies, *project_dependencies)
        )
        sync_project_dependencies = (
            normalized_profile.sync_dependencies and pyproject_owned
        )
        if normalized_profile.sync_dependencies and not pyproject_owned:
            diagnostics.append(
                _diagnostic(
                    "unowned_dependency_configuration_not_executed",
                    "warning",
                    project_text(language, "env_unowned_pyproject"),
                )
            )

        shared_cache.mkdir(parents=True, exist_ok=True)
        if _is_link_like(shared_cache):
            raise ProjectPythonEnvironmentError(
                f"Shared Python cache root must not be a link: {shared_cache}"
            )

        # Build at its final path: moving a venv invalidates console scripts.
        # Retain the previous environment for existing runs and failed upgrades.
        if environment_present_before and environment_owned:
            local_environment = (
                project_root / ".screph" / "environments" / uuid.uuid4().hex
            )
        local_environment.parent.mkdir(parents=True, exist_ok=True)

        if effective_manager == "uv":
            assert uv_path is not None
            _prepare_uv_configuration(
                project_root=project_root,
                shared_cache=shared_cache,
                diagnostics=diagnostics,
                language_code=language,
            )
            _prepare_with_uv(
                environment_path=local_environment,
                uv_path=uv_path,
                bootstrap=bootstrap,
                project_root=project_root,
                shared_cache=shared_cache,
                profile=normalized_profile,
                sync_dependencies=sync_project_dependencies,
            )
            storage_mode = "shared_runtime_profile_with_project_overlay"
        else:
            _prepare_with_stdlib_venv(
                environment_path=local_environment,
                bootstrap=bootstrap,
                project_root=project_root,
                shared_cache=shared_cache,
                dependencies=project_dependencies,
                profile=normalized_profile,
                sync_dependencies=sync_project_dependencies,
            )
            uv_version = ""
            storage_mode = "shared_runtime_profile_with_project_overlay"
            diagnostics.append(
                _diagnostic(
                    "stdlib_project_overlay",
                    "info",
                    project_text(language, "env_stdlib_overlay"),
                )
            )

        if _file_sha256(pyproject_path) != pyproject_digest:
            raise ProjectPythonEnvironmentError(
                "Dependency input changed during preparation; candidate was not activated"
            )
        lock_digest = _file_sha256(lock_path) if lock_path.is_file() else None
        local_python = _resolve_local_environment_python(local_environment)
        local_probe = _probe_python(local_python, source="project_environment")
        if local_probe.version != bootstrap.version:
            raise ProjectPythonEnvironmentError(
                "Project overlay Python differs from the requested exact runtime version."
            )
        if shared_profile is not None:
            _link_shared_runtime_profile(
                local_python=local_probe.executable,
                shared_profile=shared_profile,
            )
        _link_screph_application_runtime(
            local_python=local_probe.executable,
            project_target=target,
            diagnostics=diagnostics,
            language_code=language,
        )

        if sync_project_dependencies:
            _smoke_project_runtime(
                local_python=local_probe.executable,
                dependencies=compatibility_dependencies,
                project_target=target,
            )

        status = "ready" if sync_project_dependencies else "prepared"
        export_dependencies = compatibility_dependencies
        if status == "ready":
            # The local interpreter already sees the baseline through .pth.
            # Snapshot effective precedence once; do not merge shadowed versions.
            export_dependencies = _installed_distribution_snapshot(
                local_probe.executable
            )
        requirements_managed = _prepare_requirements(
            project_root=project_root,
            profile=normalized_profile,
            dependencies=export_dependencies,
            previous_contract=previous_contract,
            language_code=language,
        )
        if not normalized_profile.sync_dependencies:
            diagnostics.append(
                _diagnostic(
                    "dependency_sync_disabled",
                    "info",
                    project_text(language, "env_dependency_sync_disabled"),
                )
            )
        if pyproject_path.exists() and not pyproject_owned:
            diagnostics.append(
                _diagnostic(
                    "existing_pyproject_preserved",
                    "info",
                    project_text(language, "env_existing_pyproject"),
                )
            )

        if (
            _file_sha256(pyproject_path) != pyproject_digest
            or (_file_sha256(lock_path) if lock_path.is_file() else None) != lock_digest
        ):
            raise ProjectPythonEnvironmentError(
                "Dependency input or lock changed before publication; candidate was not activated"
            )
        payload = _build_contract_payload(
            status=status,
            requested_manager=normalized_profile.manager,
            effective_manager=effective_manager,
            manager_version=uv_version,
            project_root=project_root,
            workspace=workspace,
            target=target,
            local_environment=local_environment,
            shared_cache=shared_cache,
            python_probe=local_probe,
            dependencies=dependencies,
            project_dependencies=project_dependencies,
            requirements_managed=requirements_managed,
            storage_mode=storage_mode,
            environment_managed=True,
            shared_profile=shared_profile,
            diagnostics=diagnostics,
        )
        _write_contract(contract_path, payload)
        return ProjectPythonEnvironmentPreparation(
            status=status,
            message=project_text(
                language,
                "env_ready" if status == "ready" else "env_prepared",
            ),
            manager=effective_manager,
            project_root=project_root,
            workspace_root=workspace,
            local_environment_path=local_environment,
            shared_cache_path=shared_cache,
            contract_path=contract_path,
            pyproject_path=pyproject_path if pyproject_path.exists() else None,
            requirements_path=(
                requirements_path if requirements_path.exists() else None
            ),
            lock_path=lock_path if lock_path.exists() else None,
            shared_profile_path=(shared_profile.root if shared_profile else None),
            diagnostics=tuple(diagnostics),
        )
    except Exception as exc:
        diagnostics.append(_diagnostic("environment_setup_failed", "error", str(exc)))
        payload = _build_contract_payload(
            status="failed",
            requested_manager=normalized_profile.manager,
            effective_manager="",
            manager_version="",
            project_root=project_root,
            workspace=workspace,
            target=target,
            local_environment=local_environment,
            shared_cache=shared_cache,
            python_probe=None,
            dependencies=dependencies,
            project_dependencies=(),
            requirements_managed=False,
            storage_mode="unavailable",
            environment_managed=(
                environment_owned
                or (
                    not environment_present_before
                    and os.path.lexists(local_environment)
                )
            ),
            shared_profile=shared_profile,
            diagnostics=diagnostics,
        )
        try:
            _write_contract(contract_path, payload)
        except Exception:
            pass
        return ProjectPythonEnvironmentPreparation(
            status="failed",
            message=project_text(language, "env_setup_failed").format(error=exc),
            project_root=project_root,
            workspace_root=workspace,
            local_environment_path=(
                local_environment if local_environment.exists() else None
            ),
            shared_cache_path=shared_cache,
            contract_path=contract_path if contract_path.exists() else None,
            pyproject_path=pyproject_path if pyproject_path.exists() else None,
            requirements_path=(
                requirements_path if requirements_path.exists() else None
            ),
            lock_path=lock_path if lock_path.exists() else None,
            shared_profile_path=(shared_profile.root if shared_profile else None),
            diagnostics=tuple(diagnostics),
        )


def load_project_python_environment(
    project_dir: Path | str,
) -> LoadedProjectPythonEnvironment | None:
    project_root = environment_root_for_directory(project_dir)
    contract_path = project_root / PROJECT_ENVIRONMENT_CONTRACT_RELATIVE_PATH
    if not contract_path.exists():
        return None
    payload = _read_contract(contract_path)
    _validate_contract_payload(payload)
    operation_path = project_root / ".screph/environment-operation.json"
    if operation_path.exists():
        operation = _load_environment_operation(operation_path)
        if (
            operation.get("status")
            in {"preparing", "failed", "cancelled", "action_required"}
            and payload.get("status") == "ready"
        ):
            payload = {
                **payload,
                "status": "prepared",
                "diagnostics": [
                    *payload.get("diagnostics", []),
                    _diagnostic(
                        "environment_operation_incomplete",
                        "warning",
                        "Requested environment preparation is incomplete; inspect or retry the operation.",
                    ),
                ],
            }
    if payload.get("status") == "ready" and payload.get(
        "integrity"
    ) != _dependency_file_integrity(project_root):
        payload = {
            **payload,
            "status": "prepared",
            "diagnostics": [
                *payload.get("diagnostics", []),
                _diagnostic(
                    "environment_metadata_stale",
                    "warning",
                    "Dependency metadata changed; prepare and verify the environment before running.",
                ),
            ],
        }
    return LoadedProjectPythonEnvironment(
        project_root=project_root,
        contract_path=contract_path,
        payload=payload,
    )


def find_project_python_environment(
    path: Path | str,
    *,
    max_parents: int = 8,
) -> LoadedProjectPythonEnvironment | None:
    candidate = safe_project_path(path)
    current = candidate if candidate.is_dir() else candidate.parent
    for _ in range(max(1, int(max_parents))):
        loaded = load_project_python_environment(current)
        if loaded is not None:
            return loaded
        if any(
            (current / name).exists()
            for name in ("SOURCE_PROJECT.json", ".screph-result.json", "pyproject.toml")
        ):
            return None
        if current.parent == current:
            break
        current = current.parent
    return None


def project_python_command_for_path(path: Path | str) -> list[str] | None:
    loaded = find_project_python_environment(path)
    if loaded is None:
        return None
    if not loaded.ready:
        status = str(loaded.payload.get("status") or "unknown")
        raise ProjectPythonEnvironmentError(
            f"Project Python environment is not ready (status={status})."
        )
    local_ref = _portable_relative_path(
        loaded.local_environment_ref,
        field="environment.local_ref",
    )
    python_path = _resolve_local_environment_python(loaded.project_root / local_ref)
    probe = _probe_python(python_path, source="project_environment")
    expected = loaded.payload.get("environment")
    expected_version = (
        str(expected.get("python_version") or "") if isinstance(expected, dict) else ""
    )
    if expected_version and probe.version != expected_version:
        raise ProjectPythonEnvironmentError(
            "Project Python interpreter no longer matches its environment contract."
        )
    shared_store = loaded.payload.get("shared_store")
    if isinstance(shared_store, dict) and shared_store.get("kind") == "runtime_profile":
        _validate_contract_shared_profile(loaded.project_root, shared_store)
    return [str(probe.executable)]


def _validate_contract_shared_profile(
    project_root: Path,
    shared_store: Mapping[str, Any],
) -> None:
    relative = _portable_relative_path(
        str(shared_store.get("relative_ref") or ""),
        field="shared_store.relative_ref",
        allow_parent=True,
    )
    root = (project_root / relative).resolve(strict=True)
    if _is_link_like(root):
        raise ProjectPythonEnvironmentError(
            "Shared runtime profile root must not be a link"
        )
    manifest_path = root / ".screph-runtime-profile.json"
    data = _read_bounded(manifest_path, _MAX_PROFILE_MANIFEST_BYTES)
    expected_digest = str(shared_store.get("manifest_sha256") or "")
    if expected_digest and hashlib.sha256(data).hexdigest() != expected_digest:
        raise ProjectPythonEnvironmentError(
            "Shared runtime profile manifest digest does not match the project contract"
        )
    try:
        manifest = json.loads(data)
    except Exception as exc:
        raise ProjectPythonEnvironmentError(
            "Shared runtime profile manifest is invalid"
        ) from exc
    if not isinstance(manifest, dict) or manifest.get("profile_id") != shared_store.get(
        "profile_id"
    ):
        raise ProjectPythonEnvironmentError(
            "Shared runtime profile identity does not match the project contract"
        )


def _action_required_preparation(
    *,
    project_root: Path,
    workspace: Path,
    shared_cache: Path,
    message: str,
    missing_components: Sequence[Mapping[str, object]],
    available_python_paths: Sequence[str],
) -> ProjectPythonEnvironmentPreparation:
    return ProjectPythonEnvironmentPreparation(
        status="action_required",
        message=message,
        project_root=project_root,
        workspace_root=workspace,
        shared_cache_path=shared_cache,
        missing_components=tuple(dict(item) for item in missing_components),
        available_python_paths=tuple(str(item) for item in available_python_paths),
    )


def _external_runtime_python_from_contract(
    contract: Mapping[str, Any] | None,
    *,
    project_root: Path,
) -> Path | None:
    """Resolve the saved external selection; corruption requires explicit repair."""

    if not isinstance(contract, Mapping):
        return None
    environment = contract.get("environment", {})
    if environment.get("python_source") != "existing_runtime":
        return None
    shared_store = contract.get("shared_store")
    if (
        not isinstance(shared_store, Mapping)
        or shared_store.get("kind") != "runtime_profile"
    ):
        raise ProjectPythonEnvironmentError(
            "Selected external runtime profile is missing"
        )
    try:
        relative = _portable_relative_path(
            str(shared_store.get("relative_ref") or ""),
            field="shared_store.relative_ref",
            allow_parent=True,
        )
        root = safe_project_path(project_root / relative)
        manifest_path = root / ".screph-runtime-profile.json"
        data = _read_bounded(manifest_path, _MAX_PROFILE_MANIFEST_BYTES)
        if hashlib.sha256(data).hexdigest() != shared_store.get("manifest_sha256"):
            raise ValueError("profile manifest digest changed")
        payload = json.loads(data)
        if (
            not isinstance(payload, Mapping)
            or payload.get("external") is not True
            or payload.get("profile_id") != shared_store.get("profile_id")
            or not isinstance(payload.get("external_python"), str)
            or not payload["external_python"]
        ):
            raise ValueError(
                "profile descriptor does not identify the selected runtime"
            )
        candidate = Path(payload["external_python"]).expanduser().absolute()
        if not candidate.is_file():
            raise ValueError("selected Python is unavailable")
        return candidate
    except (OSError, ValueError, ProjectPythonEnvironmentError) as exc:
        raise ProjectPythonEnvironmentError(
            f"Selected external runtime is unavailable or changed; select it again: {exc}"
        ) from exc


def _missing_dependency_components(
    dependencies: Sequence[str],
    *,
    network_allowed: bool = True,
) -> tuple[dict[str, object], ...]:
    result: list[dict[str, object]] = []
    for raw in dependencies:
        requirement = Requirement(raw)
        if requirement.marker is not None and not requirement.marker.evaluate():
            continue
        result.append(
            {
                "id": canonicalize_name(requirement.name),
                "title": requirement.name,
                "kind": "python_package",
                "requested_version": str(requirement.specifier).lstrip("="),
                "installable": True,
                "network_allowed": bool(network_allowed),
            }
        )
    return tuple(result)


def _shared_profile_id(
    *,
    python_version: str,
    dependencies: Sequence[str],
    source_identity: str = "managed",
) -> str:
    identity = json.dumps(
        {
            "schema": 1,
            "python_version": python_version,
            "dependencies": list(dependencies),
            "source_identity": source_identity,
            "platform": sys.platform,
            "machine": platform.machine(),
            "architecture": os.environ.get("PROCESSOR_ARCHITEW6432")
            or os.environ.get("PROCESSOR_ARCHITECTURE", ""),
        },
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(identity).hexdigest()[:16]
    version_token = python_version.replace(".", "-")
    return f"py-{version_token}-{digest}"


def _load_shared_runtime_profile(
    *,
    root: Path,
    profile_id: str,
    python_version: str,
    dependencies: Sequence[str],
) -> _SharedRuntimeProfile | None:
    manifest_path = root / ".screph-runtime-profile.json"
    if not manifest_path.exists():
        return None
    if _is_link_like(root) or manifest_path.is_symlink() or not manifest_path.is_file():
        raise ProjectPythonEnvironmentError(
            f"Shared runtime profile has an unsafe layout: {root}"
        )
    try:
        payload = json.loads(_read_bounded(manifest_path, _MAX_PROFILE_MANIFEST_BYTES))
    except Exception as exc:
        raise ProjectPythonEnvironmentError(
            f"Shared runtime profile manifest is invalid: {manifest_path}: {exc}"
        ) from exc
    expected = {
        "profile_id": profile_id,
        "python_version": python_version,
        "dependencies": list(dependencies),
        "status": "ready",
    }
    if not isinstance(payload, dict) or any(
        payload.get(key) != value for key, value in expected.items()
    ):
        raise ProjectPythonEnvironmentError(
            f"Shared runtime profile identity does not match its path: {root}"
        )
    external = bool(payload.get("external", False))
    if external:
        if not isinstance(payload.get("external"), bool):
            raise ProjectPythonEnvironmentError(
                "Shared runtime profile external flag is invalid"
            )
        python_path = Path(str(payload.get("external_python") or "")).expanduser()
        if not python_path.is_file():
            raise ProjectPythonEnvironmentError(
                f"External runtime Python is unavailable: {python_path}"
            )
    else:
        python_path = _resolve_local_environment_python(root)
    probe = _probe_python(
        python_path,
        source="existing_runtime" if external else "shared_runtime_profile",
    )
    if probe.version != python_version:
        raise ProjectPythonEnvironmentError(
            f"Shared runtime profile Python version changed: {root}"
        )
    expected_python_digest = str(payload.get("python_sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_python_digest):
        raise ProjectPythonEnvironmentError(
            f"Shared runtime profile Python digest is missing: {root}"
        )
    if _file_sha256(probe.executable) != expected_python_digest:
        raise ProjectPythonEnvironmentError(
            f"Shared runtime profile Python executable changed: {root}"
        )
    _assert_requirement_versions(probe.executable, dependencies)
    resolved = _installed_distribution_snapshot(probe.executable)
    if payload.get("resolved_dependencies") != list(resolved):
        raise ProjectPythonEnvironmentError(
            f"Shared runtime profile package snapshot changed: {root}"
        )
    resolved_digest = hashlib.sha256("\n".join(resolved).encode("utf-8")).hexdigest()
    if payload.get("resolved_sha256") != resolved_digest:
        raise ProjectPythonEnvironmentError(
            f"Shared runtime profile package snapshot digest changed: {root}"
        )
    site_packages = (
        Path(str(payload.get("external_site_packages") or "")).expanduser()
        if external
        else _site_packages_for_python(probe.executable)
    )
    if not site_packages.is_dir():
        raise ProjectPythonEnvironmentError(
            f"Shared runtime site-packages are unavailable: {site_packages}"
        )
    return _SharedRuntimeProfile(
        profile_id=profile_id,
        root=root.resolve(strict=True),
        python=probe.executable,
        site_packages=site_packages.resolve(strict=True),
        python_source=str(payload.get("python_source") or ""),
        external=external,
    )


def _prepare_external_runtime_profile(
    *,
    root: Path,
    profile_id: str,
    python_probe: _PythonProbe,
    dependencies: Sequence[str],
    site_packages: Path,
) -> _SharedRuntimeProfile:
    profiles_root = root.parent
    profiles_root.mkdir(parents=True, exist_ok=True)
    if _is_link_like(profiles_root):
        raise ProjectPythonEnvironmentError(
            f"Shared runtime profiles root must not be a link: {profiles_root}"
        )
    if root.exists():
        existing = _load_shared_runtime_profile(
            root=root,
            profile_id=profile_id,
            python_version=python_probe.version,
            dependencies=dependencies,
        )
        if existing is not None:
            return existing
        raise ProjectPythonEnvironmentError(
            f"Shared runtime profile descriptor already exists: {root}"
        )
    resolved = _installed_distribution_snapshot(python_probe.executable)
    manifest = {
        "schema_version": 1,
        "status": "ready",
        "external": True,
        "profile_id": profile_id,
        "python_version": python_probe.version,
        "python_source": "existing_runtime",
        "python_sha256": _file_sha256(python_probe.executable),
        "external_python": str(python_probe.executable),
        "external_site_packages": str(site_packages.resolve(strict=True)),
        "dependencies": list(dependencies),
        "resolved_dependencies": list(resolved),
        "resolved_sha256": hashlib.sha256(
            "\n".join(resolved).encode("utf-8")
        ).hexdigest(),
        "manager": "external",
    }
    temporary = profiles_root / f".e-{uuid.uuid4().hex[:8]}"
    temporary.mkdir(parents=True, exist_ok=False)
    try:
        _atomic_write(
            temporary / ".screph-runtime-profile.json",
            (
                json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2)
                + "\n"
            ).encode("utf-8"),
        )
        os.replace(
            _extended_windows_path(temporary),
            _extended_windows_path(root),
        )
    finally:
        if temporary.exists():
            _remove_profile_install_temporary(temporary, profiles_root)
    loaded = _load_shared_runtime_profile(
        root=root,
        profile_id=profile_id,
        python_version=python_probe.version,
        dependencies=dependencies,
    )
    if loaded is None:
        raise ProjectPythonEnvironmentError(
            "External runtime profile descriptor disappeared after publication"
        )
    return loaded


def _prepare_shared_runtime_profile(
    *,
    root: Path,
    profile_id: str,
    bootstrap: _PythonProbe,
    dependencies: Sequence[str],
    effective_manager: str,
    uv_path: Path | None,
    shared_cache: Path,
    profile: _EnvironmentProfile,
    language_code: str,
) -> _SharedRuntimeProfile:
    language = validate_project_language(language_code)
    profiles_root = root.parent
    profiles_root.mkdir(parents=True, exist_ok=True)
    if _is_link_like(profiles_root):
        raise ProjectPythonEnvironmentError(
            f"Shared runtime profiles root must not be a link: {profiles_root}"
        )
    lock_path = profiles_root / f".{profile_id}.install.lock"
    with _exclusive_profile_lock(lock_path, timeout=profile.setup_timeout_seconds):
        existing = _load_shared_runtime_profile(
            root=root,
            profile_id=profile_id,
            python_version=bootstrap.version,
            dependencies=dependencies,
        )
        if existing is not None:
            return existing
        operation_path = root / ".screph-profile-preparing.json"
        if root.exists():
            if not operation_path.is_file() or _is_link_like(root):
                raise ProjectPythonEnvironmentError(
                    project_text(language, "env_unfinished_shared_profile").format(
                        path=root
                    )
                )
            interrupted = json.loads(_read_bounded(operation_path, _MAX_CONTRACT_BYTES))
            if interrupted != {"profile_id": profile_id, "status": "preparing"}:
                raise ProjectPythonEnvironmentError(
                    "Unrecognized incomplete shared profile; preserved"
                )
            safe_project_path(root)
            root.rename(profiles_root / f".failed-{profile_id}-{uuid.uuid4().hex}")
        root.mkdir()
        _atomic_write(
            operation_path,
            json.dumps({"profile_id": profile_id, "status": "preparing"}).encode(
                "utf-8"
            ),
        )
        if uv_path is not None:
            argv = [
                str(uv_path),
                "venv",
                str(root),
                "--allow-existing",
                "--python",
                str(bootstrap.executable),
                "--no-python-downloads",
                "--no-config",
                "--cache-dir",
                str(shared_cache),
            ]
            _run_checked(
                argv,
                cwd=profiles_root,
                env=_environment_for_package_manager(shared_cache, profile),
                timeout=profile.setup_timeout_seconds,
                label="shared runtime profile creation",
            )
        else:
            _run_checked(
                [str(bootstrap.executable), "-m", "venv", str(root)],
                cwd=profiles_root,
                env=os.environ.copy(),
                timeout=profile.setup_timeout_seconds,
                label="shared runtime profile creation",
            )
        profile_python = _resolve_local_environment_python(root)
        active_dependencies = tuple(
            item
            for item in dependencies
            if Requirement(item).marker is None or Requirement(item).marker.evaluate()
        )
        if active_dependencies:
            if uv_path is not None:
                argv = [
                    str(uv_path),
                    "pip",
                    "install",
                    "--python",
                    str(profile_python),
                    "--no-config",
                    "--cache-dir",
                    str(shared_cache),
                    *active_dependencies,
                ]
                if not profile.allow_network:
                    argv.append("--offline")
            else:
                argv = [
                    str(profile_python),
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    *active_dependencies,
                ]
                if not profile.allow_network:
                    argv.append("--no-index")
            _run_checked(
                argv,
                cwd=profiles_root,
                env=_environment_for_package_manager(shared_cache, profile),
                timeout=profile.setup_timeout_seconds,
                label="shared runtime dependency installation",
            )
        _assert_requirement_versions(profile_python, dependencies)
        resolved = _installed_distribution_snapshot(profile_python)
        resolved_digest = hashlib.sha256(
            "\n".join(resolved).encode("utf-8")
        ).hexdigest()
        manifest = {
            "schema_version": 1,
            "status": "ready",
            "profile_id": profile_id,
            "python_version": bootstrap.version,
            "python_source": bootstrap.source,
            # Validate the executable that consumers will actually run.
            # A venv may copy, hard-link or wrap the bootstrap executable;
            # hashing the bootstrap path here would make a valid profile
            # look corrupt on platforms where those bytes differ.
            "python_sha256": _file_sha256(profile_python),
            "bootstrap_python_sha256": _file_sha256(bootstrap.executable),
            "dependencies": list(dependencies),
            "resolved_dependencies": list(resolved),
            "resolved_sha256": resolved_digest,
            "manager": effective_manager,
        }
        _atomic_write(
            root / ".screph-runtime-profile.json",
            (
                json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2)
                + "\n"
            ).encode("utf-8"),
        )
        operation_path.unlink()
    loaded = _load_shared_runtime_profile(
        root=root,
        profile_id=profile_id,
        python_version=bootstrap.version,
        dependencies=dependencies,
    )
    if loaded is None:
        raise ProjectPythonEnvironmentError(
            "Shared runtime profile disappeared after installation"
        )
    return loaded


class _exclusive_profile_lock(AdvisoryFileLock):
    def __init__(self, path: Path, *, timeout: int) -> None:
        super().__init__(path, timeout_seconds=max(1, int(timeout)))


def _remove_profile_install_temporary(path: Path, profiles_root: Path) -> None:
    resolved = path.resolve(strict=False)
    root = profiles_root.resolve(strict=True)
    if (
        resolved.parent != root
        or re.fullmatch(r"\.[ie]-[0-9a-f]{8}", resolved.name) is None
    ):
        raise ProjectPythonEnvironmentError(
            f"Refusing to remove an unexpected runtime profile path: {resolved}"
        )
    shutil.rmtree(resolved)


def _site_packages_for_python(python_path: Path) -> Path:
    completed = subprocess.run(
        [
            str(python_path),
            "-I",
            "-c",
            "import json,site;print(json.dumps(site.getsitepackages()))",
        ],
        cwd=str(python_path.parent),
        shell=False,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if completed.returncode != 0:
        raise ProjectPythonEnvironmentError(
            f"Cannot locate site-packages for {python_path}"
        )
    try:
        values = json.loads(completed.stdout)
    except Exception as exc:
        raise ProjectPythonEnvironmentError(
            f"Invalid site-packages response from {python_path}"
        ) from exc
    candidates = values if isinstance(values, list) else ()
    for value in candidates:
        candidate = Path(str(value)).resolve(strict=False)
        if candidate.is_dir() and candidate.name.casefold() == "site-packages":
            return candidate.resolve(strict=True)
    for value in candidates:
        candidate = Path(str(value)).resolve(strict=False)
        if candidate.is_dir() and (candidate / "site-packages").is_dir():
            return (candidate / "site-packages").resolve(strict=True)
    raise ProjectPythonEnvironmentError(
        f"Python environment has no site-packages directory: {python_path}"
    )


def _assert_requirement_versions(
    python_path: Path,
    requirements: Sequence[str],
) -> None:
    active = tuple(
        Requirement(item)
        for item in requirements
        if Requirement(item).marker is None or Requirement(item).marker.evaluate()
    )
    if not active:
        return
    names = [item.name for item in active]
    code = (
        "import importlib.metadata as metadata\n"
        "import json\n"
        "import sys\n"
        "names = json.loads(sys.argv[1])\n"
        "result = {}\n"
        "for name in names:\n"
        "    try:\n"
        "        result[name] = metadata.version(name)\n"
        "    except metadata.PackageNotFoundError:\n"
        "        result[name] = None\n"
        "print(json.dumps(result))\n"
    )
    completed = subprocess.run(
        [str(python_path), "-I", "-c", code, json.dumps(names)],
        cwd=str(python_path.parent),
        shell=False,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        raise ProjectPythonEnvironmentError(
            "Shared runtime dependency probe failed: "
            + (completed.stderr or completed.stdout or "").strip()[:1024]
        )
    try:
        installed = json.loads(completed.stdout)
    except Exception as exc:
        raise ProjectPythonEnvironmentError(
            "Shared runtime dependency probe returned invalid JSON"
        ) from exc
    issues: list[str] = []
    for requirement in active:
        version = installed.get(requirement.name)
        if version is None:
            issues.append(f"{requirement.name}: missing")
        elif Version(str(version)) not in requirement.specifier:
            issues.append(
                f"{requirement.name}: installed {version}, expected {requirement.specifier}"
            )
    if issues:
        raise ProjectPythonEnvironmentError(
            "Shared runtime profile does not satisfy selected versions: "
            + "; ".join(issues)
        )


def _installed_distribution_snapshot(python_path: Path) -> tuple[str, ...]:
    code = (
        "import importlib.metadata as metadata\n"
        "items = {}\n"
        "for distribution in metadata.distributions():\n"
        "    name = distribution.metadata.get('Name')\n"
        "    version = distribution.version\n"
        "    if name and version:\n"
        "        normalized = name.lower().replace('_', '-').replace('.', '-')\n"
        "        items.setdefault(normalized, version)\n"
        "print('\\n'.join(f'{name}=={version}' for name, version in sorted(items.items())))\n"
    )
    completed = subprocess.run(
        [str(python_path), "-I", "-c", code],
        cwd=str(python_path.parent),
        shell=False,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        raise ProjectPythonEnvironmentError(
            "Cannot snapshot shared runtime packages: "
            + (completed.stderr or completed.stdout or "").strip()[:1024]
        )
    return tuple(line.strip() for line in completed.stdout.splitlines() if line.strip())


def _link_shared_runtime_profile(
    *,
    local_python: Path,
    shared_profile: _SharedRuntimeProfile,
) -> None:
    local_site_packages = _site_packages_for_python(local_python)
    shared_site_packages = shared_profile.site_packages.resolve(strict=True)
    if "\n" in str(shared_site_packages) or "\r" in str(shared_site_packages):
        raise ProjectPythonEnvironmentError("Invalid shared runtime profile path")
    profile_ref = (
        str(shared_site_packages)
        if shared_profile.external
        else os.path.relpath(shared_site_packages, local_site_packages).replace(
            "\\", "/"
        )
    )
    _atomic_write(
        local_site_packages / "screph_shared_runtime_profile.pth",
        (profile_ref + "\n").encode("utf-8"),
    )


def _smoke_project_runtime(
    *,
    local_python: Path,
    dependencies: Sequence[str],
    project_target: str,
) -> None:
    _assert_requirement_versions(local_python, dependencies)
    if project_target not in {"screph_automate", "pyautogui"}:
        return
    completed = subprocess.run(
        [
            str(local_python),
            "-I",
            "-c",
            "from automation_runtime import click_in_area, load_project_elements",
        ],
        cwd=str(local_python.parent),
        shell=False,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        raise ProjectPythonEnvironmentError(
            "Automation runtime smoke test failed: "
            + (completed.stderr or completed.stdout or "").strip()[:2048]
        )


def _normalize_profile(profile: object) -> _EnvironmentProfile:
    if isinstance(profile, _EnvironmentProfile):
        candidate = profile
    else:
        if is_dataclass(profile) and not isinstance(profile, type):
            raw = asdict(profile)
        elif isinstance(profile, Mapping):
            raw = dict(profile)
        else:
            raw = {}
        candidate = _EnvironmentProfile(
            enabled=_strict_bool(raw.get("enabled", True), "enabled"),
            manager=_strict_manager(raw.get("manager", "auto")),
            python_version=_strict_python_version(
                raw.get("python_version", DEFAULT_PROJECT_PYTHON_VERSION)
            ),
            missing_component_action=_strict_missing_component_action(
                raw.get("missing_component_action", "ask")
            ),
            dependency_versions=_strict_dependency_versions(
                raw.get(
                    "dependency_versions",
                    PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS,
                )
            ),
            create_pyproject=_strict_bool(
                raw.get("create_pyproject", True), "create_pyproject"
            ),
            create_requirements=_strict_bool(
                raw.get("create_requirements", True), "create_requirements"
            ),
            sync_dependencies=_strict_bool(
                raw.get("sync_dependencies", True), "sync_dependencies"
            ),
            allow_network=_strict_bool(raw.get("allow_network", True), "allow_network"),
            include_target_dependencies=_strict_bool(
                raw.get("include_target_dependencies", True),
                "include_target_dependencies",
            ),
            include_ml_dependencies=_strict_bool(
                raw.get("include_ml_dependencies", False),
                "include_ml_dependencies",
            ),
            setup_timeout_seconds=_strict_int(
                raw.get("setup_timeout_seconds", 900),
                name="setup_timeout_seconds",
                minimum=30,
                maximum=3600,
            ),
        )
    return _EnvironmentProfile(
        enabled=_strict_bool(candidate.enabled, "enabled"),
        manager=_strict_manager(candidate.manager),
        python_version=_strict_python_version(candidate.python_version),
        missing_component_action=_strict_missing_component_action(
            candidate.missing_component_action
        ),
        dependency_versions=_strict_dependency_versions(candidate.dependency_versions),
        create_pyproject=_strict_bool(candidate.create_pyproject, "create_pyproject"),
        create_requirements=_strict_bool(
            candidate.create_requirements, "create_requirements"
        ),
        sync_dependencies=_strict_bool(
            candidate.sync_dependencies, "sync_dependencies"
        ),
        allow_network=_strict_bool(candidate.allow_network, "allow_network"),
        include_target_dependencies=_strict_bool(
            candidate.include_target_dependencies, "include_target_dependencies"
        ),
        include_ml_dependencies=_strict_bool(
            candidate.include_ml_dependencies, "include_ml_dependencies"
        ),
        setup_timeout_seconds=_strict_int(
            candidate.setup_timeout_seconds,
            name="setup_timeout_seconds",
            minimum=30,
            maximum=3600,
        ),
    )


def _strict_bool(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise ProjectPythonEnvironmentError(
            f"result_project.python_environment.{name} must be a boolean"
        )
    return value


def _strict_manager(value: object) -> str:
    if not isinstance(value, str):
        raise ProjectPythonEnvironmentError(
            "result_project.python_environment.manager must be a string"
        )
    normalized = value.strip().lower()
    if normalized not in _SUPPORTED_MANAGERS:
        raise ProjectPythonEnvironmentError(
            "result_project.python_environment.manager is invalid"
        )
    return normalized


def _strict_missing_component_action(value: object) -> str:
    if not isinstance(value, str):
        raise ProjectPythonEnvironmentError(
            "result_project.python_environment.missing_component_action "
            "must be a string"
        )
    normalized = value.strip().lower()
    if normalized not in {"ask", "install", "fail"}:
        raise ProjectPythonEnvironmentError(
            "result_project.python_environment.missing_component_action is invalid"
        )
    return normalized


def _strict_python_version(value: object) -> str:
    version = _strict_exact_version(value, name="python_version")
    parsed = Version(version)
    if (
        len(parsed.release) != 3
        or parsed.epoch
        or parsed.pre is not None
        or parsed.post is not None
        or parsed.dev is not None
        or parsed.local is not None
    ):
        raise ProjectPythonEnvironmentError(
            "result_project.python_environment.python_version must be an exact "
            "stable major.minor.patch version"
        )
    return version


def _strict_dependency_versions(value: object) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise ProjectPythonEnvironmentError(
            "result_project.python_environment.dependency_versions must be an object"
        )
    unknown = sorted(set(value) - set(PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS))
    if unknown:
        raise ProjectPythonEnvironmentError(
            "result_project.python_environment.dependency_versions contains "
            "unknown packages: " + ", ".join(str(item) for item in unknown)
        )
    result = dict(PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS)
    for package, raw_version in value.items():
        result[str(package)] = _strict_exact_version(
            raw_version,
            name=f"dependency_versions.{package}",
        )
    return result


def _strict_exact_version(value: object, *, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProjectPythonEnvironmentError(
            f"result_project.python_environment.{name} must be a non-empty version string"
        )
    try:
        return str(Version(value.strip()))
    except InvalidVersion as exc:
        raise ProjectPythonEnvironmentError(
            f"result_project.python_environment.{name} must be an exact PEP 440 version"
        ) from exc


def _strict_int(value: object, *, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProjectPythonEnvironmentError(
            f"result_project.python_environment.{name} must be an integer"
        )
    if not minimum <= value <= maximum:
        raise ProjectPythonEnvironmentError(
            f"result_project.python_environment.{name} must be in "
            f"[{minimum}, {maximum}]"
        )
    return value


def _validated_roots(
    project_dir: Path | str,
    workspace_root: Path | str,
) -> tuple[Path, Path]:
    project = Path(project_dir).expanduser().resolve(strict=True)
    workspace = Path(workspace_root).expanduser().resolve(strict=True)
    if not project.is_dir() or not workspace.is_dir():
        raise ProjectPythonEnvironmentError("Project and workspace roots must exist")
    try:
        project.relative_to(workspace)
    except ValueError as exc:
        raise ProjectPythonEnvironmentError(
            "Project directory must be inside the selected code workspace"
        ) from exc
    if workspace.parent == workspace:
        raise ProjectPythonEnvironmentError(
            "A filesystem root cannot own the shared project environment cache"
        )
    return project, workspace


def _shared_runtime_root(project_root: Path, workspace: Path) -> Path:
    _ = project_root
    return (workspace.parent / ".screph" / "python").resolve(strict=False)


def _deduplicate_requirements(requirements: Sequence[str]) -> tuple[str, ...]:
    seen: dict[tuple, Requirement] = {}
    for raw in requirements:
        try:
            parsed = Requirement(raw)
        except InvalidRequirement as exc:
            raise ProjectPythonEnvironmentError(
                f"Invalid project requirement: {raw}"
            ) from exc
        key = (
            canonicalize_name(parsed.name),
            tuple(sorted(parsed.extras)),
            str(parsed.marker or ""),
        )
        previous = seen.get(key)
        if previous is None:
            seen[key] = parsed
            continue
        if previous.url or parsed.url:
            if previous.url != parsed.url:
                raise ProjectPythonEnvironmentError(
                    f"Conflicting dependency sources for {parsed.name}"
                )
            continue
        combined = previous.specifier & parsed.specifier
        pins = [
            item.version
            for item in combined
            if item.operator == "==" and "*" not in item.version
        ]
        if pins and any(not combined.contains(pin, prereleases=True) for pin in pins):
            raise ProjectPythonEnvironmentError(
                f"Conflicting project dependency constraints for {parsed.name}: {combined}"
            )
        previous.specifier = combined
    return tuple(str(item) for item in seen.values())


def _requirements_for_target(
    target: str,
    profile: _EnvironmentProfile,
) -> tuple[str, ...]:
    result: list[str] = []
    if profile.include_target_dependencies:
        if target in {"screph_automate", "pyautogui"}:
            result.extend(_SCRIPT_REQUIREMENTS)
            result.extend(_SCREPH_AUTOMATION_RUNTIME_REQUIREMENTS)
        elif target == "screph_cv":
            result.extend(_CV_REQUIREMENTS)
    if profile.include_ml_dependencies:
        result.extend(_ML_REQUIREMENTS)
    seen: set[str] = set()
    deduplicated: list[str] = []
    for requirement in result:
        key = re.split(r"[<>=!~;\[]", requirement, maxsplit=1)[0].strip().lower()
        key = key.replace("_", "-")
        if key in seen:
            continue
        seen.add(key)
        deduplicated.append(_requirement_with_selected_version(requirement, profile))
    return tuple(deduplicated)


def _project_requirements(
    project_root: Path, target: str, profile: _EnvironmentProfile,
) -> tuple[str, ...]:
    """Merge actual delivered code dependencies into the managed baseline.

    Only the owned result descriptor declares a canonical source; arbitrary JSON
    files and ambient Python imports cannot add project dependencies.
    """
    from .cv_code_delivery import load_cv_project_delivery
    from .result_project_adapter import RESULT_PROJECT_MANIFEST, resolve_result_project_source

    baseline = _requirements_for_target(target, profile)
    manifest = safe_project_path(project_root / RESULT_PROJECT_MANIFEST)
    if not manifest.exists():
        return baseline
    payload = json.loads(_read_bounded(manifest, _MAX_PROFILE_MANIFEST_BYTES))
    if not isinstance(payload, dict):
        raise ProjectPythonEnvironmentError("Invalid result project manifest")
    source = resolve_result_project_source(manifest, payload)
    # Projects authored before the delivery module may have parameter-only data.
    # Once a delivery index exists, it must validate even in parameters mode.
    from screen_selector.cv.delivery_contracts import project_cv_delivery_profile
    canonical = json.loads(_read_bounded(source, 32 * 1024 * 1024))
    if (not source.with_name("cv_delivery.json").exists()
            and project_cv_delivery_profile(canonical).mode == "parameters"):
        return baseline
    delivery = load_cv_project_delivery(source)
    return _deduplicate_requirements((*baseline, *delivery.index["requirements"]))


def _requirement_with_selected_version(
    raw_requirement: str,
    profile: _EnvironmentProfile,
) -> str:
    try:
        parsed = Requirement(raw_requirement)
    except InvalidRequirement as exc:
        raise ProjectPythonEnvironmentError(
            f"Invalid built-in project dependency: {raw_requirement}"
        ) from exc
    if parsed.url:
        # Source recipes already carry their exact reviewed revision; they are
        # not package-index versions and must not be rewritten as ==version.
        return str(parsed)
    selected_versions = {
        canonicalize_name(package): version
        for package, version in profile.dependency_versions.items()
    }
    selected = selected_versions.get(canonicalize_name(parsed.name))
    if not selected:
        raise ProjectPythonEnvironmentError(
            f"No version is configured for project dependency {parsed.name}"
        )
    requirement = f"{parsed.name}=={selected}"
    if parsed.marker is not None:
        requirement += f"; {parsed.marker}"
    return requirement


def _prepare_dependency_files_without_environment(
    *,
    project_root: Path,
    project_name: str,
    profile: _EnvironmentProfile,
    dependencies: tuple[str, ...],
    diagnostics: list[dict[str, str]],
    language_code: str,
) -> None:
    probe = _probe_python(Path(sys.executable), source="application_python")
    _prepare_pyproject(
        project_root=project_root,
        project_name=project_name,
        project_target="internal",
        profile=profile,
        python_probe=probe,
        diagnostics=diagnostics,
        explicit_dependencies=dependencies,
        language_code=language_code,
    )
    _prepare_requirements(
        project_root=project_root,
        profile=profile,
        dependencies=dependencies,
        previous_contract=None,
        language_code=language_code,
    )


def _prepare_pyproject(
    *,
    project_root: Path,
    project_name: str,
    project_target: str,
    profile: _EnvironmentProfile,
    python_probe: _PythonProbe,
    diagnostics: list[dict[str, str]],
    explicit_dependencies: tuple[str, ...] | None = None,
    language_code: str,
) -> tuple[tuple[str, ...], bool]:
    language = validate_project_language(language_code)
    path = project_root / "pyproject.toml"
    if path.exists():
        if path.is_symlink() or not path.is_file():
            raise ProjectPythonEnvironmentError(
                "Existing pyproject.toml must be a regular file"
            )
        raw = _read_bounded(path, _MAX_CONFIGURATION_BYTES)
        try:
            payload = tomllib.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ProjectPythonEnvironmentError(
                f"Existing pyproject.toml is invalid: {exc}"
            ) from exc
        project = payload.get("project")
        dependencies = (
            tuple(str(item) for item in project.get("dependencies", ()))
            if isinstance(project, dict)
            and isinstance(project.get("dependencies", ()), list)
            else ()
        )
        text = raw.decode("utf-8")
        managed = text.startswith(_MANAGED_MARKER)
        if managed:
            # Only this field belongs to the Python selection. Preserve all
            # user dependencies and other TOML sections verbatim.
            pattern = r"""(?ms)(^\[project\][^\r\n]*\r?\n(?:(?!^\[).)*?^requires-python[ \t]*=[ \t]*)[\"'][^\"'\r\n]*[\"']"""
            updated, count = re.subn(
                pattern,
                lambda match: match[1] + json.dumps(f"=={python_probe.version}"),
                text,
                count=1,
            )
            if count != 1:
                raise ProjectPythonEnvironmentError(
                    "Managed pyproject has no unambiguous requires-python field"
                )
            if updated != text:
                _atomic_write(path, updated.encode("utf-8"))
        return dependencies, managed
    dependencies = (
        explicit_dependencies
        if explicit_dependencies is not None
        else _requirements_for_target(project_target, profile)
    )
    if not profile.create_pyproject:
        raise ProjectPythonEnvironmentError(
            project_text(language, "env_pyproject_required")
        )
    normalized_name = _normalize_project_name(project_name)
    requires_python = f"=={python_probe.version}"
    dependency_lines = "\n".join(
        f"    {json.dumps(item, ensure_ascii=False)}," for item in dependencies
    )
    text = (
        f"{_MANAGED_MARKER}\n"
        "[project]\n"
        f"name = {json.dumps(normalized_name)}\n"
        'version = "0.1.0"\n'
        f"requires-python = {json.dumps(requires_python)}\n"
        "dependencies = [\n"
        f"{dependency_lines}\n"
        "]\n"
    )
    _atomic_write(path, text.encode("utf-8"))
    return dependencies, True


def _prepare_requirements(
    *,
    project_root: Path,
    profile: _EnvironmentProfile,
    dependencies: tuple[str, ...],
    previous_contract: dict[str, Any] | None,
    language_code: str,
) -> bool:
    language = validate_project_language(language_code)
    path = project_root / "requirements.txt"
    if not profile.create_requirements:
        return False
    body = "\n".join(dependencies)
    desired_text = (
        f"{_MANAGED_MARKER}\n"
        f"# {project_text(language, 'env_requirements_baseline_comment')}\n"
        f"# {project_text(language, 'env_requirements_pyproject_comment')}\n"
        f"# {project_text(language, 'env_requirements_add_comment')}\n"
        + (f"\n{body}\n" if body else "\n")
    )
    managed = False
    if path.exists():
        if path.is_symlink() or not path.is_file():
            raise ProjectPythonEnvironmentError(
                "Existing requirements.txt must be a regular file"
            )
        text = _read_bounded(path, _MAX_CONFIGURATION_BYTES).decode("utf-8")
        previous_managed = False
        if isinstance(previous_contract, dict):
            dependencies_payload = previous_contract.get("dependencies")
            if isinstance(dependencies_payload, dict):
                previous_managed = bool(
                    dependencies_payload.get("requirements_managed")
                )
        managed = previous_managed or text.startswith(_MANAGED_MARKER)
        if not managed:
            return False
        integrity = (
            (previous_contract or {}).get("integrity", {}).get("requirements.txt")
        )
        if integrity is not None:
            if integrity.get("sha256_bytes") != _file_sha256(path):
                raise ProjectPythonEnvironmentError(
                    "Generated requirements.txt changed; preserve edits and refresh from the authoritative dependency file explicitly"
                )
        elif text != desired_text:
            raise ProjectPythonEnvironmentError(
                "Existing requirements export has no matching ownership baseline; preserved"
            )
    _atomic_write(path, desired_text.encode("utf-8"))
    return True


def _resolve_bootstrap_python(
    *,
    settings_manager: object | None,
    explicit: Path | str | None,
    target: str,
    requested_version: str,
    uv_path: Path | None,
    shared_runtime_root: Path,
) -> tuple[_PythonProbe | None, tuple[str, ...]]:
    candidates: list[tuple[Path, str]] = []
    if explicit is not None:
        probe = _probe_python(Path(explicit), source="explicit")
        if probe.version != requested_version:
            raise ProjectPythonEnvironmentError(
                f"Selected Python {probe.version} does not match requested {requested_version}"
            )
        return probe, (str(probe.executable),)
    if uv_path is not None:
        managed = _find_python_with_uv(
            uv_path=uv_path,
            requested_version=requested_version,
            shared_runtime_root=shared_runtime_root,
            managed_only=True,
        )
        if managed is not None:
            candidates.append((managed, "uv_managed_python"))
    try:
        from runtime.dependencies import RuntimeDependencyService

        service = RuntimeDependencyService(settings_manager=settings_manager)
        component_ids = ["python.automation"]
        if target in {"screph_automate", "pyautogui"}:
            component_ids.append("script.runtime")
        elif target == "screph_cv":
            component_ids.append("cv.runtime")
        for component_id in component_ids:
            try:
                command = service.python_command_for_component(component_id)
            except Exception:
                continue
            if len(command) == 1:
                candidates.append((Path(command[0]), component_id))
    except Exception:
        pass
    candidates.append((Path(sys.executable), "application_python"))
    discovered = shutil.which("python")
    if discovered:
        candidates.append((Path(discovered), "system_path"))
    candidates.extend(
        (path, "windows_registry")
        for path in _detect_windows_python_candidates(requested_version)
    )
    candidates.extend(
        (path, "python_launcher")
        for path in _resolve_python_launcher_candidates(requested_version)
    )
    if uv_path is not None:
        system_python = _find_python_with_uv(
            uv_path=uv_path,
            requested_version=requested_version,
            shared_runtime_root=shared_runtime_root,
            managed_only=False,
        )
        if system_python is not None:
            candidates.append((system_python, "system_discovery"))

    available: list[str] = []
    seen: set[str] = set()
    for candidate, source in candidates:
        key = os.path.normcase(str(candidate.expanduser().absolute()))
        if key in seen:
            continue
        seen.add(key)
        try:
            probe = _probe_python(candidate, source=source)
        except Exception:
            continue
        available.append(str(probe.executable))
        if probe.version == requested_version:
            return probe, tuple(available)
    return None, tuple(available)


def _detect_windows_python_candidates(requested_version: str) -> tuple[Path, ...]:
    if os.name != "nt":
        return ()
    try:
        parsed = Version(requested_version)
        version_tokens = {
            requested_version,
            f"{parsed.major}.{parsed.minor}",
        }
        import winreg
    except Exception:
        return ()
    candidates: list[Path] = []
    roots = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    key_prefixes = (
        r"Software\Python\PythonCore",
        r"Software\WOW6432Node\Python\PythonCore",
    )
    for root in roots:
        for prefix in key_prefixes:
            for token in version_tokens:
                try:
                    with winreg.OpenKey(root, f"{prefix}\\{token}\\InstallPath") as key:
                        install_path = str(winreg.QueryValueEx(key, "")[0] or "")
                except OSError:
                    continue
                if install_path:
                    candidates.append(Path(install_path) / "python.exe")
    return tuple(candidates)


def _resolve_python_launcher_candidates(requested_version: str) -> tuple[Path, ...]:
    launcher = shutil.which("py")
    if not launcher:
        return ()
    parsed = Version(requested_version)
    candidates: list[Path] = []
    for selector in (f"-{parsed.major}.{parsed.minor}", f"-{parsed.major}"):
        completed = subprocess.run(
            [launcher, selector, "-c", "import sys; print(sys.executable)"],
            shell=False,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if completed.returncode == 0:
            output = completed.stdout.strip().splitlines()
            if output:
                candidates.append(Path(output[-1].strip().strip('"')))
    return tuple(candidates)


def _find_python_with_uv(
    *,
    uv_path: Path,
    requested_version: str,
    shared_runtime_root: Path,
    managed_only: bool,
) -> Path | None:
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    env["UV_PYTHON_INSTALL_DIR"] = str(shared_runtime_root / "managed-python")
    argv = [
        str(uv_path),
        "python",
        "find",
        requested_version,
        "--no-python-downloads",
        "--no-config",
    ]
    argv.append("--managed-python" if managed_only else "--no-managed-python")
    completed = subprocess.run(
        argv,
        cwd=str(shared_runtime_root.parent.parent),
        env=env,
        shell=False,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if completed.returncode != 0:
        return None
    output = (completed.stdout or "").strip().splitlines()
    if not output:
        return None
    candidate = Path(output[-1].strip().strip('"')).expanduser()
    return candidate if candidate.is_file() else None


def _install_managed_python(
    *,
    uv_path: Path,
    requested_version: str,
    shared_runtime_root: Path,
    shared_cache: Path,
    allow_network: bool,
    timeout: int,
    language_code: str,
) -> _PythonProbe:
    language = validate_project_language(language_code)
    shared_runtime_root.parent.mkdir(parents=True, exist_ok=True)
    if _is_link_like(shared_runtime_root):
        raise ProjectPythonEnvironmentError(
            f"Shared Python runtime root must not be a link: {shared_runtime_root}"
        )
    shared_runtime_root.mkdir(parents=True, exist_ok=True)
    with _exclusive_profile_lock(
        shared_runtime_root / ".python-install.lock",
        timeout=timeout,
    ):
        # Another save may have completed the same installation while this
        # process was waiting for the lock.
        existing = _find_python_with_uv(
            uv_path=uv_path,
            requested_version=requested_version,
            shared_runtime_root=shared_runtime_root,
            managed_only=True,
        )
        if existing is not None:
            probe = _probe_python(existing, source="uv_managed_python")
            if probe.version == requested_version:
                return probe

        install_root = shared_runtime_root / "managed-python"
        install_root.mkdir(parents=True, exist_ok=True)
        if _is_link_like(install_root):
            raise ProjectPythonEnvironmentError(
                f"Managed Python install root must not be a link: {install_root}"
            )
        env = os.environ.copy()
        env.pop("VIRTUAL_ENV", None)
        env["UV_PYTHON_INSTALL_DIR"] = str(install_root)
        env["UV_CACHE_DIR"] = str(shared_cache)
        argv = [
            str(uv_path),
            "python",
            "install",
            requested_version,
            "--install-dir",
            str(install_root),
            "--no-registry",
            "--no-progress",
            "--no-config",
        ]
        if not allow_network:
            argv.append("--offline")
        _run_checked(
            argv,
            cwd=shared_runtime_root.parent,
            env=env,
            timeout=timeout,
            label=f"managed Python {requested_version} installation",
        )
        executable = _find_python_with_uv(
            uv_path=uv_path,
            requested_version=requested_version,
            shared_runtime_root=shared_runtime_root,
            managed_only=True,
        )
        if executable is None:
            raise ProjectPythonEnvironmentError(
                project_text(
                    language,
                    "env_uv_python_not_found_after_install",
                ).format(version=requested_version)
            )
        probe = _probe_python(executable, source="uv_managed_python")
        if probe.version != requested_version:
            raise ProjectPythonEnvironmentError(
                "Installed managed Python does not match the requested exact version"
            )
        return probe


def _probe_python(executable: Path, *, source: str) -> _PythonProbe:
    path = executable.expanduser().absolute()
    path.stat()
    if not path.is_file() or _is_windows_store_stub(path):
        raise ProjectPythonEnvironmentError(f"Unavailable Python executable: {path}")
    code = (
        "import json,sys;print(json.dumps({"
        "'version':'.'.join(map(str,sys.version_info[:3])),"
        "'major':sys.version_info[0],'minor':sys.version_info[1],"
        "'base_prefix':sys.base_prefix}))"
    )
    completed = subprocess.run(
        [str(path), "-I", "-c", code],
        cwd=str(path.parent),
        shell=False,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if completed.returncode != 0:
        raise ProjectPythonEnvironmentError(
            f"Python probe failed for {path}: {completed.stderr.strip()[:512]}"
        )
    try:
        payload = json.loads(completed.stdout)
        return _PythonProbe(
            executable=path,
            version=str(payload["version"]),
            major=int(payload["major"]),
            minor=int(payload["minor"]),
            base_prefix=str(payload["base_prefix"]),
            source=source,
        )
    except Exception as exc:
        raise ProjectPythonEnvironmentError(
            f"Invalid Python probe response from {path}"
        ) from exc


def _resolve_uv(
    *,
    requested_manager: str,
    explicit: Path | str | None,
    settings_manager: object | None,
) -> tuple[Path | None, str]:
    if requested_manager == "venv":
        return None, ""
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(Path(explicit))
    env_candidate = str(os.environ.get("SCREPH_UV_EXECUTABLE") or "").strip()
    if env_candidate:
        candidates.append(Path(env_candidate))
    try:
        from runtime.dependencies import RuntimeDependencyService

        command = RuntimeDependencyService(
            settings_manager=settings_manager
        ).python_command_for_component("codegen.runtime")
        if len(command) == 1:
            scripts = Path(command[0]).expanduser().absolute().parent
            candidates.append(scripts / ("uv.exe" if os.name == "nt" else "uv"))
    except Exception:
        pass
    discovered = shutil.which("uv")
    if discovered:
        candidates.append(Path(discovered))
    seen: set[str] = set()
    for candidate in candidates:
        path = candidate.expanduser().resolve(strict=False)
        key = os.path.normcase(str(path))
        if key in seen:
            continue
        seen.add(key)
        if not path.is_file() or _is_windows_store_stub(path):
            continue
        completed = subprocess.run(
            [str(path), "--version"],
            shell=False,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if completed.returncode == 0:
            return path.resolve(strict=True), completed.stdout.strip()[:128]
    return None, ""


def _prepare_uv_configuration(
    *,
    project_root: Path,
    shared_cache: Path,
    diagnostics: list[dict[str, str]],
    language_code: str,
) -> None:
    language = validate_project_language(language_code)
    path = project_root / "uv.toml"
    relative_cache = os.path.relpath(shared_cache, project_root).replace("\\", "/")
    text = (
        f"{_MANAGED_MARKER}\n"
        f"cache-dir = {json.dumps(relative_cache)}\n"
        'link-mode = "hardlink"\n'
    )
    if path.exists():
        if path.is_symlink() or not path.is_file():
            raise ProjectPythonEnvironmentError(
                "Existing uv.toml must be a regular file"
            )
        existing = _read_bounded(path, _MAX_CONFIGURATION_BYTES).decode("utf-8")
        try:
            tomllib.loads(existing)
        except Exception as exc:
            raise ProjectPythonEnvironmentError(
                f"Existing uv.toml is invalid: {exc}"
            ) from exc
        if existing.startswith(_MANAGED_MARKER):
            _atomic_write(path, text.encode("utf-8"))
        else:
            diagnostics.append(
                _diagnostic(
                    "existing_uv_config_preserved",
                    "info",
                    project_text(language, "env_existing_uv_preserved"),
                )
            )
        return
    _atomic_write(path, text.encode("utf-8"))


def _prepare_with_uv(
    *,
    environment_path: Path,
    uv_path: Path,
    bootstrap: _PythonProbe,
    project_root: Path,
    shared_cache: Path,
    profile: _EnvironmentProfile,
    sync_dependencies: bool,
) -> None:
    local_environment = environment_path
    if os.path.lexists(local_environment):
        raise ProjectPythonEnvironmentError(
            "New project environment path already exists; previous environment preserved"
        )
    env = _environment_for_package_manager(shared_cache, profile)
    env["UV_PROJECT_ENVIRONMENT"] = str(local_environment)
    if sync_dependencies:
        argv = [
            str(uv_path),
            "sync",
            "--python",
            str(bootstrap.executable),
            "--no-python-downloads",
            "--link-mode",
            "hardlink",
            "--cache-dir",
            str(shared_cache),
            "--no-install-project",
        ]
    else:
        argv = [
            str(uv_path),
            "venv",
            "--python",
            str(bootstrap.executable),
            "--allow-existing",
            "--no-python-downloads",
            "--link-mode",
            "hardlink",
            "--cache-dir",
            str(shared_cache),
            str(local_environment),
        ]
    if not profile.allow_network:
        argv.append("--offline")
    _run_checked(
        argv,
        cwd=project_root,
        env=env,
        timeout=profile.setup_timeout_seconds,
        label="uv project environment setup",
    )


def _prepare_with_stdlib_venv(
    *,
    environment_path: Path,
    bootstrap: _PythonProbe,
    project_root: Path,
    shared_cache: Path,
    dependencies: tuple[str, ...],
    profile: _EnvironmentProfile,
    sync_dependencies: bool,
) -> None:
    local_environment = environment_path
    if os.path.lexists(local_environment):
        raise ProjectPythonEnvironmentError(
            "New project environment path already exists; previous environment preserved"
        )
    if not os.path.lexists(local_environment):
        _run_checked(
            [str(bootstrap.executable), "-m", "venv", str(local_environment)],
            cwd=project_root,
            env=os.environ.copy(),
            timeout=profile.setup_timeout_seconds,
            label="stdlib venv creation",
        )
    if not sync_dependencies:
        return
    local_python = _resolve_local_environment_python(local_environment)
    argv = [
        str(local_python),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
    ]
    argv.extend(dependencies)
    if not dependencies:
        return
    if not profile.allow_network:
        argv.append("--no-index")
    _run_checked(
        argv,
        cwd=project_root,
        env=_environment_for_package_manager(shared_cache, profile),
        timeout=profile.setup_timeout_seconds,
        label="project dependency installation",
    )


def _environment_for_package_manager(
    shared_cache: Path,
    profile: _EnvironmentProfile,
) -> dict[str, str]:
    env = os.environ.copy()
    env["UV_CACHE_DIR"] = str(shared_cache)
    env["UV_LINK_MODE"] = "hardlink"
    env["UV_PYTHON_DOWNLOADS"] = "never"
    env["PIP_CACHE_DIR"] = str(shared_cache / "pip-downloads")
    if not profile.allow_network:
        env["UV_OFFLINE"] = "1"
        env["PIP_NO_INDEX"] = "1"
    return env


def _run_checked(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout: int,
    label: str,
) -> None:
    from runtime.process_host import (
        ControlledProcessHost,
        ProcessLaunchSpec,
        ProcessSubjectRef,
    )
    from .project_job import cancel_token, check_cancelled

    check_cancelled()
    subject = json.dumps({"argv": list(argv), "cwd": str(cwd)}, sort_keys=True).encode(
        "utf-8"
    )
    launch_id = uuid.uuid4().hex
    spec = ProcessLaunchSpec(
        launch_id=launch_id,
        executable=str(Path(argv[0]).expanduser().absolute()),
        argv=tuple(argv[1:]),
        cwd=str(cwd.resolve()),
        subject=ProcessSubjectRef(
            subject_id=label,
            subject_revision=launch_id,
            file_path=str(cwd.resolve() / ".package-operation.json"),
            digest="sha256:" + hashlib.sha256(subject).hexdigest(),
            media_type="application/json",
        ),
        subject_payload=subject,
        environment=dict(env),
        timeout_seconds=timeout,
        stdout_limit_bytes=256 * 1024,
        stderr_limit_bytes=256 * 1024,
    )
    session = ControlledProcessHost().start(spec)
    try:
        while True:
            token = cancel_token.get()
            if token is not None and token.is_set():
                session.request_stop("Project preparation cancelled")
            try:
                completed = session.wait(timeout=0.1)
                break
            except TimeoutError:
                continue
    finally:
        session.close()
    check_cancelled()
    if completed.exit_code != 0:
        details = (completed.stderr_tail or completed.stdout_tail or "").strip()[:2048]
        raise ProjectPythonEnvironmentError(
            f"{label} failed with exit code {completed.exit_code}: {details}"
        )


def _resolve_local_environment_python(local_environment: Path) -> Path:
    environment_root = safe_project_path(local_environment)
    if not environment_root.is_dir():
        raise ProjectPythonEnvironmentError(
            "Project environment must be a declared directory"
        )
    executable = environment_root / (
        Path("Scripts") / "python.exe" if os.name == "nt" else Path("bin") / "python"
    )
    executable.stat()
    if not executable.is_file():
        raise ProjectPythonEnvironmentError(
            "Project environment Python must be an existing file"
        )
    return executable


def _link_screph_application_runtime(
    *,
    local_python: Path,
    project_target: str,
    diagnostics: list[dict[str, str]],
    language_code: str,
) -> None:
    language = validate_project_language(language_code)
    if project_target not in {"screph_automate", "pyautogui"}:
        return
    application_root = _screph_application_root()
    if application_root is None:
        diagnostics.append(
            _diagnostic(
                "automation_runtime_not_linked",
                "warning",
                project_text(language, "env_runtime_not_linked"),
            )
        )
        return
    site_packages = _site_packages_for_python(local_python)
    if "\n" in str(application_root) or "\r" in str(application_root):
        raise ProjectPythonEnvironmentError("Invalid Screph application runtime path")
    _atomic_write(
        site_packages / "screph_application_runtime.pth",
        (str(application_root) + "\n").encode("utf-8"),
    )


def _screph_application_root() -> Path | None:
    try:
        spec = importlib.util.find_spec("automation_runtime")
    except Exception:
        return None
    if spec is None or not spec.submodule_search_locations:
        return None
    for location in spec.submodule_search_locations:
        package = Path(str(location)).resolve(strict=False)
        root = package.parent
        if package.is_dir() and (package / "__init__.py").is_file():
            return root.resolve(strict=True)
    return None


def _build_contract_payload(
    *,
    status: str,
    requested_manager: str,
    effective_manager: str,
    manager_version: str,
    project_root: Path,
    workspace: Path,
    target: str,
    local_environment: Path,
    shared_cache: Path,
    python_probe: _PythonProbe | None,
    dependencies: Sequence[str],
    project_dependencies: Sequence[str],
    requirements_managed: bool,
    storage_mode: str,
    environment_managed: bool,
    shared_profile: _SharedRuntimeProfile | None,
    diagnostics: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    project_relative = project_root.relative_to(workspace).as_posix() or "."
    cache_relative = os.path.relpath(shared_cache, project_root).replace("\\", "/")
    if shared_profile is not None:
        shared_relative = os.path.relpath(shared_profile.root, project_root).replace(
            "\\", "/"
        )
        shared_store_kind = "runtime_profile"
        link_mode = "pth_overlay"
        profile_id = shared_profile.profile_id
        manifest_sha256 = hashlib.sha256(
            _read_bounded(
                shared_profile.root / ".screph-runtime-profile.json",
                _MAX_PROFILE_MANIFEST_BYTES,
            )
        ).hexdigest()
    elif effective_manager == "external":
        shared_relative = cache_relative
        shared_store_kind = "external"
        link_mode = "none"
        profile_id = ""
        manifest_sha256 = ""
    else:
        shared_relative = cache_relative
        shared_store_kind = "unavailable"
        link_mode = "none"
        profile_id = ""
        manifest_sha256 = ""
    payload: dict[str, Any] = {
        "$schema": PROJECT_PYTHON_ENVIRONMENT_SCHEMA_URI,
        "schema_version": PROJECT_PYTHON_ENVIRONMENT_SCHEMA_VERSION,
        "status": status,
        "manager": {
            "requested": requested_manager,
            "effective": effective_manager,
            "version": manager_version,
        },
        "project": {
            "workspace_relative_root": project_relative,
            "target": target,
        },
        "environment": {
            "local_ref": local_environment.relative_to(project_root).as_posix(),
            "storage_mode": storage_mode,
            "managed_by_screph": bool(environment_managed),
            "python_version": python_probe.version if python_probe else "",
            "python_source": (
                shared_profile.python_source
                if shared_profile is not None and shared_profile.python_source
                else python_probe.source
                if python_probe
                else ""
            ),
        },
        "shared_store": {
            "kind": shared_store_kind,
            "relative_ref": shared_relative,
            "cache_relative_ref": cache_relative,
            "link_mode": link_mode,
            "mutable_by_agent": False,
            "profile_id": profile_id,
            "manifest_sha256": manifest_sha256,
        },
        "dependencies": {
            "authoritative_file": "pyproject.toml",
            "lock_file": "uv.lock" if effective_manager == "uv" else "",
            "compatibility_file": "requirements.txt",
            "requirements_managed": bool(requirements_managed),
            "baseline": list(dependencies),
            "project": list(project_dependencies),
        },
        "commands": {
            "run": [
                str(
                    _environment_python_relative(
                        local_environment.relative_to(project_root)
                    )
                ),
                "main.py",
            ]
        },
        "integrity": _dependency_file_integrity(project_root),
        "diagnostics": [dict(item) for item in diagnostics],
    }
    return payload


def _environment_python_relative(environment: Path) -> Path:
    return environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _dependency_file_integrity(project_root: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for name in ("pyproject.toml", "requirements.txt", "uv.toml", "uv.lock"):
        path = project_root / name
        if not path.is_file() or path.is_symlink():
            continue
        data = _read_bounded(path, _MAX_CONFIGURATION_BYTES)
        result[name] = {
            "sha256_bytes": hashlib.sha256(data).hexdigest(),
            "size_bytes": len(data),
        }
    return result


def _write_contract(path: Path, payload: Mapping[str, Any]) -> None:
    if payload.get("status") == "ready":
        from .project_job import check_cancelled

        check_cancelled()
    _validate_contract_payload(payload)
    data = (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")
    if len(data) > _MAX_CONTRACT_BYTES:
        raise ProjectPythonEnvironmentError("Python environment contract is too large")
    _atomic_write(path, data)


def _load_owned_contract_if_present(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    payload = _read_contract(path)
    _validate_contract_payload(payload)
    return payload


def _load_environment_operation(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(_read_bounded(path, _MAX_CONTRACT_BYTES))
    except (OSError, ValueError) as exc:
        raise ProjectPythonEnvironmentError(
            f"Invalid Python environment operation journal: {exc}"
        ) from exc
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != "1.0.0"
        or not isinstance(payload.get("operation_id"), str)
        or not payload["operation_id"]
        or not isinstance(payload.get("status"), str)
        or payload.get("status")
        not in {
            "preparing",
            "ready",
            "prepared",
            "preserved",
            "disabled",
            "failed",
            "cancelled",
            "action_required",
        }
    ):
        raise ProjectPythonEnvironmentError(
            "Invalid Python environment operation journal"
        )
    return payload


def _read_contract(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ProjectPythonEnvironmentError(
            "Python environment contract must be a regular file"
        )
    try:
        payload = json.loads(_read_bounded(path, _MAX_CONTRACT_BYTES))
    except Exception as exc:
        raise ProjectPythonEnvironmentError(
            f"Invalid Python environment contract: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise ProjectPythonEnvironmentError(
            "Python environment contract must be a JSON object"
        )
    return payload


def _validate_contract_payload(payload: Mapping[str, Any]) -> None:
    if payload.get("$schema") != PROJECT_PYTHON_ENVIRONMENT_SCHEMA_URI:
        raise ProjectPythonEnvironmentError("Unknown Python environment schema")
    if payload.get("schema_version") != PROJECT_PYTHON_ENVIRONMENT_SCHEMA_VERSION:
        raise ProjectPythonEnvironmentError("Unknown Python environment schema version")
    if payload.get("status") not in {
        "disabled",
        "prepared",
        "ready",
        "preserved",
        "failed",
    }:
        raise ProjectPythonEnvironmentError("Invalid Python environment status")
    manager = payload.get("manager")
    environment = payload.get("environment")
    shared_store = payload.get("shared_store")
    dependencies = payload.get("dependencies")
    if not all(
        isinstance(item, dict)
        for item in (manager, environment, shared_store, dependencies)
    ):
        raise ProjectPythonEnvironmentError(
            "Python environment contract sections are missing"
        )
    if not isinstance(environment.get("managed_by_screph"), bool):
        raise ProjectPythonEnvironmentError(
            "Python environment ownership flag is invalid"
        )
    _portable_relative_path(
        str(environment.get("local_ref") or ""), field="environment.local_ref"
    )
    _portable_relative_path(
        str(shared_store.get("relative_ref") or ""),
        field="shared_store.relative_ref",
        allow_parent=True,
    )
    _portable_relative_path(
        str(shared_store.get("cache_relative_ref") or ""),
        field="shared_store.cache_relative_ref",
        allow_parent=True,
    )
    baseline = dependencies.get("baseline")
    if not isinstance(baseline, list) or not all(
        isinstance(item, str) and item.strip() for item in baseline
    ):
        raise ProjectPythonEnvironmentError(
            "Python environment dependency baseline is invalid"
        )
    project_dependencies = dependencies.get("project")
    if not isinstance(project_dependencies, list) or not all(
        isinstance(item, str) and item.strip() for item in project_dependencies
    ):
        raise ProjectPythonEnvironmentError(
            "Python environment project dependency list is invalid"
        )
    profile_id = shared_store.get("profile_id")
    manifest_sha256 = shared_store.get("manifest_sha256")
    if not isinstance(profile_id, str) or not isinstance(manifest_sha256, str):
        raise ProjectPythonEnvironmentError(
            "Python environment shared profile identity is invalid"
        )
    if manifest_sha256 and not re.fullmatch(r"[0-9a-f]{64}", manifest_sha256):
        raise ProjectPythonEnvironmentError(
            "Python environment shared profile manifest digest is invalid"
        )
    if shared_store.get("kind") == "runtime_profile":
        if not profile_id or not manifest_sha256:
            raise ProjectPythonEnvironmentError(
                "Runtime profile shared store requires profile_id and manifest digest"
            )


def _portable_relative_path(
    value: str,
    *,
    field: str,
    allow_parent: bool = False,
) -> Path:
    text = str(value or "").strip().replace("\\", "/")
    path = Path(text)
    if (
        not text
        or path.is_absolute()
        or PureWindowsPath(text).drive
        or (not allow_parent and ".." in path.parts)
    ):
        raise ProjectPythonEnvironmentError(f"{field} must be a portable relative path")
    return path


def _normalize_project_name(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower())
    normalized = normalized.strip("-")
    return normalized or "screph-project"


def _diagnostic(code: str, severity: str, message: str) -> dict[str, str]:
    return {
        "code": str(code),
        "severity": str(severity),
        "message": str(message)[:2048],
    }


def _read_bounded(path: Path, limit: int) -> bytes:
    safe_project_path(path)
    size = path.stat().st_size
    if size > limit:
        raise ProjectPythonEnvironmentError(
            f"Configuration file exceeds {limit} bytes: {path}"
        )
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit or len(data) != size:
        raise ProjectPythonEnvironmentError(
            f"Configuration file changed while read: {path}"
        )
    return data


def _file_sha256(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ProjectPythonEnvironmentError(
            f"Expected a regular executable file for hashing: {path}"
        )
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write(path: Path, data: bytes) -> None:
    safe_project_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ProjectPythonEnvironmentError(f"Refusing to replace a symlink: {path}")
    handle, temporary_name = tempfile.mkstemp(prefix=".w-", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(
            _extended_windows_path(temporary),
            _extended_windows_path(path),
        )
    finally:
        temporary.unlink(missing_ok=True)


def _extended_windows_path(path: Path) -> str:
    raw = os.fspath(path.resolve())
    if os.name != "nt" or raw.startswith("\\\\?\\"):
        return raw
    if raw.startswith("\\\\"):
        return "\\\\?\\UNC\\" + raw[2:]
    return "\\\\?\\" + raw


def _is_link_like(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        attributes = int(getattr(path.lstat(), "st_file_attributes", 0) or 0)
        return bool(attributes & _WINDOWS_REPARSE_POINT)
    except FileNotFoundError:
        return False


def _is_windows_store_stub(path: Path) -> bool:
    normalized = str(path).replace("\\", "/").casefold()
    return "/microsoft/windowsapps/" in normalized


__all__ = [
    "PROJECT_ENVIRONMENT_CONTRACT_RELATIVE_PATH",
    "PROJECT_PYTHON_ENVIRONMENT_SCHEMA_URI",
    "PROJECT_PYTHON_ENVIRONMENT_SCHEMA_VERSION",
    "PROJECT_PYTHON_ENVIRONMENT_SEMANTIC_ROLE",
    "LoadedProjectPythonEnvironment",
    "ProjectPythonEnvironmentError",
    "ProjectPythonEnvironmentPreparation",
    "find_project_python_environment",
    "load_project_python_environment",
    "prepare_project_python_environment",
    "project_python_command_for_path",
]
