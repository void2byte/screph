"""Capture agent adapter."""

from __future__ import annotations

import logging
from collections import OrderedDict
from dataclasses import replace
import json
from pathlib import Path
from threading import Event
from typing import Any, Mapping
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QThreadPool, QUrl
from PySide6.QtGui import QDesktopServices
from screen_selector.cv.action_consumer.exports import ActionCvProjectGraphImporter
from screen_selector.cv.action_consumer.domain.manifests import ActionCvArtifactLayout
from screen_selector.cv.action_consumer.exports.revision import current_review_revision, file_sha256

from ai_agent.adapters.capture_artifacts import (
    action_cv_artifact_subfolder_payload,
    action_cv_artifacts_payload,
    action_cv_exports_folder_payload,
    action_cv_llm_artifacts_payload,
    action_cv_review_state_payload,
    automation_context_payload,
    choose_existing_recording_dir,
    materialize_repro_bundle,
    repro_bundle_payload,
)
from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus, ActionRiskLevel
from ai_agent.adapters.capture_frame_reads import (
    CaptureFrameRead, frame_facts, frame_refusal_message, freeze_named_frame,
)
from ai_agent.adapters.capture_observations import read_capture_observation
from ai_agent.adapters.action_previews import ActionPreviews
from ai_agent.adapters.capture_timeline import (
    CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
    CAPTURE_EDIT_TIMELINE_SELECTION_ACTION,
    CAPTURE_FOCUS_TIMELINE_SELECTION_ACTION,
    CAPTURE_REMOVE_TIMELINE_SELECTION_ACTION,
    build_created_timeline_selection_snapshot,
    resolve_timeline_selection_creation,
    resolve_timeline_selection_mutation,
    timeline_snapshot_apply_error,
    timeline_selection_snapshot_mapping,
)

CAPTURE_EXPLAIN_STATE_ACTION = "capture.explain_state"
CAPTURE_EXPLAIN_SOURCE_ERROR_ACTION = "capture.explain_source_error"
CAPTURE_EXPLAIN_EXPORT_OPTIONS_ACTION = "capture.explain_export_options"
CAPTURE_SUMMARIZE_TIMELINE_SELECTION_ACTION = "capture.summarize_timeline_selection"
CAPTURE_EXPLAIN_FRAME_STATISTICS_ACTION = "capture.explain_frame_statistics"
CAPTURE_EXPLAIN_AUTOMATION_CONTEXT_ACTION = "capture.explain_automation_context"
CAPTURE_EXPLAIN_ACTION_CV_ARTIFACTS_ACTION = "capture.explain_action_cv_artifacts"
CAPTURE_EXPLAIN_ACTION_CV_REVIEW_STATE_ACTION = (
    "capture.explain_action_cv_review_state"
)
CAPTURE_EXPLAIN_ACTION_CV_LLM_ARTIFACTS_ACTION = (
    "capture.explain_action_cv_llm_artifacts"
)
CAPTURE_OPEN_PREVIEW_ACTION = "capture.open_preview"
CAPTURE_OPEN_SOURCE_MANAGER_ACTION = "capture.open_source_manager"
CAPTURE_OPEN_AUTOMATION_CONTEXT_FOLDER_ACTION = "capture.open_automation_context_folder"
CAPTURE_OPEN_ACTION_CV_ARTIFACTS_FOLDER_ACTION = "capture.open_action_cv_artifacts_folder"
CAPTURE_OPEN_ACTION_CV_EXPORTS_FOLDER_ACTION = "capture.open_action_cv_exports_folder"
CAPTURE_OPEN_ACTION_CV_DIAGNOSTICS_FOLDER_ACTION = (
    "capture.open_action_cv_diagnostics_folder"
)
CAPTURE_OPEN_ACTION_CV_LLM_REQUESTS_FOLDER_ACTION = (
    "capture.open_action_cv_llm_requests_folder"
)
CAPTURE_OPEN_ACTION_CV_LLM_RESPONSES_FOLDER_ACTION = (
    "capture.open_action_cv_llm_responses_folder"
)
CAPTURE_SEND_FRAMES_TO_CV_ACTION = "capture.send_frames_to_cv"
CAPTURE_REPAIR_SOURCE_ACTION = "capture.repair_source"
CAPTURE_EXPORT_REPRO_BUNDLE_ACTION = "capture.export_repro_bundle"
CAPTURE_OPEN_EXPORT_FOLDER_ACTION = "capture.open_export_folder"
CAPTURE_OPEN_CAPTURE_SETTINGS_ACTION = "capture.open_capture_settings"
CAPTURE_OPEN_ACTION_CV_REVIEW_ACTION = "capture.open_action_cv_review"
CAPTURE_OPEN_ACTION_CV_LLM_SETTINGS_ACTION = "capture.open_action_cv_llm_settings"
CAPTURE_EXPORT_FRAMES_PNG_ACTION = "capture.export_frames_png"
CAPTURE_CLEAR_FRAMES_ACTION = "capture.clear_frames"
CAPTURE_SET_FPS_ACTION = "capture.set_fps"
CAPTURE_SELECT_SOURCE_DRAFT_ACTION = "capture.select_source_draft"
CAPTURE_CREATE_ACTION_CV_CONSUMER_REQUEST_ACTION = (
    "capture.create_action_cv_consumer_request"
)
CAPTURE_IMPORT_ACTION_CV_PROJECT_GRAPH_ACTION = (
    "capture.import_action_cv_project_graph"
)
_ACTION_CV_LLM_SETTINGS_PAGE = "action_cv_llm"

logger = logging.getLogger(__name__)


