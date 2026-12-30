"""Agent support for Screph automation/input libraries and explicit test runs.

Screph prepares visual/task context for a coding agent; generated programs own
recognition and input execution. This adapter explains readiness, prepares
drafts, and routes explicit runs through their owners. It does not replace
Screph Code or infer an input backend from CV evidence.
"""

from __future__ import annotations

from datetime import datetime
import json
import logging
from pathlib import Path
import shutil
from typing import Any, Mapping

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from .platform_action_previews import PlatformActionPreviewOwner, file_scope
from screph_process.messages import translate

AUTOMATION_EXPLAIN_PROJECT_READINESS_ACTION = (
    "automation.explain_project_readiness"
)
AUTOMATION_VALIDATE_PROJECT_ACTION = "automation.validate_project"
AUTOMATION_EXPLAIN_COORDINATE_CONTRACT_ACTION = (
    "automation.explain_coordinate_contract"
)
AUTOMATION_EXPLAIN_INPUT_BACKEND_ACTION = "automation.explain_input_backend"
AUTOMATION_SUMMARIZE_EVT_TRACE_ACTION = "automation.summarize_evt_trace"
AUTOMATION_CREATE_SCRIPT_DRAFT_ACTION = "automation.create_script_draft"
AUTOMATION_TEST_INPUT_DEVICE_ACTION = "automation.test_input_device"
AUTOMATION_EXPLAIN_EXECUTION_READINESS_ACTION = (
    "automation.explain_execution_readiness"
)
AUTOMATION_OPEN_MANAGER_WITH_PROJECT_ACTION = (
    "automation.open_manager_with_project"
)
AUTOMATION_PREPARE_RECORDED_REPLAY_ACTION = "automation.prepare_recorded_replay"
AUTOMATION_EXPORT_REPRO_CONTEXT_ACTION = "automation.export_repro_context"
AUTOMATION_RUN_REPLAY_ACTION = "automation.run_replay"

logger = logging.getLogger(__name__)


