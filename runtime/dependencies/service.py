"""Runtime dependency service shared by installer and application UI."""

from __future__ import annotations

import copy
import json
import logging
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from screph_process import platform_support

from utils.app_paths import get_runtime_file, resolve_runtime_path
from utils.release_endpoints import DEFAULT_ML_RUNTIME_PACK_PUBLICATION_URL

from .assets import managed_asset_specs_for_component
from .artifacts import artifact_requirements_for_component
from .external_pack_download import (
    RuntimeExternalPackDownloadError,
    inspect_external_pack_download_cache,
    latest_external_pack_archive_path,
)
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
from .probes import (
    ProbeResult,
    detect_global_executable_candidates,
    detect_global_python_candidates,
    probe_executable,
    probe_executable_command,
    probe_python_environment,
)
from .state_store import (
    RuntimeDependencyComponentState,
    RuntimeDependencySnapshot,
    RuntimeDependencyStateError,
    RuntimeDependencyStateStore,
    utc_timestamp,
)
from .subscriptions import (
    RuntimeDependencySubscriptionHub,
    get_runtime_dependency_subscription_hub,
)


logger = logging.getLogger(__name__)


class RuntimeDependencyServiceError(RuntimeError):
    pass


class RuntimeDependencyPolicyError(RuntimeDependencyServiceError):
    """A cached mutation plan no longer represents the owner's current policy."""

    code = "runtime_dependency_policy_stale"


def _same_runtime_path(left: str | Path, right: str | Path) -> bool:
    try:
        return Path(left).expanduser().resolve(strict=False) == Path(
            right
        ).expanduser().resolve(strict=False)
    except Exception:
        return False