class CaptureAgentAdapter:
    key = "capture"
    competence = "capture"

    def __init__(
        self,
        capture_widget: Any = None,
        *,
        host_main_window: Any = None,
    ) -> None:
        self.capture_widget = capture_widget
        self.host_main_window = host_main_window
        self._owned_exports = {}
        self._owned_action_cv = {}
        self._frame_reads: dict[str, CaptureFrameRead] = {}
        self._previews = ActionPreviews()
        self._preview_targets = OrderedDict()

    def preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if self.capture_widget is None or spec.risk_level is ActionRiskLevel.READ_ONLY:
            return self._preview(request, spec)
        try:
            return self._guarded_preview(request, spec)
        except (ValueError, RuntimeError, OSError, AttributeError) as exc:
            code = ("agent.capture.context_missing" if str(exc) == "agent.capture.context_missing"
                    else "agent.capture.preview_unavailable")
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code=code, message=QCoreApplication.translate(
                    "CaptureAgentAdapter", "Контекст действия захвата недоступен. Подготовьте действие заново."))

    def _guarded_preview(self, request, spec):
        before = self._preview_fingerprint(request, spec)
        if before is None:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.capture.revision_unavailable", message=QCoreApplication.translate(
                    "CaptureAgentAdapter", "Идентичность источника захвата недоступна."))
        result = self._preview(request, spec)
        if result.status is ActionStatus.PREVIEW:
            if before != self._preview_fingerprint(request, spec):
                return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                    code="agent.capture.preview_stale", message=QCoreApplication.translate(
                        "CaptureAgentAdapter", "Источник захвата изменился при подготовке действия."))
            token = self._previews.prepare(request)
            self._preview_targets[token] = before
            while len(self._preview_targets) > 64:
                self._preview_targets.popitem(last=False)
            return replace(result, preview_token=token)
        return result

    def _preview_fingerprint(self, request, spec):
        if spec.kind in {"capture.cancel_export", "capture.cancel_action_cv"}:
            identity = str(request.input_payload.get("job_id") or "")
            owners = self._owned_exports if spec.kind == "capture.cancel_export" else self._owned_action_cv
            return (id(owners.get(identity)), identity)
        binding, controller, error = self._binding_or_error(spec)
        if error is not None:
            return None
        state, selection, observation = read_capture_observation(binding,
            state_reader=lambda: _capture_state_payload(binding, controller),
            selection_reader=lambda: _timeline_selection_summary(binding, controller))
        if spec.permission_required and not observation:
            return None
        target = {key: state.get(key) for key in (
            "source_type", "source_path", "source_paths", "stream_url", "camera_index", "backend",
            "frame_count", "current_frame", "fps", "recording_state", "stream_active", "pending_media_import",
            "selected_track_item", "action_cv_recording_dir", "last_output_path", "recording_strategy",
            "export_settings", "project_timeline_state")}
        if spec.kind in {CAPTURE_CREATE_ACTION_CV_CONSUMER_REQUEST_ACTION,
                         CAPTURE_IMPORT_ACTION_CV_PROJECT_GRAPH_ACTION}:
            action_cv = _action_cv_request_payload(binding, controller)
            target["action_cv"] = action_cv
            if spec.kind == CAPTURE_IMPORT_ACTION_CV_PROJECT_GRAPH_ACTION and action_cv.get("recording_dir"):
                from screen_selector.selector.application.element_commands import ElementCommandService
                canvas = getattr(self.host_main_window, "canvas_controller", None)
                if canvas is None:
                    raise ValueError("agent.capture.context_missing")
                try:
                    target["canvas"] = (id(canvas), ElementCommandService(canvas).capture_turn_revision().digest)
                except (AttributeError, ValueError, RuntimeError) as exc:
                    raise ValueError("agent.capture.context_missing") from exc
                layout = ActionCvArtifactLayout.for_recording(str(action_cv["recording_dir"]))
                target["review_revision"] = current_review_revision(layout)
                target["export_digests"] = {
                    name: file_sha256(layout.exports_dir / name) if (layout.exports_dir / name).is_file() else None
                    for name in ("export_manifest.json", "project_graph_patch.json")}
        return (id(binding), json.dumps([observation.get("revision"), target, selection],
                                       sort_keys=True, ensure_ascii=False, allow_nan=False))

    def discard_preview_token(self, token):
        self._previews.discard(token)
        self._preview_targets.pop(token, None)

    def _preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        binding, controller, error = self._binding_or_error(spec)
        if error is not None:
            return error
        assert binding is not None
        assert controller is not None
        if spec.kind in {"capture.append_image_files", "capture.seek_frame", "capture.inspect_clip_groups", "capture.remove_clips",
                         "capture.reorder_clips", "capture.set_clip_groups", "capture.activate_clip_group",
                         "capture.remove_frames", "capture.edit_clip_text"}:
            return self._timeline_command(binding, controller, request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == "capture.read_frame":
            return self._read_frame(binding, request, spec, status=ActionStatus.PREVIEW)
        if spec.kind in {"capture.export_status", "capture.cancel_export"}:
            return self._export_operation(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind in {"capture.action_cv_status", "capture.cancel_action_cv"}:
            return self._action_cv_operation(request, spec, status=ActionStatus.PREVIEW)
        if spec.kind == CAPTURE_EXPLAIN_STATE_ACTION:
            return self._explain_state(binding, controller, spec, status=ActionStatus.PREVIEW)
        if spec.kind == CAPTURE_EXPLAIN_SOURCE_ERROR_ACTION:
            return self._explain_source_error(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_EXPLAIN_EXPORT_OPTIONS_ACTION:
            return self._explain_export_options(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_SUMMARIZE_TIMELINE_SELECTION_ACTION:
            return self._summarize_timeline_selection(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_EXPLAIN_FRAME_STATISTICS_ACTION:
            return self._explain_frame_statistics(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_EXPLAIN_AUTOMATION_CONTEXT_ACTION:
            return self._explain_automation_context(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_EXPLAIN_ACTION_CV_ARTIFACTS_ACTION:
            return self._explain_action_cv_artifacts(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_EXPLAIN_ACTION_CV_REVIEW_STATE_ACTION:
            return self._explain_action_cv_review_state(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_EXPLAIN_ACTION_CV_LLM_ARTIFACTS_ACTION:
            return self._explain_action_cv_llm_artifacts(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_OPEN_PREVIEW_ACTION:
            return self._open_preview(binding, controller, spec, status=ActionStatus.PREVIEW)
        if spec.kind == CAPTURE_OPEN_SOURCE_MANAGER_ACTION:
            return self._open_source_manager(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_OPEN_AUTOMATION_CONTEXT_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
                target_key="automation_context",
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_ARTIFACTS_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
                target_key="action_cv",
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_EXPORTS_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
                target_key="action_cv_exports",
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_DIAGNOSTICS_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
                target_key="action_cv_diagnostics",
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_LLM_REQUESTS_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
                target_key="action_cv_llm_requests",
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_LLM_RESPONSES_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
                target_key="action_cv_llm_responses",
            )
        if spec.kind == CAPTURE_SEND_FRAMES_TO_CV_ACTION:
            return self._send_frames_to_cv(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_REPAIR_SOURCE_ACTION:
            return self._repair_source(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_EXPORT_REPRO_BUNDLE_ACTION:
            return self._export_repro_bundle(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_OPEN_EXPORT_FOLDER_ACTION:
            return self._open_export_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_OPEN_CAPTURE_SETTINGS_ACTION:
            return self._open_capture_settings(
                binding,
                controller,
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_REVIEW_ACTION:
            return self._open_action_cv_review(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_LLM_SETTINGS_ACTION:
            return self._open_action_cv_llm_settings(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_EXPORT_FRAMES_PNG_ACTION:
            return self._export_frames_png(
                binding,
                controller,
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_CLEAR_FRAMES_ACTION:
            return self._clear_frames(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_SET_FPS_ACTION:
            return self._set_fps(
                binding,
                controller,
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_SELECT_SOURCE_DRAFT_ACTION:
            return self._select_source_draft(
                binding,
                controller,
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_CREATE_TIMELINE_SELECTION_ACTION:
            return self._create_timeline_selection(
                binding,
                controller,
                request,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind in {
            CAPTURE_EDIT_TIMELINE_SELECTION_ACTION,
            CAPTURE_REMOVE_TIMELINE_SELECTION_ACTION,
            CAPTURE_FOCUS_TIMELINE_SELECTION_ACTION,
        }:
            return self._mutate_timeline_selection(
                binding, controller, request, spec, status=ActionStatus.PREVIEW
            )
        if spec.kind == CAPTURE_CREATE_ACTION_CV_CONSUMER_REQUEST_ACTION:
            return self._create_action_cv_consumer_request(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        if spec.kind == CAPTURE_IMPORT_ACTION_CV_PROJECT_GRAPH_ACTION:
            return self._import_action_cv_project_graph(
                binding,
                controller,
                spec,
                status=ActionStatus.PREVIEW,
            )
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.risk_level is not ActionRiskLevel.READ_ONLY and not request.preview_token:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.capture.preview_required", message=QCoreApplication.translate(
                    "CaptureAgentAdapter", "Сначала подготовьте и подтвердите действие захвата."))
        if request.preview_token:
            target = self._preview_targets.pop(request.preview_token, None)
            try:
                self._previews.consume(request)
                if target is None or target != self._preview_fingerprint(request, spec):
                    raise ValueError("agent.capture.preview_stale")
            except (ValueError, RuntimeError, OSError, AttributeError) as exc:
                return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                    code="agent.capture.preview_stale", message=str(exc))
        return self._apply(request, spec)

    def _apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        binding, controller, error = self._binding_or_error(spec)
        if error is not None:
            return error
        assert binding is not None
        assert controller is not None
        if spec.kind in {"capture.append_image_files", "capture.seek_frame", "capture.inspect_clip_groups", "capture.remove_clips",
                         "capture.reorder_clips", "capture.set_clip_groups", "capture.activate_clip_group",
                         "capture.remove_frames", "capture.edit_clip_text"}:
            return self._timeline_command(binding, controller, request, spec, status=ActionStatus.APPLIED)
        if spec.kind == "capture.read_frame":
            return self._read_frame(binding, request, spec, status=ActionStatus.APPLIED)
        if spec.kind in {"capture.export_status", "capture.cancel_export"}:
            return self._export_operation(request, spec, status=ActionStatus.APPLIED)
        if spec.kind in {"capture.action_cv_status", "capture.cancel_action_cv"}:
            return self._action_cv_operation(request, spec, status=ActionStatus.APPLIED)
        if spec.kind == CAPTURE_EXPLAIN_STATE_ACTION:
            return self._explain_state(binding, controller, spec, status=ActionStatus.APPLIED)
        if spec.kind == CAPTURE_EXPLAIN_SOURCE_ERROR_ACTION:
            return self._explain_source_error(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_EXPLAIN_EXPORT_OPTIONS_ACTION:
            return self._explain_export_options(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_SUMMARIZE_TIMELINE_SELECTION_ACTION:
            return self._summarize_timeline_selection(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_EXPLAIN_FRAME_STATISTICS_ACTION:
            return self._explain_frame_statistics(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_EXPLAIN_AUTOMATION_CONTEXT_ACTION:
            return self._explain_automation_context(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_EXPLAIN_ACTION_CV_ARTIFACTS_ACTION:
            return self._explain_action_cv_artifacts(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_EXPLAIN_ACTION_CV_REVIEW_STATE_ACTION:
            return self._explain_action_cv_review_state(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_EXPLAIN_ACTION_CV_LLM_ARTIFACTS_ACTION:
            return self._explain_action_cv_llm_artifacts(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_OPEN_PREVIEW_ACTION:
            return self._open_preview(binding, controller, spec, status=ActionStatus.APPLIED)
        if spec.kind == CAPTURE_OPEN_SOURCE_MANAGER_ACTION:
            return self._open_source_manager(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_OPEN_AUTOMATION_CONTEXT_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
                target_key="automation_context",
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_ARTIFACTS_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
                target_key="action_cv",
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_EXPORTS_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
                target_key="action_cv_exports",
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_DIAGNOSTICS_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
                target_key="action_cv_diagnostics",
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_LLM_REQUESTS_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
                target_key="action_cv_llm_requests",
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_LLM_RESPONSES_FOLDER_ACTION:
            return self._open_recording_artifact_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
                target_key="action_cv_llm_responses",
            )
        if spec.kind == CAPTURE_SEND_FRAMES_TO_CV_ACTION:
            return self._send_frames_to_cv(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_REPAIR_SOURCE_ACTION:
            return self._repair_source(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_EXPORT_REPRO_BUNDLE_ACTION:
            return self._export_repro_bundle(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_OPEN_EXPORT_FOLDER_ACTION:
            return self._open_export_folder(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_OPEN_CAPTURE_SETTINGS_ACTION:
            return self._open_capture_settings(
                binding,
                controller,
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_REVIEW_ACTION:
            return self._open_action_cv_review(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_OPEN_ACTION_CV_LLM_SETTINGS_ACTION:
            return self._open_action_cv_llm_settings(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_EXPORT_FRAMES_PNG_ACTION:
            return self._export_frames_png(
                binding,
                controller,
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_CLEAR_FRAMES_ACTION:
            return self._clear_frames(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_SET_FPS_ACTION:
            return self._set_fps(
                binding,
                controller,
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_SELECT_SOURCE_DRAFT_ACTION:
            return self._select_source_draft(
                binding,
                controller,
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_CREATE_TIMELINE_SELECTION_ACTION:
            return self._create_timeline_selection(
                binding,
                controller,
                request,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind in {
            CAPTURE_EDIT_TIMELINE_SELECTION_ACTION,
            CAPTURE_REMOVE_TIMELINE_SELECTION_ACTION,
            CAPTURE_FOCUS_TIMELINE_SELECTION_ACTION,
        }:
            return self._mutate_timeline_selection(
                binding, controller, request, spec, status=ActionStatus.APPLIED
            )
        if spec.kind == CAPTURE_CREATE_ACTION_CV_CONSUMER_REQUEST_ACTION:
            return self._create_action_cv_consumer_request(
                binding,
                controller,
                spec,
                status=ActionStatus.APPLIED,
            )
        if spec.kind == CAPTURE_IMPORT_ACTION_CV_PROJECT_GRAPH_ACTION:
            return self._import_action_cv_project_graph(
                binding,
                controller,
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
        kind = str(revert_token.get("kind") or CAPTURE_EXPORT_FRAMES_PNG_ACTION)
        if kind == CAPTURE_SET_FPS_ACTION:
            return self._revert_set_fps(revert_token)
        if kind == CAPTURE_SELECT_SOURCE_DRAFT_ACTION:
            return self._revert_select_source_draft(revert_token)
        if kind in {
            CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            CAPTURE_EDIT_TIMELINE_SELECTION_ACTION,
            CAPTURE_REMOVE_TIMELINE_SELECTION_ACTION,
            CAPTURE_FOCUS_TIMELINE_SELECTION_ACTION,
        }:
            return self._revert_timeline_selection(revert_token)
        return ActionResult.unsupported_action(
            kind=kind,
            competence=self.competence,
            adapter_key=self.key,
        )

    def _binding_or_error(
        self,
        spec: ActionSpec,
    ) -> tuple[Any | None, Any | None, ActionResult | None]:
        binding = self.capture_widget
        if binding is None:
            logger.error("agent.capture.widget_missing")
            return None, None, ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.widget_missing",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Виджет захвата не подключён к агенту.",
                ),
                details={"adapter_key": self.key},
            )
        controller = getattr(binding, "controller", None) or binding
        return binding, controller, None

    def _explain_state(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        payload, _, observation = read_capture_observation(
            binding, state_reader=lambda: _capture_state_payload(binding, controller),
            selection_reader=lambda: _timeline_selection_summary(binding, controller),
        )
        message = _state_message(payload)
        return _status_payload_result(
            spec,
            status=status,
            message=message,
            payload={
                "adapter_key": self.key,
                "capture_state": payload,
                "capture_observation": observation,
                "context_chips": _state_context_chips(payload),
            },
        )

    def _explain_export_options(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        capture_state = _capture_state_payload(binding, controller)
        selection = _timeline_selection_summary(binding, controller)
        payload = {
            "adapter_key": self.key,
            "capture_state": capture_state,
            "selection_summary": selection,
            "export_settings": dict(capture_state.get("export_settings") or {}),
        }
        if capture_state.get("frame_count", 0) > 0:
            message = (
                QCoreApplication.translate(
                    "AgentMessages",
                    "Экспорт кадров доступен: {frame_count} frames, storage={storage_mode}.",
                ).format(
                    frame_count=capture_state.get('frame_count', 0),
                    storage_mode=capture_state.get('storage_mode') or 'unknown',
                )
            )
        else:
            message = QCoreApplication.translate(
                "AgentMessages",
                "Экспорт кадров пока недоступен: таймлайн пуст.",
            )
        return _status_payload_result(spec, status=status, message=message, payload=payload)

    def _explain_source_error(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        state = _capture_state_payload(binding, controller)
        source_error = _source_error_payload(binding, controller)
        message = str(source_error.get("summary") or "").strip()
        if not message:
            message = QCoreApplication.translate(
                "AgentMessages",
                "Источник capture не сообщает активных ошибок.",
            )
        return _status_payload_result(
            spec,
            status=status,
            message=message,
            payload={
                "adapter_key": self.key,
                "capture_state": state,
                "source_error": source_error,
            },
        )

    def _summarize_timeline_selection(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        _, selection, observation = read_capture_observation(
            binding, state_reader=lambda: _capture_state_payload(binding, controller),
            selection_reader=lambda: _timeline_selection_summary(binding, controller),
        )
        return _status_payload_result(
            spec,
            status=status,
            message=_selection_message(selection),
            payload={
                "adapter_key": self.key,
                "selection_summary": selection,
                "capture_observation": observation,
            },
        )

    def _explain_frame_statistics(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        capture_state = _capture_state_payload(binding, controller)
        stats = dict(capture_state.get("statistics") or {})
        message = (
            QCoreApplication.translate(
                "AgentMessages",
                "Статистика capture: frames={frame_count}, current={current_frame}, "
                "fps={fps}.",
            ).format(
                frame_count=capture_state.get('frame_count', 0),
                current_frame=capture_state.get('current_frame', 0),
                fps=capture_state.get('fps', 0),
            )
        )
        return _status_payload_result(
            spec,
            status=status,
            message=message,
            payload={
                "adapter_key": self.key,
                "statistics": stats,
                "capture_state": capture_state,
            },
        )

    def _explain_automation_context(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del binding
        state = _capture_state_payload(self.capture_widget, controller)
        payload = automation_context_payload(_recording_dir_for_controller(controller))
        if not bool(payload.get("available")):
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=str(
                    payload.get("error_code")
                    or "agent.capture.automation_context_unavailable"
                ),
                message=str(
                    payload.get("message")
                    or QCoreApplication.translate(
                        "AgentMessages",
                        "Automation context capture недоступен.",
                    )
                ),
                details={"adapter_key": self.key, "automation_context": payload},
            )
        return _status_payload_result(
            spec,
            status=status,
            message=str(
                payload.get("message")
                or QCoreApplication.translate(
                    "AgentMessages",
                    "Automation context capture готов для просмотра.",
                )
            ),
            payload={
                "adapter_key": self.key,
                "capture_state": state,
                "automation_context": payload,
                "context_summary": {
                    "path": str(payload.get("path") or ""),
                    "step_count": int(payload.get("step_count") or 0),
                    "event_count": int(payload.get("event_count") or 0),
                },
            },
        )

    def _explain_action_cv_artifacts(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del binding
        state = _capture_state_payload(self.capture_widget, controller)
        payload = action_cv_artifacts_payload(_recording_dir_for_controller(controller))
        if not bool(payload.get("available")):
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=str(
                    payload.get("error_code")
                    or "agent.capture.action_cv_artifacts_unavailable"
                ),
                message=str(
                    payload.get("message")
                    or QCoreApplication.translate(
                        "AgentMessages",
                        "Action CV artifacts недоступны.",
                    )
                ),
                details={"adapter_key": self.key, "action_cv_artifacts": payload},
            )
        return _status_payload_result(
            spec,
            status=status,
            message=str(
                payload.get("message")
                or QCoreApplication.translate(
                    "AgentMessages",
                    "Action CV artifacts capture готовы для просмотра.",
                )
            ),
            payload={
                "adapter_key": self.key,
                "capture_state": state,
                "action_cv_artifacts": payload,
                "context_summary": {
                    "path": str(payload.get("path") or ""),
                    "review_dir_present": bool(payload.get("review_dir_present")),
                    "exports_dir_present": bool(payload.get("exports_dir_present")),
                    "diagnostics_dir_present": bool(
                        payload.get("diagnostics_dir_present")
                    ),
                },
            },
        )

    def _explain_action_cv_review_state(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del binding
        state = _capture_state_payload(self.capture_widget, controller)
        payload = action_cv_review_state_payload(
            _recording_dir_for_controller(controller), state
        )
        if not bool(payload.get("available")):
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=str(
                    payload.get("error_code")
                    or "agent.capture.action_cv_review_state_unavailable"
                ),
                message=str(
                    payload.get("message")
                    or QCoreApplication.translate(
                        "AgentMessages",
                        "Action CV review state недоступен.",
                    )
                ),
                details={"adapter_key": self.key, "action_cv_review_state": payload},
            )
        session = payload.get("session")
        selected_action = payload.get("selected_action")
        session_summary = session if isinstance(session, Mapping) else {}
        selected_summary = selected_action if isinstance(selected_action, Mapping) else {}
        return _status_payload_result(
            spec,
            status=status,
            message=str(
                payload.get("message")
                or QCoreApplication.translate(
                    "AgentMessages",
                    "Action CV review state capture готов для просмотра.",
                )
            ),
            payload={
                "adapter_key": self.key,
                "capture_state": state,
                "action_cv_review_state": payload,
                "context_summary": {
                    "recording_dir": str(payload.get("recording_dir") or ""),
                    "session_status": str(session_summary.get("status") or ""),
                    "review_total": int(session_summary.get("review_total") or 0),
                    "accepted_total": int(session_summary.get("accepted_total") or 0),
                    "failed_total": int(session_summary.get("failed_total") or 0),
                    "exports_dir_path": str(payload.get("exports_dir_path") or ""),
                    "selected_action_id": str(
                        selected_summary.get("action_id")
                        or payload.get("selected_action_id")
                        or ""
                    ),
                    "selected_action_status": str(selected_summary.get("status") or ""),
                },
            },
        )

    def _explain_action_cv_llm_artifacts(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del binding
        state = _capture_state_payload(self.capture_widget, controller)
        payload = action_cv_llm_artifacts_payload(
            _recording_dir_for_controller(controller), state
        )
        if not bool(payload.get("available")):
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=str(
                    payload.get("error_code")
                    or "agent.capture.action_cv_llm_artifacts_unavailable"
                ),
                message=str(
                    payload.get("message")
                    or QCoreApplication.translate(
                        "AgentMessages",
                        "Action CV LLM artifacts недоступны.",
                    )
                ),
                details={"adapter_key": self.key, "action_cv_llm_artifacts": payload},
            )
        return _status_payload_result(
            spec,
            status=status,
            message=str(
                payload.get("message")
                or QCoreApplication.translate(
                    "AgentMessages",
                    "Action CV LLM artifacts готовы для просмотра.",
                )
            ),
            payload={
                "adapter_key": self.key,
                "capture_state": state,
                "action_cv_llm_artifacts": payload,
                "context_summary": {
                    "recording_dir": str(payload.get("recording_dir") or ""),
                    "request_count": int(payload.get("request_count") or 0),
                    "response_count": int(payload.get("response_count") or 0),
                    "queue_item_count": int(payload.get("queue_item_count") or 0),
                    "queue_status_counts": dict(
                        payload.get("queue_status_counts") or {}
                    ),
                    "diagnostics_file_count": int(
                        payload.get("diagnostics_file_count") or 0
                    ),
                    "selected_action_id": str(
                        payload.get("selected_action_id") or ""
                    ),
                    "selected_action_queue_status": str(
                        payload.get("selected_action_queue_status") or ""
                    ),
                },
            },
        )

    def _open_preview(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        opener = _preview_window_opener(controller)
        if opener is None:
            logger.error("agent.capture.preview_unavailable")
            return _failed(
                spec,
                "agent.capture.preview_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось найти публичный путь открытия preview окна capture.",
                ),
            )
        payload = {"adapter_key": self.key, "target": "preview_window"}
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Откроется окно preview захвата.",
                ),
                preview_payload=payload,
            )
        try:
            opener()
        except Exception as exc:
            logger.exception("agent.capture.preview_open_failed")
            return _failed(
                spec,
                "agent.capture.preview_open_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось открыть preview окна capture: {exc}",
                ).format(exc=exc),
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "Окно preview захвата открыто."),
            output_payload=payload,
        )

    def _open_source_manager(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        state = _capture_state_payload(binding, controller)
        source_type = str(state.get("source_type") or "").strip()
        supported_source_types = ("media_files", "video_file", "image_sequence")
        if source_type not in supported_source_types:
            logger.error(
                "agent.capture.source_manager_unavailable_for_source_type source_type=%s",
                source_type,
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.source_manager_unavailable_for_source_type",
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Менеджер источников capture доступен только для media_files, "
                        "video_file и image_sequence. Сейчас выбран "
                        "source_type={source_type}.",
                    ).format(source_type=source_type or 'unknown')
                ),
                details={
                    "adapter_key": self.key,
                    "source_type": source_type,
                    "supported_source_types": list(supported_source_types),
                },
            )
        opener = getattr(binding, "open_source_manager", None)
        if not callable(opener):
            opener = getattr(controller, "open_source_manager", None)
        if not callable(opener):
            logger.error("agent.capture.source_manager_api_unavailable")
            return _failed(
                spec,
                "agent.capture.source_manager_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture widget не предоставляет публичный open_source_manager().",
                ),
                {
                    "source_type": source_type,
                    "supported_source_types": list(supported_source_types),
                },
            )
        payload = {
            "adapter_key": self.key,
            "capture_state": state,
            "context_summary": {
                "source_type": source_type,
                "supported_source_types": list(supported_source_types),
            },
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Откроется менеджер источников capture.",
                ),
                preview_payload=payload,
            )
        try:
            selection_changed = bool(opener())
        except Exception as exc:
            logger.exception("agent.capture.source_manager_open_failed")
            return _failed(
                spec,
                "agent.capture.source_manager_open_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось открыть менеджер источников capture: {exc}",
                ).format(exc=exc),
                {"source_type": source_type},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(
                QCoreApplication.translate("AgentMessages", "Менеджер источников capture открыт.")
                if selection_changed
                else QCoreApplication.translate(
                    "AgentMessages",
                    "Менеджер источников capture закрыт без изменения выбора.",
                )
            ),
            output_payload={
                **payload,
                "selection_changed": selection_changed,
            },
        )

    def _send_frames_to_cv(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        state = _capture_state_payload(binding, controller)
        selection = _timeline_selection_summary(binding, controller)
        handoff = _cv_handoff_payload(state, selection)
        if not bool(handoff.get("available")):
            code = str(handoff.get("error_code") or "agent.capture.cv_handoff_unavailable")
            message = str(handoff.get("message") or QCoreApplication.translate(
                "AgentMessages",
                "Capture CV handoff недоступен.",
            )).strip()
            logger.error("%s", code)
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=code,
                message=message,
                details={
                    "adapter_key": self.key,
                    "capture_state": state,
                    "selection_summary": selection,
                    "cv_handoff": handoff,
                },
            )
        payload = {
            "adapter_key": self.key,
            "capture_state": state,
            "selection_summary": selection,
            "cv_handoff": handoff,
            "context_summary": {
                "focus_frame": int(handoff.get("focus_frame") or 0),
                "focus_reason": str(handoff.get("focus_reason") or ""),
                "selection_count": int(selection.get("selection_count") or 0),
                "selection_frame_count": int(selection.get("selected_frame_count") or 0),
                "current_frame": int(state.get("current_frame") or 0),
            },
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=str(handoff.get("message") or QCoreApplication.translate(
                    "AgentMessages",
                    "Кадр capture будет передан в CV.",
                )),
                preview_payload=payload,
                requires_confirmation=True,
            )
        main_window = self.host_main_window
        if main_window is None:
            logger.error("agent.capture.main_window_missing")
            return _failed(
                spec,
                "agent.capture.main_window_missing",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture agent не получил selector main window binding.",
                ),
            )
        bridge = getattr(main_window, "capture_bridge", None)
        if bridge is None:
            logger.error("agent.capture.capture_bridge_missing")
            return _failed(
                spec,
                "agent.capture.capture_bridge_missing",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Selector capture bridge недоступен для handoff в CV.",
                ),
            )
        opener = getattr(bridge, "open_frame_in_cv", None)
        if not callable(opener):
            logger.error("agent.capture.cv_handoff_api_unavailable")
            return _failed(
                spec,
                "agent.capture.cv_handoff_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture bridge не предоставляет публичный open_frame_in_cv().",
                ),
            )
        focus_frame = int(handoff.get("focus_frame") or 0)
        try:
            opened = bool(opener(focus_frame))
        except Exception as exc:
            logger.exception("agent.capture.cv_handoff_failed")
            return _failed(
                spec,
                "agent.capture.cv_handoff_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось передать кадр capture в CV: {exc}",
                ).format(exc=exc),
                {"focus_frame": focus_frame},
            )
        if not opened:
            logger.error("agent.capture.cv_handoff_failed frame=%s", focus_frame)
            return _failed(
                spec,
                "agent.capture.cv_handoff_failed",
                QCoreApplication.translate("AgentMessages", "Capture bridge не открыл CV handoff."),
                {"focus_frame": focus_frame},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "Кадр capture передан в CV."),
            output_payload=payload,
        )

    def _repair_source(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        state = _capture_state_payload(binding, controller)
        repair = _source_repair_payload(state)
        if not bool(repair.get("available")):
            code = str(repair.get("error_code") or "agent.capture.source_repair_unavailable")
            message = str(repair.get("message") or QCoreApplication.translate(
                "AgentMessages",
                "Repair source сейчас недоступен.",
            )).strip()
            logger.error("%s", code)
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=code,
                message=message,
                details={
                    "adapter_key": self.key,
                    "capture_state": state,
                    "repair": repair,
                },
            )
        payload = {
            "adapter_key": self.key,
            "capture_state": state,
            "source_repair": repair,
            "context_summary": {
                "source_type": str(state.get("source_type") or ""),
                "strategy": str(repair.get("strategy") or ""),
                "source_label": str(repair.get("source_label") or ""),
                "current_frame": int(state.get("current_frame") or 0),
            },
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=str(repair.get("message") or QCoreApplication.translate(
                    "AgentMessages",
                    "Источник capture будет переподключен.",
                )),
                preview_payload=payload,
                requires_confirmation=True,
            )
        strategy = str(repair.get("strategy") or "").strip()
        try:
            if strategy == "restart_live_source":
                stop_live = getattr(binding, "stop_live_source", None)
                if not callable(stop_live):
                    stop_live = getattr(controller, "stop_live_source", None)
                start_live = getattr(binding, "start_live_source", None)
                if not callable(start_live):
                    start_live = getattr(controller, "start_live_source", None)
                if not callable(stop_live) or not callable(start_live):
                    logger.error("agent.capture.source_repair_live_api_unavailable")
                    return _failed(
                        spec,
                        "agent.capture.source_repair_live_api_unavailable",
                        QCoreApplication.translate(
                            "AgentMessages",
                            "Capture binding не предоставляет stop/start live source API.",
                        ),
                        {"strategy": strategy},
                    )
                stop_live()
                repaired = bool(start_live())
                payload["request_accepted"] = repaired
                payload["completion_qualified"] = False
            elif strategy == "reopen_media_sources":
                importer = getattr(binding, "import_media_sources", None)
                if not callable(importer):
                    importer = getattr(controller, "import_media_sources", None)
                if not callable(importer):
                    logger.error("agent.capture.source_repair_media_api_unavailable")
                    return _failed(
                        spec,
                        "agent.capture.source_repair_media_api_unavailable",
                        QCoreApplication.translate(
                            "AgentMessages",
                            "Capture binding не предоставляет import_media_sources().",
                        ),
                        {"strategy": strategy},
                    )
                repaired = bool(
                    importer(
                        repair.get("source_payload"),
                        append=False,
                        focus_frame_index=int(state.get("current_frame") or 0),
                    )
                )
            else:
                logger.error("agent.capture.source_repair_strategy_unknown strategy=%s", strategy)
                return _failed(
                    spec,
                    "agent.capture.source_repair_strategy_unknown",
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Неизвестная стратегия repair source: {strategy}.",
                    ).format(strategy=strategy or 'unknown'),
                    {"strategy": strategy},
                )
        except Exception as exc:
            logger.exception("agent.capture.source_repair_failed")
            return _failed(
                spec,
                "agent.capture.source_repair_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось переподключить source capture: {exc}",
                ).format(exc=exc),
                {"strategy": strategy},
            )
        if not repaired:
            logger.error("agent.capture.source_repair_failed strategy=%s", strategy)
            return _failed(
                spec,
                "agent.capture.source_repair_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture source repair не завершился успешно.",
                ),
                {"strategy": strategy},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=(QCoreApplication.translate(
                "AgentMessages",
                "Запрос переподключения live-источника принят; готовность подтверждается "
                "отдельно.",
            )
                     if strategy == "restart_live_source" else QCoreApplication.translate(
                         "AgentMessages",
                         "Источник capture переподключен.",
                     )),
            output_payload=payload,
        )

    def _export_repro_bundle(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        state = _capture_state_payload(binding, controller)
        recording_dir = _recording_dir_for_controller(controller)
        bundle = repro_bundle_payload(recording_dir, state)
        if not bool(bundle.get("available")):
            code = str(bundle.get("error_code") or "agent.capture.repro_bundle_unavailable")
            message = str(bundle.get("message") or QCoreApplication.translate(
                "AgentMessages",
                "Capture repro bundle недоступен.",
            )).strip()
            logger.error("%s", code)
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=code,
                message=message,
                details={
                    "adapter_key": self.key,
                    "capture_state": state,
                    "repro_bundle": bundle,
                },
            )
        payload = {
            "adapter_key": self.key,
            "capture_state": state,
            "repro_bundle": bundle,
            "context_summary": {
                "recording_dir": str(bundle.get("recording_dir") or ""),
                "artifact_count": int(bundle.get("artifact_count") or 0),
                "action_cv_present": bool(bundle.get("action_cv_present")),
                "automation_context_present": bool(bundle.get("automation_context_present")),
            },
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=str(bundle.get("message") or QCoreApplication.translate(
                    "AgentMessages",
                    "Будет подготовлен локальный repro bundle capture.",
                )),
                preview_payload=payload,
                requires_confirmation=True,
            )
        assert recording_dir is not None
        try:
            created = materialize_repro_bundle(
                recording_dir=recording_dir,
                bundle_payload=bundle,
                capture_state=state,
            )
        except Exception as exc:
            logger.exception("agent.capture.repro_bundle_export_failed")
            return _failed(
                spec,
                "agent.capture.repro_bundle_export_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось подготовить capture repro bundle: {exc}",
                ).format(exc=exc),
                {"recording_dir": str(recording_dir)},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Локальный capture repro bundle подготовлен.",
            ),
            output_payload={
                **payload,
                "bundle_dir": str(created["bundle_dir"]),
                "created_paths": list(created["created_paths"]),
            },
        )

    def _open_export_folder(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del binding
        target_path = _last_output_path(controller)
        if not target_path:
            logger.error("agent.capture.output_path_missing")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.output_path_missing",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Папка экспорта еще не определена. Сначала выполните экспорт кадров.",
                ),
                details={"adapter_key": self.key},
            )
        payload = {"adapter_key": self.key, "path": target_path}
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Откроется папка capture-экспорта: {target_path}",
                ).format(target_path=target_path),
                preview_payload=payload,
            )
        opened = bool(QDesktopServices.openUrl(QUrl.fromLocalFile(target_path)))
        if not opened:
            logger.error("agent.capture.open_export_folder_failed path=%s", target_path)
            return _failed(
                spec,
                "agent.capture.open_export_folder_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось открыть папку capture-экспорта.",
                ),
                {"path": target_path},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "Папка capture-экспорта открыта."),
            output_payload=payload,
        )

    def _open_recording_artifact_folder(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
        target_key: str,
    ) -> ActionResult:
        del binding
        if target_key == "automation_context":
            payload = automation_context_payload(_recording_dir_for_controller(controller))
            target_path = str(payload.get("path") or "").strip()
            label = "automation_context"
            unavailable_code = "agent.capture.automation_context_unavailable"
        elif target_key == "action_cv_exports":
            payload = action_cv_exports_folder_payload(
                _recording_dir_for_controller(controller)
            )
            target_path = str(payload.get("path") or "").strip()
            label = "action_cv_exports"
            unavailable_code = "agent.capture.action_cv_exports_folder_unavailable"
        elif target_key == "action_cv_diagnostics":
            payload = action_cv_artifact_subfolder_payload(
                _recording_dir_for_controller(controller),
                target_key=target_key,
            )
            target_path = str(payload.get("path") or "").strip()
            label = "action_cv_diagnostics"
            unavailable_code = "agent.capture.action_cv_diagnostics_folder_unavailable"
        elif target_key == "action_cv_llm_requests":
            payload = action_cv_artifact_subfolder_payload(
                _recording_dir_for_controller(controller),
                target_key=target_key,
            )
            target_path = str(payload.get("path") or "").strip()
            label = "action_cv_llm_requests"
            unavailable_code = "agent.capture.action_cv_llm_requests_folder_unavailable"
        elif target_key == "action_cv_llm_responses":
            payload = action_cv_artifact_subfolder_payload(
                _recording_dir_for_controller(controller),
                target_key=target_key,
            )
            target_path = str(payload.get("path") or "").strip()
            label = "action_cv_llm_responses"
            unavailable_code = "agent.capture.action_cv_llm_responses_folder_unavailable"
        else:
            payload = action_cv_artifacts_payload(_recording_dir_for_controller(controller))
            target_path = str(payload.get("path") or "").strip()
            label = "action_cv"
            unavailable_code = "agent.capture.action_cv_artifacts_unavailable"
        if not bool(payload.get("available")) or not target_path:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=str(payload.get("error_code") or unavailable_code),
                message=str(
                    payload.get("message")
                    or QCoreApplication.translate(
                        "AgentMessages",
                        "Папка {label} недоступна.",
                    ).format(label=label)
                ),
                details={"adapter_key": self.key, "artifact_folder": payload},
            )
        result_payload = {"adapter_key": self.key, "path": target_path, "target": label}
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Откроется папка {label}: {target_path}",
                ).format(label=label, target_path=target_path),
                preview_payload=result_payload,
            )
        opened = bool(QDesktopServices.openUrl(QUrl.fromLocalFile(target_path)))
        if not opened:
            logger.error("agent.capture.open_artifact_folder_failed target=%s path=%s", label, target_path)
            return _failed(
                spec,
                "agent.capture.open_artifact_folder_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось открыть папку {label}.",
                ).format(label=label),
                {"target": label, "path": target_path},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Папка {label} открыта.",
            ).format(label=label),
            output_payload=result_payload,
        )

    def _open_capture_settings(
        self,
        binding: Any,
        controller: Any,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        page = str(
            request.input_payload.get("page")
            or request.input_payload.get("initial_page")
            or ""
        ).strip()
        opener = getattr(binding, "show_advanced_settings", None)
        if not callable(opener):
            opener = getattr(controller, "show_advanced_settings", None)
        if not callable(opener):
            logger.error("agent.capture.settings_open_unavailable")
            return _failed(
                spec,
                "agent.capture.settings_open_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture settings window недоступно через current binding.",
                ),
            )
        payload = {"adapter_key": self.key, "page": page or "default"}
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Откроются расширенные настройки capture.",
                    )
                    if not page
                    else QCoreApplication.translate(
                        "AgentMessages",
                        "Откроются расширенные настройки capture: page={page}.",
                    ).format(page=page)
                ),
                preview_payload=payload,
            )
        try:
            opener(initial_page=page)
        except Exception as exc:
            logger.exception("agent.capture.settings_open_failed")
            return _failed(
                spec,
                "agent.capture.settings_open_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось открыть настройки capture: {exc}",
                ).format(exc=exc),
                {"page": page},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "Настройки capture открыты."),
            output_payload=payload,
        )

    def _create_action_cv_consumer_request(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        state = _capture_state_payload(binding, controller)
        action_cv = _action_cv_request_payload(binding, controller)
        if not bool(action_cv.get("available")):
            code = str(
                action_cv.get("error_code")
                or "agent.capture.action_cv_unavailable"
            )
            message = str(
                action_cv.get("message")
                or QCoreApplication.translate("AgentMessages", "Action CV rerun сейчас недоступен.")
            ).strip()
            logger.error("%s", code)
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=code,
                message=message,
                details={
                    "adapter_key": self.key,
                    "action_cv": action_cv,
                },
            )
        payload = {
            "adapter_key": self.key,
            "capture_state": state,
            "action_cv": action_cv,
            "context_summary": {
                "recording_dir": str(action_cv.get("recording_dir") or ""),
                "source_type": str(state.get("source_type") or ""),
                "recording_strategy": str(state.get("recording_strategy") or ""),
                "delegate_labeling_llm": bool(
                    action_cv.get("settings", {}).get("delegate_labeling_llm", False)
                ),
                "auto_run_on_recording_stop": bool(
                    action_cv.get("settings", {}).get("auto_run_on_recording_stop", False)
                ),
            },
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Будет запущен полный rerun Action CV consumer для {recording_dir}.",
                    ).format(recording_dir=action_cv.get('recording_dir'))
                ),
                preview_payload=payload,
                requires_confirmation=True,
            )
        runner = getattr(controller, "start_action_cv_consumer_operation", None)
        owner = getattr(controller, "action_cv_consumer_controller", None)
        if not callable(runner):
            logger.error("agent.capture.action_cv_retry_api_unavailable")
            return _failed(
                spec,
                "agent.capture.action_cv_retry_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture controller не предоставляет "
                    "start_action_cv_consumer_operation().",
                ),
                {"action_cv": action_cv},
            )
        try:
            operation = runner(str(action_cv.get("recording_dir") or ""))
        except Exception as exc:
            logger.exception("agent.capture.action_cv_retry_failed")
            return _failed(
                spec,
                "agent.capture.action_cv_retry_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось запустить Action CV consumer: {exc}",
                ).format(exc=exc),
                {"action_cv": action_cv},
            )
        if not isinstance(operation, dict) or not operation.get("job_id") or owner is None:
            logger.error("agent.capture.action_cv_retry_failed")
            return _failed(
                spec,
                "agent.capture.action_cv_retry_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture widget не запустил Action CV consumer.",
                ),
                {"action_cv": action_cv},
            )
        self._owned_action_cv[str(operation["job_id"])] = owner
        for identity in tuple(self._owned_action_cv):
            if len(self._owned_action_cv) <= 64:
                break
            try:
                terminal = self._owned_action_cv[identity].operation_status(identity).get("terminal")
            except (ValueError, RuntimeError):
                terminal = True
            if terminal:
                del self._owned_action_cv[identity]
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "CaptureAgentAdapter", "Запрос на повторный запуск Action CV принят. Результат доступен по идентификатору задания."),
            output_payload={**payload, **operation},
        )

    def _open_action_cv_review(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del controller
        state = _capture_state_payload(binding, binding.controller)
        action_cv = _action_cv_request_payload(binding, binding.controller)
        review_payload = _action_cv_review_payload(state, action_cv)
        if not bool(review_payload.get("available")):
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=str(
                    review_payload.get("error_code")
                    or "agent.capture.action_cv_review_unavailable"
                ),
                message=str(
                    review_payload.get("message")
                    or QCoreApplication.translate("AgentMessages", "Action CV review недоступен.")
                ),
                details={
                    "adapter_key": self.key,
                    "action_cv_review": review_payload,
                },
            )
        payload = {
            "adapter_key": self.key,
            "action_cv_review": review_payload,
            "context_summary": {
                "recording_dir": str(review_payload.get("recording_dir") or ""),
                "action_id": str(review_payload.get("action_id") or ""),
            },
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Откроется Action CV review panel.",
                ),
                preview_payload=payload,
            )
        review_widget, review_dock, error = self._review_panel_or_error(spec)
        if error is not None:
            return error
        assert review_widget is not None
        recording_dir = str(review_payload.get("recording_dir") or "")
        try:
            review_widget.set_recording_dir(recording_dir)
            action_payload = review_payload.get("selected_action_payload")
            if isinstance(action_payload, Mapping) and action_payload:
                setter = getattr(review_widget, "set_action_payload", None)
                if callable(setter):
                    setter(dict(action_payload))
            if review_dock is not None:
                review_dock.setVisible(True)
                raiser = getattr(review_dock, "raise_", None)
                if callable(raiser):
                    raiser()
                activator = getattr(review_dock, "activateWindow", None)
                if callable(activator):
                    activator()
        except Exception as exc:
            logger.exception("agent.capture.action_cv_review_open_failed")
            return _failed(
                spec,
                "agent.capture.action_cv_review_open_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось открыть Action CV review panel: {exc}",
                ).format(exc=exc),
                {"action_cv_review": review_payload},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "Action CV review panel открыт."),
            output_payload=payload,
        )

    def _open_action_cv_llm_settings(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del controller
        payload = {
            "adapter_key": self.key,
            "page": _ACTION_CV_LLM_SETTINGS_PAGE,
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Откроются настройки Action CV / LLM.",
                ),
                preview_payload=payload,
            )
        opener = getattr(binding, "show_advanced_settings", None)
        if not callable(opener):
            logger.error("agent.capture.action_cv_settings_unavailable")
            return _failed(
                spec,
                "agent.capture.action_cv_settings_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture widget не предоставляет show_advanced_settings() для Action "
                    "CV.",
                ),
            )
        try:
            opener(initial_page=_ACTION_CV_LLM_SETTINGS_PAGE)
        except Exception as exc:
            logger.exception("agent.capture.action_cv_settings_open_failed")
            return _failed(
                spec,
                "agent.capture.action_cv_settings_open_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось открыть настройки Action CV: {exc}",
                ).format(exc=exc),
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "Настройки Action CV открыты."),
            output_payload=payload,
        )

    def _import_action_cv_project_graph(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        del binding
        state = _capture_state_payload(self.capture_widget, controller)
        action_cv = _action_cv_request_payload(self.capture_widget, controller)
        review_payload = _action_cv_review_payload(state, action_cv)
        if not bool(review_payload.get("available")):
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=str(
                    review_payload.get("error_code")
                    or "agent.capture.action_cv_import_unavailable"
                ),
                message=str(
                    review_payload.get("message")
                    or QCoreApplication.translate("AgentMessages", "Action CV import недоступен.")
                ),
                details={
                    "adapter_key": self.key,
                    "action_cv_review": review_payload,
                },
            )
        payload = {
            "adapter_key": self.key,
            "action_cv_review": review_payload,
            "context_summary": {
                "recording_dir": str(review_payload.get("recording_dir") or ""),
                "action_id": str(review_payload.get("action_id") or ""),
            },
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Будет импортирован Action CV project graph в canvas.",
                ),
                preview_payload=payload,
                requires_confirmation=True,
            )
        main_window = self.host_main_window
        if main_window is None:
            logger.error("agent.capture.main_window_missing")
            return _failed(
                spec,
                "agent.capture.main_window_missing",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture agent не получил selector main window binding.",
                ),
            )
        canvas_controller = getattr(main_window, "canvas_controller", None)
        if canvas_controller is None:
            logger.error("agent.capture.canvas_controller_missing")
            return _failed(
                spec,
                "agent.capture.canvas_controller_missing",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Selector canvas controller недоступен для Action CV import.",
                ),
            )
        recording_dir = str(review_payload.get("recording_dir") or "")
        try:
            result = ActionCvProjectGraphImporter.for_recording(
                recording_dir
            ).import_into_canvas_controller(canvas_controller)
        except Exception as exc:
            logger.exception("agent.capture.action_cv_import_failed")
            return _failed(
                spec,
                "agent.capture.action_cv_import_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось импортировать Action CV project graph: {exc}",
                ).format(exc=exc),
                {"recording_dir": recording_dir},
            )
        result_payload = result.to_dict()
        review_widget = getattr(main_window, "action_cv_review_widget", None)
        setter = getattr(review_widget, "set_project_import_result", None)
        if callable(setter):
            try:
                setter(result_payload)
            except Exception:
                logger.exception("agent.capture.action_cv_import_result_publish_failed")
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Action CV project graph импортирован в canvas.",
            ),
            output_payload={
                **payload,
                "import_result": result_payload,
            },
        )

    def _review_panel_or_error(
        self,
        spec: ActionSpec,
    ) -> tuple[Any | None, Any | None, ActionResult | None]:
        main_window = self.host_main_window
        if main_window is None:
            logger.error("agent.capture.main_window_missing")
            return None, None, _failed(
                spec,
                "agent.capture.main_window_missing",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture agent не получил selector main window binding.",
                ),
            )
        review_widget = getattr(main_window, "action_cv_review_widget", None)
        if review_widget is None:
            logger.error("agent.capture.action_cv_review_widget_missing")
            return None, None, _failed(
                spec,
                "agent.capture.action_cv_review_widget_missing",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Action CV review widget недоступен в текущем shell.",
                ),
            )
        return review_widget, getattr(main_window, "action_cv_review_dock", None), None

    def _export_frames_png(
        self,
        binding: Any,
        controller: Any,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        target_dir, error = _resolve_export_directory(request, spec)
        if error is not None:
            return error
        assert target_dir is not None
        state = _capture_state_payload(binding, controller)
        frame_count = int(state.get("frame_count") or 0)
        if frame_count <= 0:
            logger.error("agent.capture.no_frames")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.no_frames",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Нечего экспортировать: capture timeline пуст.",
                ),
                details={"adapter_key": self.key, "path": str(target_dir)},
            )
        selection = _timeline_selection_summary(binding, controller)
        payload = {
            "adapter_key": self.key,
            "context_summary": {
                "path": str(target_dir),
                "frame_count": frame_count,
                "storage_mode": str(state.get("storage_mode") or ""),
                "selection_frame_count": int(selection.get("selected_frame_count") or 0),
                "selection_count": int(selection.get("selection_count") or 0),
            },
            "selection_summary": selection,
            "capture_state": state,
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Будет запущен PNG export в {target_dir} для {frame_count} кадров.",
                    ).format(target_dir=target_dir, frame_count=frame_count)
                ),
                preview_payload=payload,
                requires_confirmation=True,
            )
        owner = getattr(controller, "export_controller", None)
        exporter = getattr(owner, "start_png_export", None)
        if not callable(exporter):
            logger.error("agent.capture.export_api_unavailable")
            return _failed(
                spec,
                "agent.capture.export_api_unavailable",
                QCoreApplication.translate("CaptureAgentAdapter", "Capture не предоставляет наблюдаемый экспорт PNG."),
                {"path": str(target_dir)},
            )
        try:
            from screen_selector.capture.application.export_controller import ExportFramesRequest
            operation = exporter(ExportFramesRequest(export_dir=str(target_dir)))
        except Exception as exc:
            logger.exception("agent.capture.export_failed")
            return _failed(
                spec,
                "agent.capture.export_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось запустить PNG export: {exc}",
                ).format(exc=exc),
                {"path": str(target_dir)},
            )
        if not isinstance(operation, dict) or not operation.get("job_id"):
            logger.error("agent.capture.export_failed path=%s", target_dir)
            return _failed(
                spec,
                "agent.capture.export_failed",
                QCoreApplication.translate("CaptureAgentAdapter", "Capture не вернул квитанцию экспорта PNG."),
                {"path": str(target_dir)},
            )
        self._owned_exports[operation["job_id"]] = owner
        for identity, export_owner in tuple(self._owned_exports.items()):
            if len(self._owned_exports) <= 64:
                break
            try:
                active = export_owner.export_operation_status(identity)["state"] in {"pending", "cancelling"}
            except (ValueError, RuntimeError):
                active = False
            if not active:
                self._owned_exports.pop(identity, None)
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "PNG export capture запущен."),
            output_payload={**payload, **operation},
        )

    def _read_frame(self, binding, request, spec, *, status):
        """Start one read. The tool session collects it by ``read_id``, so the GUI never waits."""
        cancelled = Event()
        try:
            frozen, others = freeze_named_frame(binding.temporal_source_service, request.input_payload, cancelled)
        except (ValueError, LookupError) as exc:
            reason = getattr(exc, "reason", "frame_source_unsupported")
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.capture." + reason, message=frame_refusal_message(reason), details={"reason": str(exc)})
        facts = frame_facts(frozen, others)
        if status is ActionStatus.PREVIEW:
            return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                                preview_payload=facts, output_payload=facts)
        read_id = uuid4().hex
        self._frame_reads[read_id] = CaptureFrameRead(frozen, cancelled)
        QThreadPool.globalInstance().start(self._frame_reads[read_id])
        return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                            output_payload={"state": "pending", "read_id": read_id, **facts})

    def frame_read_placement(self, read_id):
        """The exact frozen placement, even when the agent will not receive pixels."""
        return self._frame_reads[read_id].placement

    def take_frame_read(self, read_id):
        """None while the worker reads; then ``(image, reason)``, which is forgotten here."""
        outcome = self._frame_reads[read_id].outcome()
        if outcome is not None:
            del self._frame_reads[read_id]
        return outcome

    def cancel_frame_read(self, read_id):
        read = self._frame_reads.pop(read_id, None)
        if read is not None:
            read.cancelled.set()

    def _export_operation(self, request, spec, *, status):
        job_id = str(request.input_payload.get("job_id") or "")
        owner = self._owned_exports.get(job_id)
        if owner is None:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.capture.export_not_owned", message=QCoreApplication.translate(
                    "CaptureAgentAdapter", "Экспорт PNG не принадлежит этому агенту."))
        try:
            operation = (owner.cancel_export_operation(job_id)
                         if spec.kind == "capture.cancel_export" and status is ActionStatus.APPLIED
                         else owner.export_operation_status(job_id))
            return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                message=QCoreApplication.translate("CaptureAgentAdapter", "Экспорт PNG: {state}").format(state=operation["state"]),
                output_payload=operation if status is ActionStatus.APPLIED else {},
                preview_payload=operation if status is ActionStatus.PREVIEW else {},
                requires_confirmation=(status is ActionStatus.PREVIEW
                                                               and spec.kind == "capture.cancel_export"))
        except (ValueError, RuntimeError) as exc:
            return _failed(spec, "agent.capture.export_unavailable", str(exc))

    def cancel_owned_export(self, job_id):
        owner = self._owned_exports.get(str(job_id))
        if owner is not None:
            return owner.cancel_export_operation(str(job_id))
        return None

    def _action_cv_operation(self, request, spec, *, status):
        identity = str(request.input_payload.get("job_id") or "")
        owner = self._owned_action_cv.get(identity)
        if owner is None:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.capture.action_cv_not_owned", message=QCoreApplication.translate(
                    "CaptureAgentAdapter", "Задание Action CV не принадлежит этому агенту."))
        try:
            payload = (owner.cancel_operation(identity)
                       if status is ActionStatus.APPLIED and spec.kind == "capture.cancel_action_cv"
                       else owner.operation_status(identity))
        except (ValueError, RuntimeError):
            return _failed(spec, "agent.capture.action_cv_unavailable", QCoreApplication.translate(
                "CaptureAgentAdapter", "Владелец задания Action CV недоступен."))
        return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
            message=QCoreApplication.translate("CaptureAgentAdapter", "Состояние задания Action CV."),
            preview_payload=payload if status is ActionStatus.PREVIEW else {},
            output_payload=payload if status is ActionStatus.APPLIED else {},
            requires_confirmation=spec.kind == "capture.cancel_action_cv" and status is ActionStatus.PREVIEW)

    def cancel_owned_action_cv(self, job_id):
        owner = self._owned_action_cv.get(str(job_id))
        return owner.cancel_operation(str(job_id)) if owner is not None else None

    def _clear_frames(
        self,
        binding: Any,
        controller: Any,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        state = _capture_state_payload(binding, controller)
        frame_count = int(state.get("frame_count") or 0)
        payload = {
            "adapter_key": self.key,
            "capture_state": state,
            "context_summary": {
                "frame_count_before": frame_count,
                "current_frame_before": int(state.get("current_frame") or 0),
                "source_type": str(state.get("source_type") or ""),
                "storage_mode": str(state.get("storage_mode") or ""),
            },
        }
        if frame_count <= 0:
            logger.error("agent.capture.clear_frames_empty")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.clear_frames_empty",
                message=QCoreApplication.translate("AgentMessages", "Capture timeline уже пуст."),
                details=payload,
            )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Будут удалены все {frame_count} кадров capture timeline.",
                ).format(frame_count=frame_count),
                preview_payload=payload,
                requires_confirmation=True,
            )
        clear_frames = getattr(binding, "clear_frames", None)
        if not callable(clear_frames):
            clear_frames = getattr(controller, "clear_frames", None)
        if not callable(clear_frames):
            logger.error("agent.capture.clear_frames_api_unavailable")
            return _failed(
                spec,
                "agent.capture.clear_frames_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture binding не предоставляет clear_frames().",
                ),
                payload,
            )
        try:
            clear_frames()
        except Exception as exc:
            logger.exception("agent.capture.clear_frames_failed")
            return _failed(
                spec,
                "agent.capture.clear_frames_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось очистить capture timeline: {exc}",
                ).format(exc=exc),
                payload,
            )
        output_payload = dict(payload)
        output_payload["context_summary"] = {
            **dict(payload["context_summary"]),
            "frame_count_after": int(_call_zeroarg(binding, "get_frame_count", default=0) or 0),
        }
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "Capture timeline очищен."),
            output_payload=output_payload,
        )

    def _set_fps(
        self,
        binding: Any,
        controller: Any,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        state = _capture_state_payload(binding, controller)
        current_fps = int(state.get("fps") or 0)
        target_fps, error = _resolve_capture_fps(request, spec)
        if error is not None:
            return error
        assert target_fps is not None
        payload = {
            "adapter_key": self.key,
            "capture_state": state,
            "context_summary": {
                "fps_before": current_fps,
                "fps_after": int(target_fps),
                "recording_state": str(state.get("recording_state") or ""),
                "storage_mode": str(state.get("storage_mode") or ""),
            },
        }
        if target_fps == current_fps:
            logger.error("agent.capture.fps_unchanged fps=%s", target_fps)
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.fps_unchanged",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Capture FPS уже установлен в {target_fps}.",
                ).format(target_fps=target_fps),
                details=payload,
            )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Capture FPS будет изменен: {current_fps} -> {target_fps}.",
                ).format(current_fps=current_fps, target_fps=target_fps),
                preview_payload=payload,
                requires_confirmation=True,
            )
        setter = getattr(binding, "set_fps", None)
        if not callable(setter):
            setter = getattr(controller, "set_fps", None)
        if not callable(setter):
            logger.error("agent.capture.set_fps_api_unavailable")
            return _failed(
                spec,
                "agent.capture.set_fps_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture binding не предоставляет set_fps().",
                ),
                payload,
            )
        try:
            setter(int(target_fps))
        except Exception as exc:
            logger.exception("agent.capture.set_fps_failed")
            return _failed(
                spec,
                "agent.capture.set_fps_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось изменить capture FPS: {exc}",
                ).format(exc=exc),
                payload,
            )
        applied_fps = int(_call_zeroarg(binding, "get_fps", default=0) or 0)
        if applied_fps != int(target_fps):
            logger.error(
                "agent.capture.set_fps_rejected requested=%s applied=%s",
                target_fps,
                applied_fps,
            )
            return _failed(
                spec,
                "agent.capture.set_fps_rejected",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture слой не применил requested FPS.",
                ),
                {
                    **payload,
                    "context_summary": {
                        **dict(payload["context_summary"]),
                        "fps_applied": applied_fps,
                    },
                },
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Capture FPS изменен: {current_fps} -> {applied_fps}.",
            ).format(current_fps=current_fps, applied_fps=applied_fps),
            output_payload={
                **payload,
                "context_summary": {
                    **dict(payload["context_summary"]),
                    "fps_applied": applied_fps,
                },
                "revert_token": {
                    "kind": CAPTURE_SET_FPS_ACTION,
                    "adapter_key": self.key,
                    "competence": spec.competence,
                    "fps": current_fps,
                    "expected_after": applied_fps,
                },
            },
        )

    def _revert_set_fps(self, revert_token: Mapping[str, Any]) -> ActionResult:
        spec = ActionSpec(
            kind=CAPTURE_SET_FPS_ACTION,
            competence=self.competence,
            title="Revert capture FPS",
        )
        binding, controller, error = self._binding_or_error(spec)
        if error is not None:
            return error
        assert binding is not None
        assert controller is not None
        target_fps = _exact_int(revert_token.get("fps"))
        expected_after = _exact_int(revert_token.get("expected_after"))
        if (
            target_fps is None
            or expected_after is None
            or not 1 <= target_fps <= 60
            or not 1 <= expected_after <= 60
        ):
            logger.error("agent.capture.invalid_revert_token_fps")
            return _failed(
                spec,
                "agent.capture.invalid_revert_token_fps",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Revert token для capture FPS не содержит валидные fps и "
                    "expected_after.",
                ),
                {"revert_token": dict(revert_token or {})},
            )
        current_fps = _exact_int(_call_zeroarg(binding, "get_fps", default=None))
        if current_fps != expected_after:
            logger.error(
                "agent.capture.revert_set_fps_stale expected=%s current=%s",
                expected_after,
                current_fps,
            )
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.revert_set_fps_stale",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "FPS захвата изменился после действия агента; откат небезопасен.",
                ),
                details={
                    "target_fps": target_fps,
                    "expected_after": expected_after,
                    "current_fps": current_fps,
                },
            )
        setter = getattr(binding, "set_fps", None)
        if not callable(setter):
            setter = getattr(controller, "set_fps", None)
        if not callable(setter):
            logger.error("agent.capture.set_fps_api_unavailable")
            return _failed(
                spec,
                "agent.capture.set_fps_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture binding не предоставляет set_fps().",
                ),
            )
        try:
            setter(int(target_fps))
        except Exception as exc:
            logger.exception("agent.capture.revert_set_fps_failed")
            return _failed(
                spec,
                "agent.capture.revert_set_fps_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось откатить capture FPS: {exc}",
                ).format(exc=exc),
                {"target_fps": target_fps},
            )
        applied_fps = int(_call_zeroarg(binding, "get_fps", default=0) or 0)
        if applied_fps != target_fps:
            logger.error(
                "agent.capture.revert_set_fps_rejected target=%s applied=%s",
                target_fps,
                applied_fps,
            )
            return _failed(
                spec,
                "agent.capture.revert_set_fps_rejected",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture слой не применил FPS при откате.",
                ),
                {"target_fps": target_fps, "fps_applied": applied_fps},
            )
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Capture FPS возвращен к {applied_fps}.",
            ).format(applied_fps=applied_fps),
            output_payload={
                "adapter_key": self.key,
                "context_summary": {
                    "fps_applied": applied_fps,
                    "reverted": True,
                },
            },
        )

    def _timeline_command(self, binding, controller, request, spec, *, status):
        try:
            source = binding.temporal_source_service.revision_snapshot()
            observation = timeline_observation(binding, controller)
            if not observation:
                raise ValueError("timeline_source_revision_unavailable")
            if spec.kind == "capture.inspect_clip_groups":
                result = {**controller.inspect_clip_groups(), "revision": observation["revision"]}
                if source != binding.temporal_source_service.revision_snapshot():
                    raise ValueError("stale_timeline_revision")
                return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                    output_payload=result, preview_payload=result)
            if (not observation or request.input_payload.get("expected_revision") != observation["revision"]
                    or source != binding.temporal_source_service.revision_snapshot()):
                raise ValueError("stale_timeline_revision")
            if spec.kind == "capture.activate_clip_group":
                group_id = request.input_payload.get("group_id")
                group = next((row for row in controller.get_clip_groups() if row["group_id"] == group_id), None)
                if group is None:
                    raise ValueError("clip_group_missing")
                from screen_selector.capture.application.clip_group_commands import group_branch
                group_branch(controller, group)
                if status is ActionStatus.APPLIED:
                    controller.activate_clip_group(group_id)
                result = {"group_id": group_id, "branch_element_id": group["branch_element_id"],
                    "state": "navigation_requested" if status is ActionStatus.APPLIED else "preview"}
            else:
                method, argument = {
                    "capture.append_image_files": ("append_image_files", "paths"),
                    "capture.remove_clips": ("remove_clips", "clip_ids"),
                    "capture.remove_frames": ("remove_frames", "frame_indices"),
                    "capture.edit_clip_text": ("describe_clip", "clip_id"),
                    "capture.reorder_clips": ("reorder_clips", "clip_ids"),
                    "capture.seek_frame": ("seek_frame", "frame_index"),
                    "capture.set_clip_groups": ("set_clip_groups", "clip_groups"),
                }[spec.kind]
                names = {"capture.set_clip_groups": ("arrange",),
                         "capture.edit_clip_text": ("label", "description")}.get(spec.kind, ())
                options = {name: request.input_payload.get(name) for name in names}
                result = getattr(controller, method)(request.input_payload.get(argument), expected_source=source,
                    apply=status is ActionStatus.APPLIED, **options)
            return ActionResult(status=status, kind=spec.kind, competence=spec.competence,
                message=QCoreApplication.translate("CaptureAgentAdapter", "Команда таймлайна подготовлена.")
                    if status is ActionStatus.PREVIEW else QCoreApplication.translate(
                        "CaptureAgentAdapter", "Команда таймлайна выполнена."),
                preview_payload=result if status is ActionStatus.PREVIEW else {},
                output_payload=result if status is ActionStatus.APPLIED else {},
                requires_confirmation=status is ActionStatus.PREVIEW)
        except RuntimeError as exc:
            return _failed(spec, "agent.capture.timeline_command_failed", str(exc),
                           {"mutation_outcome": "inspect_owner_before_retry"})
        except (ValueError, OSError, AttributeError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.capture.timeline_command_rejected",
                message=QCoreApplication.translate("CaptureAgentAdapter", "Команда таймлайна отклонена. Прочитайте состояние захвата заново."),
                details={"reason": str(exc)})

    def _select_source_draft(
        self,
        binding: Any,
        controller: Any,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        state = _capture_state_payload(binding, controller)
        draft_update, error = _resolve_source_draft_update(request, spec, state=state)
        if error is not None:
            return error
        assert draft_update is not None
        current_source = _capture_source_settings_from_state(state)
        payload = {
            "adapter_key": self.key,
            "capture_state": state,
            "source_draft": dict(draft_update),
            "context_summary": {
                "source_type_before": str(current_source.get("source_type") or ""),
                "source_type_after": str(
                    draft_update.get("source_type", current_source.get("source_type", ""))
                ),
                "recording_state": str(state.get("recording_state") or ""),
                "stream_active": bool(state.get("stream_active")),
            },
        }
        if str(state.get("recording_state") or "") != "stopped" or bool(
            state.get("stream_active")
        ):
            logger.error("agent.capture.source_draft_while_active")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.source_draft_while_active",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Нельзя менять draft source во время записи, паузы или активного live "
                    "source.",
                ),
                details=payload,
            )
        if draft_update == current_source:
            logger.error("agent.capture.source_draft_unchanged")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.source_draft_unchanged",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Draft source уже соответствует requested настройкам.",
                ),
                details=payload,
            )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Draft source будет изменен: {source_type} -> {source_type2}.",
                    ).format(
                        source_type=current_source.get('source_type') or 'unknown',
                        source_type2=draft_update.get('source_type') or current_source.get('source_type') or 'unknown',
                    )
                ),
                preview_payload=payload,
                requires_confirmation=True,
            )
        settings = _capture_settings_from_controller(controller)
        if settings is None:
            logger.error("agent.capture.source_settings_api_unavailable")
            return _failed(
                spec,
                "agent.capture.source_settings_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture controller не предоставляет capture_settings для source draft.",
                ),
                payload,
            )
        updater = getattr(settings, "update_source_settings", None)
        if not callable(updater):
            logger.error("agent.capture.source_settings_api_unavailable")
            return _failed(
                spec,
                "agent.capture.source_settings_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture settings не предоставляет update_source_settings().",
                ),
                payload,
            )
        try:
            updater(**draft_update)
        except Exception as exc:
            logger.exception("agent.capture.source_draft_apply_failed")
            return _failed(
                spec,
                "agent.capture.source_draft_apply_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось обновить draft source capture: {exc}",
                ).format(exc=exc),
                payload,
            )
        updated_state = _capture_state_payload(binding, controller)
        applied_source = _capture_source_settings_from_state(updated_state)
        if not _source_draft_matches(draft_update, applied_source):
            logger.error("agent.capture.source_draft_apply_rejected")
            return _failed(
                spec,
                "agent.capture.source_draft_apply_rejected",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture слой не применил requested source draft.",
                ),
                {
                    **payload,
                    "applied_source": applied_source,
                },
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "Draft source capture обновлен."),
            output_payload={
                **payload,
                "applied_source": applied_source,
                "revert_token": {
                    "kind": CAPTURE_SELECT_SOURCE_DRAFT_ACTION,
                    "adapter_key": self.key,
                    "competence": spec.competence,
                    "source_settings": current_source,
                    "expected_after": applied_source,
                },
            },
        )

    def _revert_select_source_draft(self, revert_token: Mapping[str, Any]) -> ActionResult:
        spec = ActionSpec(
            kind=CAPTURE_SELECT_SOURCE_DRAFT_ACTION,
            competence=self.competence,
            title="Revert capture source draft",
        )
        binding, controller, error = self._binding_or_error(spec)
        if error is not None:
            return error
        assert binding is not None
        assert controller is not None
        source_settings = revert_token.get("source_settings")
        expected_after = revert_token.get("expected_after")
        draft_update = _normalize_revert_source_snapshot(
            source_settings, spec
        )
        if draft_update is None:
            return _failed(
                spec,
                "agent.capture.invalid_revert_token_source_settings",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Revert token для source draft не содержит полный валидный source "
                    "snapshot.",
                ),
                {"revert_token": dict(revert_token or {})},
            )
        expected_source = _normalize_revert_source_snapshot(
            expected_after, spec
        )
        if expected_source is None:
            return _failed(
                spec,
                "agent.capture.invalid_revert_token_source_settings",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Revert token для source draft не содержит полный валидный "
                    "expected_after snapshot.",
                ),
                {"revert_token": dict(revert_token or {})},
            )
        state = _capture_state_payload(binding, controller)
        if str(state.get("recording_state") or "") != "stopped" or bool(
            state.get("stream_active")
        ):
            logger.error("agent.capture.source_draft_while_active")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.source_draft_while_active",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Нельзя менять draft source во время записи, паузы или активного live "
                    "source.",
                ),
                details={"capture_state": state},
            )
        current_source = _capture_source_settings_from_state(state)
        if current_source != expected_source:
            logger.error("agent.capture.revert_source_draft_stale")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.revert_source_draft_stale",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Черновик источника изменился после действия агента; откат небезопасен.",
                ),
                details={
                    "target_source": dict(draft_update),
                    "expected_after": dict(expected_source),
                    "current_source": current_source,
                },
            )
        settings = _capture_settings_from_controller(controller)
        if settings is None or not callable(getattr(settings, "update_source_settings", None)):
            logger.error("agent.capture.source_settings_api_unavailable")
            return _failed(
                spec,
                "agent.capture.source_settings_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture settings не предоставляет update_source_settings().",
                ),
            )
        try:
            settings.update_source_settings(**draft_update)
        except Exception as exc:
            logger.exception("agent.capture.revert_source_draft_failed")
            return _failed(
                spec,
                "agent.capture.revert_source_draft_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось откатить draft source capture: {exc}",
                ).format(exc=exc),
                {"source_settings": dict(draft_update)},
            )
        applied_source = _capture_source_settings_from_state(
            _capture_state_payload(binding, controller)
        )
        if not _source_draft_matches(draft_update, applied_source):
            logger.error("agent.capture.revert_source_draft_rejected")
            return _failed(
                spec,
                "agent.capture.revert_source_draft_rejected",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture слой не применил source draft при откате.",
                ),
                {
                    "target_source": dict(draft_update),
                    "applied_source": applied_source,
                },
            )
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate("AgentMessages", "Draft source capture возвращен."),
            output_payload={
                "adapter_key": self.key,
                "applied_source": applied_source,
                "context_summary": {"reverted": True},
            },
        )

    def _create_timeline_selection(
        self,
        binding: Any,
        controller: Any,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        state = _capture_state_payload(binding, controller)
        selection = _timeline_selection_summary(binding, controller)
        draft_error = timeline_snapshot_apply_error(selection, spec)
        if draft_error is not None:
            return draft_error
        selection_payload, error = resolve_timeline_selection_creation(
            request,
            spec,
            frame_count=int(state.get("frame_count") or 0),
            existing_selection=selection,
        )
        if error is not None:
            return error
        assert selection_payload is not None
        before_snapshot = timeline_selection_snapshot_mapping(selection)
        after_snapshot = build_created_timeline_selection_snapshot(
            before_snapshot,
            selection_payload,
        )
        payload = {
            "adapter_key": self.key,
            "capture_state": state,
            "selection_before": selection,
            "selection_after": after_snapshot,
            "context_summary": {
                "frame_count": int(state.get("frame_count") or 0),
                "selection_count_before": int(selection.get("selection_count") or 0),
                "selection_count_after": len(after_snapshot.get("selections") or []),
                "active_selection_id": str(after_snapshot.get("active_selection_id") or ""),
            },
        }
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Будет создан interval selection {start_frame}..{end_frame}.",
                    ).format(
                        start_frame=selection_payload['start_frame'],
                        end_frame=selection_payload['end_frame'],
                    )
                ),
                preview_payload=payload,
                requires_confirmation=True,
            )
        applier = getattr(binding, "apply_timeline_selection_snapshot", None)
        if not callable(applier):
            applier = getattr(controller, "apply_timeline_selection_snapshot", None)
        if not callable(applier):
            logger.error("agent.capture.timeline_selection_api_unavailable")
            return _failed(
                spec,
                "agent.capture.timeline_selection_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture binding не предоставляет apply_timeline_selection_snapshot().",
                ),
                payload,
            )
        try:
            applier(after_snapshot)
        except Exception as exc:
            logger.exception("agent.capture.timeline_selection_apply_failed")
            return _failed(
                spec,
                "agent.capture.timeline_selection_apply_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось применить capture timeline selection: {exc}",
                ).format(exc=exc),
                payload,
            )
        applied_selection = _timeline_selection_summary(binding, controller)
        applied_snapshot = timeline_selection_snapshot_mapping(applied_selection)
        if applied_snapshot != after_snapshot:
            logger.error("agent.capture.timeline_selection_apply_rejected")
            return _failed(
                spec,
                "agent.capture.timeline_selection_apply_rejected",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture слой не применил requested timeline selection.",
                ),
                {
                    **payload,
                    "applied_selection": applied_selection,
                },
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Capture timeline selection обновлен.",
            ),
            output_payload={
                **payload,
                "applied_selection": applied_selection,
                "revert_token": {
                    "kind": CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
                    "adapter_key": self.key,
                    "competence": spec.competence,
                    "snapshot": before_snapshot,
                    "expected_after": applied_snapshot,
                },
            },
        )

    def _revert_timeline_selection(self, revert_token: Mapping[str, Any]) -> ActionResult:
        spec = ActionSpec(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            competence=self.competence,
            title="Revert capture timeline selection",
        )
        binding, controller, error = self._binding_or_error(spec)
        if error is not None:
            return error
        assert binding is not None
        assert controller is not None
        snapshot = revert_token.get("snapshot")
        expected_after = revert_token.get("expected_after")
        if not isinstance(snapshot, Mapping) or not isinstance(expected_after, Mapping):
            logger.error("agent.capture.invalid_revert_token_snapshot")
            return _failed(
                spec,
                "agent.capture.invalid_revert_token_snapshot",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Revert token для timeline selection не содержит snapshot и "
                    "expected_after.",
                ),
                {"revert_token": dict(revert_token or {})},
            )
        selection = _timeline_selection_summary(binding, controller)
        draft_error = timeline_snapshot_apply_error(selection, spec)
        if draft_error is not None:
            return draft_error
        current_snapshot = timeline_selection_snapshot_mapping(
            selection
        )
        if current_snapshot != dict(expected_after):
            logger.error("agent.capture.revert_timeline_selection_stale")
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.revert_timeline_selection_stale",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Timeline selection изменился после agent action; откат небезопасен.",
                ),
                details={
                    "expected_after": dict(expected_after),
                    "current_snapshot": current_snapshot,
                },
            )
        applier = getattr(binding, "apply_timeline_selection_snapshot", None)
        if not callable(applier):
            applier = getattr(controller, "apply_timeline_selection_snapshot", None)
        if not callable(applier):
            logger.error("agent.capture.timeline_selection_api_unavailable")
            return _failed(
                spec,
                "agent.capture.timeline_selection_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture binding не предоставляет apply_timeline_selection_snapshot().",
                ),
            )
        try:
            applier(dict(snapshot))
        except Exception as exc:
            logger.exception("agent.capture.revert_timeline_selection_failed")
            return _failed(
                spec,
                "agent.capture.revert_timeline_selection_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось откатить capture timeline selection: {exc}",
                ).format(exc=exc),
                {"snapshot": dict(snapshot)},
            )
        applied = timeline_selection_snapshot_mapping(
            _timeline_selection_summary(binding, controller)
        )
        if applied != dict(snapshot):
            logger.error("agent.capture.revert_timeline_selection_rejected")
            return _failed(
                spec,
                "agent.capture.revert_timeline_selection_rejected",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture слой не применил timeline selection при откате.",
                ),
                {"target_snapshot": dict(snapshot), "applied_snapshot": applied},
            )
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Capture timeline selection возвращен.",
            ),
            output_payload={
                "adapter_key": self.key,
                "applied_snapshot": applied,
                "context_summary": {"reverted": True},
            },
        )

    def _mutate_timeline_selection(
        self,
        binding: Any,
        controller: Any,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        state = _capture_state_payload(binding, controller)
        selection = _timeline_selection_summary(binding, controller)
        draft_error = timeline_snapshot_apply_error(selection, spec)
        if draft_error is not None:
            return draft_error
        before_snapshot = timeline_selection_snapshot_mapping(selection)
        after_snapshot, target, error = resolve_timeline_selection_mutation(
            request,
            spec,
            frame_count=int(state.get("frame_count") or 0),
            before_snapshot=before_snapshot,
        )
        if error is not None:
            return error
        assert after_snapshot is not None
        assert target is not None
        payload = {
            "adapter_key": self.key,
            "capture_state": state,
            "selection_before": before_snapshot,
            "selection_after": after_snapshot,
            "context_summary": {
                "selection_id": str(target.get("selection_id") or ""),
                "operation": spec.kind.rsplit(".", 1)[-1],
                "selection_count_before": len(before_snapshot["selections"]),
                "selection_count_after": len(after_snapshot["selections"]),
                "active_selection_id_after": str(
                    after_snapshot.get("active_selection_id") or ""
                ),
            },
        }
        if after_snapshot == before_snapshot:
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.timeline_selection_unchanged",
                message=QCoreApplication.translate(
                    "AgentMessages",
                    "Requested timeline selection mutation не меняет состояние.",
                ),
                details=payload,
            )
        if status is ActionStatus.PREVIEW:
            return ActionResult(
                status=status,
                kind=spec.kind,
                competence=spec.competence,
                message=(
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Timeline selection {selection_id} будет изменен операцией "
                        "{operation}.",
                    ).format(
                        selection_id=target['selection_id'],
                        operation=payload['context_summary']['operation'],
                    )
                ),
                preview_payload=payload,
                requires_confirmation=True,
            )
        applier = getattr(binding, "apply_timeline_selection_snapshot", None)
        if not callable(applier):
            applier = getattr(controller, "apply_timeline_selection_snapshot", None)
        if not callable(applier):
            logger.error("agent.capture.timeline_selection_api_unavailable")
            return _failed(
                spec,
                "agent.capture.timeline_selection_api_unavailable",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture binding не предоставляет apply_timeline_selection_snapshot().",
                ),
                payload,
            )
        try:
            applier(after_snapshot)
        except Exception as exc:
            logger.exception("agent.capture.timeline_selection_apply_failed")
            return _failed(
                spec,
                "agent.capture.timeline_selection_apply_failed",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Не удалось применить timeline selection mutation: {exc}",
                ).format(exc=exc),
                payload,
            )
        applied = timeline_selection_snapshot_mapping(
            _timeline_selection_summary(binding, controller)
        )
        if applied != after_snapshot:
            logger.error("agent.capture.timeline_selection_apply_rejected")
            return _failed(
                spec,
                "agent.capture.timeline_selection_apply_rejected",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture слой не применил requested timeline selection mutation.",
                ),
                {**payload, "applied_snapshot": applied},
            )
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=QCoreApplication.translate(
                "AgentMessages",
                "Timeline selection {selection_id} обновлен.",
            ).format(selection_id=target['selection_id']),
            output_payload={
                **payload,
                "applied_snapshot": applied,
                "revert_token": {
                    "kind": spec.kind,
                    "adapter_key": self.key,
                    "competence": spec.competence,
                    "snapshot": before_snapshot,
                    "expected_after": applied,
                },
            },
        )


