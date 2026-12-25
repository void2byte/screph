"""JSON CLI bridge for runtime dependency checks and installer scripts."""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from dataclasses import replace
from pathlib import Path
from typing import Any, Sequence

from screph_process import platform_support
from utils.installation_telemetry import PackageDownloadTelemetry

from .artifacts import artifact_requirements_for_component
from .manifest import (
    SOURCE_CUSTOM,
    SOURCE_GLOBAL,
    SOURCE_INSTALL_GLOBAL,
    SOURCE_LOCAL,
    SOURCE_SKIP,
    DependencyComponent,
    RuntimeDependencyManifest,
    default_runtime_dependency_manifest,
)
from .service import RuntimeDependencyService, RuntimeDependencyServiceError
from .state_store import RuntimeDependencyStateStore
from .installer import RuntimeDependencyInstaller
from .external_pack_download import download_external_pack_archive


def _component_to_dict(component: DependencyComponent) -> dict[str, Any]:
    available_sources = component.available_sources()
    return {
        "id": component.id,
        "title": component.title,
        "group": component.group,
        "feature_gate": component.feature_gate,
        "estimated_local_size_mb": component.estimated_local_size_mb,
        "default_checked": component.default_checked,
        "default_policy": component.default_policy,
        "allowed_sources": (
            list(component.allowed_sources)
            if platform_support.current_platform() == "windows"
            else list(available_sources)
        ),
        "available_sources": list(available_sources),
        "platform": platform_support.current_platform(),
        "supported_platforms": list(component.supported_platforms),
        "managed_platforms": list(component.managed_platforms),
        "local_path_parts": (
            list(component.local_path_parts) if SOURCE_LOCAL in available_sources else []
        ),
        "probe_kind": component.probe_kind,
        "probe_args": list(component.probe_args),
        "global_executable_names": (
            list(component.global_executable_names)
            if platform_support.current_platform() == "windows"
            else [name for name in component.global_executable_names if not name.lower().endswith(".exe")]
        ),
        "known_global_paths": (
            list(component.known_global_paths)
            if platform_support.current_platform() == "windows" else []
        ),
        "required_imports": list(component.required_imports),
        "source_url": component.source_url if SOURCE_LOCAL in available_sources else "",
        "license_name": component.license_name,
        "description": component.description,
        "packages": [
            {
                "id": package.id,
                "title": package.title,
                "root_requirement": package.root_requirement,
                "import_names": list(package.import_names),
                "estimated_local_size_mb": package.estimated_local_size_mb,
                "default_checked": package.default_checked,
                "description": package.description,
                "default_settings": package.default_settings,
            }
            for package in component.packages
        ],
        "default_settings": component.default_settings_for_platform(),
        "requirement": artifact_requirements_for_component(component).to_dict(),
    }


def _manifest_payload(manifest: RuntimeDependencyManifest) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "components": [
            _component_to_dict(component) for component in manifest.components
        ],
    }


def _filtered_manifest(component_ids: Sequence[str]) -> RuntimeDependencyManifest:
    manifest = default_runtime_dependency_manifest()
    ids = [str(component_id).strip() for component_id in component_ids]
    ids = [component_id for component_id in ids if component_id]
    if not ids:
        return manifest
    by_id = manifest.by_id()
    missing = [component_id for component_id in ids if component_id not in by_id]
    if missing:
        raise RuntimeDependencyServiceError(
            "Unknown runtime dependency component(s): " + ", ".join(missing)
        )
    return RuntimeDependencyManifest(tuple(by_id[component_id] for component_id in ids))


def _settings_manager_for_cli(config_dir: str | None):
    if config_dir:
        os.environ["SCREPH_CONFIG_DIR"] = str(config_dir)
    from settings_modules.settings_manager import SettingsManager

    return SettingsManager.instance()


def _service_for_args(
    args,
    *,
    filter_components: bool = True,
) -> RuntimeDependencyService:
    manifest = (
        _filtered_manifest(getattr(args, "component", []) or [])
        if filter_components
        else default_runtime_dependency_manifest()
    )
    settings_manager = _settings_manager_for_cli(getattr(args, "config_dir", None))
    state_path = getattr(args, "state_path", None)
    state_store = RuntimeDependencyStateStore(state_path) if state_path else None
    return RuntimeDependencyService(
        settings_manager=settings_manager,
        manifest=manifest,
        state_store=state_store,
        strict_policy_components=False,
    )


