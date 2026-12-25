"""Project data-contract agent adapter."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from .platform_action_previews import PlatformActionPreviewOwner, file_scope

PROJECT_EXPLAIN_SCHEMA_STATUS_ACTION = "project.explain_schema_status"
PROJECT_EXPLAIN_ARTIFACT_VALIDATION_ACTION = "project.explain_artifact_validation"
PROJECT_VALIDATE_ARTIFACTS_ACTION = "project.validate_artifacts"
PROJECT_EXPORT_FOR_AI_AGENT_ACTION = "project.export_for_ai_agent"
PROJECT_EXPORT_FOR_AUTOMATION_ACTION = "project.export_for_automation"
PROJECT_AUDIT_HISTORY_MIRROR_ACTION = "project.audit_history_mirror"

logger = logging.getLogger(__name__)


class ProjectDataAgentAdapter(PlatformActionPreviewOwner):
    key = "project_data"
    competence = "project_data"

    def __init__(self, *, canvas_controller: Any = None) -> None:
        self._init_action_previews()
        self.canvas_controller = canvas_controller

    def _preview_scope(self, request, spec):
        return {"canvas": id(self.canvas_controller),
                "current_project": str(getattr(self.canvas_controller, "current_project_file_path", "") or ""),
                "source": file_scope(_project_path_for_request(request, self.canvas_controller)),
                "destination": file_scope(request.input_payload.get("output_path"))}

    def _preview_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, status=ActionStatus.PREVIEW)

    def _apply_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, status=ActionStatus.APPLIED)

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        del context
        kind = str(revert_token.get("kind") or "project.revert")
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def _dispatch(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        project_path = _project_path_for_request(request, self.canvas_controller)
        if not project_path:
            logger.error("agent.project_data.project_path_missing")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.project_data.project_path_missing",
                message="Project data diagnostics require saved canonical project JSON.",
                details={"adapter_key": self.key},
            )
        read_result = _read_project(project_path)
        if spec.kind == PROJECT_EXPLAIN_SCHEMA_STATUS_ACTION:
            payload = _schema_status_payload(project_path, read_result)
            if not bool(payload["schema_status"]["ok"]):
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code=str(payload["schema_status"]["error"] or "agent.project_data.schema_invalid"),
                    message=_schema_status_message(payload),
                    details=payload,
                )
            result_status = status
            return ActionResult(
                status=result_status,
                kind=spec.kind,
                competence=spec.competence,
                message=_schema_status_message(payload),
                preview_payload=payload if result_status is ActionStatus.PREVIEW else {},
                output_payload=payload if result_status is ActionStatus.APPLIED else {},
            )
        if spec.kind == PROJECT_EXPLAIN_ARTIFACT_VALIDATION_ACTION:
            if not read_result.ok:
                payload = _schema_status_payload(project_path, read_result)
                logger.error(
                    "agent.project_data.artifact_validation_project_invalid path=%s error=%s",
                    project_path,
                    read_result.error,
                )
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.project_data.project_invalid",
                    message=(
                        "Artifact validation requires a readable canonical project: "
                        f"{read_result.error}"
                    ),
                    details=payload,
                )
            payload = _artifact_validation_payload(project_path, read_result)
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=_artifact_validation_message(payload),
                preview_payload=payload if status is ActionStatus.PREVIEW else {},
                output_payload=payload if status is ActionStatus.APPLIED else {},
            )
        if spec.kind == PROJECT_VALIDATE_ARTIFACTS_ACTION:
            if not read_result.ok:
                return _invalid_project_result(spec, project_path, read_result)
            payload = _artifact_validation_payload(project_path, read_result)
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=_artifact_validation_message(payload),
                preview_payload=payload if status is ActionStatus.PREVIEW else {},
                output_payload=payload if status is ActionStatus.APPLIED else {},
                requires_confirmation=status is ActionStatus.PREVIEW,
            )
        if spec.kind == PROJECT_AUDIT_HISTORY_MIRROR_ACTION:
            if not read_result.ok:
                return _invalid_project_result(spec, project_path, read_result)
            from ai_agent.chat.workspace_store import audit_project_mirror

            payload = {
                "adapter_key": self.key,
                "mirror_audit": audit_project_mirror(project_path),
            }
            audit_status = str(payload["mirror_audit"].get("status") or "error")
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=f"Project agent history mirror audit: {audit_status}.",
                preview_payload=payload if status is ActionStatus.PREVIEW else {},
                output_payload=payload if status is ActionStatus.APPLIED else {},
            )
        if spec.kind in {
            PROJECT_EXPORT_FOR_AI_AGENT_ACTION,
            PROJECT_EXPORT_FOR_AUTOMATION_ACTION,
        }:
            if not read_result.ok:
                return _invalid_project_result(spec, project_path, read_result)
            return _export_project_result(
                request=request,
                spec=spec,
                status=status,
                project_path=project_path,
                for_automation=spec.kind == PROJECT_EXPORT_FOR_AUTOMATION_ACTION,
            )
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )


def _project_path_for_request(
    request: ActionRequest,
    canvas_controller: Any,
) -> str:
    payload_path = str(request.input_payload.get("project_path") or "").strip()
    if payload_path:
        return payload_path
    context = request.context
    context_path = str(getattr(context, "project_path", "") or "").strip()
    if context_path:
        return context_path
    return str(getattr(canvas_controller, "current_project_file_path", "") or "").strip()


def _read_project(project_path: str):
    from screen_selector.selector.persistence.project_package_reader import (
        ProjectPackageReader,
    )

    try:
        return ProjectPackageReader().read(project_path)
    except Exception as exc:
        logger.exception("agent.project_data.project_read_failed path=%s", project_path)
        return _ReadFailure(error=f"project_read_failed:{exc}")


class _ReadFailure:
    ok = False
    payload: dict[str, Any] = {}
    project_dir = ""
    artifact_root_rel = ""
    manifest_rel_path = ""
    metadata: dict[str, Any] = {}

    def __init__(self, *, error: str) -> None:
        self.error = error


def _invalid_project_result(
    spec: ActionSpec,
    project_path: str,
    read_result: Any,
) -> ActionResult:
    payload = _schema_status_payload(project_path, read_result)
    error = str(getattr(read_result, "error", "") or "project_read_failed")
    logger.error(
        "agent.project_data.project_invalid action=%s path=%s error=%s",
        spec.kind,
        project_path,
        error,
    )
    return ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code="agent.project_data.project_invalid",
        message=f"Action requires a readable canonical project: {error}",
        details=payload,
    )


def _export_project_result(
    *,
    request: ActionRequest,
    spec: ActionSpec,
    status: ActionStatus,
    project_path: str,
    for_automation: bool,
) -> ActionResult:
    from screen_selector.selector.persistence.result_export_service import (
        ResultExportService,
    )

    service = ResultExportService()
    try:
        profile = _automation_export_profile(request) if for_automation else None
        export_payload = service.build_from_project_file(
            project_path,
            export_profile=profile,
        )
    except Exception as exc:
        logger.exception(
            "agent.project_data.export_build_failed action=%s path=%s",
            spec.kind,
            project_path,
        )
        return ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.project_data.export_build_failed",
            message=f"Could not build project export: {exc}",
            details={"adapter_key": ProjectDataAgentAdapter.key},
        )

    output_path = str(request.input_payload.get("output_path") or "").strip()
    summary = _export_summary(export_payload)
    if status is ActionStatus.PREVIEW:
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Project export preview is ready: {summary['element_count']} elements.",
            preview_payload={
                "adapter_key": ProjectDataAgentAdapter.key,
                "project_path": project_path,
                "output_path": output_path,
                "export_profile": dict(export_payload.get("export_profile") or {}),
                "export_summary": summary,
            },
            requires_confirmation=True,
        )
    if not output_path:
        logger.error("agent.project_data.export_output_path_missing action=%s", spec.kind)
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.project_data.export_output_path_missing",
            message="Project export apply requires an explicit output_path.",
            details={"adapter_key": ProjectDataAgentAdapter.key},
        )
    if Path(output_path).resolve() == Path(project_path).resolve():
        logger.error(
            "agent.project_data.export_overwrites_project path=%s", project_path
        )
        return ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.project_data.export_overwrites_project",
            message="Project export cannot overwrite the canonical project JSON.",
            details={
                "adapter_key": ProjectDataAgentAdapter.key,
                "project_path": project_path,
                "output_path": output_path,
            },
        )
    write_result = service.write_for_ai_agent_project_file(
        project_path,
        output_path=output_path,
        export_profile=profile,
    )
    if not write_result.ok:
        logger.error(
            "agent.project_data.export_write_failed action=%s path=%s error=%s",
            spec.kind,
            output_path,
            write_result.error,
        )
        return ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.project_data.export_write_failed",
            message=f"Could not write project export: {write_result.error}",
            details={"adapter_key": ProjectDataAgentAdapter.key, "output_path": output_path},
        )
    return ActionResult(
        status=ActionStatus.APPLIED,
        kind=spec.kind,
        competence=spec.competence,
        message=f"Project export written: {write_result.path}",
        output_payload={
            "adapter_key": ProjectDataAgentAdapter.key,
            "project_path": project_path,
            "output_path": write_result.path,
            "export_profile": dict(export_payload.get("export_profile") or {}),
            "export_summary": summary,
        },
    )


def _automation_export_profile(request: ActionRequest) -> dict[str, Any]:
    automation_profile = request.input_payload.get("automation_profile")
    if automation_profile is not None and not isinstance(automation_profile, Mapping):
        raise TypeError("automation_profile must be an object")
    return {
        "name": "automation_runtime_context",
        "automation_profiles": dict(automation_profile or {}),
    }


def _export_summary(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "json_role": str(payload.get("json_role") or ""),
        "schema_version": str(payload.get("schema_version") or ""),
        "element_count": len(list(payload.get("elements") or [])),
        "relation_count": len(list(payload.get("relations") or [])),
        "asset_count": len(list(payload.get("assets") or [])),
        "tree_module_count": len(list(payload.get("tree_modules") or [])),
        "mode_package_ref_count": len(list(payload.get("mode_package_refs") or [])),
    }


def _schema_status_payload(project_path: str, read_result: Any) -> dict[str, Any]:
    payload = dict(getattr(read_result, "payload", {}) or {})
    metadata = dict(getattr(read_result, "metadata", {}) or {})
    return {
        "adapter_key": ProjectDataAgentAdapter.key,
        "project_path": str(project_path or ""),
        "schema_status": {
            "ok": bool(getattr(read_result, "ok", False)),
            "error": str(getattr(read_result, "error", "") or ""),
            "json_role": str(payload.get("json_role") or ""),
            "schema_version": str(payload.get("schema_version") or ""),
            "schema_uri": str(payload.get("$schema") or ""),
        },
        "project_summary": {
            "project_dir": str(getattr(read_result, "project_dir", "") or ""),
            "artifact_root": str(getattr(read_result, "artifact_root_rel", "") or ""),
            "cv_result_manifest_path": str(
                getattr(read_result, "manifest_rel_path", "") or ""
            ),
            "source_images": len(list(payload.get("source_images") or [])),
            "gui_elements": len(list(payload.get("gui_elements") or [])),
            "image_features": len(list(payload.get("image_features") or [])),
            "feature_matches": len(list(payload.get("feature_matches") or [])),
            "edges": len(list(payload.get("edges") or [])),
            "regions": len(list(payload.get("regions") or [])),
            "metadata_keys": sorted(str(key) for key in metadata.keys()),
        },
    }


def _artifact_validation_payload(project_path: str, read_result: Any) -> dict[str, Any]:
    from screen_selector.selector.persistence.artifact_index_validator import (
        ArtifactIndexValidator,
    )
    from project_core.storage import ArtifactStore

    payload = dict(getattr(read_result, "payload", {}) or {})
    project_dir = Path(str(getattr(read_result, "project_dir", "") or Path(project_path).parent))
    artifact_root = str(getattr(read_result, "artifact_root_rel", "") or "").strip()
    artifact_store = ArtifactStore(project_dir / artifact_root)
    report = ArtifactIndexValidator(
        project_dir=str(project_dir),
        artifact_dir_name=artifact_root,
        artifact_store=artifact_store,
    ).validate_project_payload(payload)
    return {
        "adapter_key": ProjectDataAgentAdapter.key,
        "project_path": str(project_path or ""),
        "artifact_root": artifact_root,
        "artifact_root_path": str((project_dir / artifact_root).resolve())
        if artifact_root
        else "",
        "artifact_validation_report": report,
        "project_summary": _schema_status_payload(project_path, read_result)[
            "project_summary"
        ],
    }


def _schema_status_message(payload: Mapping[str, Any]) -> str:
    status = payload.get("schema_status") if isinstance(payload.get("schema_status"), Mapping) else {}
    if bool(status.get("ok")):
        return (
            "Project schema status: ok | "
            f"role={status.get('json_role') or 'unknown'} | "
            f"version={status.get('schema_version') or 'unknown'}"
        )
    return f"Project schema status: failed | error={status.get('error') or 'unknown'}"


def _artifact_validation_message(payload: Mapping[str, Any]) -> str:
    report = (
        payload.get("artifact_validation_report")
        if isinstance(payload.get("artifact_validation_report"), Mapping)
        else {}
    )
    return (
        "Project artifact validation: "
        f"{report.get('status') or 'unknown'} | "
        f"checked={int(report.get('artifacts_checked') or 0)} | "
        f"missing={int(report.get('missing_artifacts_count') or 0)} | "
        f"schema_errors={int(report.get('schema_errors_count') or 0)}"
    )