def _status_payload_result(
    spec: ActionSpec,
    *,
    status: ActionStatus,
    message: str,
    payload: Mapping[str, Any],
) -> ActionResult:
    if status is ActionStatus.PREVIEW:
        return ActionResult(
            status=status,
            kind=spec.kind,
            competence=spec.competence,
            message=message,
            preview_payload=dict(payload),
        )
    return ActionResult(
        status=status,
        kind=spec.kind,
        competence=spec.competence,
        message=message,
        output_payload=dict(payload),
    )


def timeline_observation(binding: Any, controller: Any) -> dict[str, Any]:
    """The finite evidence whose ``revision`` every timeline command expects; empty when it is unavailable."""
    return read_capture_observation(
        binding, state_reader=lambda: _capture_state_payload(binding, controller),
        selection_reader=lambda: _timeline_selection_summary(binding, controller))[2]


def _capture_state_payload(binding: Any, controller: Any) -> dict[str, Any]:
    model = getattr(controller, "model", None)
    capture_settings = getattr(model, "capture_settings", None)
    source_settings = getattr(capture_settings, "source_settings", None)
    export_settings = getattr(capture_settings, "export_settings", None)
    playback_settings = getattr(capture_settings, "playback_settings", None)
    playback_controller = getattr(controller, "playback_controller", None)
    source_controller = getattr(controller, "source_controller", None)
    source_description = ""
    describe_source = getattr(source_controller, "describe_source", None)
    if callable(describe_source):
        try:
            source_description = str(describe_source() or "").strip()
        except Exception:
            logger.exception("agent.capture.describe_source_failed")
    statistics = {}
    get_statistics = getattr(model, "get_statistics", None)
    if callable(get_statistics):
        try:
            statistics = dict(get_statistics() or {})
        except Exception:
            logger.exception("agent.capture.statistics_read_failed")
    get_recording_strategy = getattr(model, "get_recording_strategy", None)
    recording_strategy = ""
    if callable(get_recording_strategy):
        try:
            recording_strategy = str(get_recording_strategy() or "").strip()
        except Exception:
            logger.exception("agent.capture.recording_strategy_read_failed")
    return {
        "source_description": source_description,
        "source_type": str(getattr(source_settings, "source_type", "") or ""),
        "source_path": str(getattr(source_settings, "source_path", "") or ""),
        "source_paths": list(getattr(source_settings, "source_paths", []) or []),
        "stream_url": str(getattr(source_settings, "stream_url", "") or ""),
        "camera_index": int(getattr(source_settings, "camera_index", 0) or 0),
        "backend": str(getattr(source_settings, "backend", "") or ""),
        "auto_start_stream": bool(
            getattr(source_settings, "auto_start_stream", False)
        ),
        "frame_count": int(_call_zeroarg(binding, "get_frame_count", default=0) or 0),
        "current_frame": int(
            _call_zeroarg_from_targets(
                (
                    model,
                    controller,
                ),
                "get_current_frame_number",
                default=0,
            )
            or 0
        ),
        "fps": int(_call_zeroarg(binding, "get_fps", default=0) or 0),
        "storage_mode": str(
            _call_zeroarg(binding, "get_capture_mode", default="") or ""
        ),
        "recording_strategy": recording_strategy,
        "recording_state": _recording_state(controller),
        "playback_state": _playback_state(playback_controller),
        "stream_active": bool(getattr(source_controller, "is_stream_active", False)),
        "pending_media_import": bool(
            _call_zeroarg(binding, "has_pending_media_import", default=False)
        ),
        "pending_media_import_summary": str(
            _call_zeroarg(binding, "pending_media_import_summary", default="") or ""
        ),
        "last_output_path": _last_output_path(controller),
        "statistics": statistics,
        "export_settings": {
            "auto_save": bool(getattr(export_settings, "auto_save", False)),
            "auto_save_interval": int(
                getattr(export_settings, "auto_save_interval", 0) or 0
            ),
            "png_compression_level": int(
                getattr(export_settings, "png_compression_level", 0) or 0
            ),
            "png_strip_alpha": bool(
                getattr(export_settings, "png_strip_alpha", False)
            ),
            "jpg_quality": int(getattr(export_settings, "jpg_quality", 0) or 0),
        },
        "playback_settings": {
            "speed": float(getattr(playback_settings, "speed", 0.0) or 0.0),
            "loop": bool(getattr(playback_settings, "loop", False)),
        },
        "project_timeline_state": _project_timeline_summary(binding),
        "selected_track_item": _selected_track_item_summary(controller),
        "action_cv_recording_dir": str(
            _call_zeroarg(binding, "get_action_cv_recording_dir", default="") or ""
        ),
    }