def _write_payload(payload: dict[str, Any], args) -> None:
    text = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2 if getattr(args, "pretty", False) else None,
    )
    output_path = getattr(args, "output", None)
    if output_path:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
    print(text)


def _status_counts(snapshot) -> dict[str, int]:
    counts: dict[str, int] = {}
    for component in snapshot.components:
        counts[component.status] = counts.get(component.status, 0) + 1
    return counts


def _check(args) -> tuple[int, dict[str, Any]]:
    service = _service_for_args(args)
    snapshot = service.refresh_status(save=not bool(getattr(args, "no_save", False)))
    blocking = [
        component.to_dict()
        for component in snapshot.components
        if component.enabled and component.status in {"missing", "broken", "unavailable"}
    ]
    return 0, {
        "ok": True,
        "action": "check",
        "requirements_satisfied": not blocking,
        "status_counts": _status_counts(snapshot),
        "blocking_components": blocking,
        "snapshot": snapshot.to_dict(),
    }


def _manifest(args) -> tuple[int, dict[str, Any]]:
    manifest = _filtered_manifest(getattr(args, "component", []) or [])
    return 0, {
        "ok": True,
        "action": "manifest",
        "manifest": _manifest_payload(manifest),
    }


def _install(args) -> tuple[int, dict[str, Any]]:
    requested_values = [
        str(component_id).strip()
        for component_id in (getattr(args, "component", []) or [])
        if str(component_id).strip()
    ]
    requested_ids = (
        {component.id for component in _filtered_manifest(requested_values).components}
        if requested_values
        else set()
    )
    # Package environments depend on the managed Python component even when
    # the requested install target is component-scoped. Keep the full snapshot
    # for dependency state, then narrow only the actual install targets.
    service = _service_for_args(args, filter_components=False)
    snapshot = service.refresh_status(save=True)
    installer = RuntimeDependencyInstaller(manifest=service.manifest)
    repair = bool(getattr(args, "repair", False))
    target_snapshot = (
        replace(
            snapshot,
            components=tuple(
                component for component in snapshot.components
                if component.id in requested_ids
            ),
        )
        if requested_ids and platform_support.current_platform() != "windows"
        else snapshot
    )
    targets = installer.build_targets(target_snapshot, include_valid=repair)
    if requested_ids:
        targets = tuple(
            target for target in targets if target.component_id in requested_ids
        )
    payload_issues = installer.validate_target_payloads(targets)
    from .pinned_acquisition import acquisition_plan, acquisition_preview_issues
    acquisition = []
    blocking_issues = payload_issues
    for target in targets:
        if (download_plan := acquisition_plan(target)) is not None:
            acquisition.append(download_plan)
            blocking_issues = acquisition_preview_issues(target, blocking_issues)
    plan = {
        "component_ids": [target.component_id for target in targets],
        "components": [target.to_dict() for target in targets],
        "install_groups": list(installer.install_group_summary(targets)),
        "payload_ready": not payload_issues,
        "payload_issues": list(payload_issues),
        "payload_acquisition": acquisition,
        "install_ready": not blocking_issues,
        "install_issues": list(blocking_issues),
        "repair": repair,
    }
    if getattr(args, "dry_run", False):
        return 0, {
            "ok": True,
            "action": "install",
            "dry_run": True,
            "install_required": bool(targets),
            "plan": plan,
            "snapshot": snapshot.to_dict(),
        }
    if not targets:
        return 0, {
            "ok": True,
            "action": "install",
            "message": "No local runtime dependency installation is required.",
            "plan": plan,
            "snapshot": snapshot.to_dict(),
        }
    component_states = {component.id: component for component in snapshot.components}
    result, pending = _run_owned_mutation(
        args, action="install", installer=installer, plan=plan,
        invoke=lambda: installer.install_targets(targets, component_states=component_states),
    )
    if pending is not None:
        return 3, pending
    payload = _mutation_payload(service, result, action="install", plan=plan)
    return (0 if result.ok else 3), payload


