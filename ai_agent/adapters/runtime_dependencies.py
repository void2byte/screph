"""Agent adapter for product runtime dependency diagnostics."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QDesktopServices

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from runtime.dependencies.service import RuntimeDependencyPolicyError
from runtime.dependencies.pinned_acquisition import (
    acquisition_plan, acquisition_preview_issues, supports_acquisition,
)
from .runtime_dependency_jobs import RuntimeDependencyJobs
from .platform_action_previews import PlatformActionPreviewOwner, file_scope

RUNTIME_DEPENDENCY_EXPLAIN_STATUS_ACTION = "runtime_dependency.explain_status"
RUNTIME_DEPENDENCY_EXPLAIN_RUNTIME_PLAN_ACTION = (
    "runtime_dependency.explain_runtime_plan"
)
DEPENDENCIES_EXPLAIN_RUNTIME_PLAN_ACTION = "dependencies.explain_runtime_plan"
RUNTIME_DEPENDENCY_OPEN_SETTINGS_ACTION = "runtime_dependency.open_settings"
RUNTIME_DEPENDENCY_OPEN_LOG_PATH_ACTION = "runtime_dependency.open_log_path"
DEPENDENCIES_OPEN_LOG_PATH_ACTION = "dependencies.open_log_path"
RUNTIME_DEPENDENCY_REPAIR_ACTION = "runtime_dependency.repair"
RUNTIME_DEPENDENCY_REMOVE_LOCAL_ACTION = "runtime_dependency.remove_local"
RUNTIME_DEPENDENCY_DOWNLOAD_EXTERNAL_PACK_ACTION = (
    "runtime_dependency.download_external_pack"
)
RUNTIME_DEPENDENCY_OPEN_DOWNLOAD_CACHE_ACTION = (
    "runtime_dependency.open_download_cache"
)
RUNTIME_DEPENDENCY_USE_DOWNLOADED_PACK_ACTION = (
    "runtime_dependency.use_downloaded_pack"
)
RUNTIME_DEPENDENCY_CLEAR_DOWNLOAD_CACHE_ACTION = (
    "runtime_dependency.clear_download_cache"
)
DEPENDENCIES_VERIFY_EXTERNAL_PACK_ACTION = "dependencies.verify_external_pack"
RUNTIME_DEPENDENCY_JOB_STATUS_ACTION = "runtime_dependency.job_status"
RUNTIME_DEPENDENCY_CANCEL_JOB_ACTION = "runtime_dependency.cancel_job"
RUNTIME_DEPENDENCY_RETRY_CLEANUP_ACTION = "runtime_dependency.retry_cleanup"
_JOB_ACTIONS = {
    RUNTIME_DEPENDENCY_JOB_STATUS_ACTION,
    RUNTIME_DEPENDENCY_CANCEL_JOB_ACTION,
    RUNTIME_DEPENDENCY_RETRY_CLEANUP_ACTION,
}

logger = logging.getLogger(__name__)


class RuntimeDependenciesAgentAdapter(PlatformActionPreviewOwner):
    key = "runtime_dependencies"
    competence = "runtime_dependencies"

    def __init__(
        self,
        *,
        settings_manager: Any,
        service: Any | None = None,
        installer_factory: Any | None = None,
        download_backend: Any | None = None,
        path_opener: Any | None = None,
        host_main_window: Any | None = None,
    ) -> None:
        self._init_action_previews()
        self.settings_manager = settings_manager
        self._service = service
        self._installer_factory = installer_factory
        self._download_backend = download_backend
        self._path_opener = path_opener
        self.host_main_window = host_main_window
        self._mutation_jobs: RuntimeDependencyJobs | None = None

    def attach_host_main_window(self, host_main_window: Any | None) -> None:
        self.host_main_window = host_main_window

    def cancel_owned_job(self, job_id: str) -> None:
        """Stop may cancel only the exact operation retained by this adapter."""
        if self._mutation_jobs is not None:
            self._mutation_jobs.cancel(job_id)

    def _stale_policy_result(self, spec, component_id, code):
        return ActionResult.blocked(
            kind=spec.kind, competence=spec.competence, code=code,
            message=QCoreApplication.translate(
                "RuntimeDependenciesAgentAdapter",
                "Настройки runtime dependency изменились. Обновите состояние перед запуском операции.",
            ),
            details={"adapter_key": self.key, "component_id": component_id},
        )

    def _mutation_busy_result(self, spec):
        jobs = self._mutation_jobs
        if jobs is None or not jobs.busy:
            return None
        return ActionResult.blocked(
            kind=spec.kind, competence=spec.competence,
            code="agent.runtime_dependency.job_busy",
            message=QCoreApplication.translate(
                "RuntimeDependenciesAgentAdapter",
                "Операция runtime dependency ещё выполняется или ожидает очистки.",
            ),
            details=jobs.snapshot(jobs.request.job_id),
        )

    def _start_mutation(self, request, spec, *, service, installer, snapshot, targets, action, payload):
        busy = self._mutation_busy_result(spec)
        if busy is not None:
            return busy
        try:
            if self._mutation_jobs is None:
                self._mutation_jobs = RuntimeDependencyJobs()
            if action == "repair":
                operation = installer.create_install_operation(
                    targets, component_states={item.id: item for item in snapshot.components},
                )
            else:
                operation = installer.create_remove_operation(targets, snapshot=snapshot)
            job = self._mutation_jobs.start(
                operation, action=action,
                component_id=str(request.input_payload["component_id"]), service=service,
            )
        except Exception:
            logger.exception("agent.runtime_dependency.job_start_failed")
            return ActionResult.failed(
                kind=spec.kind, competence=spec.competence,
                code="agent.runtime_dependency.job_start_failed",
                message=QCoreApplication.translate(
                    "RuntimeDependenciesAgentAdapter",
                    "Не удалось запустить операцию runtime dependency.",
                ),
                details={"adapter_key": self.key},
            )
        return ActionResult(
            status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence,
            message=QCoreApplication.translate(
                "RuntimeDependenciesAgentAdapter",
                "Операция runtime dependency принята. Завершение проверяется по job_id.",
            ),
            output_payload={**payload, **job},
        )

    def _job_action(self, request, spec, *, status):
        job_id = str(request.input_payload.get("job_id") or "")
        try:
            jobs = self._mutation_jobs
            if jobs is None:
                raise KeyError(job_id)
            payload = jobs.snapshot(job_id)
            if status is ActionStatus.APPLIED:
                if spec.kind == RUNTIME_DEPENDENCY_CANCEL_JOB_ACTION:
                    payload = jobs.cancel(job_id)
                elif spec.kind == RUNTIME_DEPENDENCY_RETRY_CLEANUP_ACTION:
                    payload = jobs.retry_cleanup(job_id)
        except KeyError:
            return ActionResult.blocked(
                kind=spec.kind, competence=spec.competence,
                code="agent.runtime_dependency.job_unknown",
                message=QCoreApplication.translate(
                    "RuntimeDependenciesAgentAdapter",
                    "Задание runtime dependency не принадлежит текущему адаптеру.",
                ),
                details={"adapter_key": self.key, "job_id": job_id},
            )
        return ActionResult(
            status=status, kind=spec.kind, competence=spec.competence,
            message=QCoreApplication.translate(
                "RuntimeDependenciesAgentAdapter", "Состояние операции runtime dependency.",
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _preview_scope(self, request, spec):
        """Bind approval to cached owner selection; never probe or fetch here."""
        kind = spec.kind
        if kind in _JOB_ACTIONS:
            return {"owner": id(self._mutation_jobs), "job_id": request.input_payload.get("job_id")}
        if kind == RUNTIME_DEPENDENCY_OPEN_SETTINGS_ACTION:
            return {"host": id(self.host_main_window)}
        if kind in {RUNTIME_DEPENDENCY_OPEN_LOG_PATH_ACTION, DEPENDENCIES_OPEN_LOG_PATH_ACTION}:
            directory = _runtime_dependency_logs_dir()
            return {"path": str(_latest_runtime_dependency_log_path(directory) or directory)}
        if kind in {RUNTIME_DEPENDENCY_DOWNLOAD_EXTERNAL_PACK_ACTION,
                    RUNTIME_DEPENDENCY_OPEN_DOWNLOAD_CACHE_ACTION,
                    RUNTIME_DEPENDENCY_USE_DOWNLOADED_PACK_ACTION,
                    RUNTIME_DEPENDENCY_CLEAR_DOWNLOAD_CACHE_ACTION}:
            component = str(request.input_payload.get("component_id") or "")
            if component != "ml.runtime":
                # The native preview returns its precise unsupported-component error.
                return {"unsupported_component": component}
        service = self._runtime_dependency_service()
        scope = {"policy": service.load_policy()}
        if kind in {RUNTIME_DEPENDENCY_REPAIR_ACTION, RUNTIME_DEPENDENCY_REMOVE_LOCAL_ACTION}:
            scope["snapshot"] = service.load_snapshot().to_dict()
        if kind == RUNTIME_DEPENDENCY_REPAIR_ACTION:
            targets = _repair_targets_for_component(
                self._runtime_dependency_installer(service), service.load_snapshot(),
                component_id=str(request.input_payload.get("component_id") or ""),
                include_valid=bool(request.input_payload.get("include_valid", False)),
            )
            scope["payload_acquisition"] = [
                plan for target in targets if (plan := acquisition_plan(target)) is not None
            ]
        if kind in {RUNTIME_DEPENDENCY_DOWNLOAD_EXTERNAL_PACK_ACTION,
                    RUNTIME_DEPENDENCY_OPEN_DOWNLOAD_CACHE_ACTION,
                    RUNTIME_DEPENDENCY_USE_DOWNLOADED_PACK_ACTION,
                    RUNTIME_DEPENDENCY_CLEAR_DOWNLOAD_CACHE_ACTION}:
            backend = self._runtime_dependency_download_backend()
            cache = backend.inspect_cache(component_id=str(request.input_payload.get("component_id") or ""))
            scope["cache"] = _cache_payload(cache)
            paths = {str(path) for name in ("file_paths", "archive_paths", "sidecar_paths", "temp_paths")
                     for path in tuple(getattr(cache, name, ()) or ())}
            scope["files"] = [file_scope(path, content=False) for path in sorted(paths)]
        if kind == RUNTIME_DEPENDENCY_DOWNLOAD_EXTERNAL_PACK_ACTION:
            scope["download"] = {
                "url": service.load_ml_runtime_pack_download_url(),
                "signer": service.load_ml_runtime_pack_expected_signer_thumbprint(),
                "trusted_chain": service.load_ml_runtime_pack_require_trusted_chain(),
            }
        return scope

    def _preview_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind in _JOB_ACTIONS:
            return self._job_action(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == RUNTIME_DEPENDENCY_EXPLAIN_STATUS_ACTION:
            return self._explain_status(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind in {
            RUNTIME_DEPENDENCY_EXPLAIN_RUNTIME_PLAN_ACTION,
            DEPENDENCIES_EXPLAIN_RUNTIME_PLAN_ACTION,
        }:
            return self._explain_runtime_plan(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == RUNTIME_DEPENDENCY_OPEN_SETTINGS_ACTION:
            return self._open_settings(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind in {
            RUNTIME_DEPENDENCY_OPEN_LOG_PATH_ACTION,
            DEPENDENCIES_OPEN_LOG_PATH_ACTION,
        }:
            return self._open_log_path(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == RUNTIME_DEPENDENCY_REPAIR_ACTION:
            return self._repair(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == RUNTIME_DEPENDENCY_REMOVE_LOCAL_ACTION:
            return self._remove_local(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == RUNTIME_DEPENDENCY_DOWNLOAD_EXTERNAL_PACK_ACTION:
            return self._download_external_pack(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == RUNTIME_DEPENDENCY_OPEN_DOWNLOAD_CACHE_ACTION:
            return self._open_download_cache(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == RUNTIME_DEPENDENCY_USE_DOWNLOADED_PACK_ACTION:
            return self._use_downloaded_pack(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == RUNTIME_DEPENDENCY_CLEAR_DOWNLOAD_CACHE_ACTION:
            return self._clear_download_cache(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == DEPENDENCIES_VERIFY_EXTERNAL_PACK_ACTION:
            return self._verify_external_pack(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def _apply_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind in _JOB_ACTIONS:
            return self._job_action(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == RUNTIME_DEPENDENCY_EXPLAIN_STATUS_ACTION:
            return self._explain_status(request, spec, status=ActionStatus.APPLIED)
        if spec.kind in {
            RUNTIME_DEPENDENCY_EXPLAIN_RUNTIME_PLAN_ACTION,
            DEPENDENCIES_EXPLAIN_RUNTIME_PLAN_ACTION,
        }:
            return self._explain_runtime_plan(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == RUNTIME_DEPENDENCY_OPEN_SETTINGS_ACTION:
            return self._open_settings(request, spec, status=ActionStatus.APPLIED)
        if spec.kind in {
            RUNTIME_DEPENDENCY_OPEN_LOG_PATH_ACTION,
            DEPENDENCIES_OPEN_LOG_PATH_ACTION,
        }:
            return self._open_log_path(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == RUNTIME_DEPENDENCY_REPAIR_ACTION:
            return self._repair(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == RUNTIME_DEPENDENCY_REMOVE_LOCAL_ACTION:
            return self._remove_local(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == RUNTIME_DEPENDENCY_DOWNLOAD_EXTERNAL_PACK_ACTION:
            return self._download_external_pack(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == RUNTIME_DEPENDENCY_OPEN_DOWNLOAD_CACHE_ACTION:
            return self._open_download_cache(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == RUNTIME_DEPENDENCY_USE_DOWNLOADED_PACK_ACTION:
            return self._use_downloaded_pack(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == RUNTIME_DEPENDENCY_CLEAR_DOWNLOAD_CACHE_ACTION:
            return self._clear_download_cache(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == DEPENDENCIES_VERIFY_EXTERNAL_PACK_ACTION:
            return self._verify_external_pack(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        del context
        kind = str(revert_token.get("kind") or "runtime_dependency.revert")
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def _explain_status(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        component_id = str(request.input_payload.get("component_id") or "").strip()
        try:
            service = self._runtime_dependency_service()
            snapshot = service.load_snapshot()
            manifest = service.manifest
        except Exception as exc:
            logger.exception("agent.runtime_dependency.snapshot_read_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.snapshot_read_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось прочитать runtime dependency snapshot: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        components = [_component_payload(component) for component in snapshot.components]
        manifest_by_id = manifest.by_id() if hasattr(manifest, "by_id") else {}
        for component in components:
            manifest_component = manifest_by_id.get(component["id"])
            if manifest_component is not None:
                component["manifest"] = _manifest_component_payload(manifest_component)
        if component_id:
            components = [
                component for component in components if component["id"] == component_id
            ]
            if not components:
                logger.error(
                    "agent.runtime_dependency.component_unknown component_id=%s",
                    component_id,
                )
                return ActionResult.blocked(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.runtime_dependency.component_unknown",
                    message=f"Runtime dependency component is unknown: {component_id}",
                    details={"adapter_key": self.key, "component_id": component_id},
                )
        status_counts: dict[str, int] = {}
        source_counts: dict[str, int] = {}
        not_ready = []
        total_size_mb = 0
        for component in components:
            component_status = str(component.get("status") or "unknown")
            source = str(component.get("selected_source") or "unknown")
            status_counts[component_status] = status_counts.get(component_status, 0) + 1
            source_counts[source] = source_counts.get(source, 0) + 1
            total_size_mb += int(component.get("estimated_local_size_mb") or 0)
            if component_status not in {"valid", "skipped"}:
                not_ready.append(component["id"])
        payload = {
            "adapter_key": self.key,
            "component_id": component_id,
            "snapshot": {
                "schema_version": snapshot.schema_version,
                "last_probe_at": snapshot.last_probe_at,
                "component_count": len(snapshot.components),
            },
            "status_counts": status_counts,
            "source_counts": source_counts,
            "components": components,
            "context_summary": {
                "component_id": component_id,
                "component_count": len(components),
                "status_counts": status_counts,
                "not_ready_count": len(not_ready),
                "not_ready": not_ready[:10],
                "estimated_local_size_mb": total_size_mb,
                "last_probe_at": snapshot.last_probe_at,
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Runtime dependencies: "
                f"components={len(components)} | not_ready={len(not_ready)}"
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_runtime_plan(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        component_id = str(request.input_payload.get("component_id") or "").strip()
        try:
            service = self._runtime_dependency_service()
            snapshot = service.load_snapshot()
            installer = self._runtime_dependency_installer(service)
            policy = service.load_policy() if hasattr(service, "load_policy") else {}
            backend = self._runtime_dependency_download_backend()
            cache = backend.inspect_cache(component_id="ml.runtime")
        except Exception as exc:
            logger.exception("agent.runtime_dependency.plan_read_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.plan_read_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось построить runtime dependency plan: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        components = list(tuple(getattr(snapshot, "components", ()) or ()))
        if component_id:
            components = [
                component
                for component in components
                if str(getattr(component, "id", "") or "") == component_id
            ]
            if not components:
                return ActionResult.blocked(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.runtime_dependency.component_unknown",
                    message=f"Runtime dependency component is unknown: {component_id}",
                    details={"adapter_key": self.key, "component_id": component_id},
                )
        plan_components = [
            _runtime_plan_component_payload(
                component=component,
                installer=installer,
                snapshot=snapshot,
                policy=policy,
            )
            for component in components
        ]
        repair_ready = sum(1 for item in plan_components if item["repair_available"])
        remove_ready = sum(1 for item in plan_components if item["remove_available"])
        download_ready = sum(
            1 for item in plan_components if item["download_external_pack_available"]
        )
        payload = {
            "adapter_key": self.key,
            "component_id": component_id,
            "plan_components": plan_components,
            "download_cache": _cache_payload(cache),
            "context_summary": {
                "component_id": component_id,
                "component_count": len(plan_components),
                "repair_ready_count": repair_ready,
                "remove_ready_count": remove_ready,
                "download_ready_count": download_ready,
                "cache_archive_count": len(tuple(getattr(cache, "archive_paths", ()) or ())),
            },
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Runtime dependency plan: "
                f"components={len(plan_components)} | repair={repair_ready} | "
                f"remove={remove_ready} | download={download_ready}"
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _repair(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        busy = self._mutation_busy_result(spec)
        if busy is not None:
            return busy
        component_id = str(request.input_payload.get("component_id") or "").strip()
        include_valid = bool(request.input_payload.get("include_valid", False))
        try:
            service = self._runtime_dependency_service()
            snapshot = _service_snapshot(service, refresh=False)
            if status is ActionStatus.APPLIED:
                service.require_current_policy(snapshot)
            installer = self._runtime_dependency_installer(service)
            targets = _repair_targets_for_component(
                installer,
                snapshot,
                component_id=component_id,
                include_valid=include_valid,
            )
        except RuntimeDependencyPolicyError as exc:
            return self._stale_policy_result(spec, component_id, exc.code)
        except Exception as exc:
            logger.exception(
                "agent.runtime_dependency.repair_prepare_failed component_id=%s",
                component_id,
            )
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.repair_prepare_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось подготовить repair runtime dependency: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        if not targets:
            logger.error(
                "agent.runtime_dependency.no_repair_targets component_id=%s",
                component_id,
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.no_repair_targets",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Для выбранного runtime dependency нет локальной цели "
                        "repair/install: {component_id}",
                    ).format(component_id=component_id)
                ),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        try:
            payload_issues = (tuple(installer.validate_target_payloads(targets))
                              if status is ActionStatus.PREVIEW else ())
            acquisition = []
            for target in targets:
                plan = acquisition_plan(target)
                if plan is not None:
                    acquisition.append(plan)
                    payload_issues = acquisition_preview_issues(target, payload_issues)
        except Exception as exc:
            logger.exception(
                "agent.runtime_dependency.payload_validation_failed "
                "component_id=%s",
                component_id,
            )
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.payload_validation_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось проверить installer payload: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        if payload_issues:
            logger.error(
                "agent.runtime_dependency.payload_issues component_id=%s "
                "issues=%s",
                component_id,
                len(payload_issues),
            )
            payload = _repair_payload(
                component_id=component_id,
                snapshot=snapshot,
                targets=targets,
                payload_issues=payload_issues,
                acquisition=acquisition,
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.payload_issues",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Локальный installer payload неполный или поврежден для "
                        "{component_id}.",
                    ).format(component_id=component_id)
                ),
                details=payload,
            )
        if status is ActionStatus.PREVIEW:
            payload = _repair_payload(
                component_id=component_id,
                snapshot=snapshot,
                targets=targets,
                payload_issues=(),
                acquisition=acquisition,
            )
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    "Runtime dependency repair preview: "
                    f"{component_id} | targets={len(targets)}"
                    + (QCoreApplication.translate(
                        "RuntimeDependenciesAgentAdapter",
                        ". Перед установкой будут скачаны закреплённые пакеты и модели."
                    ) if any(item["network_required"] for item in acquisition) else "")
                ),
                preview_payload=payload,
            )
        return self._start_mutation(
            request, spec, service=service, installer=installer,
            snapshot=snapshot, targets=targets, action="repair",
            payload=_repair_payload(
                component_id=component_id, snapshot=snapshot,
                targets=targets, payload_issues=(), acquisition=acquisition,
            ),
        )

    def _download_external_pack(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        component_id = str(request.input_payload.get("component_id") or "").strip()
        if component_id != "ml.runtime":
            logger.error(
                "agent.runtime_dependency.external_pack_unsupported "
                "component_id=%s",
                component_id,
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.external_pack_unsupported",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "External runtime pack download пока поддерживается только для "
                        "ml.runtime.",
                    )
                ),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        try:
            service = self._runtime_dependency_service()
            backend = self._runtime_dependency_download_backend()
            url = str(service.load_ml_runtime_pack_download_url() or "").strip()
            expected_signer = str(
                service.load_ml_runtime_pack_expected_signer_thumbprint() or ""
            ).strip()
            require_trusted_chain = bool(
                service.load_ml_runtime_pack_require_trusted_chain()
            )
            cache = backend.inspect_cache(component_id=component_id)
            latest_archive = backend.latest_archive_path(cache)
            _ensure_external_pack_download_settings_ready(
                url=url,
                expected_signer=expected_signer,
                require_trusted_chain=require_trusted_chain,
            )
        except Exception as exc:
            logger.exception(
                "agent.runtime_dependency.download_prepare_failed "
                "component_id=%s",
                component_id,
            )
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.download_prepare_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось подготовить download runtime pack: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        publication = None
        preflight_enabled = bool(request.input_payload.get("preflight", True))
        if preflight_enabled:
            try:
                publication = backend.fetch_publication_manifest(
                    archive_url=url,
                    component_id=component_id,
                    expected_signer_thumbprint=expected_signer,
                    require_trusted_chain=require_trusted_chain,
                )
            except Exception as exc:
                logger.exception(
                    "agent.runtime_dependency.download_preflight_failed "
                    "component_id=%s",
                    component_id,
                )
                return ActionResult.blocked(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.runtime_dependency.download_preflight_failed",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "publication.json не прошел проверку: {exc}",
                    ).format(exc=exc),
                    details={
                        "adapter_key": self.key,
                        "component_id": component_id,
                        "url": url,
                    },
                )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=f"Runtime dependency download preview: {component_id}",
                preview_payload=_download_payload(
                    component_id=component_id,
                    url=url,
                    expected_signer=expected_signer,
                    require_trusted_chain=require_trusted_chain,
                    cache=cache,
                    latest_archive=latest_archive,
                    publication=publication,
                    download_result=None,
                ),
            )
        try:
            result = backend.download_archive(
                archive_url=url,
                component_id=component_id,
                expected_signer_thumbprint=expected_signer,
                require_trusted_chain=require_trusted_chain,
            )
            service.set_component_external_payload_path(
                component_id,
                str(getattr(result, "archive_path", "") or ""),
            )
            refreshed_snapshot = _service_snapshot(service, refresh=True)
            cache_after = backend.inspect_cache(component_id=component_id)
            latest_after = backend.latest_archive_path(cache_after)
        except Exception as exc:
            logger.exception(
                "agent.runtime_dependency.download_failed component_id=%s",
                component_id,
            )
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.download_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось скачать runtime pack: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        output = _download_payload(
            component_id=component_id,
            url=url,
            expected_signer=expected_signer,
            require_trusted_chain=require_trusted_chain,
            cache=cache_after,
            latest_archive=latest_after,
            publication=publication,
            download_result=result,
        )
        output["snapshot"] = {
            "schema_version": getattr(refreshed_snapshot, "schema_version", 1),
            "last_probe_at": str(getattr(refreshed_snapshot, "last_probe_at", "") or ""),
            "component_count": len(
                tuple(getattr(refreshed_snapshot, "components", ()) or ())
            ),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "ML runtime pack скачан и проверен: {component_id}",
            ).format(component_id=component_id),
            output_payload=output,
        )

    def _clear_download_cache(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        component_id = str(request.input_payload.get("component_id") or "").strip()
        if component_id != "ml.runtime":
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.external_pack_unsupported",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Download cache cleanup пока поддерживается только для ml.runtime.",
                    )
                ),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        try:
            service = self._runtime_dependency_service()
            backend = self._runtime_dependency_download_backend()
            cache = backend.inspect_cache(component_id=component_id)
            file_count = len(tuple(getattr(cache, "file_paths", ()) or ())) + len(
                tuple(getattr(cache, "temp_paths", ()) or ())
            )
        except Exception as exc:
            logger.exception("agent.runtime_dependency.cache_prepare_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.cache_prepare_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось подготовить очистку download cache: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        if file_count <= 0:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.cache_empty",
                message=QCoreApplication.translate("AgentMessages", "Download cache уже пуст."),
                details={
                    "adapter_key": self.key,
                    "component_id": component_id,
                    "cache": _cache_payload(cache),
                },
            )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=f"Download cache cleanup preview: {component_id}",
                preview_payload=_clear_cache_payload(
                    component_id=component_id,
                    cache=cache,
                    cleared_external_payload=False,
                ),
            )
        try:
            removed = backend.clear_cache(component_id=component_id)
            cleared_external_payload = _clear_external_payload_if_cache_owned(
                service,
                component_id=component_id,
                cache_dir=getattr(removed, "download_dir", None),
            )
            refreshed_snapshot = _service_snapshot(service, refresh=True)
        except Exception as exc:
            logger.exception("agent.runtime_dependency.cache_clear_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.cache_clear_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось очистить download cache: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        output = _clear_cache_payload(
            component_id=component_id,
            cache=removed,
            cleared_external_payload=cleared_external_payload,
        )
        output["snapshot"] = {
            "schema_version": getattr(refreshed_snapshot, "schema_version", 1),
            "last_probe_at": str(getattr(refreshed_snapshot, "last_probe_at", "") or ""),
            "component_count": len(
                tuple(getattr(refreshed_snapshot, "components", ()) or ())
            ),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Download cache очищен: {component_id}",
            ).format(component_id=component_id),
            output_payload=output,
        )

    def _open_download_cache(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        component_id = str(request.input_payload.get("component_id") or "").strip()
        if component_id != "ml.runtime":
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.external_pack_unsupported",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Managed download cache пока поддерживается только для ml.runtime.",
                    )
                ),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        try:
            backend = self._runtime_dependency_download_backend()
            cache = backend.inspect_cache(component_id=component_id)
            latest_archive = backend.latest_archive_path(cache)
            payload = _open_download_cache_payload(
                component_id=component_id,
                cache=cache,
                latest_archive=latest_archive,
            )
        except Exception as exc:
            logger.exception("agent.runtime_dependency.open_cache_prepare_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.open_cache_prepare_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось подготовить открытие download cache: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Откроется managed download cache: {component_id}",
                ).format(component_id=component_id),
                preview_payload=payload,
            )
        target_path = Path(str(getattr(cache, "download_dir", "") or "")).expanduser()
        try:
            target_path.mkdir(parents=True, exist_ok=True)
            opened = bool(self._runtime_dependency_path_opener()(target_path))
        except Exception as exc:
            logger.exception("agent.runtime_dependency.open_cache_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.open_cache_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось открыть download cache: {exc}",
                ).format(exc=exc),
                details=payload,
            )
        if not opened:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.open_cache_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Система не открыла managed download cache.",
                ),
                details=payload,
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Managed download cache открыт: {component_id}",
            ).format(component_id=component_id),
            output_payload=payload,
        )

    def _use_downloaded_pack(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        component_id = str(request.input_payload.get("component_id") or "").strip()
        if component_id != "ml.runtime":
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.external_pack_unsupported",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Выбор скачанного runtime pack пока поддерживается только для "
                        "ml.runtime.",
                    )
                ),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        try:
            service = self._runtime_dependency_service()
            backend = self._runtime_dependency_download_backend()
            cache = backend.inspect_cache(component_id=component_id)
            latest_archive = backend.latest_archive_path(cache)
        except Exception as exc:
            logger.exception(
                "agent.runtime_dependency.use_downloaded_prepare_failed"
            )
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.use_downloaded_prepare_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось подготовить выбор скачанного runtime pack: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        if latest_archive is None:
            payload = _use_downloaded_pack_payload(
                component_id=component_id,
                cache=cache,
                latest_archive=None,
                active_external_payload_path="",
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.downloaded_pack_missing",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "В managed download cache нет скачанного ML runtime pack.",
                ),
                details=payload,
            )
        active_external_payload_path = _active_external_payload_path(
            service,
            component_id=component_id,
        )
        payload = _use_downloaded_pack_payload(
            component_id=component_id,
            cache=cache,
            latest_archive=latest_archive,
            active_external_payload_path=active_external_payload_path,
        )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Скачанный runtime pack будет выбран: {component_id}",
                ).format(component_id=component_id),
                preview_payload=payload,
            )
        try:
            service.set_component_external_payload_path(
                component_id,
                str(latest_archive),
            )
            refreshed_snapshot = _service_snapshot(service, refresh=True)
        except Exception as exc:
            logger.exception("agent.runtime_dependency.use_downloaded_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.use_downloaded_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось выбрать скачанный runtime pack: {exc}",
                ).format(exc=exc),
                details=payload,
            )
        output = _use_downloaded_pack_payload(
            component_id=component_id,
            cache=cache,
            latest_archive=latest_archive,
            active_external_payload_path=str(latest_archive),
        )
        output["snapshot"] = {
            "schema_version": getattr(refreshed_snapshot, "schema_version", 1),
            "last_probe_at": str(getattr(refreshed_snapshot, "last_probe_at", "") or ""),
            "component_count": len(
                tuple(getattr(refreshed_snapshot, "components", ()) or ())
            ),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Скачанный ML runtime pack выбран как active Offline pack.",
            ),
            output_payload=output,
        )

    def _verify_external_pack(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        component_id = str(request.input_payload.get("component_id") or "").strip()
        if component_id != "ml.runtime":
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.external_pack_unsupported",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Проверка external runtime pack пока поддерживается только для "
                        "ml.runtime.",
                    )
                ),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        try:
            service = self._runtime_dependency_service()
            snapshot = _service_snapshot(service, refresh=True)
            installer = self._runtime_dependency_installer(service)
            targets = tuple(
                target
                for target in installer.build_targets(
                    snapshot,
                    include_valid=True,
                )
                if str(getattr(target, "component_id", "") or "") == component_id
            )
        except Exception as exc:
            logger.exception(
                "agent.runtime_dependency.verify_external_prepare_failed "
                "component_id=%s",
                component_id,
            )
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.verify_external_prepare_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось подготовить проверку external runtime pack: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        if not targets:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.no_verify_targets",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Для выбранного runtime dependency нет локальной external payload "
                        "цели: {component_id}",
                    ).format(component_id=component_id)
                ),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        try:
            payload_issues = tuple(installer.validate_target_payloads(targets))
        except Exception as exc:
            logger.exception(
                "agent.runtime_dependency.verify_external_validation_failed "
                "component_id=%s",
                component_id,
            )
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.verify_external_validation_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось проверить external runtime pack: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        payload = _verify_external_pack_payload(
            component_id=component_id,
            snapshot=snapshot,
            targets=targets,
            payload_issues=payload_issues,
        )
        if payload_issues:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.external_pack_invalid",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "External runtime pack не прошел проверку installer payload.",
                ),
                details=payload,
            )
        message = (
            QCoreApplication.translate(
                "AgentMessages",
                "External runtime pack прошел проверку: {component_id} | targets={count}",
            ).format(component_id=component_id, count=len(targets))
        )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=message,
                preview_payload=payload,
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=message,
            output_payload=payload,
        )

    def _remove_local(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        busy = self._mutation_busy_result(spec)
        if busy is not None:
            return busy
        component_id = str(request.input_payload.get("component_id") or "").strip()
        try:
            service = self._runtime_dependency_service()
            snapshot = _service_snapshot(service, refresh=False)
            if status is ActionStatus.APPLIED:
                service.require_current_policy(snapshot)
            installer = self._runtime_dependency_installer(service)
            targets = tuple(
                installer.build_remove_targets(
                    snapshot,
                    selected_component_ids=(component_id,),
                )
            )
        except RuntimeDependencyPolicyError as exc:
            return self._stale_policy_result(spec, component_id, exc.code)
        except Exception as exc:
            logger.exception(
                "agent.runtime_dependency.remove_prepare_failed component_id=%s",
                component_id,
            )
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.remove_prepare_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось подготовить удаление runtime dependency: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        if not targets:
            logger.error(
                "agent.runtime_dependency.no_remove_targets component_id=%s",
                component_id,
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.no_remove_targets",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Для выбранного runtime dependency нет локальной цели удаления: "
                        "{component_id}",
                    ).format(component_id=component_id)
                ),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        try:
            remove_issues = tuple(
                installer.validate_remove_targets(targets, snapshot=snapshot)
            ) if status is ActionStatus.PREVIEW else ()
        except Exception as exc:
            logger.exception(
                "agent.runtime_dependency.remove_validation_failed "
                "component_id=%s",
                component_id,
            )
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.remove_validation_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось проверить удаление runtime dependency: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        if remove_issues:
            payload = _remove_payload(
                component_id=component_id,
                snapshot=snapshot,
                targets=targets,
                remove_issues=remove_issues,
            )
            logger.error(
                "agent.runtime_dependency.remove_issues component_id=%s "
                "issues=%s",
                component_id,
                len(remove_issues),
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.remove_issues",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Удаление runtime dependency заблокировано: {component_id}",
                ).format(component_id=component_id),
                details=payload,
            )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    "Runtime dependency remove preview: "
                    f"{component_id} | targets={len(targets)}"
                ),
                preview_payload=_remove_payload(
                    component_id=component_id,
                    snapshot=snapshot,
                    targets=targets,
                    remove_issues=(),
                ),
            )
        return self._start_mutation(
            request, spec, service=service, installer=installer,
            snapshot=snapshot, targets=targets, action="remove",
            payload=_remove_payload(
                component_id=component_id, snapshot=snapshot,
                targets=targets, remove_issues=(),
            ),
        )

    def _open_settings(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        component_id = str(request.input_payload.get("component_id") or "").strip()
        opener = getattr(
            self.host_main_window,
            "open_runtime_dependencies_settings",
            None,
        )
        if not callable(opener):
            logger.error(
                "agent.runtime_dependency.open_settings_unavailable "
                "component_id=%s",
                component_id,
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.open_settings_unavailable",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Host window не предоставляет open_runtime_dependencies_settings().",
                    )
                ),
                details={"adapter_key": self.key, "component_id": component_id},
            )
        if status is ActionStatus.APPLIED:
            try:
                opener(component_id)
            except Exception as exc:
                logger.exception("agent.runtime_dependency.open_settings_failed")
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.runtime_dependency.open_settings_failed",
                    message=QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось открыть настройки зависимостей: {exc}",
                    ).format(exc=exc),
                    details={"adapter_key": self.key, "component_id": component_id},
                )
        payload = {
            "adapter_key": self.key,
            "component_id": component_id,
            "context_summary": {"component_id": component_id},
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Runtime dependency settings"
                + (f": {component_id}" if component_id else "")
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _open_log_path(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        component_id = str(request.input_payload.get("component_id") or "").strip()
        logs_dir = _runtime_dependency_logs_dir()
        latest_log_path = _latest_runtime_dependency_log_path(logs_dir)
        target_path = latest_log_path or logs_dir
        payload = {
            "adapter_key": self.key,
            "component_id": component_id,
            "path": str(target_path),
            "latest_log_path": str(latest_log_path or ""),
            "context_summary": {
                "component_id": component_id,
                "path": str(target_path),
                "has_latest_log": latest_log_path is not None,
            },
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Откроется runtime dependency log path.",
                ),
                preview_payload=payload,
            )
        try:
            opened = bool(self._runtime_dependency_path_opener()(target_path))
        except Exception as exc:
            logger.exception("agent.runtime_dependency.open_log_path_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.open_log_path_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось открыть runtime dependency log path: {exc}",
                ).format(exc=exc),
                details=payload,
            )
        if not opened:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.runtime_dependency.open_log_path_failed",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Система не открыла runtime dependency log path.",
                ),
                details=payload,
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Runtime dependency log path открыт.",
            ),
            output_payload=payload,
        )

    def _runtime_dependency_service(self) -> Any:
        if self._service is not None:
            return self._service
        from runtime.dependencies import RuntimeDependencyService

        self._service = RuntimeDependencyService(settings_manager=self.settings_manager)
        return self._service

    def _runtime_dependency_installer(self, service: Any) -> Any:
        if self._installer_factory is not None:
            return self._installer_factory(service)
        from runtime.dependencies.installer import RuntimeDependencyInstaller

        return RuntimeDependencyInstaller(manifest=service.manifest)

    def _runtime_dependency_download_backend(self) -> Any:
        if self._download_backend is not None:
            return self._download_backend
        from runtime.dependencies.external_pack_download import (
            clear_external_pack_download_cache,
            download_external_pack_archive,
            fetch_external_pack_publication_manifest,
            inspect_external_pack_download_cache,
            latest_external_pack_archive_path,
        )

        class _Backend:
            @staticmethod
            def inspect_cache(*, component_id: str):
                return inspect_external_pack_download_cache(component_id=component_id)

            @staticmethod
            def latest_archive_path(cache):
                return latest_external_pack_archive_path(cache)

            @staticmethod
            def clear_cache(*, component_id: str):
                return clear_external_pack_download_cache(component_id=component_id)

            @staticmethod
            def fetch_publication_manifest(**kwargs):
                return fetch_external_pack_publication_manifest(**kwargs)

            @staticmethod
            def download_archive(**kwargs):
                return download_external_pack_archive(**kwargs)

        self._download_backend = _Backend()
        return self._download_backend

    def _runtime_dependency_path_opener(self):
        if self._path_opener is not None:
            return self._path_opener

        def _open(path: Path) -> bool:
            return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))

        self._path_opener = _open
        return self._path_opener


def _component_payload(component: Any) -> dict[str, Any]:
    to_dict = getattr(component, "to_dict", None)
    if callable(to_dict):
        payload = dict(to_dict())
    else:
        payload = {
            "id": str(getattr(component, "id", "")),
            "title": str(getattr(component, "title", "")),
            "group": str(getattr(component, "group", "")),
            "feature_gate": str(getattr(component, "feature_gate", "")),
            "selected_source": str(getattr(component, "selected_source", "")),
            "effective_source": str(getattr(component, "effective_source", "")),
            "status": str(getattr(component, "status", "unknown")),
            "local_status": str(getattr(component, "local_status", "unknown")),
            "global_status": str(getattr(component, "global_status", "unknown")),
            "custom_status": str(getattr(component, "custom_status", "unknown")),
            "version": str(getattr(component, "version", "")),
            "path": str(getattr(component, "path", "")),
            "local_path": str(getattr(component, "local_path", "")),
            "detected_global_path": str(getattr(component, "detected_global_path", "")),
            "custom_path": str(getattr(component, "custom_path", "")),
            "estimated_local_size_mb": int(
                getattr(component, "estimated_local_size_mb", 0) or 0
            ),
            "enabled": bool(getattr(component, "enabled", True)),
            "last_error": str(getattr(component, "last_error", "")),
        }
    return _safe_component_payload(payload)


def _service_snapshot(service: Any, *, refresh: bool) -> Any:
    if refresh:
        refresh_status = getattr(service, "refresh_status", None)
        if not callable(refresh_status):
            raise RuntimeError("RuntimeDependencyService has no refresh_status().")
        return refresh_status()
    load_snapshot = getattr(service, "load_snapshot", None)
    if not callable(load_snapshot):
        raise RuntimeError("RuntimeDependencyService has no load_snapshot().")
    return load_snapshot()


def _runtime_dependency_logs_dir() -> Path:
    from utils.app_paths import get_runtime_file

    return get_runtime_file("logs")


def _latest_runtime_dependency_log_path(logs_dir: Path) -> Path | None:
    if not logs_dir.exists():
        return None
    candidates = list(logs_dir.glob("installer-runtime-*.log"))
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.name.lower())


def _ensure_external_pack_download_settings_ready(
    *,
    url: str,
    expected_signer: str,
    require_trusted_chain: bool,
) -> None:
    if not url:
        raise RuntimeError(
            QCoreApplication.translate(
                "AgentMessages",
                "URL для ML runtime pack не задан. Укажите publication.json/zip URL или "
                "SCREPH_ML_RUNTIME_PACK_URL.",
            )
        )
    if not expected_signer and not require_trusted_chain:
        raise RuntimeError(
            QCoreApplication.translate(
                "AgentMessages",
                "Политика подписи ML runtime pack неполная: включите trusted chain или "
                "укажите signer thumbprint.",
            )
        )


def _clear_external_payload_if_cache_owned(
    service: Any,
    *,
    component_id: str,
    cache_dir: Any,
) -> bool:
    if cache_dir is None:
        return False
    load_policy = getattr(service, "load_policy", None)
    set_external_payload_path = getattr(service, "set_component_external_payload_path", None)
    if not callable(load_policy) or not callable(set_external_payload_path):
        return False
    policy = load_policy()
    if not isinstance(policy, Mapping):
        return False
    component_policy = policy.get(component_id, {})
    if not isinstance(component_policy, Mapping):
        return False
    external_payload_path = str(component_policy.get("external_payload_path") or "").strip()
    if not external_payload_path:
        return False
    payload_path = Path(external_payload_path).expanduser()
    try:
        payload_path.resolve(strict=False).relative_to(
            Path(cache_dir).resolve(strict=False)
        )
    except ValueError:
        return False
    set_external_payload_path(component_id, "")
    return True


def _repair_targets_for_component(
    installer: Any,
    snapshot: Any,
    *,
    component_id: str,
    include_valid: bool,
) -> tuple[Any, ...]:
    targets = tuple(
        installer.build_targets(snapshot, include_valid=include_valid)
    )
    return tuple(
        target
        for target in targets
        if str(getattr(target, "component_id", "") or "") == component_id
    )


def _repair_payload(
    *,
    component_id: str,
    snapshot: Any,
    targets: tuple[Any, ...],
    payload_issues: tuple[Any, ...],
    acquisition: list[dict[str, Any]],
) -> dict[str, Any]:
    target_payloads = [_target_payload(target) for target in targets]
    issue_payloads = [_safe_component_payload(issue) for issue in payload_issues]
    return {
        "adapter_key": RuntimeDependenciesAgentAdapter.key,
        "component_id": component_id,
        "snapshot": {
            "schema_version": getattr(snapshot, "schema_version", 1),
            "last_probe_at": str(getattr(snapshot, "last_probe_at", "") or ""),
            "component_count": len(tuple(getattr(snapshot, "components", ()) or ())),
        },
        "targets": target_payloads,
        "payload_issues": issue_payloads,
        "payload_acquisition": acquisition,
        "context_summary": {
            "component_id": component_id,
            "target_count": len(target_payloads),
            "payload_issue_count": len(issue_payloads),
            "download_required": any(item["network_required"] for item in acquisition),
            "target_titles": [
                str(item.get("title") or item.get("component_id") or "")
                for item in target_payloads[:5]
            ],
        },
    }


def _remove_payload(
    *,
    component_id: str,
    snapshot: Any,
    targets: tuple[Any, ...],
    remove_issues: tuple[Any, ...],
) -> dict[str, Any]:
    target_payloads = [_target_payload(target) for target in targets]
    issue_payloads = [_safe_component_payload(issue) for issue in remove_issues]
    return {
        "adapter_key": RuntimeDependenciesAgentAdapter.key,
        "component_id": component_id,
        "snapshot": {
            "schema_version": getattr(snapshot, "schema_version", 1),
            "last_probe_at": str(getattr(snapshot, "last_probe_at", "") or ""),
            "component_count": len(tuple(getattr(snapshot, "components", ()) or ())),
        },
        "targets": target_payloads,
        "remove_issues": issue_payloads,
        "context_summary": {
            "component_id": component_id,
            "target_count": len(target_payloads),
            "remove_issue_count": len(issue_payloads),
            "target_titles": [
                str(item.get("title") or item.get("component_id") or "")
                for item in target_payloads[:5]
            ],
        },
    }


def _clear_cache_payload(
    *,
    component_id: str,
    cache: Any,
    cleared_external_payload: bool,
) -> dict[str, Any]:
    file_count = len(tuple(getattr(cache, "file_paths", ()) or ())) + len(
        tuple(getattr(cache, "temp_paths", ()) or ())
    )
    return {
        "adapter_key": RuntimeDependenciesAgentAdapter.key,
        "component_id": component_id,
        "cache": _cache_payload(cache),
        "cleared_external_payload": cleared_external_payload,
        "context_summary": {
            "component_id": component_id,
            "file_count": file_count,
            "total_size_bytes": int(getattr(cache, "total_size_bytes", 0) or 0),
            "cleared_external_payload": cleared_external_payload,
        },
    }


def _open_download_cache_payload(
    *,
    component_id: str,
    cache: Any,
    latest_archive: Any,
) -> dict[str, Any]:
    cache_payload = _cache_payload(cache)
    file_count = len(tuple(getattr(cache, "file_paths", ()) or ())) + len(
        tuple(getattr(cache, "temp_paths", ()) or ())
    )
    latest_archive_text = str(latest_archive or "")
    return {
        "adapter_key": RuntimeDependenciesAgentAdapter.key,
        "component_id": component_id,
        "cache": cache_payload,
        "latest_archive_path": latest_archive_text,
        "context_summary": {
            "component_id": component_id,
            "path": str(cache_payload.get("download_dir") or ""),
            "file_count": file_count,
            "total_size_bytes": int(getattr(cache, "total_size_bytes", 0) or 0),
            "latest_archive_path": latest_archive_text,
        },
    }


def _use_downloaded_pack_payload(
    *,
    component_id: str,
    cache: Any,
    latest_archive: Any,
    active_external_payload_path: str,
) -> dict[str, Any]:
    cache_payload = _cache_payload(cache)
    latest_archive_text = str(latest_archive or "")
    return {
        "adapter_key": RuntimeDependenciesAgentAdapter.key,
        "component_id": component_id,
        "cache": cache_payload,
        "latest_archive_path": latest_archive_text,
        "active_external_payload_path": active_external_payload_path,
        "context_summary": {
            "component_id": component_id,
            "path": str(cache_payload.get("download_dir") or ""),
            "latest_archive_path": latest_archive_text,
            "active_external_payload_path": active_external_payload_path,
        },
    }


def _verify_external_pack_payload(
    *,
    component_id: str,
    snapshot: Any,
    targets: tuple[Any, ...],
    payload_issues: tuple[Mapping[str, Any], ...],
) -> dict[str, Any]:
    return {
        "adapter_key": RuntimeDependenciesAgentAdapter.key,
        "component_id": component_id,
        "targets": [_target_payload(target) for target in targets],
        "payload_issues": [_safe_leaf(dict(item)) for item in payload_issues],
        "snapshot": {
            "schema_version": getattr(snapshot, "schema_version", 1),
            "last_probe_at": str(getattr(snapshot, "last_probe_at", "") or ""),
            "component_count": len(tuple(getattr(snapshot, "components", ()) or ())),
        },
        "context_summary": {
            "component_id": component_id,
            "target_count": len(targets),
            "payload_issue_count": len(payload_issues),
        },
    }


def _download_payload(
    *,
    component_id: str,
    url: str,
    expected_signer: str,
    require_trusted_chain: bool,
    cache: Any,
    latest_archive: Any,
    publication: Any,
    download_result: Any,
) -> dict[str, Any]:
    publication_payload = _publication_payload(publication)
    download_payload = _download_result_payload(download_result)
    latest_archive_text = str(latest_archive or "")
    return {
        "adapter_key": RuntimeDependenciesAgentAdapter.key,
        "component_id": component_id,
        "url": url,
        "expected_signer_thumbprint": expected_signer,
        "require_trusted_chain": require_trusted_chain,
        "cache": _cache_payload(cache),
        "latest_archive_path": latest_archive_text,
        "publication": publication_payload,
        "download_result": download_payload,
        "context_summary": {
            "component_id": component_id,
            "url": url,
            "has_expected_signer": bool(expected_signer),
            "require_trusted_chain": require_trusted_chain,
            "cache_archive_count": int(
                len(tuple(getattr(cache, "archive_paths", ()) or ()))
            ),
            "latest_archive_path": latest_archive_text,
            "publication_version": str(publication_payload.get("version") or ""),
        },
    }


def _runtime_plan_component_payload(
    *,
    component: Any,
    installer: Any,
    snapshot: Any,
    policy: Any,
) -> dict[str, Any]:
    component_id = str(getattr(component, "id", "") or "")
    selected_source = str(getattr(component, "selected_source", "") or "")
    status = str(getattr(component, "status", "unknown") or "unknown")
    enabled = bool(getattr(component, "enabled", True))
    repair_targets = ()
    remove_targets = ()
    try:
        repair_targets = _repair_targets_for_component(
            installer,
            snapshot,
            component_id=component_id,
            include_valid=False,
        )
    except Exception:
        repair_targets = ()
    try:
        remove_targets = tuple(
            installer.build_remove_targets(
                snapshot,
                selected_component_ids=(component_id,),
            )
        )
    except Exception:
        remove_targets = ()
    active_external_payload_path = ""
    if isinstance(policy, Mapping):
        component_policy = policy.get(component_id, {})
        if isinstance(component_policy, Mapping):
            active_external_payload_path = str(
                component_policy.get("external_payload_path") or ""
            ).strip()
    return {
        "id": component_id,
        "title": str(getattr(component, "title", "") or ""),
        "selected_source": selected_source,
        "status": status,
        "enabled": enabled,
        "repair_available": bool(repair_targets),
        "remove_available": bool(remove_targets),
        "download_external_pack_available": component_id == "ml.runtime",
        "download_on_install_available": supports_acquisition(component_id),
        "download_on_install_action": (
            RUNTIME_DEPENDENCY_REPAIR_ACTION if supports_acquisition(component_id) else ""
        ),
        "downloaded_external_payload_path": str(
            getattr(component, "downloaded_external_payload_path", "") or ""
        ),
        "active_external_payload_path": active_external_payload_path,
        "last_error": str(getattr(component, "last_error", "") or ""),
        "estimated_local_size_mb": int(
            getattr(component, "estimated_local_size_mb", 0) or 0
        ),
    }


def _active_external_payload_path(
    service: Any,
    *,
    component_id: str,
) -> str:
    load_policy = getattr(service, "load_policy", None)
    if not callable(load_policy):
        return ""
    policy = load_policy()
    if not isinstance(policy, Mapping):
        return ""
    component_policy = policy.get(component_id, {})
    if not isinstance(component_policy, Mapping):
        return ""
    return str(component_policy.get("external_payload_path") or "").strip()


def _cache_payload(cache: Any) -> dict[str, Any]:
    return {
        "component_id": str(getattr(cache, "component_id", "") or ""),
        "download_dir": str(getattr(cache, "download_dir", "") or ""),
        "archive_paths": [
            str(path) for path in tuple(getattr(cache, "archive_paths", ()) or ())
        ],
        "sidecar_paths": [
            str(path) for path in tuple(getattr(cache, "sidecar_paths", ()) or ())
        ],
        "temp_paths": [
            str(path) for path in tuple(getattr(cache, "temp_paths", ()) or ())
        ],
        "total_size_bytes": int(getattr(cache, "total_size_bytes", 0) or 0),
    }


def _publication_payload(publication: Any) -> dict[str, Any]:
    if publication is None:
        return {}
    return _safe_component_payload(
        {
            "component_id": str(getattr(publication, "component_id", "")),
            "version": str(getattr(publication, "version", "")),
            "channel": str(getattr(publication, "channel", "")),
            "manifest_url": str(getattr(publication, "manifest_url", "")),
            "archive_url": str(getattr(publication, "archive_url", "")),
            "archive_filename": str(getattr(publication, "archive_filename", "")),
            "archive_size_bytes": int(
                getattr(publication, "archive_size_bytes", 0) or 0
            ),
            "archive_sha256": str(getattr(publication, "archive_sha256", "")),
            "signature_expected_signer_thumbprint": str(
                getattr(publication, "signature_expected_signer_thumbprint", "")
            ),
            "signature_signer_thumbprint": str(
                getattr(publication, "signature_signer_thumbprint", "")
            ),
            "signature_signer_subject": str(
                getattr(publication, "signature_signer_subject", "")
            ),
            "signature_trusted_chain_required": bool(
                getattr(publication, "signature_trusted_chain_required", False)
            ),
            "sbom_package_count": int(
                getattr(publication, "sbom_package_count", 0) or 0
            ),
        }
    )


def _download_result_payload(download_result: Any) -> dict[str, Any]:
    if download_result is None:
        return {}
    return _safe_component_payload(
        {
            "component_id": str(getattr(download_result, "component_id", "")),
            "archive_path": str(getattr(download_result, "archive_path", "")),
            "manifest_path": str(getattr(download_result, "manifest_path", "")),
            "sha256_path": str(getattr(download_result, "sha256_path", "")),
            "signature_path": str(getattr(download_result, "signature_path", "")),
            "signature_metadata_path": str(
                getattr(download_result, "signature_metadata_path", "")
            ),
            "signature_payload": getattr(download_result, "signature_payload", {}),
        }
    )


def _target_payload(target: Any) -> dict[str, Any]:
    to_dict = getattr(target, "to_dict", None)
    if callable(to_dict):
        return _safe_component_payload(to_dict())
    return _safe_component_payload(
        {
            "component_id": str(getattr(target, "component_id", "")),
            "title": str(getattr(target, "title", "")),
            "status": str(getattr(target, "status", "")),
            "target_path": str(getattr(target, "target_path", "")),
            "install_group": str(getattr(target, "install_group", "")),
            "enabled_package_ids": list(
                tuple(getattr(target, "enabled_package_ids", ()) or ())
            ),
            "external_payload_path": str(
                getattr(target, "external_payload_path", "")
            ),
        }
    )


def _manifest_component_payload(component: Any) -> dict[str, Any]:
    return {
        "id": str(getattr(component, "id", "")),
        "title": str(getattr(component, "title", "")),
        "group": str(getattr(component, "group", "")),
        "feature_gate": str(getattr(component, "feature_gate", "")),
        "default_checked": bool(getattr(component, "default_checked", True)),
        "default_policy": str(getattr(component, "default_policy", "")),
        "allowed_sources": [
            str(item) for item in tuple(getattr(component, "allowed_sources", ()))
        ],
        "probe_kind": str(getattr(component, "probe_kind", "")),
        "required_imports": [
            str(item) for item in tuple(getattr(component, "required_imports", ()))
        ],
        "license_name": str(getattr(component, "license_name", "")),
        "description": str(getattr(component, "description", "")),
        "package_count": len(tuple(getattr(component, "packages", ()) or ())),
    }


def _safe_component_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for key, value in payload.items():
        if value is None or isinstance(value, (str, int, float, bool)):
            safe[str(key)] = value
        elif isinstance(value, Mapping):
            safe[str(key)] = {
                str(sub_key): _safe_leaf(sub_value)
                for sub_key, sub_value in list(value.items())[:50]
            }
        elif isinstance(value, (list, tuple)):
            safe[str(key)] = [_safe_leaf(item) for item in list(value)[:50]]
        else:
            safe[str(key)] = repr(value)
    return safe


def _safe_leaf(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _safe_leaf(item) for key, item in list(value.items())[:20]}
    if isinstance(value, (list, tuple)):
        return [_safe_leaf(item) for item in list(value)[:20]]
    return repr(value)