def _state_message(payload: Mapping[str, Any]) -> str:
    return (
        "Capture state: "
        f"{payload.get('source_type') or 'unknown'} | "
        f"frames={payload.get('frame_count', 0)} | "
        f"current={payload.get('current_frame', 0)} | "
        f"recording={payload.get('recording_state') or 'unknown'} | "
        f"storage={payload.get('storage_mode') or 'unknown'}"
    )


def _state_context_chips(payload: Mapping[str, Any]) -> list[dict[str, str]]:
    chips = [
        {"label": "source", "value": str(payload.get("source_type") or "unknown")},
        {"label": "frames", "value": str(payload.get("frame_count", 0))},
        {"label": "current", "value": str(payload.get("current_frame", 0))},
        {"label": "recording", "value": str(payload.get("recording_state") or "unknown")},
        {"label": "playback", "value": str(payload.get("playback_state") or "unknown")},
        {"label": "storage", "value": str(payload.get("storage_mode") or "unknown")},
    ]
    source_description = str(payload.get("source_description") or "").strip()
    if source_description:
        chips.append({"label": "source_label", "value": source_description})
    last_output_path = str(payload.get("last_output_path") or "").strip()
    if last_output_path:
        chips.append({"label": "output", "value": last_output_path})
    return chips


def _timeline_selection_summary(binding: Any, controller: Any) -> dict[str, Any]:
    snapshot = _call_zeroarg(binding, "get_timeline_selection_snapshot", default=None)
    committed = list(getattr(snapshot, "selections", ()) or ())
    active = getattr(snapshot, "active", None)
    committed_ranges = [_selection_entry_payload(item) for item in committed]
    active_payload = _selection_entry_payload(active) if active is not None else {}
    selected_track_item = _selected_track_item_summary(controller)
    selected_frame_count = sum(
        int(item.get("frame_count") or 0)
        for item in committed_ranges
    )
    committed_ids = {
        str(item.get("selection_id") or "")
        for item in committed_ranges
        if str(item.get("selection_id") or "")
    }
    active_selection_id = str(active_payload.get("selection_id") or "")
    if (
        active_payload
        and not bool(active_payload.get("is_draft"))
        and active_selection_id not in committed_ids
    ):
        selected_frame_count += int(active_payload.get("frame_count") or 0)
    return {
        "selection_count": len(committed_ranges),
        "selected_frame_count": selected_frame_count,
        "committed_ranges": committed_ranges,
        "active_selection": active_payload,
        "selected_track_item": selected_track_item,
    }