def _run_owned_mutation(args, *, action, installer, plan, invoke):
    """Retry only cleanup of this invocation's retained original operation."""
    try:
        result = invoke()
    except Exception as error:
        if getattr(error, "code", None) != "install_cleanup_pending":
            raise
        operation = error.operation
        # Parsed args stay alive through main()'s JSON publication and exit.
        # Retain this invocation's original authority without a global registry;
        # returning pending evidence never claims that dropping it proves exit.
        args._retained_install_operation = operation
        # One bounded explicit retry of these original handles. A CLI exit is
        # not evidence of release; unresolved authority lasts until CLI exit.
        if operation.finish_cleanup() is not True:
            return None, {"ok": False, "action": action, "code": "install_cleanup_pending",
                       "cleanup_complete": False, "cleanup_error_code": operation.cleanup_error_code,
                       "plan": plan, "log_path": str(installer.log.path)}
        result = operation.outcome().result
    return result, None


def _mutation_payload(service, result, *, action, plan):
    """Keep the mutation receipt independent of a later status projection."""
    payload = result.to_dict()
    payload.update(action=action, plan=plan)
    try:
        refreshed = service.refresh_status(save=True)
    except Exception as error:
        payload.update(status_refreshed=False, status_refresh_error=str(error))
    else:
        payload.update(status_refreshed=True, snapshot=refreshed.to_dict())
    return payload


def _remove(args) -> tuple[int, dict[str, Any]]:
    component_ids = [
        str(component_id).strip()
        for component_id in (getattr(args, "component", []) or [])
        if str(component_id).strip()
    ]
    if not component_ids:
        raise RuntimeDependencyServiceError(
            "remove requires at least one --component value"
        )
    service = _service_for_args(args, filter_components=False)
    known_components = service.manifest.by_id()
    missing = [
        component_id
        for component_id in component_ids
        if component_id not in known_components
    ]
    if missing:
        raise RuntimeDependencyServiceError(
            "Unknown runtime dependency component(s): " + ", ".join(missing)
        )
    snapshot = service.refresh_status(save=True)
    installer = RuntimeDependencyInstaller(manifest=service.manifest)
    targets = installer.build_remove_targets(
        snapshot,
        selected_component_ids=component_ids,
    )
    remove_issues = installer.validate_remove_targets(targets, snapshot=snapshot)
    plan = {
        "component_ids": [target.component_id for target in targets],
        "components": [target.to_dict() for target in targets],
        "install_groups": list(installer.install_group_summary(targets)),
        "remove_ready": not remove_issues,
        "remove_issues": list(remove_issues),
    }
    if getattr(args, "dry_run", False):
        return 0, {
            "ok": True,
            "action": "remove",
            "dry_run": True,
            "remove_required": bool(targets),
            "plan": plan,
            "snapshot": snapshot.to_dict(),
        }
    if not targets:
        return 0, {
            "ok": True,
            "action": "remove",
            "message": "No local runtime dependency removal is required.",
            "plan": plan,
            "snapshot": snapshot.to_dict(),
        }
    result, pending = _run_owned_mutation(
        args, action="remove", installer=installer, plan=plan,
        invoke=lambda: installer.remove_targets(targets, snapshot=snapshot),
    )
    if pending is not None:
        return 3, pending
    payload = _mutation_payload(service, result, action="remove", plan=plan)
    return (0 if result.ok else 3), payload