class RuntimeDependencyService:
    def __init__(
        self,
        *,
        settings_manager: Any | None = None,
        manifest: RuntimeDependencyManifest | None = None,
        state_store: RuntimeDependencyStateStore | None = None,
        global_python_candidates: Sequence[Sequence[str]] | None = None,
        strict_policy_components: bool = True,
        subscription_hub: RuntimeDependencySubscriptionHub | None = None,
    ) -> None:
        self.settings_manager = settings_manager
        self.manifest = manifest or default_runtime_dependency_manifest()
        self.state_store = state_store or RuntimeDependencyStateStore()
        self.strict_policy_components = bool(strict_policy_components)
        self.subscription_hub = (
            subscription_hub or get_runtime_dependency_subscription_hub()
        )
        self._global_python_candidates = (
            [tuple(candidate) for candidate in global_python_candidates]
            if global_python_candidates is not None
            else None
        )

    def default_component_settings(self) -> dict[str, dict[str, Any]]:
        return self.manifest.default_component_settings()

    def load_policy(self) -> dict[str, dict[str, Any]]:
        defaults = self.default_component_settings()
        if self.settings_manager is None:
            return defaults
        try:
            value = self.settings_manager.get_setting(
                "runtime_dependencies.components",
                defaults,
                expected_type=dict,
            )
        except Exception as exc:
            raise RuntimeDependencyServiceError(
                f"Failed to read runtime dependency settings: {exc}"
            ) from exc
        if not isinstance(value, Mapping):
            raise RuntimeDependencyServiceError(
                "runtime_dependencies.components must be an object"
            )
        policy = copy.deepcopy(defaults)
        known_components = self.manifest.by_id()
        for component_id, component_policy in value.items():
            component_id = str(component_id)
            if component_id not in known_components:
                if not self.strict_policy_components:
                    continue
                raise RuntimeDependencyServiceError(
                    f"Unknown runtime dependency component in settings: {component_id}"
                )
            if not isinstance(component_policy, Mapping):
                raise RuntimeDependencyServiceError(
                    "Runtime dependency component policy must be an object: "
                    f"{component_id}"
                )
            merged = dict(policy.get(component_id, {}))
            merged.update(dict(component_policy))
            self._validate_component_policy(known_components[component_id], merged)
            policy[component_id] = merged
        return policy

    def set_component_source(self, component_id: str, source: str) -> None:
        if source not in {
            SOURCE_LOCAL,
            SOURCE_GLOBAL,
            SOURCE_CUSTOM,
            SOURCE_INSTALL_GLOBAL,
            SOURCE_SKIP,
        }:
            raise RuntimeDependencyServiceError(
                f"Unsupported dependency source: {source}"
            )
        policy = self.load_policy()
        component = self.manifest.by_id().get(component_id)
        if component is None:
            raise RuntimeDependencyServiceError(
                f"Unknown runtime dependency component: {component_id}"
            )
        if source not in component.allowed_sources and source != SOURCE_SKIP:
            raise RuntimeDependencyServiceError(
                f"Source {source!r} is not allowed for {component_id}"
            )
        self._require_available_source(component, source)
        component_policy = dict(policy.get(component_id, {}))
        component_policy["selected_source"] = source
        component_policy["use_detected_global"] = source == SOURCE_GLOBAL
        policy[component_id] = component_policy
        self._persist_policy(policy)

    def set_component_enabled(self, component_id: str, enabled: bool) -> None:
        policy = self.load_policy()
        if component_id not in self.manifest.by_id():
            raise RuntimeDependencyServiceError(
                f"Unknown runtime dependency component: {component_id}"
            )
        component_policy = dict(policy.get(component_id, {}))
        component_policy["enabled"] = bool(enabled)
        policy[component_id] = component_policy
        self._persist_policy(policy)

    def set_component_custom_path(self, component_id: str, custom_path: str) -> None:
        policy = self.load_policy()
        component = self.manifest.by_id().get(component_id)
        if component is None:
            raise RuntimeDependencyServiceError(
                f"Unknown runtime dependency component: {component_id}"
            )
        self._require_available_source(component, SOURCE_CUSTOM)
        component_policy = dict(policy.get(component_id, {}))
        path = str(custom_path or "").strip()
        if path and component.probe_kind != "executable":
            # Do not resolve symlinks: bin/python can identify a virtual environment.
            path = str(Path(path).expanduser().absolute())
        component_policy["custom_path"] = path
        component_policy["selected_source"] = SOURCE_CUSTOM
        component_policy["use_detected_global"] = False
        policy[component_id] = component_policy
        self._persist_policy(policy)

    def set_component_external_payload_path(
        self,
        component_id: str,
        external_payload_path: str,
    ) -> None:
        policy = self.load_policy()
        component = self.manifest.by_id().get(component_id)
        if component is None:
            raise RuntimeDependencyServiceError(
                f"Unknown runtime dependency component: {component_id}"
            )
        if external_payload_path:
            self._require_available_source(component, SOURCE_LOCAL)
        component_policy = dict(policy.get(component_id, {}))
        component_policy["external_payload_path"] = str(
            external_payload_path or ""
        ).strip()
        policy[component_id] = component_policy
        self._persist_policy(policy)

    def mark_component_external_payload_download_canceled(
        self,
        component_id: str,
        message: str,
    ) -> RuntimeDependencySnapshot:
        if component_id not in self.manifest.by_id():
            raise RuntimeDependencyServiceError(
                f"Unknown runtime dependency component: {component_id}"
            )
        snapshot = self.load_snapshot()
        components: list[RuntimeDependencyComponentState] = []
        found = False
        for component_state in snapshot.components:
            if component_state.id != component_id:
                components.append(component_state)
                continue
            found = True
            components.append(
                replace(
                    component_state,
                    external_payload_status="download_canceled",
                    external_payload_error=str(message or "Download canceled."),
                )
            )
        if not found:
            raise RuntimeDependencyServiceError(
                f"Runtime dependency component is missing from snapshot: {component_id}"
            )
        updated = RuntimeDependencySnapshot(
            schema_version=snapshot.schema_version,
            last_probe_at=snapshot.last_probe_at,
            components=tuple(components),
        )
        self.state_store.save(updated)
        self.subscription_hub.notify(updated)
        return updated

    def set_component_package_enabled(
        self,
        component_id: str,
        package_id: str,
        enabled: bool,
    ) -> None:
        policy = self.load_policy()
        component = self.manifest.by_id().get(component_id)
        if component is None:
            raise RuntimeDependencyServiceError(
                f"Unknown runtime dependency component: {component_id}"
            )
        if package_id not in component.package_by_id():
            raise RuntimeDependencyServiceError(
                f"Unknown runtime dependency package for {component_id}: {package_id}"
            )
        component_policy = dict(policy.get(component_id, {}))
        package_overrides = self._package_overrides_for_component(
            component,
            component_policy,
        )
        package_policy = dict(package_overrides.get(package_id, {}))
        package_policy["enabled"] = bool(enabled)
        package_overrides[package_id] = package_policy
        component_policy["package_overrides"] = package_overrides
        policy[component_id] = component_policy
        self._persist_policy(policy)

    def set_advanced_mode_enabled(self, enabled: bool) -> None:
        if self.settings_manager is None:
            raise RuntimeDependencyServiceError(
                "Cannot persist advanced dependency mode without settings manager"
            )
        if not self.settings_manager.set_setting(
            "runtime_dependencies.advanced_mode_enabled",
            bool(enabled),
        ):
            raise RuntimeDependencyServiceError(
                "Failed to save runtime dependency advanced mode"
            )

    def load_advanced_mode_enabled(self) -> bool:
        if self.settings_manager is None:
            return False
        try:
            return bool(
                self.settings_manager.get_setting(
                    "runtime_dependencies.advanced_mode_enabled",
                    False,
                    expected_type=bool,
                )
            )
        except Exception as exc:
            raise RuntimeDependencyServiceError(
                f"Failed to read runtime dependency advanced mode: {exc}"
            ) from exc

    def load_ml_runtime_pack_download_url(self) -> str:
        env_value = self._load_env_setting("SCREPH_ML_RUNTIME_PACK_URL")
        if env_value:
            return env_value
        value = self._load_string_setting(
            "runtime_dependencies.ml_runtime_pack_download_url",
            "",
        )
        if value:
            return value
        try:
            from utils.app_version import load_version_info

            version_value = load_version_info().runtime_dependency_publication_url
        except Exception as exc:
            logger.error(
                "Failed to load runtime dependency publication URL from version metadata: %s",
                exc,
            )
            version_value = ""
        if version_value:
            return version_value
        return DEFAULT_ML_RUNTIME_PACK_PUBLICATION_URL

    def set_ml_runtime_pack_download_url(self, value: str) -> None:
        self._set_string_setting(
            "runtime_dependencies.ml_runtime_pack_download_url",
            value,
        )

    def load_ml_runtime_pack_expected_signer_thumbprint(self) -> str:
        env_value = self._load_env_setting(
            "SCREPH_ML_RUNTIME_PACK_EXPECTED_SIGNER_THUMBPRINT"
        )
        if env_value:
            return env_value
        value = self._load_string_setting(
            "runtime_dependencies.ml_runtime_pack_expected_signer_thumbprint",
            "",
        )
        if value:
            return value
        try:
            from utils.app_version import load_version_info

            return load_version_info().ml_runtime_pack_expected_signer_thumbprint
        except Exception as exc:
            logger.error(
                "Failed to load ML runtime signer thumbprint from version metadata: %s",
                exc,
            )
            return ""

    def set_ml_runtime_pack_expected_signer_thumbprint(self, value: str) -> None:
        self._set_string_setting(
            "runtime_dependencies.ml_runtime_pack_expected_signer_thumbprint",
            value,
        )

    def load_ml_runtime_pack_require_trusted_chain(self) -> bool:
        try:
            from utils.app_version import load_version_info

            version_default = (
                load_version_info().ml_runtime_pack_require_trusted_chain
            )
        except Exception as exc:
            logger.error(
                "Failed to load ML runtime trusted-chain policy from version metadata: %s",
                exc,
            )
            version_default = True
        if self.settings_manager is None:
            return version_default
        try:
            return bool(
                self.settings_manager.get_setting(
                    "runtime_dependencies.ml_runtime_pack_require_trusted_chain",
                    version_default,
                    expected_type=bool,
                )
            )
        except Exception as exc:
            raise RuntimeDependencyServiceError(
                f"Failed to read ML runtime pack signature policy: {exc}"
            ) from exc

    def set_ml_runtime_pack_require_trusted_chain(self, value: bool) -> None:
        if self.settings_manager is None:
            raise RuntimeDependencyServiceError(
                "Cannot persist ML runtime pack signature policy without settings manager"
            )
        if not self.settings_manager.set_setting(
            "runtime_dependencies.ml_runtime_pack_require_trusted_chain",
            bool(value),
        ):
            raise RuntimeDependencyServiceError(
                "Failed to save ML runtime pack signature policy"
            )

    def _load_string_setting(self, key: str, default: str) -> str:
        if self.settings_manager is None:
            return default
        try:
            return str(
                self.settings_manager.get_setting(
                    key,
                    default,
                    expected_type=str,
                )
                or ""
            ).strip()
        except Exception as exc:
            raise RuntimeDependencyServiceError(f"Failed to read {key}: {exc}") from exc

    def _set_string_setting(self, key: str, value: str) -> None:
        if self.settings_manager is None:
            raise RuntimeDependencyServiceError(
                f"Cannot persist {key} without settings manager"
            )
        if not self.settings_manager.set_setting(key, str(value or "").strip()):
            raise RuntimeDependencyServiceError(f"Failed to save {key}")

    def _load_env_setting(self, key: str) -> str:
        import os

        return str(os.environ.get(key) or "").strip()

    def _persist_policy(self, policy: Mapping[str, Mapping[str, Any]]) -> None:
        if self.settings_manager is None:
            raise RuntimeDependencyServiceError(
                "Cannot persist runtime dependency policy without settings manager"
            )
        normalized = {str(key): dict(value) for key, value in policy.items()}
        for component_id, component_policy in normalized.items():
            component = self.manifest.by_id().get(component_id)
            if component is None:
                raise RuntimeDependencyServiceError(
                    f"Unknown runtime dependency component: {component_id}"
                )
            self._validate_component_policy(component, component_policy)
        if not self.settings_manager.set_setting(
            "runtime_dependencies.components",
            normalized,
        ):
            raise RuntimeDependencyServiceError(
                "Failed to save runtime dependency policy"
            )

    def load_snapshot(self) -> RuntimeDependencySnapshot:
        try:
            snapshot = self.state_store.load()
        except RuntimeDependencyStateError:
            raise
        if snapshot.components:
            if any(
                component.platform != platform_support.current_platform()
                for component in snapshot.components
            ):
                return self._snapshot_from_manifest(last_probe_at="")
            saved = {component.id: component for component in snapshot.components}
            if set(saved) != set(self.manifest.by_id()):
                defaults = self._snapshot_from_manifest(last_probe_at=snapshot.last_probe_at)
                return replace(snapshot, components=tuple(
                    saved.get(component.id, component) for component in defaults.components
                ))
            return snapshot
        return self._snapshot_from_manifest(last_probe_at="")

    def require_current_policy(self, snapshot: RuntimeDependencySnapshot) -> None:
        """Admit cached selection only; never probe, refresh, persist or rebase it."""
        current = self.load_policy()
        saved = {component.id: component for component in snapshot.components}
        if len(saved) != len(snapshot.components) or set(saved) != set(self.manifest.by_id()):
            raise RuntimeDependencyPolicyError("runtime_dependency_policy_stale: component set changed")
        for component in self.manifest.components:
            expected = self._component_policy_fields(component, current[component.id])
            actual = {name: getattr(saved[component.id], name) for name in expected}
            try:
                # JSON types are significant: bool/int nested overrides must not
                # compare equal through Python's True == 1 dictionary equality.
                def exact(value):
                    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":"), allow_nan=False).encode("utf-8")

                matches = exact(actual) == exact(expected)
            except (TypeError, ValueError, UnicodeError):
                matches = False
            if not matches:
                raise RuntimeDependencyPolicyError(
                    f"runtime_dependency_policy_stale: selection changed for {component.id}")

    def refresh_status(
        self,
        *,
        save: bool = True,
        component_ids: Iterable[str] | None = None,
        notify: bool = True,
        cancel_check: Callable[[], None] | None = None,
        python_probe_timeout_sec: int = 15,
    ) -> RuntimeDependencySnapshot:
        if type(python_probe_timeout_sec) is not int or not 1 <= python_probe_timeout_sec <= 60:
            raise ValueError("Python probe timeout must be an integer from 1 to 60 seconds")
        if cancel_check is not None:
            cancel_check()
        policy = self.load_policy()
        manifest_by_id = self.manifest.by_id()
        if component_ids is None:
            selected_ids = set(manifest_by_id)
        else:
            selected_ids = {
                str(component_id).strip()
                for component_id in component_ids
                if str(component_id).strip()
            }
            unknown = sorted(selected_ids - set(manifest_by_id))
            if unknown:
                raise RuntimeDependencyServiceError(
                    "Unknown runtime dependency component(s): "
                    + ", ".join(unknown)
                )
        selected_components = tuple(
            component
            for component in self.manifest.components
            if component.id in selected_ids
        )
        probed_by_id: dict[str, RuntimeDependencyComponentState] = {}
        if selected_components:
            portable = platform_support.current_platform() != "windows"
            needs_global_python = any(
                item.probe_kind != "executable"
                and (
                    not portable
                    or (
                        SOURCE_GLOBAL in item.available_sources()
                        and bool(
                            policy.get(item.id, {}).get("enabled", item.default_checked)
                        )
                        and str(
                            policy.get(item.id, {}).get("selected_source") or SOURCE_LOCAL
                        ) == SOURCE_GLOBAL
                    )
                )
                for item in selected_components
            )
            global_python_candidates = (
                self._global_python_commands() if needs_global_python else ()
            )
            for component in selected_components:
                if cancel_check is not None:
                    cancel_check()
                probed_by_id[component.id] = self._probe_component(
                    component,
                    policy.get(component.id, {}),
                    global_python_candidates,
                    cancel_check=cancel_check,
                    python_probe_timeout_sec=python_probe_timeout_sec,
                )
        if len(selected_components) == len(self.manifest.components):
            components = tuple(
                probed_by_id[component.id]
                for component in self.manifest.components
            )
        else:
            previous_by_id = {
                component.id: component for component in self.load_snapshot().components
            }
            defaults_by_id = {
                component.id: component
                for component in self._snapshot_from_manifest(
                    last_probe_at=""
                ).components
            }
            components = tuple(
                probed_by_id.get(component.id)
                or previous_by_id.get(component.id)
                or defaults_by_id[component.id]
                for component in self.manifest.components
            )
        snapshot = RuntimeDependencySnapshot(
            schema_version=1,
            last_probe_at=utc_timestamp(),
            components=components,
        )
        if cancel_check is not None:
            cancel_check()
        if save:
            self.state_store.save(snapshot)
        if notify:
            self.subscription_hub.notify(snapshot)
        return snapshot

    def python_command_for_component(self, component_id: str) -> list[str]:
        component = self.manifest.by_id().get(component_id)
        if component is None:
            raise RuntimeDependencyServiceError(
                f"Unknown runtime dependency component: {component_id}"
            )
        if component.probe_kind == "executable" and not component.required_imports:
            raise RuntimeDependencyServiceError(
                f"Runtime dependency component is not a Python runtime: {component_id}"
            )

        policy = self.load_policy()
        component_policy = policy.get(component_id, {})
        self._validate_component_policy(component, component_policy)
        if not bool(component_policy.get("enabled", component.default_checked)):
            raise RuntimeDependencyServiceError(
                f"Runtime dependency component is disabled: {component.title}"
            )

        selected_source = str(component_policy.get("selected_source") or SOURCE_LOCAL)
        self._require_available_source(component, selected_source)
        if selected_source == SOURCE_SKIP:
            raise RuntimeDependencyServiceError(
                f"Runtime dependency component is skipped: {component.title}"
            )
        if selected_source == SOURCE_LOCAL:
            local_path = self._component_local_path(component, component_policy)
            return self._existing_python_command(
                local_path,
                source_label="local managed runtime",
                component=component,
            )
        if selected_source == SOURCE_CUSTOM:
            custom_path = str(component_policy.get("custom_path") or "").strip()
            if not custom_path:
                raise RuntimeDependencyServiceError(
                    f"Custom Python source is selected for {component.title}, "
                    "but custom_path is empty"
                )
            return self._existing_python_command(
                Path(custom_path).expanduser(),
                source_label="custom runtime",
                component=component,
            )
        if selected_source in {SOURCE_GLOBAL, SOURCE_INSTALL_GLOBAL}:
            global_probe = self._probe_global(
                component,
                required_imports=self._required_imports_for_component(
                    component,
                    self._package_overrides_for_component(component, component_policy),
                ),
            )
            if global_probe.is_valid and global_probe.path:
                return [global_probe.path]
            raise RuntimeDependencyServiceError(
                f"Selected global Python runtime is not ready for {component.title}: "
                f"{global_probe.status}. {global_probe.error}".strip()
            )
        raise RuntimeDependencyServiceError(
            f"Unsupported selected source for {component.title}: {selected_source}"
        )

    def python_candidates_for_component(
        self,
        component_id: str,
        *,
        additional_paths: Sequence[str] = (),
        cancel_check: Callable[[], None] | None = None,
    ) -> tuple[ProbeResult, ...]:
        """Inspect existing interpreters, without installing or selecting anything.

        Every result checks the whole component in one interpreter. Callers run
        this blocking operation outside the GUI thread and persist an explicit
        choice through ``set_component_custom_path``.
        """
        if cancel_check is not None:
            cancel_check()
        component = self.manifest.by_id().get(component_id)
        if component is None or component.probe_kind == "executable":
            raise RuntimeDependencyServiceError(
                f"Not a Python runtime component: {component_id}"
            )
        self._require_available_source(component, SOURCE_CUSTOM)
        component_policy = self.load_policy().get(component_id, {})
        imports = self._required_imports_for_component(
            component,
            self._package_overrides_for_component(component, component_policy),
        )
        paths = [*additional_paths, str(component_policy.get("custom_path") or "")]
        commands = [
            (str(Path(path).expanduser().absolute()),)
            for path in paths if str(path).strip()
        ]
        commands.extend(self._global_python_commands())
        return tuple(self._iter_python_probes(
            commands, required_imports=imports, cancel_check=cancel_check,
        ))

    def executable_path_for_component(self, component_id: str) -> str:
        if component_id == "codex.runtime":
            component = self.manifest.component(component_id)
            policy = self.load_policy()[component_id]
            self._require_available_source(component, str(policy.get("selected_source") or SOURCE_LOCAL))
            from .codex import selected_executable, probe
            executable = selected_executable(self.settings_manager)
            probe(executable)
            return str(executable)
        component = self.manifest.by_id().get(component_id)
        if component is None:
            raise RuntimeDependencyServiceError(
                f"Unknown runtime dependency component: {component_id}"
            )
        if component.probe_kind != "executable":
            raise RuntimeDependencyServiceError(
                f"Runtime dependency component is not an executable: {component_id}"
            )

        policy = self.load_policy()
        component_policy = policy.get(component_id, {})
        self._validate_component_policy(component, component_policy)
        if not bool(component_policy.get("enabled", component.default_checked)):
            raise RuntimeDependencyServiceError(
                f"Runtime dependency component is disabled: {component.title}"
            )

        selected_source = str(component_policy.get("selected_source") or SOURCE_LOCAL)
        self._require_available_source(component, selected_source)
        if selected_source == SOURCE_SKIP:
            raise RuntimeDependencyServiceError(
                f"Runtime dependency component is skipped: {component.title}"
            )
        if selected_source == SOURCE_LOCAL:
            local_path = self._component_local_path(component, component_policy)
            return self._existing_executable_path(
                local_path,
                source_label="local managed runtime",
                component=component,
            )
        if selected_source == SOURCE_CUSTOM:
            custom_path = str(component_policy.get("custom_path") or "").strip()
            if not custom_path:
                raise RuntimeDependencyServiceError(
                    f"Custom executable source is selected for {component.title}, "
                    "but custom_path is empty"
                )
            return self._existing_executable_path(
                Path(custom_path).expanduser(),
                source_label="custom runtime",
                component=component,
            )
        if selected_source in {SOURCE_GLOBAL, SOURCE_INSTALL_GLOBAL}:
            global_probe = self._probe_global(component)
            if global_probe.is_valid and global_probe.path:
                return global_probe.path
            raise RuntimeDependencyServiceError(
                f"Selected global executable is not ready for {component.title}: "
                f"{global_probe.status}. {global_probe.error}".strip()
            )
        raise RuntimeDependencyServiceError(
            f"Unsupported selected source for {component.title}: {selected_source}"
        )

    def _component_policy_fields(self, component, component_policy):
        """Transient normalized policy/layout projection, without observations."""
        self._validate_component_policy(component, component_policy)
        available_sources = component.available_sources()
        local_path = (self._component_local_path(component, component_policy)
                      if SOURCE_LOCAL in available_sources else None)
        return {
            "enabled": bool(component_policy.get("enabled", component.default_checked)),
            "selected_source": str(component_policy.get("selected_source") or SOURCE_LOCAL),
            "custom_path": str(component_policy.get("custom_path") or "").strip(),
            "external_payload_path": str(component_policy.get("external_payload_path") or "").strip(),
            "package_overrides": self._package_overrides_for_component(component, component_policy),
            "local_path": str(local_path) if local_path is not None else "",
            "platform": platform_support.current_platform(),
            "available_sources": available_sources,
        }

    def _snapshot_from_manifest(self, *, last_probe_at: str) -> RuntimeDependencySnapshot:
        policy = self.load_policy()
        components = []
        for component in self.manifest.components:
            component_policy = policy.get(component.id, {})
            policy_fields = self._component_policy_fields(component, component_policy)
            selected_source = policy_fields["selected_source"]
            available_sources = policy_fields["available_sources"]
            local_path = policy_fields["local_path"]
            external_payload_path = policy_fields["external_payload_path"]
            external_payload_state = self._external_payload_state_for_component(
                component,
                external_payload_path,
            )
            package_overrides = policy_fields["package_overrides"]
            components.append(
                RuntimeDependencyComponentState(
                    id=component.id,
                    title=component.title,
                    group=component.group,
                    feature_gate=component.feature_gate,
                    **policy_fields,
                    effective_source=selected_source,
                    status=(
                        "skipped"
                        if selected_source == SOURCE_SKIP
                        or not bool(component_policy.get("enabled", component.default_checked))
                        else (
                            "unknown" if selected_source in available_sources
                            else "unavailable"
                        )
                    ),
                    local_status=("unknown" if local_path else "unavailable"),
                    global_status="unknown",
                    custom_status="unknown",
                    path=local_path,
                    external_payload_status=external_payload_state["status"],
                    external_payload_error=external_payload_state["error"],
                    downloaded_external_payload_path=external_payload_state[
                        "downloaded_path"
                    ],
                    downloaded_external_payload_size_bytes=external_payload_state[
                        "downloaded_size_bytes"
                    ],
                    downloaded_external_payload_count=external_payload_state[
                        "downloaded_count"
                    ],
                    estimated_local_size_mb=self._estimated_local_size_for_component(
                        component,
                        package_overrides,
                    ),
                    estimated_saved_mb_if_global=0,
                    last_error=(
                        self._unavailable_source_message(component, selected_source)
                        if selected_source not in available_sources else ""
                    ),
                )
            )
        return RuntimeDependencySnapshot(
            schema_version=1,
            last_probe_at=last_probe_at,
            components=tuple(components),
        )

    def _probe_component(
        self,
        component: DependencyComponent,
        component_policy: Mapping[str, Any],
        global_python_candidates: Sequence[Sequence[str]],
        *,
        cancel_check: Callable[[], None] | None = None,
        python_probe_timeout_sec: int = 15,
    ) -> RuntimeDependencyComponentState:
        selected_source = str(component_policy.get("selected_source") or SOURCE_LOCAL)
        enabled = bool(component_policy.get("enabled", component.default_checked))
        available_sources = component.available_sources()
        local_path = (
            self._component_local_path(component, component_policy)
            if SOURCE_LOCAL in available_sources else None
        )
        custom_path = str(component_policy.get("custom_path") or "").strip()
        external_payload_path = str(
            component_policy.get("external_payload_path") or ""
        ).strip()
        external_payload_state = self._external_payload_state_for_component(
            component,
            external_payload_path,
        )
        package_overrides = self._package_overrides_for_component(
            component,
            component_policy,
        )
        required_imports = self._required_imports_for_component(
            component,
            package_overrides,
        )

        local_probe = (
            self._probe_local(component, local_path, required_imports=required_imports,
                              python_probe_timeout_sec=python_probe_timeout_sec)
            if local_path is not None else ProbeResult(status="unavailable")
        )
        if cancel_check is not None:
            cancel_check()
        probe_external = (
            platform_support.current_platform() == "windows"
            or (enabled and selected_source != SOURCE_SKIP)
        )
        global_probe = (
            self._probe_global(
                component,
                python_candidates=global_python_candidates,
                required_imports=required_imports,
                cancel_check=cancel_check,
                python_probe_timeout_sec=python_probe_timeout_sec,
            )
            if SOURCE_GLOBAL in available_sources
            and probe_external
            and (
                platform_support.current_platform() == "windows"
                or selected_source == SOURCE_GLOBAL
            )
            else ProbeResult(
                status="unknown" if SOURCE_GLOBAL in available_sources else "unavailable"
            )
        )
        if cancel_check is not None:
            cancel_check()
        custom_probe = (
            self._probe_custom(component, custom_path, required_imports=required_imports,
                               python_probe_timeout_sec=python_probe_timeout_sec)
            if SOURCE_CUSTOM in available_sources
            and probe_external
            and (
                platform_support.current_platform() == "windows"
                or selected_source == SOURCE_CUSTOM
            )
            else ProbeResult(
                status="unknown" if SOURCE_CUSTOM in available_sources else "unavailable"
            )
        )
        source_probe = (
            self._probe_for_selected_source(
                selected_source,
                local_probe=local_probe,
                global_probe=global_probe,
                custom_probe=custom_probe,
                custom_path=custom_path,
            )
            if selected_source in available_sources
            else ProbeResult(
                status="unavailable",
                error=self._unavailable_source_message(component, selected_source),
            )
        )

        estimated_local_size_mb = self._estimated_local_size_for_component(
            component,
            package_overrides,
        )
        savings = estimated_local_size_mb if global_probe.is_valid else 0
        status = source_probe.status
        if selected_source == SOURCE_SKIP or not enabled:
            status = "skipped"
        if component.packages and enabled and not self._enabled_package_ids(
            component,
            package_overrides,
        ):
            status = "skipped"
        return RuntimeDependencyComponentState(
            id=component.id,
            title=component.title,
            group=component.group,
            feature_gate=component.feature_gate,
            selected_source=selected_source,
            effective_source=selected_source,
            status=status,
            local_status=local_probe.status,
            global_status=global_probe.status,
            custom_status=custom_probe.status,
            version=source_probe.version,
            path=source_probe.path,
            local_path=str(local_path) if local_path is not None else "",
            detected_global_path=global_probe.path,
            custom_path=custom_path,
            external_payload_path=external_payload_path,
            external_payload_status=external_payload_state["status"],
            external_payload_error=external_payload_state["error"],
            downloaded_external_payload_path=external_payload_state["downloaded_path"],
            downloaded_external_payload_size_bytes=external_payload_state[
                "downloaded_size_bytes"
            ],
            downloaded_external_payload_count=external_payload_state[
                "downloaded_count"
            ],
            estimated_local_size_mb=estimated_local_size_mb,
            estimated_saved_mb_if_global=savings,
            enabled=enabled,
            last_error=source_probe.error,
            installed_by_screph=local_probe.is_valid,
            package_overrides=package_overrides,
            available_sources=available_sources,
            platform=platform_support.current_platform(),
        )

    def _external_payload_state_for_component(
        self,
        component: DependencyComponent,
        external_payload_path: str,
    ) -> dict[str, Any]:
        requirement = artifact_requirements_for_component(component)
        if not requirement.external_payload_required:
            return {
                "status": "not_required",
                "error": "",
                "downloaded_path": "",
                "downloaded_size_bytes": 0,
                "downloaded_count": 0,
            }
        try:
            cache = inspect_external_pack_download_cache(component_id=component.id)
            downloaded_path = latest_external_pack_archive_path(cache)
            downloaded_path_text = str(downloaded_path) if downloaded_path else ""
            downloaded_size_bytes = (
                downloaded_path.stat().st_size
                if downloaded_path is not None and downloaded_path.exists()
                else 0
            )
            downloaded_count = len(cache.archive_paths)
            active_path = str(external_payload_path or "").strip()
            active_matches_download = bool(
                active_path
                and any(
                    _same_runtime_path(active_path, path)
                    for path in cache.archive_paths
                )
            )
            if active_path:
                if not Path(active_path).expanduser().exists():
                    status = "active_missing"
                elif active_matches_download:
                    status = "active_downloaded"
                elif downloaded_path is not None:
                    status = "downloaded_not_selected"
                else:
                    status = "active_external"
            elif downloaded_path is not None:
                status = "downloaded_not_selected"
            else:
                status = "not_downloaded"
            return {
                "status": status,
                "error": "",
                "downloaded_path": downloaded_path_text,
                "downloaded_size_bytes": downloaded_size_bytes,
                "downloaded_count": downloaded_count,
            }
        except RuntimeExternalPackDownloadError as exc:
            logger.error(
                "Failed to inspect external payload download cache for %s: %s",
                component.id,
                exc,
            )
            return {
                "status": "cache_error",
                "error": str(exc),
                "downloaded_path": "",
                "downloaded_size_bytes": 0,
                "downloaded_count": 0,
            }
        except Exception as exc:
            logger.exception(
                "Unexpected external payload cache error for %s",
                component.id,
            )
            return {
                "status": "cache_error",
                "error": str(exc),
                "downloaded_path": "",
                "downloaded_size_bytes": 0,
                "downloaded_count": 0,
            }

    def _probe_for_selected_source(
        self,
        selected_source: str,
        *,
        local_probe: ProbeResult,
        global_probe: ProbeResult,
        custom_probe: ProbeResult,
        custom_path: str,
    ) -> ProbeResult:
        if selected_source == SOURCE_LOCAL:
            return local_probe
        if selected_source == SOURCE_GLOBAL:
            return global_probe
        if selected_source == SOURCE_INSTALL_GLOBAL:
            return global_probe
        if selected_source == SOURCE_SKIP:
            return ProbeResult(status="skipped")
        if selected_source == SOURCE_CUSTOM:
            if not custom_path:
                return ProbeResult(
                    status="broken",
                    error="Custom source is selected but custom_path is empty",
                )
            return custom_probe
        raise RuntimeDependencyServiceError(
            f"Unsupported selected runtime dependency source: {selected_source}"
        )

    def _probe_local(
        self,
        component: DependencyComponent,
        local_path: Path,
        *,
        required_imports: tuple[str, ...] | None = None,
        python_probe_timeout_sec: int = 15,
    ) -> ProbeResult:
        if component.id == "codex.runtime":
            from .codex import probe, CodexRuntimeError, runtime_root, managed_executable
            try:
                if local_path == runtime_root():
                    # A broken descriptor is represented by its owning directory in metadata.
                    # It is never an executable fallback.
                    local_path = managed_executable()
                version = probe(local_path)
                return ProbeResult(status="valid", path=str(local_path), version=version)
            except CodexRuntimeError as exc:
                return ProbeResult(status="missing" if not local_path.is_file() else "broken",
                                   path=str(local_path), error=str(exc))
        imports = component.required_imports if required_imports is None else required_imports
        if component.probe_kind == "executable":
            probe = probe_executable_command(
                local_path,
                version_args=component.probe_args,
            )
            return self._combine_local_probe_with_managed_assets(component, probe)
        if component.probe_kind == "python" or component.required_imports:
            if not local_path.exists():
                return ProbeResult(status="missing", path=str(local_path))
            probe = probe_python_environment(
                (str(local_path),),
                required_imports=imports,
                timeout_sec=python_probe_timeout_sec,
            )
            return self._combine_local_probe_with_managed_assets(component, probe)
        probe = probe_executable(local_path)
        return self._combine_local_probe_with_managed_assets(component, probe)

    def _combine_local_probe_with_managed_assets(
        self,
        component: DependencyComponent,
        base_probe: ProbeResult,
    ) -> ProbeResult:
        if not base_probe.is_valid:
            return base_probe
        asset_probe = self._probe_managed_assets(component)
        if asset_probe.is_valid:
            return base_probe
        return ProbeResult(
            status=asset_probe.status,
            path=base_probe.path,
            version=base_probe.version,
            error=asset_probe.error,
        )

    def _probe_managed_assets(self, component: DependencyComponent) -> ProbeResult:
        specs = managed_asset_specs_for_component(component.id)
        if not specs:
            return ProbeResult(status="valid")
        valid_paths: list[str] = []
        for spec in specs:
            target = spec.resolve_target()
            if not target.exists():
                return ProbeResult(
                    status="missing",
                    path=str(target),
                    error=(
                        f"Managed asset missing for {component.title}: "
                        f"{spec.title} at {target}"
                    ),
                )
            missing_files: list[str] = []
            for relative_file in spec.required_files:
                normalized = PurePosixPath(str(relative_file).replace("\\", "/"))
                if normalized.is_absolute() or ".." in normalized.parts:
                    return ProbeResult(
                        status="broken",
                        path=str(target),
                        error=(
                            f"Managed asset required file path is unsafe for "
                            f"{spec.id}: {relative_file}"
                        ),
                    )
                if not (target / Path(*normalized.parts)).is_file():
                    missing_files.append(relative_file)
            if missing_files:
                return ProbeResult(
                    status="broken",
                    path=str(target),
                    error=(
                        f"Managed asset required files are missing for "
                        f"{spec.id}: {', '.join(missing_files)}"
                    ),
                )
            valid_paths.append(str(target))
        return ProbeResult(status="valid", path="; ".join(valid_paths))

    def _probe_global(
        self,
        component: DependencyComponent,
        *,
        python_candidates: Sequence[Sequence[str]] | None = None,
        required_imports: tuple[str, ...] | None = None,
        cancel_check: Callable[[], None] | None = None,
        python_probe_timeout_sec: int = 15,
    ) -> ProbeResult:
        if component.id == "codex.runtime":
            import shutil
            from .codex import native_executable_name
            candidate = shutil.which(native_executable_name())
            return self._probe_local(component, Path(candidate)) if candidate else ProbeResult(status="missing")
        imports = component.required_imports if required_imports is None else required_imports
        if component.probe_kind == "executable":
            last_error = ""
            names = component.global_executable_names
            if not names and component.local_path_parts:
                names = (component.local_path_parts[-1],)
            known_paths = component.known_global_paths
            if platform_support.current_platform() != "windows":
                names = tuple(name for name in names if not name.lower().endswith(".exe"))
                known_paths = ()
            candidates = detect_global_executable_candidates(
                names,
                known_paths=known_paths,
            )
            for candidate in candidates:
                if cancel_check is not None:
                    cancel_check()
                result = probe_executable_command(
                    candidate,
                    version_args=component.probe_args,
                )
                if result.is_valid:
                    return result
                last_error = result.error
            return ProbeResult(status="missing", error=last_error)
        candidates = (
            self._global_python_commands()
            if python_candidates is None else python_candidates
        )
        first_broken = None
        for result in self._iter_python_probes(
            candidates, required_imports=imports, cancel_check=cancel_check,
            python_probe_timeout_sec=python_probe_timeout_sec,
        ):
            if result.is_valid:
                return result
            if first_broken is None and result.status == "broken":
                first_broken = result
        return first_broken or ProbeResult(
            status="missing", error="No compatible Python interpreter was found.",
        )

    def _probe_custom(
        self,
        component: DependencyComponent,
        custom_path: str,
        *,
        required_imports: tuple[str, ...] | None = None,
        python_probe_timeout_sec: int = 15,
    ) -> ProbeResult:
        imports = component.required_imports if required_imports is None else required_imports
        if not custom_path:
            return ProbeResult(status="unknown")
        path = Path(custom_path).expanduser()
        if component.id == "codex.runtime":
            if not path.is_absolute():
                return ProbeResult(status="broken", error="Codex requires an absolute executable path.")
            return self._probe_local(component, path)
        if component.probe_kind == "executable":
            return probe_executable_command(
                path,
                version_args=component.probe_args,
            )
        if component.probe_kind == "python" or component.required_imports:
            if not path.exists():
                return ProbeResult(status="missing", path=str(path))
            return probe_python_environment(
                (str(path),),
                required_imports=imports,
                timeout_sec=python_probe_timeout_sec,
            )
        return probe_executable(path)

    def _global_python_commands(self) -> Sequence[Sequence[str]]:
        if self._global_python_candidates is not None:
            return self._global_python_candidates
        return detect_global_python_candidates()

    @staticmethod
    def _iter_python_probes(
        candidates: Sequence[Sequence[str]],
        *,
        required_imports: tuple[str, ...],
        cancel_check: Callable[[], None] | None = None,
        python_probe_timeout_sec: int = 15,
    ) -> Iterator[ProbeResult]:
        seen_commands: set[tuple[str, ...]] = set()
        seen_paths: set[str] = set()
        windows = platform_support.current_platform() == "windows"
        for command in candidates:
            command = tuple(command)
            if not command:
                continue
            key = tuple(part.casefold() if windows else part for part in command)
            if key in seen_commands:
                continue
            seen_commands.add(key)
            if cancel_check is not None:
                cancel_check()
            result = probe_python_environment(command, required_imports=required_imports,
                                              timeout_sec=python_probe_timeout_sec)
            if cancel_check is not None:
                cancel_check()
            path_key = result.path.casefold() if windows else result.path
            if path_key and path_key in seen_paths:
                continue
            if path_key:
                seen_paths.add(path_key)
            yield result

    def _component_local_path(
        self,
        component: DependencyComponent,
        component_policy: Mapping[str, Any],
    ) -> Path:
        if component.id == "codex.runtime":
            from .codex import managed_executable, runtime_root, CodexRuntimeError
            try:
                return managed_executable()
            except CodexRuntimeError:
                return runtime_root()
        configured = str(component_policy.get("local_path") or "").strip()
        if configured:
            return resolve_runtime_path(configured)
        if component.local_path_parts:
            return get_runtime_file(*component.local_path_parts)
        return get_runtime_file("deps", component.id.replace(".", "_"))

    def _existing_python_command(
        self,
        path: Path,
        *,
        source_label: str,
        component: DependencyComponent,
    ) -> list[str]:
        if not path.exists():
            raise RuntimeDependencyServiceError(
                f"Selected {source_label} for {component.title} is missing: {path}"
            )
        if not path.is_file():
            raise RuntimeDependencyServiceError(
                f"Selected {source_label} for {component.title} is not a file: {path}"
            )
        return [str(path)]

    def _existing_executable_path(
        self,
        path: Path,
        *,
        source_label: str,
        component: DependencyComponent,
    ) -> str:
        probe = probe_executable_command(path, version_args=component.probe_args)
        if probe.is_valid and probe.path:
            return probe.path
        if probe.status == "missing":
            raise RuntimeDependencyServiceError(
                f"Selected {source_label} for {component.title} is missing: {path}"
            )
        raise RuntimeDependencyServiceError(
            f"Selected {source_label} for {component.title} is broken: "
            f"{probe.error or probe.status}"
        )

    def _unavailable_source_message(
        self,
        component: DependencyComponent,
        source: str,
    ) -> str:
        return (
            f"Runtime dependency source {source!r} for {component.id} is unavailable "
            f"on {platform_support.current_platform()}"
        )

    def _require_available_source(
        self,
        component: DependencyComponent,
        source: str,
    ) -> None:
        if source not in component.available_sources():
            raise RuntimeDependencyServiceError(
                self._unavailable_source_message(component, source)
            )

    def _validate_component_policy(
        self,
        component: DependencyComponent,
        component_policy: Mapping[str, Any],
    ) -> None:
        selected_source = str(component_policy.get("selected_source") or SOURCE_LOCAL)
        allowed = set(component.allowed_sources) | {SOURCE_SKIP}
        if selected_source not in allowed:
            raise RuntimeDependencyServiceError(
                f"Unsupported selected source for {component.id}: {selected_source}"
            )
        for key in ("enabled", "use_detected_global", "allow_global_install"):
            if key in component_policy and not isinstance(component_policy[key], bool):
                raise RuntimeDependencyServiceError(
                    f"{component.id}.{key} must be a boolean"
                )
        for key in ("global_path", "local_path", "custom_path", "external_payload_path"):
            if key in component_policy and not isinstance(component_policy[key], str):
                raise RuntimeDependencyServiceError(
                    f"{component.id}.{key} must be a string"
                )
        package_overrides = component_policy.get("package_overrides", {})
        if package_overrides is not None and not isinstance(package_overrides, Mapping):
            raise RuntimeDependencyServiceError(
                f"{component.id}.package_overrides must be an object"
            )
        if isinstance(package_overrides, Mapping):
            known_packages = component.package_by_id()
            for package_id, package_policy in package_overrides.items():
                package_id = str(package_id)
                if package_id not in known_packages:
                    raise RuntimeDependencyServiceError(
                        f"Unknown package override for {component.id}: {package_id}"
                    )
                if not isinstance(package_policy, Mapping):
                    raise RuntimeDependencyServiceError(
                        f"{component.id}.package_overrides.{package_id} must be an object"
                    )
                if "enabled" in package_policy and not isinstance(
                    package_policy["enabled"],
                    bool,
                ):
                    raise RuntimeDependencyServiceError(
                        f"{component.id}.package_overrides.{package_id}.enabled "
                        "must be a boolean"
                    )

    def _package_overrides_for_component(
        self,
        component: DependencyComponent,
        component_policy: Mapping[str, Any],
    ) -> dict[str, dict[str, Any]]:
        overrides = {
            package.id: package.default_settings for package in component.packages
        }
        raw_overrides = component_policy.get("package_overrides", {})
        if not isinstance(raw_overrides, Mapping):
            return overrides
        for package_id, raw_package_policy in raw_overrides.items():
            package_id = str(package_id)
            if package_id not in overrides or not isinstance(raw_package_policy, Mapping):
                continue
            package_policy = dict(overrides[package_id])
            package_policy.update(dict(raw_package_policy))
            overrides[package_id] = package_policy
        return overrides

    def _enabled_package_ids(
        self,
        component: DependencyComponent,
        package_overrides: Mapping[str, Mapping[str, Any]],
    ) -> tuple[str, ...]:
        enabled: list[str] = []
        for package in component.packages:
            package_policy = package_overrides.get(package.id, {})
            if bool(package_policy.get("enabled", package.default_checked)):
                enabled.append(package.id)
        return tuple(enabled)

    def _required_imports_for_component(
        self,
        component: DependencyComponent,
        package_overrides: Mapping[str, Mapping[str, Any]],
    ) -> tuple[str, ...]:
        if not component.packages:
            return component.required_imports
        imports: list[str] = list(component.required_imports)
        enabled_package_ids = set(
            self._enabled_package_ids(component, package_overrides)
        )
        for package in component.packages:
            if package.id not in enabled_package_ids:
                continue
            imports.extend(package.import_names)
        return tuple(dict.fromkeys(imports))

    def _estimated_local_size_for_component(
        self,
        component: DependencyComponent,
        package_overrides: Mapping[str, Mapping[str, Any]],
    ) -> int:
        if not component.packages:
            return component.estimated_local_size_mb
        total = 0
        for package in component.packages:
            package_policy = package_overrides.get(package.id, {})
            if bool(package_policy.get("enabled", package.default_checked)):
                total += package.estimated_local_size_mb
        return total