def _source_error_payload(binding: Any, controller: Any) -> dict[str, Any]:
    model = getattr(controller, "model", None)
    current_frame = int(
        _call_zeroarg_from_targets((model, controller), "get_current_frame_number", default=0)
        or 0
    )
    frame_error = ""
    frame_state: dict[str, Any] = {}
    get_frame_error = getattr(model, "get_timeline_frame_error", None)
    if callable(get_frame_error):
        try:
            frame_error = str(get_frame_error(current_frame) or "").strip()
        except Exception:
            logger.exception("agent.capture.frame_error_read_failed")
    get_frame_state = getattr(model, "get_external_frame_state", None)
    if callable(get_frame_state):
        try:
            payload = get_frame_state(current_frame)
            frame_state = dict(payload) if isinstance(payload, Mapping) else {}
        except Exception:
            logger.exception("agent.capture.frame_state_read_failed")
    pending_import = bool(
        _call_zeroarg(binding, "has_pending_media_import", default=False)
    )
    pending_summary = str(
        _call_zeroarg(binding, "pending_media_import_summary", default="") or ""
    ).strip()
    if frame_error:
        summary = QCoreApplication.translate(
            "AgentMessages",
            "Ошибка источника на кадре {current_frame}: {frame_error}",
        ).format(current_frame=current_frame, frame_error=frame_error)
    elif pending_import and pending_summary:
        summary = QCoreApplication.translate(
            "AgentMessages",
            "Импорт capture source еще выполняется: {pending_summary}",
        ).format(pending_summary=pending_summary)
    else:
        state_name = str(frame_state.get("state") or "").strip()
        if state_name and state_name not in {"ready", "unknown"}:
            summary = QCoreApplication.translate(
                "AgentMessages",
                "Состояние source frame {current_frame}: {state_name}",
            ).format(current_frame=current_frame, state_name=state_name)
        else:
            summary = QCoreApplication.translate(
                "AgentMessages",
                "Источник capture не сообщает активных ошибок.",
            )
    return {
        "current_frame": current_frame,
        "frame_error": frame_error,
        "frame_state": frame_state,
        "pending_media_import": pending_import,
        "pending_media_import_summary": pending_summary,
        "summary": summary,
    }