def _download(args) -> tuple[int, dict[str, Any]]:
    component_ids = [
        str(component_id).strip()
        for component_id in (getattr(args, "component", []) or [])
        if str(component_id).strip()
    ]
    if not component_ids:
        component_ids = ["ml.runtime"]
    if len(component_ids) != 1:
        raise RuntimeDependencyServiceError(
            "download requires exactly one --component value"
        )
    component_id = component_ids[0]
    if component_id != "ml.runtime":
        raise RuntimeDependencyServiceError(
            "download is currently supported only for ml.runtime"
        )
    service = _service_for_args(args, filter_components=False)
    if component_id not in service.manifest.by_id():
        raise RuntimeDependencyServiceError(
            f"Unknown runtime dependency component: {component_id}"
        )
    archive_url = str(getattr(args, "download_url", "") or "").strip()
    if not archive_url:
        archive_url = service.load_ml_runtime_pack_download_url()
    expected_signer = str(
        getattr(args, "expected_signer_thumbprint", "") or ""
    ).strip()
    if not expected_signer:
        expected_signer = service.load_ml_runtime_pack_expected_signer_thumbprint()
    require_trusted_chain_value = str(
        getattr(args, "require_trusted_chain", "") or ""
    ).strip()
    require_trusted_chain = (
        service.load_ml_runtime_pack_require_trusted_chain()
        if not require_trusted_chain_value
        else _parse_optional_bool(require_trusted_chain_value)
    )
    download_dir_value = str(getattr(args, "download_dir", "") or "").strip()
    download_dir = Path(download_dir_value) if download_dir_value else None
    observation = PackageDownloadTelemetry.for_installer(
        config_dir=str(getattr(args, "config_dir", "") or ""),
        package_id=component_id,
        archive_url=archive_url,
    )
    try:
        result = download_external_pack_archive(
            archive_url=archive_url,
            component_id=component_id,
            download_dir=download_dir,
            expected_signer_thumbprint=expected_signer,
            require_trusted_chain=require_trusted_chain,
            progress_callback=observation.progress if observation is not None else None,
        )
    except BaseException:
        if observation is not None:
            observation.finish(verified=False)
        raise
    if observation is not None:
        observation.finish(verified=True)
    if not bool(getattr(args, "no_save", False)):
        service.set_component_external_payload_path(
            component_id,
            str(result.archive_path),
        )
        snapshot = service.refresh_status(save=True)
    else:
        snapshot = service.refresh_status(save=False)
    return 0, {
        "ok": True,
        "action": "download",
        "component_id": component_id,
        "archive_url": archive_url,
        "archive_path": str(result.archive_path),
        "manifest_path": str(result.manifest_path),
        "sha256_path": str(result.sha256_path),
        "signature_path": str(result.signature_path),
        "signature_metadata_path": str(result.signature_metadata_path),
        "signature": result.signature_payload,
        "saved_external_payload_path": not bool(getattr(args, "no_save", False)),
        "snapshot": snapshot.to_dict(),
    }


def _parse_optional_bool(value: str) -> bool:
    normalized = str(value or "").strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise RuntimeDependencyServiceError(
        f"Expected boolean value, got: {value!r}"
    )


def _parse_package_enabled(value: str) -> tuple[str, bool]:
    text = str(value or "").strip()
    if "=" not in text:
        raise RuntimeDependencyServiceError(
            f"Expected --package-enabled package_id=true, got: {value!r}"
        )
    package_id, enabled = text.split("=", 1)
    package_id = package_id.strip()
    if not package_id:
        raise RuntimeDependencyServiceError(
            f"Expected package id in --package-enabled, got: {value!r}"
        )
    return package_id, _parse_optional_bool(enabled)