class AutomationRuntimeAgentAdapter(PlatformActionPreviewOwner):
    key = "automation_runtime"
    competence = "automation"

    def __init__(
        self,
        *,
        settings_manager: Any,
        host_main_window: Any | None = None,
        project_validator: Any | None = None,
        manager_controller: Any | None = None,
    ) -> None:
        self._init_action_previews()
        self.settings_manager = settings_manager
        self.host_main_window = host_main_window
        self._project_validator = project_validator
        self._manager_controller = manager_controller
        self._input_settings_loader = None
        self._input_settings_path = None
        self._mouse_settings_reader = None

    def attach_host_main_window(self, host_main_window: Any | None) -> None:
        self.host_main_window = host_main_window

    def _preview_scope(self, request, spec):
        raw_project = request.input_payload.get("project_path") or _attached_current_project_path(self.host_main_window)
        raw_script = request.input_payload.get("script_path")
        project_path, script_path = (None, None)
        unresolved = None
        if raw_project or raw_script:
            try:
                project_path, script_path = _resolve_project_and_script_paths(
                    raw_project_path=str(raw_project or raw_script), raw_script_path=str(raw_script or ""))
            except RuntimeError as exc:
                # The native preview refuses such a target with its precise error.
                unresolved = str(exc)
        manager = _attached_automation_manager_window(self.host_main_window)
        recording = request.input_payload.get("recording_path") or _read_text_widget(getattr(manager, "recording_path_edit", None))
        scope = {"host": id(self.host_main_window), "manager": id(manager),
                 "controller": id(self._manager_controller), "project": file_scope(project_path),
                 "script": file_scope(script_path), "unresolved": unresolved,
                 "recording": file_scope(recording, content=False),
                 "recording_loop": _read_checked_widget(getattr(manager, "recording_loop_checkbox", None))}
        if spec.kind == AUTOMATION_CREATE_SCRIPT_DRAFT_ACTION and project_path:
            scope["draft"] = file_scope(_resolve_script_draft_path(request=request, project_path=project_path))
        if spec.kind == AUTOMATION_TEST_INPUT_DEVICE_ACTION:
            scope["input_settings"] = file_scope(self._input_settings_path_fn()())
        if spec.kind == AUTOMATION_EXPORT_REPRO_CONTEXT_ACTION and project_path:
            scope["export_root"] = file_scope(_resolve_repro_export_root(request=request, project_path=project_path), content=False)
        return scope

    def _preview_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == AUTOMATION_EXPLAIN_PROJECT_READINESS_ACTION:
            return self._explain_project_readiness(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == AUTOMATION_VALIDATE_PROJECT_ACTION:
            return self._validate_project(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == AUTOMATION_EXPLAIN_COORDINATE_CONTRACT_ACTION:
            return self._explain_coordinate_contract(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == AUTOMATION_EXPLAIN_INPUT_BACKEND_ACTION:
            return self._explain_input_backend(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == AUTOMATION_SUMMARIZE_EVT_TRACE_ACTION:
            return self._summarize_evt_trace(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == AUTOMATION_CREATE_SCRIPT_DRAFT_ACTION:
            return self._create_script_draft(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == AUTOMATION_TEST_INPUT_DEVICE_ACTION:
            return self._test_input_device(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == AUTOMATION_EXPLAIN_EXECUTION_READINESS_ACTION:
            return self._explain_execution_readiness(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == AUTOMATION_OPEN_MANAGER_WITH_PROJECT_ACTION:
            return self._open_manager_with_project(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == AUTOMATION_PREPARE_RECORDED_REPLAY_ACTION:
            return self._prepare_recorded_replay(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == AUTOMATION_EXPORT_REPRO_CONTEXT_ACTION:
            return self._export_repro_context(
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == AUTOMATION_RUN_REPLAY_ACTION:
            return self._run_replay(request, spec, status=ActionStatus.PREVIEW)
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def _apply_action(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind == AUTOMATION_EXPLAIN_PROJECT_READINESS_ACTION:
            return self._explain_project_readiness(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == AUTOMATION_VALIDATE_PROJECT_ACTION:
            return self._validate_project(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == AUTOMATION_EXPLAIN_COORDINATE_CONTRACT_ACTION:
            return self._explain_coordinate_contract(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == AUTOMATION_EXPLAIN_INPUT_BACKEND_ACTION:
            return self._explain_input_backend(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == AUTOMATION_SUMMARIZE_EVT_TRACE_ACTION:
            return self._summarize_evt_trace(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == AUTOMATION_CREATE_SCRIPT_DRAFT_ACTION:
            return self._create_script_draft(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == AUTOMATION_TEST_INPUT_DEVICE_ACTION:
            return self._test_input_device(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == AUTOMATION_EXPLAIN_EXECUTION_READINESS_ACTION:
            return self._explain_execution_readiness(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == AUTOMATION_OPEN_MANAGER_WITH_PROJECT_ACTION:
            return self._open_manager_with_project(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == AUTOMATION_PREPARE_RECORDED_REPLAY_ACTION:
            return self._prepare_recorded_replay(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == AUTOMATION_EXPORT_REPRO_CONTEXT_ACTION:
            return self._export_repro_context(
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == AUTOMATION_RUN_REPLAY_ACTION:
            return self._run_replay(request, spec, status=ActionStatus.APPLIED)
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
        kind = str(revert_token.get("kind") or "automation.revert")
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def _explain_project_readiness(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            resolved = _resolve_automation_project_context(
                request,
                host_main_window=self.host_main_window,
                validator=self._project_validator_fn(),
            )
        except Exception as exc:
            logger.exception("agent.automation.project_prepare_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.project_prepare_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось прочитать automation project: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        payload = _automation_project_payload(resolved, adapter_key=self.key)
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                "Automation project readiness: "
                + ("valid" if resolved["is_valid"] else "invalid")
            ),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _validate_project(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            resolved = _resolve_automation_project_context(
                request,
                host_main_window=self.host_main_window,
                validator=self._project_validator_fn(),
            )
        except Exception as exc:
            logger.exception("agent.automation.validation_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.validation_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось провалидировать automation project: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        payload = _automation_project_payload(resolved, adapter_key=self.key)
        payload["validation_summary"] = {
            "checked": True,
            "error_count": len(payload["validation_errors"]),
            "project_valid": bool(payload["is_valid"]),
        }
        payload["context_summary"]["validated"] = True
        message = (
            "Automation project validation passed."
            if resolved["is_valid"]
            else f"Automation project validation found {len(payload['validation_errors'])} issue(s)."
        )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=message,
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_coordinate_contract(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            resolved = _resolve_automation_project_context(
                request,
                host_main_window=self.host_main_window,
                validator=self._project_validator_fn(),
            )
        except Exception as exc:
            logger.exception("agent.automation.coordinate_contract_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.coordinate_contract_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось прочитать coordinate contract: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        payload = _automation_coordinate_payload(resolved, adapter_key=self.key)
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message="Automation coordinate contract summary prepared.",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _explain_input_backend(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del request
        try:
            settings = self._input_settings_loader_fn()(allow_missing=False)
            settings_path = self._input_settings_path_fn()()
            mouse_snapshot = None
            mouse_error = ""
            try:
                mouse_snapshot = self._mouse_settings_reader_fn()()
            except Exception as exc:
                mouse_error = str(exc)
            payload = _automation_input_backend_payload(
                settings=settings,
                settings_path=settings_path,
                mouse_snapshot=mouse_snapshot,
                mouse_error=mouse_error,
                adapter_key=self.key,
            )
        except Exception as exc:
            logger.exception("agent.automation.input_backend_failed")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.input_backend_unavailable",
                message=translate(
                    "AgentMessages",
                    "Не удалось прочитать automation input backend: {exc}",
                ).format(exc=exc),
                details={
                    "adapter_key": self.key,
                    "context_summary": {"error": str(exc)},
                },
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message="Automation input backend summary prepared.",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _summarize_evt_trace(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del request
        window = _attached_automation_manager_window(self.host_main_window)
        if window is None:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.manager_unavailable",
                message=translate(
                    "AgentMessages",
                    "Automation Manager не открыт и EVT trace недоступен.",
                ),
                details={"adapter_key": self.key},
            )
        payload = _automation_evt_payload(window, adapter_key=self.key)
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message="Automation EVT trace summary prepared.",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _create_script_draft(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            resolved = _resolve_automation_project_context(
                request,
                host_main_window=self.host_main_window,
                validator=self._project_validator_fn(),
            )
            replay = _try_resolve_recorded_replay_context(
                request,
                host_main_window=self.host_main_window,
            )
            draft_path = _resolve_script_draft_path(
                request=request,
                project_path=Path(str(resolved["project_path"])),
            )
            draft_text = _render_automation_script_draft(
                resolved=resolved,
                replay=replay,
            )
        except Exception as exc:
            logger.exception("agent.automation.script_draft_prepare_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.script_draft_prepare_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось подготовить automation script draft: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        payload = _automation_script_draft_payload(
            resolved=resolved,
            replay=replay,
            draft_path=draft_path,
            draft_text=draft_text,
            adapter_key=self.key,
        )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message="Automation script draft preview is ready.",
                preview_payload=payload,
            )
        try:
            draft_path.parent.mkdir(parents=True, exist_ok=True)
            # Exclusive creation closes the preview/apply overwrite race.
            with draft_path.open("x", encoding="utf-8") as stream:
                stream.write(draft_text)
        except Exception as exc:
            logger.exception("agent.automation.script_draft_write_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.script_draft_write_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось записать automation script draft: {exc}",
                ).format(exc=exc),
                details=payload,
            )
        payload["draft_written"] = True
        payload["context_summary"]["draft_written"] = True
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=translate("AgentMessages", "Automation script draft сохранен локально."),
            output_payload=payload,
        )

    def _test_input_device(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        probe_mode = str(
            request.input_payload.get("probe_mode")
            or request.input_payload.get("mode")
            or "readiness"
        ).strip()
        if probe_mode not in {"readiness", "open_serial"}:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.input_device_probe_mode_invalid",
                message=translate(
                    "AgentMessages",
                    "Неподдерживаемый input device probe_mode: {probe_mode!r}",
                ).format(probe_mode=probe_mode),
                details={"adapter_key": self.key, "probe_mode": probe_mode},
            )
        try:
            payload = _automation_input_device_probe_payload(
                settings=self._input_settings_loader_fn()(allow_missing=False),
                settings_path=self._input_settings_path_fn()(),
                available_ports=self._available_ports_fn()(),
                probe_mode=probe_mode,
                adapter_key=self.key,
            )
        except Exception as exc:
            logger.exception("agent.automation.input_device_probe_failed")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.input_device_unavailable",
                message=translate(
                    "AgentMessages",
                    "Не удалось проверить automation input device: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key, "context_summary": {"error": str(exc)}},
            )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message="Automation input device probe preview is ready.",
                preview_payload=payload,
            )
        if not payload["context_summary"]["port_configured"]:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.input_device_port_missing",
                message=translate("AgentMessages", "COM-port для Arduino input device не настроен."),
                details=payload,
            )
        if not payload["context_summary"]["configured_port_available"]:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.input_device_port_unavailable",
                message=translate(
                    "AgentMessages",
                    "Настроенный COM-port Arduino input device сейчас недоступен.",
                ),
                details=payload,
            )
        if probe_mode == "open_serial":
            try:
                serial_result = self._serial_probe_fn()(
                    port=str(payload["context_summary"]["port"]),
                    baud_rate=int(payload["context_summary"]["baud_rate"]),
                )
            except Exception as exc:
                logger.exception("agent.automation.input_device_serial_probe_failed")
                return ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.automation.input_device_serial_probe_failed",
                    message=translate(
                        "AgentMessages",
                        "Serial probe Arduino input device не удался: {exc}",
                    ).format(exc=exc),
                    details=payload,
                )
            payload["serial_probe"] = dict(serial_result)
            payload["context_summary"]["serial_probe_ok"] = bool(
                dict(serial_result).get("ok")
            )
        else:
            payload["context_summary"]["serial_probe_ok"] = None
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message="Automation input device probe completed.",
            output_payload=payload,
        )

    def _explain_execution_readiness(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            resolved = _resolve_execution_readiness_context(
                request,
                host_main_window=self.host_main_window,
                validator=self._project_validator_fn(),
            )
            runtime_payload = _script_runtime_dependency_payload(
                self._runtime_dependency_service_fn(),
            )
            payload = _automation_execution_readiness_payload(
                resolved=resolved,
                runtime_payload=runtime_payload,
                adapter_key=self.key,
            )
        except Exception as exc:
            logger.exception("agent.automation.execution_readiness_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.execution_readiness_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось проверить readiness automation script: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message="Automation script execution readiness summary prepared.",
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
        )

    def _open_manager_with_project(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            resolved = _resolve_automation_project_context(
                request,
                host_main_window=self.host_main_window,
                validator=self._project_validator_fn(),
            )
        except Exception as exc:
            logger.exception("agent.automation.manager_prepare_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.manager_prepare_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось подготовить Automation Manager: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        if not resolved["script_path"]:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.script_missing",
                message=(
                    translate(
                        "AgentMessages",
                        "Automation script не найден. Укажите `script_path` или "
                        "подготовьте `main.py` рядом с project JSON.",
                    )
                ),
                details=_automation_project_payload(resolved, adapter_key=self.key),
            )
        payload = _automation_project_payload(resolved, adapter_key=self.key)
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message="Automation Manager will open with the resolved script.",
                preview_payload=payload,
            )
        try:
            window = self._manager_controller_obj().open_manager(
                host_main_window=self.host_main_window,
                script_path=Path(resolved["script_path"]),
            )
        except Exception as exc:
            logger.exception("agent.automation.manager_open_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.manager_open_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось открыть Automation Manager: {exc}",
                ).format(exc=exc),
                details=payload,
            )
        payload["manager_opened"] = True
        payload["context_summary"]["manager_opened"] = True
        payload["manager_window_class"] = type(window).__name__ if window else ""
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=translate("AgentMessages", "Automation Manager открыт."),
            output_payload=payload,
        )

    def _prepare_recorded_replay(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            resolved = _resolve_automation_project_context(
                request,
                host_main_window=self.host_main_window,
                validator=self._project_validator_fn(),
            )
            replay = _resolve_recorded_replay_context(
                request,
                host_main_window=self.host_main_window,
            )
        except Exception as exc:
            logger.exception("agent.automation.recorded_replay_prepare_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.recorded_replay_prepare_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось подготовить recorded replay: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        if not resolved["script_path"]:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.script_missing",
                message=(
                    translate(
                        "AgentMessages",
                        "Для recorded replay нужен Python script. Не найден `main.py` "
                        "рядом с project JSON и не передан `script_path`.",
                    )
                ),
                details=_automation_project_payload(resolved, adapter_key=self.key),
            )
        payload = _automation_project_payload(resolved, adapter_key=self.key)
        payload["recorded_replay"] = _recorded_replay_payload(replay)
        payload["context_summary"].update(payload["recorded_replay"]["context_summary"])
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message="Recorded replay preparation preview is ready.",
                preview_payload=payload,
            )
        try:
            controller = self._manager_controller_obj()
            window = controller.open_manager(
                host_main_window=self.host_main_window,
                script_path=Path(resolved["script_path"]),
            )
            controller.prepare_recorded_replay(
                window,
                recording_path=str(replay["recording_path"]),
                loop=bool(replay["loop"]),
            )
        except Exception as exc:
            logger.exception("agent.automation.recorded_replay_apply_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.recorded_replay_apply_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось подготовить recorded replay в manager: {exc}",
                ).format(exc=exc),
                details=payload,
            )
        payload["recorded_replay_prepared"] = True
        payload["context_summary"]["recorded_replay_prepared"] = True
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=translate("AgentMessages", "Recorded replay подготовлен в Automation Manager."),
            output_payload=payload,
        )

    def _export_repro_context(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            resolved = _resolve_automation_project_context(
                request,
                host_main_window=self.host_main_window,
                validator=self._project_validator_fn(),
            )
            replay = _try_resolve_recorded_replay_context(
                request,
                host_main_window=self.host_main_window,
            )
            input_backend = _try_collect_input_backend_payload(self)
            evt_trace = _try_collect_evt_payload(self.host_main_window, adapter_key=self.key)
            export_root = _resolve_repro_export_root(
                request=request,
                project_path=Path(str(resolved["project_path"])),
            )
        except Exception as exc:
            logger.exception("agent.automation.repro_context_prepare_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.repro_context_prepare_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось подготовить automation repro context: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        payload = _automation_repro_context_payload(
            resolved=resolved,
            replay=replay,
            input_backend=input_backend,
            evt_trace=evt_trace,
            export_root=export_root,
            adapter_key=self.key,
        )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message="Automation repro context export preview is ready.",
                preview_payload=payload,
                requires_confirmation=True,
            )
        try:
            created = _materialize_automation_repro_bundle(payload)
        except Exception as exc:
            logger.exception("agent.automation.repro_context_export_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.repro_context_export_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось экспортировать automation repro context: {exc}",
                ).format(exc=exc),
                details=payload,
            )
        payload["bundle_dir"] = str(created["bundle_dir"])
        payload["created_paths"] = created["created_paths"]
        payload["context_summary"]["bundle_dir"] = payload["bundle_dir"]
        payload["context_summary"]["created_file_count"] = len(payload["created_paths"])
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=translate("AgentMessages", "Automation repro context экспортирован локально."),
            output_payload=payload,
        )

    def _run_replay(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            resolved = _resolve_automation_project_context(
                request,
                host_main_window=self.host_main_window,
                validator=self._project_validator_fn(),
            )
        except Exception as exc:
            logger.exception("agent.automation.replay_prepare_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.replay_prepare_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось подготовить automation replay: {exc}",
                ).format(exc=exc),
                details={"adapter_key": self.key},
            )
        if not resolved["is_valid"]:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.project_invalid",
                message=translate("AgentMessages", "Automation project не готов к запуску replay."),
                details=_automation_project_payload(resolved, adapter_key=self.key),
            )
        if not resolved["script_path"]:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.script_missing",
                message=(
                    translate(
                        "AgentMessages",
                        "Automation replay требует Python script. Не найден `main.py` "
                        "рядом с project JSON и не передан `script_path`.",
                    )
                ),
                details=_automation_project_payload(resolved, adapter_key=self.key),
            )
        payload = _automation_project_payload(resolved, adapter_key=self.key)
        recording_path = str(request.input_payload.get("recording_path") or "").strip()
        if recording_path:
            payload["recording_path"] = recording_path
            payload["context_summary"]["recording_path"] = recording_path
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message="Automation replay preview is ready.",
                preview_payload=payload,
            )
        try:
            controller = self._manager_controller_obj()
            window = controller.open_manager(
                host_main_window=self.host_main_window,
                script_path=Path(resolved["script_path"]),
            )
            controller.start_replay(
                window,
                recording_path=recording_path,
            )
        except Exception as exc:
            logger.exception("agent.automation.replay_start_failed")
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.automation.replay_start_failed",
                message=translate(
                    "AgentMessages",
                    "Не удалось запустить automation replay: {exc}",
                ).format(exc=exc),
                details=payload,
            )
        payload["replay_started"] = True
        payload["context_summary"]["replay_started"] = True
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=translate(
                "AgentMessages",
                "Automation replay запущен через Automation Manager.",
            ),
            output_payload=payload,
        )

    def _project_validator_fn(self):
        if self._project_validator is not None:
            return self._project_validator
        from automation_runtime.manager_gui.gui_automation.projects import (
            validate_project,
        )

        self._project_validator = validate_project
        return self._project_validator

    def _manager_controller_obj(self):
        if self._manager_controller is not None:
            return self._manager_controller
        self._manager_controller = _DefaultAutomationManagerController()
        return self._manager_controller

    def _input_settings_loader_fn(self):
        if self._input_settings_loader is not None:
            return self._input_settings_loader
        from screph_input.settings import (
            load_input_emulation_settings,
        )

        self._input_settings_loader = load_input_emulation_settings
        return self._input_settings_loader

    def _input_settings_path_fn(self):
        if self._input_settings_path is not None:
            return self._input_settings_path
        from screph_input.settings import (
            settings_file_path,
        )

        self._input_settings_path = settings_file_path
        return self._input_settings_path

    def _mouse_settings_reader_fn(self):
        if self._mouse_settings_reader is not None:
            return self._mouse_settings_reader
        from screph_input.input_devices.windows_mouse_settings import (
            read_current_settings,
        )

        self._mouse_settings_reader = read_current_settings
        return self._mouse_settings_reader

    def _available_ports_fn(self):
        fn = getattr(self, "_available_ports", None)
        if fn is not None:
            return fn
        from screph_input.input_devices.arduino_protocol import (
            available_ports,
        )

        self._available_ports = available_ports
        return self._available_ports

    def _serial_probe_fn(self):
        fn = getattr(self, "_serial_probe", None)
        if fn is not None:
            return fn
        self._serial_probe = _open_and_close_qserial_port
        return self._serial_probe

    def _runtime_dependency_service_fn(self):
        service = getattr(self, "_runtime_dependency_service", None)
        if service is not None:
            return service
        from runtime.dependencies import RuntimeDependencyService

        self._runtime_dependency_service = RuntimeDependencyService(
            settings_manager=self.settings_manager,
        )
        return self._runtime_dependency_service


class _DefaultAutomationManagerController:
    def open_manager(self, *, host_main_window: Any, script_path: Path):
        if host_main_window is None:
            raise RuntimeError("Host main window is not attached.")
        action_handler = getattr(host_main_window, "action_handler", None)
        if action_handler is None:
            raise RuntimeError("Host main window has no action_handler.")
        setattr(action_handler, "last_exported_script_path", str(script_path))
        opener = getattr(action_handler, "open_automation_manager", None)
        if not callable(opener):
            raise RuntimeError("Action handler has no open_automation_manager().")
        opener()
        window = getattr(host_main_window, "_automation_manager_window", None)
        if window is None:
            raise RuntimeError("Automation Manager window was not created.")
        script_path_edit = getattr(window, "script_path_edit", None)
        if script_path_edit is not None and hasattr(script_path_edit, "setText"):
            script_path_edit.setText(str(script_path))
        return window

    def start_replay(self, window: Any, *, recording_path: str = "") -> None:
        if window is None:
            raise RuntimeError("Automation Manager window is unavailable.")
        if recording_path:
            recording_edit = getattr(window, "recording_path_edit", None)
            if recording_edit is not None and hasattr(recording_edit, "setText"):
                recording_edit.setText(recording_path)
            recording_checkbox = getattr(window, "use_recording_checkbox", None)
            if recording_checkbox is not None and hasattr(
                recording_checkbox, "setChecked"
            ):
                recording_checkbox.setChecked(True)
        starter = getattr(window, "_on_start_clicked", None)
        if not callable(starter):
            raise RuntimeError("Automation Manager has no start handler.")
        starter()

    def prepare_recorded_replay(
        self,
        window: Any,
        *,
        recording_path: str,
        loop: bool,
    ) -> None:
        if window is None:
            raise RuntimeError("Automation Manager window is unavailable.")
        recording_edit = getattr(window, "recording_path_edit", None)
        if recording_edit is not None and hasattr(recording_edit, "setText"):
            recording_edit.setText(recording_path)
        recording_checkbox = getattr(window, "use_recording_checkbox", None)
        if recording_checkbox is not None and hasattr(recording_checkbox, "setChecked"):
            recording_checkbox.setChecked(True)
        loop_checkbox = getattr(window, "recording_loop_checkbox", None)
        if loop_checkbox is not None and hasattr(loop_checkbox, "setChecked"):
            loop_checkbox.setChecked(bool(loop))


def _resolve_automation_project_context(
    request: ActionRequest,
    *,
    host_main_window: Any,
    validator: Any,
) -> dict[str, Any]:
    raw_project_path = str(request.input_payload.get("project_path") or "").strip()
    raw_script_path = str(request.input_payload.get("script_path") or "").strip()
    if not raw_project_path:
        raw_project_path = _attached_current_project_path(host_main_window)
    if not raw_project_path and raw_script_path:
        raw_project_path = raw_script_path
    if not raw_project_path:
        raise RuntimeError(
            "Automation action requires `project_path` or an attached current project."
        )
    project_json_path, script_path = _resolve_project_and_script_paths(
        raw_project_path=raw_project_path,
        raw_script_path=raw_script_path,
    )
    project_payload = _load_project_payload(project_json_path)
    is_valid, validation_errors = validator(str(project_json_path))
    coordinate_contract = project_payload.get("coordinate_contract")
    if not isinstance(coordinate_contract, Mapping):
        coordinate_contract = {}
    capture_context = project_payload.get("capture_context")
    if not isinstance(capture_context, Mapping):
        capture_context = {}
    capture_target = capture_context.get("capture_target")
    if not isinstance(capture_target, Mapping):
        capture_target = {}
    gui_elements = project_payload.get("gui_elements")
    if not isinstance(gui_elements, list):
        gui_elements = []
    return {
        "project_path": str(project_json_path),
        "script_path": str(script_path) if script_path is not None else "",
        "project_payload": project_payload,
        "coordinate_contract": dict(coordinate_contract),
        "capture_target": dict(capture_target),
        "capture_context": dict(capture_context),
        "is_valid": bool(is_valid),
        "validation_errors": [str(item) for item in list(validation_errors or ())[:20]],
        "element_count": len(gui_elements),
        "resolved_from_attached_project": not bool(request.input_payload.get("project_path")),
    }


def _attached_current_project_path(host_main_window: Any) -> str:
    canvas_controller = getattr(host_main_window, "canvas_controller", None)
    if canvas_controller is None:
        return ""
    return str(getattr(canvas_controller, "current_project_file_path", "") or "").strip()


def _attached_automation_manager_window(host_main_window: Any) -> Any | None:
    if host_main_window is None:
        return None
    return getattr(host_main_window, "_automation_manager_window", None)


def _resolve_execution_readiness_context(
    request: ActionRequest,
    *,
    host_main_window: Any,
    validator: Any,
) -> dict[str, Any]:
    raw_project_path = str(request.input_payload.get("project_path") or "").strip()
    raw_script_path = str(request.input_payload.get("script_path") or "").strip()
    if not raw_project_path:
        raw_project_path = _attached_current_project_path(host_main_window)
    if raw_project_path:
        resolved = _resolve_automation_project_context(
            request,
            host_main_window=host_main_window,
            validator=validator,
        )
        if not resolved["script_path"] and raw_script_path:
            script_path = Path(raw_script_path).expanduser()
            if script_path.exists() and script_path.is_file():
                resolved["script_path"] = str(script_path.resolve())
        return {
            **resolved,
            "script_only": False,
        }
    if not raw_script_path:
        raise RuntimeError(
            "Execution readiness requires `script_path`, `project_path`, or an attached current project."
        )
    script_path = Path(raw_script_path).expanduser()
    if not script_path.exists():
        raise RuntimeError(f"Automation script does not exist: {script_path}")
    if not script_path.is_file():
        raise RuntimeError(f"Automation script path is not a file: {script_path}")
    if script_path.suffix.lower() != ".py":
        raise RuntimeError(
            f"Automation script must be a `.py` file, got: {script_path.suffix}"
        )
    return {
        "project_path": "",
        "script_path": str(script_path.resolve()),
        "project_payload": {},
        "coordinate_contract": {},
        "capture_target": {},
        "capture_context": {},
        "is_valid": False,
        "validation_errors": [],
        "element_count": 0,
        "resolved_from_attached_project": False,
        "script_only": True,
    }


def _resolve_project_and_script_paths(
    *,
    raw_project_path: str,
    raw_script_path: str,
) -> tuple[Path, Path | None]:
    candidate = Path(raw_project_path).expanduser()
    if not candidate.exists():
        raise RuntimeError(f"Automation path does not exist: {candidate}")
    project_json_path: Path | None = None
    script_path: Path | None = None
    if candidate.is_file() and candidate.suffix.lower() == ".json":
        project_json_path = candidate
        default_script = candidate.with_name("main.py")
        if default_script.exists():
            script_path = default_script
    elif candidate.is_file() and candidate.suffix.lower() == ".py":
        script_path = candidate
        sibling_json = candidate.with_suffix(".json")
        if sibling_json.exists():
            project_json_path = sibling_json
        else:
            json_candidates = sorted(candidate.parent.glob("*.json"))
            if len(json_candidates) == 1:
                project_json_path = json_candidates[0]
    else:
        raise RuntimeError(
            "Automation action expects a `.json` project or `.py` script path."
        )
    if raw_script_path:
        explicit_script = Path(raw_script_path).expanduser()
        if not explicit_script.exists() or not explicit_script.is_file():
            raise RuntimeError(f"Automation script does not exist: {explicit_script}")
        script_path = explicit_script
    if project_json_path is None:
        raise RuntimeError(
            translate(
                "AgentMessages",
                "Не удалось определить automation project JSON для выбранного пути.",
            )
        )
    return project_json_path.resolve(), script_path.resolve() if script_path else None


def _load_project_payload(project_json_path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(project_json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Failed to read automation project JSON: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise RuntimeError("Automation project JSON root must be an object.")
    return dict(payload)


def _automation_project_payload(
    resolved: Mapping[str, Any],
    *,
    adapter_key: str,
) -> dict[str, Any]:
    validation_errors = list(resolved.get("validation_errors") or ())
    return {
        "adapter_key": adapter_key,
        "project_path": str(resolved.get("project_path") or ""),
        "script_path": str(resolved.get("script_path") or ""),
        "is_valid": bool(resolved.get("is_valid")),
        "validation_errors": validation_errors,
        "coordinate_contract": dict(resolved.get("coordinate_contract") or {}),
        "capture_target": dict(resolved.get("capture_target") or {}),
        "context_summary": {
            "project_path": str(resolved.get("project_path") or ""),
            "script_path": str(resolved.get("script_path") or ""),
            "is_valid": bool(resolved.get("is_valid")),
            "error_count": len(validation_errors),
            "element_count": int(resolved.get("element_count") or 0),
            "coordinate_space": str(
                dict(resolved.get("coordinate_contract") or {}).get("space") or ""
            ),
            "capture_target_kind": str(
                dict(resolved.get("capture_target") or {}).get("kind") or ""
            ),
            "resolved_from_attached_project": bool(
                resolved.get("resolved_from_attached_project")
            ),
        },
    }


def _automation_coordinate_payload(
    resolved: Mapping[str, Any],
    *,
    adapter_key: str,
) -> dict[str, Any]:
    coordinate_contract = dict(resolved.get("coordinate_contract") or {})
    capture_context = dict(resolved.get("capture_context") or {})
    capture_target = dict(resolved.get("capture_target") or {})
    raw_size = capture_context.get("raw_size_px")
    if not isinstance(raw_size, Mapping):
        raw_size = {}
    return {
        "adapter_key": adapter_key,
        "project_path": str(resolved.get("project_path") or ""),
        "coordinate_contract": coordinate_contract,
        "capture_target": capture_target,
        "capture_context": capture_context,
        "context_summary": {
            "project_path": str(resolved.get("project_path") or ""),
            "coordinate_space": str(coordinate_contract.get("space") or ""),
            "coordinate_units": str(coordinate_contract.get("units") or ""),
            "coordinate_origin": str(coordinate_contract.get("origin") or ""),
            "capture_target_kind": str(capture_target.get("kind") or ""),
            "raw_width": int(raw_size.get("w") or raw_size.get("width") or 0),
            "raw_height": int(raw_size.get("h") or raw_size.get("height") or 0),
        },
    }


def _automation_input_backend_payload(
    *,
    settings: Mapping[str, Any],
    settings_path: Path,
    mouse_snapshot: Any,
    mouse_error: str,
    adapter_key: str,
) -> dict[str, Any]:
    port = str(settings.get("port") or "").strip()
    active_monitor = str(settings.get("active_monitor") or "").strip()
    avrdude_path = Path(str(settings.get("avrdude_path") or "")).expanduser()
    hex_path = Path(str(settings.get("hex_file_path") or "")).expanduser()
    mouse_payload = {}
    if mouse_snapshot is not None:
        to_dict = getattr(mouse_snapshot, "to_dict", None)
        if callable(to_dict):
            mouse_payload = dict(to_dict())
        else:
            mouse_payload = {
                "pointer_speed": getattr(mouse_snapshot, "pointer_speed", None),
                "threshold1": getattr(mouse_snapshot, "threshold1", None),
                "threshold2": getattr(mouse_snapshot, "threshold2", None),
                "acceleration_level": getattr(
                    mouse_snapshot,
                    "acceleration_level",
                    None,
                ),
                "snap_to_default_button": getattr(
                    mouse_snapshot,
                    "snap_to_default_button",
                    None,
                ),
                "mouse_trails": getattr(mouse_snapshot, "mouse_trails", None),
                "swapped_buttons": getattr(mouse_snapshot, "swapped_buttons", None),
            }
    return {
        "adapter_key": adapter_key,
        "settings_path": str(settings_path),
        "input_settings": dict(settings),
        "mouse_settings": mouse_payload,
        "mouse_settings_error": mouse_error,
        "context_summary": {
            "settings_path": str(settings_path),
            "port_configured": bool(port),
            "port": port,
            "active_monitor": active_monitor,
            "baud_rate": int(settings.get("baud_rate") or 0),
            "avrdude_exists": avrdude_path.is_file(),
            "hex_exists": hex_path.is_file(),
            "mouse_settings_available": bool(mouse_payload),
            "mouse_settings_error": mouse_error,
        },
    }


def _automation_input_device_probe_payload(
    *,
    settings: Mapping[str, Any],
    settings_path: Path,
    available_ports: list[Mapping[str, Any]],
    probe_mode: str,
    adapter_key: str,
) -> dict[str, Any]:
    port = str(settings.get("port") or "").strip()
    normalized_port = port.upper()
    ports = [dict(item) for item in available_ports]
    configured_port = {}
    for item in ports:
        if str(item.get("port") or "").upper() == normalized_port:
            configured_port = item
            break
    avrdude_path = Path(str(settings.get("avrdude_path") or "")).expanduser()
    hex_path = Path(str(settings.get("hex_file_path") or "")).expanduser()
    looks_like_arduino = _port_payload_looks_like_arduino(configured_port)
    issue_codes: list[str] = []
    if not port:
        issue_codes.append("port_missing")
    elif not configured_port:
        issue_codes.append("port_unavailable")
    if configured_port and not looks_like_arduino:
        issue_codes.append("port_identity_uncertain")
    if not avrdude_path.is_file():
        issue_codes.append("avrdude_missing")
    if not hex_path.is_file():
        issue_codes.append("firmware_hex_missing")
    return {
        "adapter_key": adapter_key,
        "settings_path": str(settings_path),
        "probe_mode": probe_mode,
        "input_settings": dict(settings),
        "available_ports": ports,
        "configured_port": configured_port,
        "issue_codes": issue_codes,
        "context_summary": {
            "settings_path": str(settings_path),
            "probe_mode": probe_mode,
            "port_configured": bool(port),
            "port": port,
            "baud_rate": int(settings.get("baud_rate") or 0),
            "available_port_count": len(ports),
            "configured_port_available": bool(configured_port),
            "configured_port_looks_like_arduino": looks_like_arduino,
            "avrdude_exists": avrdude_path.is_file(),
            "hex_exists": hex_path.is_file(),
            "issue_count": len(issue_codes),
        },
    }


def _script_runtime_dependency_payload(service: Any) -> dict[str, Any]:
    try:
        snapshot = service.load_snapshot()
    except Exception as exc:
        return {
            "component_id": "script.runtime",
            "available": False,
            "error": str(exc),
            "component": {},
        }
    component_payload = {}
    for component in tuple(getattr(snapshot, "components", ()) or ()):
        if str(getattr(component, "id", "")) != "script.runtime":
            continue
        to_dict = getattr(component, "to_dict", None)
        component_payload = dict(to_dict()) if callable(to_dict) else {
            key: getattr(component, key, "")
            for key in (
                "id",
                "title",
                "selected_source",
                "effective_source",
                "status",
                "path",
                "local_path",
                "detected_global_path",
                "custom_path",
                "last_error",
            )
        }
        break
    if not component_payload:
        return {
            "component_id": "script.runtime",
            "available": False,
            "error": "script.runtime component is missing from runtime dependency snapshot.",
            "component": {},
        }
    status = str(component_payload.get("status") or "").strip()
    return {
        "component_id": "script.runtime",
        "available": status in {"valid", "ready", "available", "installed"},
        "error": str(component_payload.get("last_error") or ""),
        "component": component_payload,
    }


def _automation_execution_readiness_payload(
    *,
    resolved: Mapping[str, Any],
    runtime_payload: Mapping[str, Any],
    adapter_key: str,
) -> dict[str, Any]:
    script_path = Path(str(resolved.get("script_path") or "")).expanduser()
    project_path = str(resolved.get("project_path") or "")
    issue_codes: list[str] = []
    if not script_path.is_file():
        issue_codes.append("script_missing")
    elif script_path.suffix.lower() != ".py":
        issue_codes.append("script_not_python")
    if project_path and not bool(resolved.get("is_valid")):
        issue_codes.append("project_invalid")
    if not bool(runtime_payload.get("available")):
        issue_codes.append("script_runtime_not_ready")
    runtime_component = dict(runtime_payload.get("component") or {})
    context_summary = {
        "project_path": project_path,
        "script_path": str(script_path) if str(script_path) != "." else "",
        "script_exists": script_path.is_file(),
        "script_only": bool(resolved.get("script_only")),
        "project_valid": bool(resolved.get("is_valid")) if project_path else None,
        "validation_error_count": len(list(resolved.get("validation_errors") or ())),
        "script_runtime_status": str(runtime_component.get("status") or ""),
        "script_runtime_source": str(runtime_component.get("effective_source") or ""),
        "script_runtime_path": str(
            runtime_component.get("path")
            or runtime_component.get("local_path")
            or runtime_component.get("custom_path")
            or runtime_component.get("detected_global_path")
            or ""
        ),
        "script_runtime_ready": bool(runtime_payload.get("available")),
        "issue_count": len(issue_codes),
        "execution_started": False,
    }
    return {
        "adapter_key": adapter_key,
        "project_path": project_path,
        "script_path": context_summary["script_path"],
        "script_runtime": dict(runtime_payload),
        "validation_errors": list(resolved.get("validation_errors") or ()),
        "issue_codes": issue_codes,
        "context_summary": context_summary,
    }


def _port_payload_looks_like_arduino(port_payload: Mapping[str, Any]) -> bool:
    if not port_payload:
        return False
    haystack = " ".join(
        str(port_payload.get(key) or "")
        for key in ("port", "description", "manufacturer", "serial")
    ).lower()
    return any(
        token in haystack
        for token in ("arduino", "leonardo", "caterina", "atmega32u4", "32u4")
    )


def _open_and_close_qserial_port(*, port: str, baud_rate: int) -> dict[str, Any]:
    from PySide6.QtCore import QIODevice
    from PySide6.QtSerialPort import QSerialPort

    serial = QSerialPort()
    try:
        serial.setPortName(port)
        serial.setBaudRate(int(baud_rate))
        if not serial.open(QIODevice.OpenModeFlag.ReadWrite):
            raise RuntimeError(serial.errorString())
        return {"ok": True, "port": port, "baud_rate": int(baud_rate)}
    finally:
        if serial.isOpen():
            serial.close()
        serial.deleteLater()


def _automation_evt_payload(window: Any, *, adapter_key: str) -> dict[str, Any]:
    actions = _list_widget_texts(getattr(window, "actions_list", None), limit=20)
    log_lines = _last_log_lines(getattr(window, "log_panel", None), limit=20)
    progress_value = _read_numeric_widget(getattr(window, "progress_bar", None))
    status_text = _read_text_widget(getattr(window, "status_label", None))
    script_path = _read_text_widget(getattr(window, "script_path_edit", None))
    return {
        "adapter_key": adapter_key,
        "script_path": script_path,
        "status_text": status_text,
        "progress_value": progress_value,
        "actions": actions,
        "log_lines": log_lines,
        "context_summary": {
            "script_path": script_path,
            "status_text": status_text,
            "progress_value": progress_value,
            "action_count": len(actions),
            "last_action": actions[-1] if actions else "",
            "log_line_count": len(log_lines),
            "last_log_line": log_lines[-1] if log_lines else "",
        },
    }


def _resolve_recorded_replay_context(
    request: ActionRequest,
    *,
    host_main_window: Any,
) -> dict[str, Any]:
    raw_recording_path = str(request.input_payload.get("recording_path") or "").strip()
    loop = bool(request.input_payload.get("recording_loop", False))
    if not raw_recording_path:
        window = _attached_automation_manager_window(host_main_window)
        raw_recording_path = _read_text_widget(
            getattr(window, "recording_path_edit", None)
        )
        if window is not None:
            loop = _read_checked_widget(getattr(window, "recording_loop_checkbox", None))
    if not raw_recording_path:
        raise RuntimeError(
            "Recorded replay requires `recording_path` or an open Automation Manager "
            "with a selected recording source."
        )
    path = Path(raw_recording_path).expanduser()
    if not path.exists():
        raise RuntimeError(f"Recorded replay path does not exist: {path}")
    source_kind = "directory" if path.is_dir() else "file"
    frame_count = 0
    video_suffix = ""
    if path.is_dir():
        frame_count = len(
            [
                item
                for item in path.iterdir()
                if item.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp"}
            ]
        )
        if frame_count <= 0:
            raise RuntimeError(
                f"Recorded replay directory has no image frames: {path}"
            )
    else:
        video_suffix = path.suffix.lower()
        if video_suffix not in {".mkv", ".avi", ".mp4", ".mov"}:
            raise RuntimeError(
                f"Recorded replay file has unsupported suffix: {video_suffix}"
            )
    return {
        "recording_path": str(path.resolve()),
        "loop": bool(loop),
        "source_kind": source_kind,
        "frame_count": frame_count,
        "video_suffix": video_suffix,
    }


def _try_resolve_recorded_replay_context(
    request: ActionRequest,
    *,
    host_main_window: Any,
) -> dict[str, Any] | None:
    try:
        return _resolve_recorded_replay_context(
            request,
            host_main_window=host_main_window,
        )
    except Exception:
        return None


def _try_collect_input_backend_payload(
    adapter: AutomationRuntimeAgentAdapter,
) -> dict[str, Any] | None:
    try:
        settings = adapter._input_settings_loader_fn()(allow_missing=False)
        settings_path = adapter._input_settings_path_fn()()
        mouse_snapshot = None
        mouse_error = ""
        try:
            mouse_snapshot = adapter._mouse_settings_reader_fn()()
        except Exception as exc:
            mouse_error = str(exc)
        return _automation_input_backend_payload(
            settings=settings,
            settings_path=settings_path,
            mouse_snapshot=mouse_snapshot,
            mouse_error=mouse_error,
            adapter_key=adapter.key,
        )
    except Exception as exc:
        return {
            "adapter_key": adapter.key,
            "error": str(exc),
            "context_summary": {"error": str(exc)},
        }


def _try_collect_evt_payload(
    host_main_window: Any,
    *,
    adapter_key: str,
) -> dict[str, Any] | None:
    window = _attached_automation_manager_window(host_main_window)
    if window is None:
        return None
    return _automation_evt_payload(window, adapter_key=adapter_key)


def _resolve_repro_export_root(
    *,
    request: ActionRequest,
    project_path: Path,
) -> Path:
    raw_export_dir = str(
        request.input_payload.get("export_dir")
        or request.input_payload.get("directory")
        or request.input_payload.get("output_dir")
        or ""
    ).strip()
    if raw_export_dir:
        return Path(raw_export_dir).expanduser().resolve()
    return (project_path.parent / ".screph_ai_assistant" / "automation_repro").resolve()


def _resolve_script_draft_path(
    *,
    request: ActionRequest,
    project_path: Path,
) -> Path:
    raw_output_path = str(
        request.input_payload.get("draft_path")
        or request.input_payload.get("output_path")
        or request.input_payload.get("path")
        or ""
    ).strip()
    metadata = getattr(request.context, "metadata", {}) or {}
    delegated_root = metadata.get("delegated_output_root")
    if delegated_root and not Path(str(delegated_root)).is_absolute():
        raise ValueError("The delegated output root must be absolute.")
    root = (Path(str(delegated_root)).expanduser().resolve() if delegated_root else
            (project_path.parent / ".screph_ai_assistant" / "automation_drafts").resolve())
    destination = (Path(raw_output_path).expanduser().resolve() if raw_output_path else
                   root / f"{project_path.stem}_agent_main.py")
    if destination.suffix.lower() != ".py" or not destination.is_relative_to(root):
        raise ValueError("Script drafts require a .py destination inside the approved automation draft directory.")
    if destination.exists():
        raise ValueError("A script draft cannot replace an existing file.")
    return destination


def _recorded_replay_payload(replay: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "recording_path": str(replay.get("recording_path") or ""),
        "loop": bool(replay.get("loop")),
        "source_kind": str(replay.get("source_kind") or ""),
        "frame_count": int(replay.get("frame_count") or 0),
        "video_suffix": str(replay.get("video_suffix") or ""),
        "context_summary": {
            "recording_path": str(replay.get("recording_path") or ""),
            "recording_loop": bool(replay.get("loop")),
            "recording_source_kind": str(replay.get("source_kind") or ""),
            "recording_frame_count": int(replay.get("frame_count") or 0),
            "recording_video_suffix": str(replay.get("video_suffix") or ""),
        },
    }


def _automation_repro_context_payload(
    *,
    resolved: Mapping[str, Any],
    replay: Mapping[str, Any] | None,
    input_backend: Mapping[str, Any] | None,
    evt_trace: Mapping[str, Any] | None,
    export_root: Path,
    adapter_key: str,
) -> dict[str, Any]:
    project_payload = _automation_project_payload(resolved, adapter_key=adapter_key)
    recording_payload = _recorded_replay_payload(replay) if isinstance(replay, Mapping) else {}
    evt_payload = dict(evt_trace) if isinstance(evt_trace, Mapping) else {}
    input_payload = dict(input_backend) if isinstance(input_backend, Mapping) else {}
    bundle_name = _automation_repro_bundle_name(Path(str(resolved.get("project_path") or "")))
    context_summary = dict(project_payload.get("context_summary") or {})
    context_summary.update(
        {
            "export_root": str(export_root),
            "bundle_name": bundle_name,
            "has_recording_context": bool(recording_payload),
            "has_evt_trace": bool(evt_payload),
            "has_input_backend": bool(input_payload) and not bool(input_payload.get("error")),
        }
    )
    if recording_payload:
        context_summary.update(recording_payload.get("context_summary") or {})
    if evt_payload:
        evt_summary = dict(evt_payload.get("context_summary") or {})
        context_summary["evt_action_count"] = int(evt_summary.get("action_count") or 0)
        context_summary["evt_log_line_count"] = int(evt_summary.get("log_line_count") or 0)
    return {
        "adapter_key": adapter_key,
        "project_path": str(resolved.get("project_path") or ""),
        "script_path": str(resolved.get("script_path") or ""),
        "is_valid": bool(resolved.get("is_valid")),
        "validation_errors": list(resolved.get("validation_errors") or ()),
        "coordinate_contract": dict(resolved.get("coordinate_contract") or {}),
        "capture_target": dict(resolved.get("capture_target") or {}),
        "export_root": str(export_root),
        "bundle_name": bundle_name,
        "recorded_replay": recording_payload,
        "input_backend": input_payload,
        "evt_trace": evt_payload,
        "context_summary": context_summary,
    }


def _automation_script_draft_payload(
    *,
    resolved: Mapping[str, Any],
    replay: Mapping[str, Any] | None,
    draft_path: Path,
    draft_text: str,
    adapter_key: str,
) -> dict[str, Any]:
    summary = dict(
        _automation_project_payload(
            resolved,
            adapter_key=adapter_key,
        )["context_summary"]
    )
    summary.update(
        {
            "draft_path": str(draft_path),
            "draft_line_count": len(draft_text.splitlines()),
            "has_recording_context": bool(replay),
        }
    )
    if isinstance(replay, Mapping):
        summary.update(_recorded_replay_payload(replay).get("context_summary") or {})
    return {
        "adapter_key": adapter_key,
        "project_path": str(resolved.get("project_path") or ""),
        "script_path": str(resolved.get("script_path") or ""),
        "draft_path": str(draft_path),
        "draft_text": draft_text,
        "recorded_replay": _recorded_replay_payload(replay)
        if isinstance(replay, Mapping)
        else {},
        "context_summary": summary,
    }


def _render_automation_script_draft(
    *,
    resolved: Mapping[str, Any],
    replay: Mapping[str, Any] | None,
) -> str:
    project_path = str(resolved.get("project_path") or "")
    project_payload = resolved.get("project_payload")
    if not isinstance(project_payload, Mapping):
        project_payload = {}
    gui_elements = project_payload.get("gui_elements")
    if not isinstance(gui_elements, list):
        gui_elements = []
    element_ids: list[str] = []
    for item in gui_elements[:8]:
        if not isinstance(item, Mapping):
            continue
        element_id = str(item.get("id") or item.get("display_id") or "").strip()
        if element_id:
            element_ids.append(element_id)
    coordinate_space = str(
        dict(resolved.get("coordinate_contract") or {}).get("space") or ""
    ).strip()
    lines = [
        '"""Draft program using the Screph automation libraries.',
        "",
        "Screph prepares visual data and the user task. The coding agent completes",
        "this program. Recognition and input run only when the program executes.",
        "The user selects the input backend in settings.",
        '"""',
        "",
        "from pathlib import Path",
        "",
        "from automation_runtime import load_project, open_project_window_binding",
        "",
        f"PROJECT_JSON = Path({project_path!r})",
    ]
    if isinstance(replay, Mapping):
        lines.append(
            f"RECORDED_REPLAY_PATH = Path({str(replay['recording_path'])!r})"
        )
    lines.extend(
        [
            "",
            "",
            "def main() -> None:",
            "    with open_project_window_binding(PROJECT_JSON) as window_binding:",
            "        bot, elements = load_project(PROJECT_JSON, window_binding=window_binding)",
            "        with bot:",
            '            print(f"Loaded automation project: {PROJECT_JSON.name}")',
            '            print(f"Resolved elements: {len(elements)}")',
        ]
    )
    if coordinate_space:
        lines.append(f"            # coordinate_space={coordinate_space!r}")
    if element_ids:
        lines.append(f"            # suggested_element_ids={element_ids!r}")
    if isinstance(replay, Mapping):
        lines.extend(
            [
                '            print(f"Recorded replay source: {RECORDED_REPLAY_PATH}")',
                "            # TODO: wire the recorded replay source into the chosen execution flow.",
            ]
        )
    lines.extend(
        [
            "            # After confirmation and input policy checks, find the target on a fresh frame.",
            "            # match = bot.find_image(template_name)",
            "            # if match is not None:",
            "            #     bot.click_bbox(match)",
            "",
            "",
            'if __name__ == "__main__":',
            "    main()",
            "",
        ]
    )
    return "\n".join(lines)


def _automation_repro_bundle_name(project_path: Path) -> str:
    stem = project_path.stem or "automation_project"
    safe_stem = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in stem)
    return f"{safe_stem}_agent_repro_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def _materialize_automation_repro_bundle(
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    export_root = Path(str(payload.get("export_root") or "")).expanduser()
    bundle_name = str(payload.get("bundle_name") or "").strip()
    if not bundle_name:
        raise RuntimeError("Automation repro bundle name is empty.")
    export_root.mkdir(parents=True, exist_ok=True)
    bundle_dir = export_root / bundle_name
    bundle_dir.mkdir(parents=True, exist_ok=False)
    created_paths: list[str] = []

    project_path = Path(str(payload.get("project_path") or "")).expanduser()
    if not project_path.is_file():
        raise RuntimeError(f"Automation project JSON is missing: {project_path}")
    project_copy_path = bundle_dir / "project.json"
    shutil.copy2(project_path, project_copy_path)
    created_paths.append(str(project_copy_path))

    script_path_raw = str(payload.get("script_path") or "").strip()
    if script_path_raw:
        script_path = Path(script_path_raw).expanduser()
        if not script_path.is_file():
            raise RuntimeError(f"Automation script is missing: {script_path}")
        script_copy_path = bundle_dir / script_path.name
        shutil.copy2(script_path, script_copy_path)
        created_paths.append(str(script_copy_path))

    manifest_path = bundle_dir / "agent_automation_repro_manifest.json"
    manifest_path.write_text(
        json.dumps(_automation_repro_manifest(payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    created_paths.append(str(manifest_path))

    input_backend = payload.get("input_backend")
    if isinstance(input_backend, Mapping) and input_backend:
        input_path = bundle_dir / "input_backend.json"
        input_path.write_text(
            json.dumps(dict(input_backend), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        created_paths.append(str(input_path))

    evt_trace = payload.get("evt_trace")
    if isinstance(evt_trace, Mapping) and evt_trace:
        evt_path = bundle_dir / "evt_trace.json"
        evt_path.write_text(
            json.dumps(dict(evt_trace), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        created_paths.append(str(evt_path))

    recorded_replay = payload.get("recorded_replay")
    if isinstance(recorded_replay, Mapping) and recorded_replay:
        replay_path = bundle_dir / "recorded_replay.json"
        replay_path.write_text(
            json.dumps(dict(recorded_replay), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        created_paths.append(str(replay_path))

    return {"bundle_dir": bundle_dir.resolve(), "created_paths": created_paths}


def _automation_repro_manifest(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "json_role": "agent_automation_repro_context",
        "created_at": datetime.now().astimezone().isoformat(),
        "project_path": str(payload.get("project_path") or ""),
        "script_path": str(payload.get("script_path") or ""),
        "is_valid": bool(payload.get("is_valid")),
        "validation_errors": list(payload.get("validation_errors") or ()),
        "coordinate_contract": dict(payload.get("coordinate_contract") or {}),
        "capture_target": dict(payload.get("capture_target") or {}),
        "context_summary": dict(payload.get("context_summary") or {}),
        "recorded_replay": dict(payload.get("recorded_replay") or {}),
        "input_backend_summary": dict(
            dict(payload.get("input_backend") or {}).get("context_summary") or {}
        ),
        "evt_trace_summary": dict(
            dict(payload.get("evt_trace") or {}).get("context_summary") or {}
        ),
    }


def _read_text_widget(widget: Any) -> str:
    if widget is None:
        return ""
    getter = getattr(widget, "text", None)
    if callable(getter):
        return str(getter() or "").strip()
    return str(getattr(widget, "_text", "") or "").strip()


def _read_checked_widget(widget: Any) -> bool:
    if widget is None:
        return False
    getter = getattr(widget, "isChecked", None)
    if callable(getter):
        return bool(getter())
    return bool(getattr(widget, "_checked", False))


def _read_numeric_widget(widget: Any) -> int:
    if widget is None:
        return 0
    getter = getattr(widget, "value", None)
    if callable(getter):
        try:
            return int(getter())
        except Exception:
            return 0
    return int(getattr(widget, "_value", 0) or 0)


def _list_widget_texts(widget: Any, *, limit: int) -> list[str]:
    if widget is None:
        return []
    count_fn = getattr(widget, "count", None)
    item_fn = getattr(widget, "item", None)
    if not callable(count_fn) or not callable(item_fn):
        return []
    items: list[str] = []
    count = int(count_fn() or 0)
    start = max(0, count - limit)
    for index in range(start, count):
        item = item_fn(index)
        text_fn = getattr(item, "text", None)
        if callable(text_fn):
            items.append(str(text_fn() or "").strip())
    return [item for item in items if item]


def _last_log_lines(widget: Any, *, limit: int) -> list[str]:
    if widget is None:
        return []
    getter = getattr(widget, "toPlainText", None)
    if not callable(getter):
        return []
    text = str(getter() or "")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-limit:]