def _selection_message(payload: Mapping[str, Any]) -> str:
    return (
        "Timeline selection: "
        f"{payload.get('selection_count', 0)} committed, "
        f"{payload.get('selected_frame_count', 0)} selected frames."
    )


def _cv_handoff_payload(
    state: Mapping[str, Any],
    selection: Mapping[str, Any],
) -> dict[str, Any]:
    frame_count = int(state.get("frame_count") or 0)
    if frame_count <= 0:
        return {
            "available": False,
            "error_code": "agent.capture.no_frames",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Нечего передавать в CV: capture timeline пуст.",
            ),
        }
    current_frame = int(state.get("current_frame") or 0)
    committed_ranges = list(selection.get("committed_ranges") or [])
    active_selection = dict(selection.get("active_selection") or {})
    focus_frame = current_frame
    focus_reason = "current_frame"
    selected_frame_count = int(selection.get("selected_frame_count") or 0)

    if _frame_is_inside_any_selection(current_frame, committed_ranges):
        focus_reason = "current_frame_in_selection"
    elif committed_ranges:
        focus_frame = int(committed_ranges[0].get("start_frame") or current_frame)
        focus_reason = "first_committed_range"
    elif active_selection and not bool(active_selection.get("is_draft")):
        focus_frame = int(active_selection.get("start_frame") or current_frame)
        focus_reason = "active_selection"

    if focus_frame < 0:
        focus_frame = 0
    if frame_count > 0:
        focus_frame = min(focus_frame, frame_count - 1)

    if selected_frame_count > 0:
        message = (
            QCoreApplication.translate(
                "AgentMessages",
                "В CV будет передан опорный кадр {focus_frame} из текущего выделения "
                "capture ({selected_frame_count} кадров, {selection_count} committed "
                "ranges).",
            ).format(
                focus_frame=focus_frame,
                selected_frame_count=selected_frame_count,
                selection_count=int(selection.get('selection_count') or 0),
            )
        )
    else:
        message = QCoreApplication.translate(
            "AgentMessages",
            "В CV будет передан текущий кадр capture: {focus_frame}.",
        ).format(focus_frame=focus_frame)

    return {
        "available": True,
        "focus_frame": focus_frame,
        "focus_reason": focus_reason,
        "selected_frame_count": selected_frame_count,
        "selection_count": int(selection.get("selection_count") or 0),
        "message": message,
    }