def _configure(args) -> tuple[int, dict[str, Any]]:
    # Configuration mutates the shared policy and state. Always use the full
    # manifest so a component-scoped command cannot erase sibling components.
    service = _service_for_args(args, filter_components=False)
    component_ids = [
        str(component_id).strip()
        for component_id in (getattr(args, "component", []) or [])
        if str(component_id).strip()
    ]
    source = str(getattr(args, "source", "") or "").strip()
    enabled = str(getattr(args, "enabled", "") or "").strip()
    custom_path = str(getattr(args, "custom_path", "") or "").strip()
    external_payload_path = str(
        getattr(args, "external_payload_path", "") or ""
    ).strip()
    advanced = str(getattr(args, "advanced", "") or "").strip()
    download_url = str(getattr(args, "download_url", "") or "").strip()
    expected_signer = str(
        getattr(args, "expected_signer_thumbprint", "") or ""
    ).strip()
    require_trusted_chain = str(
        getattr(args, "require_trusted_chain", "") or ""
    ).strip()
    use_detected_globals = bool(getattr(args, "use_detected_globals", False))
    package_enabled_values = list(getattr(args, "package_enabled", []) or [])

    if not component_ids and (
        source
        or enabled
        or custom_path
        or external_payload_path
        or package_enabled_values
    ):
        raise RuntimeDependencyServiceError(
            "configure requires --component when changing component policy"
        )
    if package_enabled_values and len(component_ids) != 1:
        raise RuntimeDependencyServiceError(
            "--package-enabled requires exactly one --component"
        )
    if advanced:
        service.set_advanced_mode_enabled(_parse_optional_bool(advanced))
    if download_url:
        service.set_ml_runtime_pack_download_url(download_url)
    if expected_signer:
        service.set_ml_runtime_pack_expected_signer_thumbprint(expected_signer)
    if require_trusted_chain:
        service.set_ml_runtime_pack_require_trusted_chain(
            _parse_optional_bool(require_trusted_chain)
        )
    for component_id in component_ids:
        if enabled:
            service.set_component_enabled(
                component_id,
                _parse_optional_bool(enabled),
            )
        if custom_path:
            service.set_component_custom_path(component_id, custom_path)
        if external_payload_path:
            service.set_component_external_payload_path(
                component_id,
                external_payload_path,
            )
        if source:
            service.set_component_source(component_id, source)
    if package_enabled_values:
        component_id = component_ids[0]
        for value in package_enabled_values:
            package_id, package_enabled = _parse_package_enabled(value)
            service.set_component_package_enabled(
                component_id,
                package_id,
                package_enabled,
            )

    if use_detected_globals:
        snapshot = service.refresh_status(
            save=False,
            component_ids=component_ids or None,
        )
        allowed_ids = set(component_ids) if component_ids else {
            component.id for component in snapshot.components
        }
        for component in snapshot.components:
            if component.id not in allowed_ids or not component.enabled:
                continue
            manifest_component = service.manifest.component(component.id)
            if SOURCE_GLOBAL not in manifest_component.available_sources():
                continue
            path = component.detected_global_path if component.global_status == "valid" else ""
            if manifest_component.probe_kind != "executable":
                if component.global_status == "unknown":
                    path = next((
                        result.path for result in service.python_candidates_for_component(component.id)
                        if result.is_valid
                    ), "")
                if path:
                    service.set_component_custom_path(component.id, path)
            elif path:
                service.set_component_source(component.id, SOURCE_GLOBAL)

    snapshot = service.refresh_status(
        save=not bool(getattr(args, "no_save", False)),
        component_ids=component_ids or None,
    )
    return 0, {
        "ok": True,
        "action": "configure",
        "status_counts": _status_counts(snapshot),
        "snapshot": snapshot.to_dict(),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Screph runtime dependency JSON bridge",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_common_options(subparser) -> None:
        subparser.add_argument("--config-dir", type=str, default="")
        subparser.add_argument("--state-path", type=str, default="")
        subparser.add_argument("--component", action="append", default=[])
        subparser.add_argument("--output", type=str, default="")
        subparser.add_argument("--pretty", action="store_true")

    manifest_parser = subparsers.add_parser("manifest")
    add_common_options(manifest_parser)

    check_parser = subparsers.add_parser("check")
    add_common_options(check_parser)
    check_parser.add_argument("--no-save", action="store_true")

    install_parser = subparsers.add_parser("install")
    add_common_options(install_parser)
    install_parser.add_argument("--dry-run", action="store_true")
    install_parser.add_argument("--repair", action="store_true")

    remove_parser = subparsers.add_parser("remove")
    add_common_options(remove_parser)
    remove_parser.add_argument("--dry-run", action="store_true")

    configure_parser = subparsers.add_parser("configure")
    add_common_options(configure_parser)
    configure_parser.add_argument(
        "--source",
        choices=[
            SOURCE_LOCAL,
            SOURCE_GLOBAL,
            SOURCE_CUSTOM,
            SOURCE_INSTALL_GLOBAL,
            SOURCE_SKIP,
        ],
        default="",
    )
    configure_parser.add_argument("--enabled", type=str, default="")
    configure_parser.add_argument("--custom-path", type=str, default="")
    configure_parser.add_argument("--external-payload-path", type=str, default="")
    configure_parser.add_argument("--download-url", type=str, default="")
    configure_parser.add_argument(
        "--expected-signer-thumbprint",
        type=str,
        default="",
    )
    configure_parser.add_argument(
        "--require-trusted-chain",
        type=str,
        default="",
    )
    configure_parser.add_argument("--advanced", type=str, default="")
    configure_parser.add_argument("--package-enabled", action="append", default=[])
    configure_parser.add_argument("--use-detected-globals", action="store_true")
    configure_parser.add_argument("--no-save", action="store_true")

    download_parser = subparsers.add_parser("download")
    add_common_options(download_parser)
    download_parser.add_argument("--download-url", type=str, default="")
    download_parser.add_argument("--download-dir", type=str, default="")
    download_parser.add_argument("--expected-signer-thumbprint", type=str, default="")
    download_parser.add_argument("--require-trusted-chain", type=str, default="")
    download_parser.add_argument("--no-save", action="store_true")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "manifest":
            exit_code, payload = _manifest(args)
        elif args.command == "check":
            exit_code, payload = _check(args)
        elif args.command == "install":
            exit_code, payload = _install(args)
        elif args.command == "remove":
            exit_code, payload = _remove(args)
        elif args.command == "configure":
            exit_code, payload = _configure(args)
        elif args.command == "download":
            exit_code, payload = _download(args)
        else:
            raise RuntimeDependencyServiceError(
                f"Unsupported dependency CLI command: {args.command}"
            )
    except Exception as exc:
        exit_code = 1
        payload = {
            "ok": False,
            "action": getattr(args, "command", ""),
            "code": "runtime_dependency_cli_error",
            "error_type": type(exc).__name__,
            "error": str(exc),
            "traceback": traceback.format_exc(),
        }
    _write_payload(payload, args)
    return int(exit_code)


def run_from_main_args(args) -> int:
    command = str(getattr(args, "runtime_dependencies", "") or "").strip()
    argv = [command]
    config_dir = str(getattr(args, "config_dir", "") or "").strip()
    if config_dir:
        argv.extend(["--config-dir", config_dir])
    output = str(getattr(args, "runtime_dependency_output", "") or "").strip()
    if output:
        argv.extend(["--output", output])
    for component_id in getattr(args, "runtime_dependency_component", []) or []:
        argv.extend(["--component", str(component_id)])
    if bool(getattr(args, "runtime_dependency_pretty", False)):
        argv.append("--pretty")
    if command == "check" and bool(getattr(args, "runtime_dependency_no_save", False)):
        argv.append("--no-save")
    if command in {"install", "remove"} and bool(
        getattr(args, "runtime_dependency_dry_run", False)
    ):
        argv.append("--dry-run")
    if command == "install" and bool(getattr(args, "runtime_dependency_repair", False)):
        argv.append("--repair")
    source = str(getattr(args, "runtime_dependency_source", "") or "").strip()
    if source:
        argv.extend(["--source", source])
    enabled = str(getattr(args, "runtime_dependency_enabled", "") or "").strip()
    if enabled:
        argv.extend(["--enabled", enabled])
    custom_path = str(getattr(args, "runtime_dependency_custom_path", "") or "").strip()
    if custom_path:
        argv.extend(["--custom-path", custom_path])
    external_payload_path = str(
        getattr(args, "runtime_dependency_external_payload_path", "") or ""
    ).strip()
    if external_payload_path:
        argv.extend(["--external-payload-path", external_payload_path])
    advanced = str(getattr(args, "runtime_dependency_advanced", "") or "").strip()
    if advanced:
        argv.extend(["--advanced", advanced])
    for value in getattr(args, "runtime_dependency_package_enabled", []) or []:
        argv.extend(["--package-enabled", str(value)])
    if command == "configure" and bool(
        getattr(args, "runtime_dependency_use_detected_globals", False)
    ):
        argv.append("--use-detected-globals")
    if command == "configure" and bool(
        getattr(args, "runtime_dependency_no_save", False)
    ):
        argv.append("--no-save")
    download_url = str(getattr(args, "runtime_dependency_download_url", "") or "").strip()
    if download_url:
        argv.extend(["--download-url", download_url])
    download_dir = str(getattr(args, "runtime_dependency_download_dir", "") or "").strip()
    if download_dir:
        argv.extend(["--download-dir", download_dir])
    expected_signer = str(
        getattr(args, "runtime_dependency_expected_signer_thumbprint", "") or ""
    ).strip()
    if expected_signer:
        argv.extend(["--expected-signer-thumbprint", expected_signer])
    require_trusted_chain = str(
        getattr(args, "runtime_dependency_require_trusted_chain", "") or ""
    ).strip()
    if require_trusted_chain:
        argv.extend(["--require-trusted-chain", require_trusted_chain])
    if command == "download" and bool(
        getattr(args, "runtime_dependency_no_save", False)
    ):
        argv.append("--no-save")
    return main(argv)


if __name__ == "__main__":
    sys.exit(main())