def _source_repair_payload(state: Mapping[str, Any]) -> dict[str, Any]:
    if bool(state.get("pending_media_import")):
        return {
            "available": False,
            "error_code": "agent.capture.source_repair_busy",
            "message": str(
                state.get("pending_media_import_summary")
                or QCoreApplication.translate(
                    "AgentMessages",
                    "Capture source import еще выполняется; repair пока недоступен.",
                )
            ),
        }
    source_type = str(state.get("source_type") or "").strip()
    if source_type in {"camera", "stream"}:
        return {
            "available": True,
            "strategy": "restart_live_source",
            "source_type": source_type,
            "source_label": str(state.get("source_description") or source_type),
            "message": (
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture live-source будет перезапущен: {source_description}.",
                ).format(source_description=str(state.get('source_description') or source_type))
            ),
        }
    if source_type in {"media_files", "video_file", "image_sequence"}:
        source_payload = _media_source_payload_for_repair(state)
        if not source_payload:
            return {
                "available": False,
                "error_code": "agent.capture.source_repair_payload_missing",
                "message": QCoreApplication.translate(
                    "AgentMessages",
                    "У capture нет сохраненного payload источника для reopen.",
                ),
            }
        return {
            "available": True,
            "strategy": "reopen_media_sources",
            "source_type": source_type,
            "source_label": _media_source_label(source_payload),
            "source_payload": source_payload,
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Capture media-source будет открыт заново из сохраненных source settings.",
            ),
        }
    if source_type == "screen":
        return {
            "available": False,
            "error_code": "agent.capture.source_repair_not_needed",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Для screen source repair не требуется: источник берется напрямую из "
                "capture backend.",
            ),
        }
    return {
        "available": False,
        "error_code": "agent.capture.source_repair_source_type_unsupported",
        "message": QCoreApplication.translate(
            "AgentMessages",
            "Repair source не поддерживается для source_type={source_type}.",
        ).format(source_type=source_type or 'unknown'),
    }


def _recording_dir_for_controller(controller: Any) -> Path | None:
    candidates: list[Path] = []
    for attribute, log_code in (
        ("action_sequence_controller", "agent.capture.repro_bundle_action_sequence_dir_failed"),
        ("recording_controller", "agent.capture.repro_bundle_recording_dir_failed"),
    ):
        source = getattr(controller, attribute, None)
        getter = getattr(source, "get_recording_output_dir", None)
        if not callable(getter):
            continue
        try:
            candidate = str(getter() or "").strip()
        except Exception:
            logger.exception(log_code)
            continue
        if candidate:
            candidates.append(Path(candidate))
    last_output = str(getattr(controller, "_last_output_path", "") or "").strip()
    if last_output:
        last_path = Path(last_output)
        if last_path.is_dir():
            candidates.append(last_path)
        elif last_path.is_file():
            candidates.append(last_path.parent)
        else:
            candidates.append(last_path)
    return choose_existing_recording_dir(candidates)


def _media_source_payload_for_repair(state: Mapping[str, Any]) -> object:
    source_paths = state.get("source_paths")
    if isinstance(source_paths, list) and source_paths:
        return list(source_paths)
    source_path = str(state.get("source_path") or "").strip()
    if source_path:
        return source_path
    project_timeline = state.get("project_timeline_state")
    if isinstance(project_timeline, Mapping):
        sources = project_timeline.get("sources")
        if isinstance(sources, list) and sources:
            return list(sources)
    return None


def _media_source_label(source_payload: object) -> str:
    if isinstance(source_payload, list):
        if not source_payload:
            return ""
        first = source_payload[0]
        if isinstance(first, Mapping):
            path = str(first.get("path") or "").strip()
            if path:
                return path
        text = str(first or "").strip()
        return text
    return str(source_payload or "").strip()


def _frame_is_inside_any_selection(
    frame_index: int,
    selections: list[object],
) -> bool:
    for item in selections:
        if not isinstance(item, Mapping):
            continue
        start_frame = _safe_int(item.get("start_frame"), default=0)
        end_frame = _safe_int(item.get("end_frame"), default=start_frame)
        if start_frame <= frame_index <= end_frame:
            return True
    return False


def _selection_entry_payload(selection: object) -> dict[str, Any]:
    if selection is None:
        return {}
    interval = getattr(selection, "interval", None)
    start_frame = _safe_int(
        getattr(interval, "normalized_start_frame", None),
        default=_safe_int(getattr(interval, "start_frame", None), default=0),
    )
    end_frame = _safe_int(
        getattr(interval, "normalized_end_frame", None),
        default=_safe_int(getattr(interval, "end_frame", None), default=start_frame),
    )
    frame_count = max(0, end_frame - start_frame + 1) if end_frame >= start_frame else 0
    return {
        "selection_id": str(getattr(selection, "selection_id", "") or ""),
        "label": str(getattr(selection, "label", "") or ""),
        "source": str(getattr(selection, "source", "") or ""),
        "tags": list(getattr(selection, "tags", ()) or ()),
        "note": str(getattr(selection, "note", "") or ""),
        "is_draft": bool(getattr(selection, "is_draft", False)),
        "start_frame": start_frame,
        "end_frame": end_frame,
        "frame_count": frame_count,
    }


def _selected_track_item_summary(controller: Any) -> dict[str, Any]:
    getter = getattr(controller, "get_selected_timeline_track_item", None)
    if not callable(getter):
        return {}
    try:
        payload = dict(getter() or {})
    except Exception:
        logger.exception("agent.capture.selected_track_item_failed")
        return {}
    item_payload = payload.get("payload")
    normalized_payload = dict(item_payload) if isinstance(item_payload, Mapping) else {}
    return {
        "track_id": str(payload.get("track_id") or ""),
        "kind": str(normalized_payload.get("kind") or ""),
        "payload": normalized_payload,
    }


def _project_timeline_summary(binding: Any) -> dict[str, Any]:
    getter = getattr(binding, "get_project_timeline_state", None)
    if not callable(getter):
        return {}
    try:
        state = getter()
    except Exception as exc:
        logger.exception("agent.capture.project_timeline_state_failed")
        return {"error": str(exc)}
    if not isinstance(state, Mapping):
        return {}
    clips = state.get("clips")
    sources = state.get("sources")
    return {
        "frame_count": int(state.get("frame_count") or 0),
        "current_frame": int(state.get("current_frame") or 0),
        "clip_count": len(list(clips or ())),
        "source_count": len(list(sources or ())),
    }


def _action_cv_request_payload(binding: Any, controller: Any) -> dict[str, Any]:
    model = getattr(controller, "model", None)
    capture_settings = getattr(model, "capture_settings", None)
    source_settings = getattr(capture_settings, "source_settings", None)
    action_cv_settings = getattr(capture_settings, "action_cv_consumer_settings", None)
    recording_dir = str(
        _call_zeroarg(binding, "get_action_cv_recording_dir", default="") or ""
    ).strip()
    source_type = str(getattr(source_settings, "source_type", "") or "")
    recording_strategy = str(
        getattr(capture_settings, "recording_strategy", "")
        or _call_zeroarg_from_targets((model,), "get_recording_strategy", default="")
        or ""
    )
    settings_payload = {
        "delegate_labeling_llm": bool(
            getattr(action_cv_settings, "delegate_labeling_llm", False)
        ),
        "auto_run_on_recording_stop": bool(
            getattr(action_cv_settings, "auto_run_on_recording_stop", False)
        ),
        "cache_llm_responses_on_disk": bool(
            getattr(action_cv_settings, "cache_llm_responses_on_disk", False)
        ),
        "method_catalog_profile": str(
            getattr(action_cv_settings, "method_catalog_profile", "") or ""
        ),
        "image_privacy_mode": str(
            getattr(action_cv_settings, "image_privacy_mode", "") or ""
        ),
        "llm_response_contract": str(
            getattr(action_cv_settings, "llm_response_contract", "") or ""
        ),
        "execute_llm_plans": bool(
            getattr(action_cv_settings, "execute_llm_plans", False)
        ),
        "require_review_default": bool(
            getattr(action_cv_settings, "require_review_default", False)
        ),
    }
    if source_type != "screen" or recording_strategy != "action_sequence":
        return {
            "available": False,
            "error_code": "agent.capture.action_cv_source_strategy_mismatch",
            "message": (
                QCoreApplication.translate(
                    "AgentMessages",
                    "Action CV rerun доступен только для source=screen и "
                    "recording_strategy=action_sequence.",
                )
            ),
            "recording_dir": recording_dir,
            "settings": settings_payload,
        }
    if not recording_dir:
        return {
            "available": False,
            "error_code": "agent.capture.action_cv_recording_dir_missing",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Для Action CV rerun не найдена папка записи.",
            ),
            "recording_dir": recording_dir,
            "settings": settings_payload,
        }
    return {
        "available": True,
        "recording_dir": recording_dir,
        "settings": settings_payload,
    }


def _action_cv_review_payload(
    capture_state: Mapping[str, Any],
    action_cv: Mapping[str, Any],
) -> dict[str, Any]:
    recording_dir = str(action_cv.get("recording_dir") or "").strip()
    if not recording_dir:
        return {
            "available": False,
            "error_code": "agent.capture.action_cv_recording_dir_missing",
            "message": QCoreApplication.translate(
                "AgentMessages",
                "Action CV review недоступен: не найдена папка записи.",
            ),
            "recording_dir": recording_dir,
        }
    selected = capture_state.get("selected_track_item")
    selected_payload = {}
    if isinstance(selected, Mapping):
        payload = selected.get("payload")
        if isinstance(payload, Mapping):
            selected_payload = dict(payload)
    action_id = str(selected_payload.get("action_id") or "").strip()
    return {
        "available": True,
        "recording_dir": recording_dir,
        "action_id": action_id,
        "selected_action_payload": selected_payload,
    }


def _recording_state(controller: Any) -> str:
    is_recording = getattr(controller, "is_recording", None)
    if callable(is_recording):
        try:
            if bool(is_recording()):
                return "recording"
        except Exception:
            logger.exception("agent.capture.is_recording_failed")
    is_paused = getattr(controller, "is_paused", None)
    if callable(is_paused):
        try:
            if bool(is_paused()):
                return "paused"
        except Exception:
            logger.exception("agent.capture.is_paused_failed")
    source_controller = getattr(controller, "source_controller", None)
    if bool(getattr(source_controller, "is_paused", False)):
        return "paused"
    return "stopped"


def _playback_state(playback_controller: Any) -> str:
    if playback_controller is None:
        return "unknown"
    state_attr = getattr(playback_controller, "playback_state", None)
    if callable(state_attr):
        try:
            return str(state_attr() or "unknown")
        except Exception:
            logger.exception("agent.capture.playback_state_failed")
            return "unknown"
    if isinstance(state_attr, str):
        return state_attr or "unknown"
    return "playing" if bool(getattr(playback_controller, "is_playing", False)) else "stopped"


def _preview_window_opener(controller: Any):
    view = getattr(controller, "view", None)
    ui_manager = getattr(view, "ui_manager", None)
    opener = getattr(ui_manager, "show_preview_window", None)
    return opener if callable(opener) else None


def _last_output_path(controller: Any) -> str:
    return str(getattr(controller, "_last_output_path", "") or "").strip()


def _resolve_export_directory(
    request: ActionRequest,
    spec: ActionSpec,
) -> tuple[Path | None, ActionResult | None]:
    raw = str(
        request.input_payload.get("directory")
        or request.input_payload.get("path")
        or request.input_payload.get("output_dir")
        or ""
    ).strip()
    if not raw:
        logger.error("agent.capture.invalid_export_directory")
        return None, _failed(
            spec,
            "agent.capture.invalid_export_directory",
            QCoreApplication.translate("AgentMessages", "Не указана папка для PNG export."),
        )
    candidate = Path(raw)
    parent = candidate if candidate.exists() and candidate.is_dir() else candidate.parent
    if not str(parent).strip() or not parent.exists():
        logger.error(
            "agent.capture.invalid_export_directory path=%s parent=%s",
            candidate,
            parent,
        )
        return None, _failed(
            spec,
            "agent.capture.invalid_export_directory",
            QCoreApplication.translate(
                "AgentMessages",
                "Папка для PNG export недоступна: parent directory не существует.",
            ),
            {"path": str(candidate)},
        )
    return candidate, None


def _call_zeroarg(binding: Any, name: str, *, default: Any) -> Any:
    func = getattr(binding, name, None)
    if not callable(func):
        return default
    try:
        return func()
    except Exception:
        logger.exception("agent.capture.call_failed name=%s", name)
        return default


def _call_zeroarg_from_targets(
    targets: tuple[Any, ...],
    name: str,
    *,
    default: Any,
) -> Any:
    for target in targets:
        if target is None:
            continue
        func = getattr(target, name, None)
        if not callable(func):
            continue
        try:
            return func()
        except Exception:
            logger.exception("agent.capture.call_failed name=%s", name)
    return default


def _safe_int(value: object, *, default: int) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _exact_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        sign = text[0] if text[0] in {"+", "-"} else ""
        digits = text[1:] if sign else text
        if digits.isascii() and digits.isdigit():
            try:
                return int(text, 10)
            except ValueError:
                return None
    return None


def _capture_source_type_keys() -> tuple[str, ...]:
    return (
        "screen",
        "camera",
        "media_files",
        "video_file",
        "image_sequence",
        "stream",
    )


def _capture_settings_from_controller(controller: Any) -> Any | None:
    model = getattr(controller, "model", None)
    return getattr(model, "capture_settings", None)


def _capture_source_settings_from_state(state: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "source_type": str(state.get("source_type") or ""),
        "source_path": str(state.get("source_path") or ""),
        "source_paths": list(state.get("source_paths") or []),
        "stream_url": str(state.get("stream_url") or ""),
        "camera_index": int(state.get("camera_index") or 0),
        "backend": str(state.get("backend") or ""),
        "auto_start_stream": bool(state.get("auto_start_stream")),
    }


_CAPTURE_SOURCE_SNAPSHOT_KEYS = (
    "source_type",
    "source_path",
    "source_paths",
    "stream_url",
    "camera_index",
    "backend",
    "auto_start_stream",
)


def _normalize_revert_source_snapshot(
    raw: object,
    spec: ActionSpec,
) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping) or any(
        key not in raw for key in _CAPTURE_SOURCE_SNAPSHOT_KEYS
    ):
        return None
    normalized, error = _normalize_source_settings_mapping(raw, spec)
    if error is not None or normalized is None:
        return None
    if set(normalized) != set(_CAPTURE_SOURCE_SNAPSHOT_KEYS):
        return None
    return normalized


def _source_draft_matches(expected: Mapping[str, Any], actual: Mapping[str, Any]) -> bool:
    for key, value in expected.items():
        if key == "source_paths":
            if list(actual.get(key) or []) != list(value or []):
                return False
            continue
        if actual.get(key) != value:
            return False
    return True


def _resolve_source_draft_update(
    request: ActionRequest,
    spec: ActionSpec,
    *,
    state: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    payload = dict(request.input_payload or {})
    source_type = payload.get("source_type", payload.get("type"))
    if source_type is not None:
        payload["source_type"] = source_type
    return _normalize_source_settings_mapping(payload, spec, state=state)


def _normalize_source_settings_mapping(
    payload: Mapping[str, Any],
    spec: ActionSpec,
    *,
    state: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    result: dict[str, Any] = {}
    raw_source_type = payload.get("source_type")
    if raw_source_type is not None:
        normalized_source_type = str(raw_source_type or "").strip().lower()
        aliases = {
            "files": "media_files",
            "file": "media_files",
            "url": "stream",
            "cam": "camera",
        }
        normalized_source_type = aliases.get(normalized_source_type, normalized_source_type)
        if normalized_source_type not in _capture_source_type_keys():
            logger.error("agent.capture.source_type_invalid source_type=%s", raw_source_type)
            return None, _failed(
                spec,
                "agent.capture.source_type_invalid",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture source_type должен быть одним из допустимых значений.",
                ),
                {
                    "source_type": raw_source_type,
                    "allowed_source_types": list(_capture_source_type_keys()),
                },
            )
        result["source_type"] = normalized_source_type
    if "source_path" in payload:
        result["source_path"] = str(payload.get("source_path") or "").strip()
    if "stream_url" in payload:
        result["stream_url"] = str(payload.get("stream_url") or "").strip()
    if "camera_index" in payload:
        camera_index = _exact_int(payload.get("camera_index"))
        if camera_index is None or camera_index < 0:
            logger.error("agent.capture.camera_index_invalid")
            return None, _failed(
                spec,
                "agent.capture.camera_index_invalid",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture camera_index должен быть целым числом >= 0.",
                ),
                {"camera_index": payload.get("camera_index")},
            )
        result["camera_index"] = camera_index
    if "backend" in payload:
        backend = str(payload.get("backend") or "").strip().lower()
        if backend and backend not in {"auto", "msmf", "dshow", "ffmpeg", "gstreamer"}:
            logger.error("agent.capture.backend_invalid backend=%s", backend)
            return None, _failed(
                spec,
                "agent.capture.backend_invalid",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture backend должен быть одним из поддерживаемых значений.",
                ),
                {"backend": backend},
            )
        result["backend"] = backend
    if "auto_start_stream" in payload:
        auto_start_stream = payload.get("auto_start_stream")
        if not isinstance(auto_start_stream, bool):
            logger.error("agent.capture.auto_start_stream_invalid")
            return None, _failed(
                spec,
                "agent.capture.auto_start_stream_invalid",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture auto_start_stream должен быть логическим значением.",
                ),
                {"auto_start_stream": auto_start_stream},
            )
        result["auto_start_stream"] = auto_start_stream
    if "source_paths" in payload:
        source_paths = payload.get("source_paths")
        if source_paths is None:
            result["source_paths"] = []
        elif isinstance(source_paths, list):
            result["source_paths"] = list(source_paths)
        else:
            logger.error("agent.capture.source_paths_invalid")
            return None, _failed(
                spec,
                "agent.capture.source_paths_invalid",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Capture source_paths должен быть списком serializable source specs.",
                ),
                {"source_paths": source_paths},
            )
    if not result:
        logger.error("agent.capture.source_draft_missing")
        details = {"allowed_source_types": list(_capture_source_type_keys())}
        if state is not None:
            details["current_source"] = _capture_source_settings_from_state(state)
        return None, _failed(
            spec,
            "agent.capture.source_draft_missing",
            QCoreApplication.translate(
                "AgentMessages",
                "Не указаны параметры для draft source capture.",
            ),
            details,
        )
    normalized_source_type = str(
        result.get("source_type")
        or (state.get("source_type") if state is not None else "")
        or ""
    )
    if normalized_source_type == "stream":
        stream_url = str(result.get("stream_url") or (state.get("stream_url") if state else "") or "").strip()
        if not stream_url:
            logger.error("agent.capture.stream_url_missing")
            return None, _failed(
                spec,
                "agent.capture.stream_url_missing",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Для source_type=stream нужен stream_url.",
                ),
            )
    if normalized_source_type in {"media_files", "video_file", "image_sequence"}:
        source_path = str(result.get("source_path") or (state.get("source_path") if state else "") or "").strip()
        source_paths = result.get("source_paths")
        if source_paths is None and state is not None:
            source_paths = list(state.get("source_paths") or [])
        if not source_path and not source_paths:
            logger.error("agent.capture.source_path_missing")
            return None, _failed(
                spec,
                "agent.capture.source_path_missing",
                QCoreApplication.translate(
                    "AgentMessages",
                    "Для file-based source нужен source_path или source_paths.",
                ),
            )
    return result, None


def _resolve_capture_fps(
    request: ActionRequest,
    spec: ActionSpec,
) -> tuple[int | None, ActionResult | None]:
    payload = dict(request.input_payload or {})
    raw = payload.get("fps", payload.get("value"))
    if raw in (None, ""):
        logger.error("agent.capture.fps_missing")
        return None, _failed(
            spec,
            "agent.capture.fps_missing",
            QCoreApplication.translate("AgentMessages", "Не указан целевой capture FPS."),
        )
    fps = _exact_int(raw)
    if fps is None or fps < 1 or fps > 60:
        logger.error("agent.capture.fps_out_of_range fps=%s", raw)
        return None, _failed(
            spec,
            "agent.capture.fps_out_of_range",
            QCoreApplication.translate(
                "AgentMessages",
                "Capture FPS должен быть в диапазоне 1..60.",
            ),
            {"fps": raw},
        )
    return int(fps), None


def _failed(
    spec: ActionSpec,
    code: str,
    message: str,
    details: Mapping[str, Any] | None = None,
) -> ActionResult:
    return ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code=code,
        message=message,
        details=details,
    )
