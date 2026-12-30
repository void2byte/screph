"""Agent composition, action authority and event/hint lifecycle."""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import replace
from datetime import datetime, timezone
from time import monotonic
from typing import Any, Callable, Mapping

from screph_process.messages import translate

from .application.task_routes import route_user_task
from .application.task_responses import _unsupported_task_response
from .intents.common import _safe_int
from .action_registry import AgentActionRegistry, build_default_action_registry
from .action_router import AgentActionRouter
from .adapters import build_default_adapters
from .contracts import ActionRequest, ActionResult, ActionRiskLevel, ActionStatus, AgentResponse, ProposedAction
from .codegen_requests import (
    CODEGEN_ACTION_REQUEST_EVENT,
    build_codegen_request_hint_response,
    codegen_owner_request,
    load_pending_codegen_requests,
    reject_codegen_action_request,
    reject_codegen_request_payload,
    resolve_codegen_action_result,
    resolve_codegen_consultation,
)
from .event_normalizer import AgentEvent, normalize_event
from .external import refusals
from .history import AgentHistoryStore
from .hints import (
    AgentHintCandidate,
    build_event_hint_response,
    build_hint_candidate,
)
from .settings_access import AIAgentSettingsAccess, agent_refusal, agent_refusal_text
from .signal_bridge import AgentSignalBinding, AgentSignalBridge

logger = logging.getLogger(__name__)

class AIAgentRuntime:
    """Own attached domain adapters, action policy and passive event state.

    Domain task parsing lives in application.task_routes; threaded conversation
    execution belongs to chat. UI hosts attach their existing public owners.
    """

    def __init__(
        self,
        *,
        settings_manager,
        action_registry: AgentActionRegistry | None = None,
        action_router: AgentActionRouter | None = None,
        history_store: AgentHistoryStore | None = None,
    ) -> None:
        if settings_manager is None:
            raise ValueError("AIAgentRuntime requires settings_manager")
        self.settings_manager = settings_manager
        self.settings_access = AIAgentSettingsAccess(settings_manager)
        self.settings = self.settings_access.load()
        self.history_store = history_store or AgentHistoryStore(
            settings_manager=settings_manager
        )
        registry = action_registry or build_default_action_registry()
        self.action_router = action_router or AgentActionRouter(
            registry=registry,
            adapters=build_default_adapters(settings_manager=settings_manager),
            policy=self.settings.policy,
        )
        self.signal_bridge = AgentSignalBridge(
            event_filter=self._agent_event_ingestion_enabled,
        )
        self._hint_queue: deque[AgentHintCandidate] = deque(maxlen=50)
        self._hint_queue_errors: deque[dict[str, str]] = deque(maxlen=50)
        self._queued_hint_ids: set[str] = set()
        self._queued_hint_group_keys: set[str] = set()
        self._hint_queue_listeners: list[Callable[[], None]] = []
        self._known_codegen_action_request_ids: set[str] = set()
        self._last_codegen_action_request_sync = 0.0
        self.signal_bridge.add_event_sink(self._queue_hint_from_event_sink)
        self._attachments: dict[str, object] = {}
        self.canvas_frame_attachment = None
        from .chat.pending_previews import PendingToolPreviews
        self._pending_tool_previews = PendingToolPreviews()
        from .adapters.chat_coordination import ChatCoordinationAgentAdapter
        self.action_router.adapters["agent_chats"] = ChatCoordinationAgentAdapter(self)
        from .adapters.dialogs import DialogsAgentAdapter
        self.action_router.adapters["dialogs"] = DialogsAgentAdapter()
        self.action_router.adapters["workspace_presentation"].selector_window = self._shown_selector_window

    def attach(self, name: str, controller: object) -> None:
        if not name:
            raise ValueError("Agent attachment name must not be empty")
        self._attachments[name] = controller
        if name == "runtime_workbench":
            from runtime.workbench.owner_port import RunInspectionPort
            from .adapters.run_inspection import RunInspectionAgentAdapter
            from .adapters.run_inspection_schemas import run_inspection_specs

            previous = self.action_router.adapters.get("runtime_workbench")
            port = RunInspectionPort(controller) if controller is not None else None
            adapter = RunInspectionAgentAdapter(port)
            self.action_router.registry.replace_owner_specs("runtime_workbench", run_inspection_specs(port))
            if isinstance(previous, RunInspectionAgentAdapter):
                previous.revoke()
            self.action_router.adapters["runtime_workbench"] = adapter
        if name in {"selector_canvas", "canvas"}:
            from .adapters.project_data import ProjectDataAgentAdapter
            from .adapters.tree_modules import TreeModulesAgentAdapter
            from .adapters.selector_commands import SelectorCommandsAgentAdapter
            from .adapters.base import MissingAttachmentAgentAdapter
            from .adapters.canvas_project_map import CanvasMapAgentAdapter

            project_map = getattr(controller, "project_map", None)
            installed = self.action_router.adapters.get("canvas_project_map")
            if project_map is not None:
                if not isinstance(installed, CanvasMapAgentAdapter) or installed.owner is not project_map:
                    self.action_router.adapters["canvas_project_map"] = CanvasMapAgentAdapter(project_map)
            elif isinstance(installed, CanvasMapAgentAdapter):
                self.action_router.adapters["canvas_project_map"] = MissingAttachmentAgentAdapter(
                    key="canvas_project_map", competence="canvas", required_attachment="selector_canvas")
            current = self.action_router.adapters.get("selector_commands")
            if not isinstance(current, SelectorCommandsAgentAdapter) or current.canvas is not controller:
                self.action_router.adapters["selector_commands"] = SelectorCommandsAgentAdapter(controller)
                from .adapters.canvas_frames import CanvasFrameAttachmentPort

                self.canvas_frame_attachment = CanvasFrameAttachmentPort(controller)
                from .adapters.canvas_regions import CanvasRegionsAgentAdapter

                self.action_router.adapters["canvas_regions"] = CanvasRegionsAgentAdapter(
                    controller, frames=self.canvas_frame_attachment,
                    element_commands=self.action_router.adapters["selector_commands"].commands,
                    check_policy=self._require_canvas_image_policy,
                )
                from .adapters.canvas_crops import CanvasCropsAgentAdapter
                from .adapters.canvas_geometry import CanvasGeometryAgentAdapter
                from .adapters.canvas_markup_transfer import CanvasMarkupTransferAgentAdapter
                from .adapters.canvas_annotations import CanvasAnnotationsAgentAdapter
                from .adapters.canvas_history import CanvasHistoryAgentAdapter
                from .adapters.canvas_features import CanvasFeaturesAgentAdapter
                from .adapters.canvas_relations import CanvasRelationsAgentAdapter
                from .adapters.project_workflow import ProjectWorkflowAgentAdapter

                commands = self.action_router.adapters["selector_commands"].commands
                self.action_router.adapters["canvas_crops"] = CanvasCropsAgentAdapter(
                    frames=self.canvas_frame_attachment, check_policy=self._require_canvas_image_policy)
                self.action_router.adapters["canvas_geometry"] = CanvasGeometryAgentAdapter(
                    controller, element_commands=commands)
                self.action_router.adapters["canvas_markup_transfer"] = CanvasMarkupTransferAgentAdapter(
                    controller, element_commands=commands)
                self.action_router.adapters["canvas_annotations"] = CanvasAnnotationsAgentAdapter(
                    controller, element_commands=commands)
                self.action_router.adapters["canvas_history"] = CanvasHistoryAgentAdapter(
                    controller, element_commands=commands)
                self.action_router.adapters["canvas_features"] = CanvasFeaturesAgentAdapter(
                    controller, element_commands=commands, frames=self.canvas_frame_attachment,
                    check_policy=self._require_canvas_image_policy)
                self.action_router.adapters["canvas_relations"] = CanvasRelationsAgentAdapter(
                    controller, element_commands=commands)
                self.action_router.adapters["project_workflow"] = ProjectWorkflowAgentAdapter(
                    controller, element_commands=commands)
            self.action_router.adapters["tree_modules"] = (
                TreeModulesAgentAdapter(
                    canvas_controller=controller,
                    settings_manager=self.settings_manager,
                )
            )
            self.action_router.adapters["project_data"] = ProjectDataAgentAdapter(
                canvas_controller=controller,
            )
        if name in {"cv", "cv_panel"}:
            from .adapters.cv import CVAgentAdapter
            from .adapters.cv_auto_tune import CVAutoTuneAgentAdapter

            current_cv_adapter = self.action_router.adapters.get("cv")
            if not (
                isinstance(current_cv_adapter, CVAgentAdapter)
                and current_cv_adapter.cv is controller
            ):
                self.action_router.adapters["cv"] = CVAgentAdapter(controller)
                self.action_router.adapters["cv_auto_tune"] = CVAutoTuneAgentAdapter(controller)
        if name in {"selector_canvas", "canvas", "cv", "cv_panel"}:
            from .adapters.project_target import ProjectTargetAgentAdapter
            from .adapters.cv_reference_image import CVReferenceImageAgentAdapter
            panel = self._attachments.get("cv") or self._attachments.get("cv_panel")
            canvas = self._attachments.get("selector_canvas") or self._attachments.get("canvas")
            cv_adapter = self.action_router.adapters.get("cv")
            reference_adapter = self.action_router.adapters.get("cv_reference_image")
            if canvas is not None and panel is not None and (
                not isinstance(reference_adapter, CVReferenceImageAgentAdapter)
                or reference_adapter.canvas is not canvas
                or reference_adapter.cv_adapter is not cv_adapter
            ):
                self.action_router.adapters["cv_reference_image"] = CVReferenceImageAgentAdapter(
                    canvas, cv_adapter=cv_adapter,
                    element_commands=self.action_router.adapters["selector_commands"].commands,
                    frames=self.canvas_frame_attachment, check_policy=self._require_canvas_image_policy)
            current_target = self.action_router.adapters.get("project_target")
            if (not isinstance(current_target, ProjectTargetAgentAdapter)
                    or current_target.panel is not panel or current_target.canvas_controller is not canvas):
                self.action_router.adapters["project_target"] = ProjectTargetAgentAdapter(
                    panel=panel, canvas_controller=canvas)
        if name in {"capture", "screen_capture_widget", "main_window", "selector_main_window"}:
            self._refresh_capture_adapter()
        if name in {"main_window", "selector_main_window"}:
            self._refresh_automation_adapter()
            from .adapters.image_edit import ImageEditAgentAdapter

            current_edit = self.action_router.adapters.get("image_edit")
            if not isinstance(current_edit, ImageEditAgentAdapter) or current_edit.main_window is not controller:
                self.action_router.adapters["image_edit"] = ImageEditAgentAdapter(controller)
            from .adapters.screen_snip import ScreenSnipAgentAdapter

            current_snip = self.action_router.adapters.get("screen_snip")
            if not isinstance(current_snip, ScreenSnipAgentAdapter) or current_snip.main_window is not controller:
                self.action_router.adapters["screen_snip"] = ScreenSnipAgentAdapter(controller)
            from .adapters.action_recording import ActionRecordingAgentAdapter

            current_recording = self.action_router.adapters.get("action_recording")
            if (not isinstance(current_recording, ActionRecordingAgentAdapter)
                    or current_recording.main_window is not controller):
                self.action_router.adapters["action_recording"] = ActionRecordingAgentAdapter(controller)
            from .adapters.learning_datasets import LearningDatasetAgentAdapter

            self.action_router.adapters["learning_dataset"] = LearningDatasetAgentAdapter(controller)
            from .adapters.learning_workspace import LearningWorkspaceAgentAdapter
            current_learning = self.action_router.adapters.get("learning_workspace")
            if not isinstance(current_learning, LearningWorkspaceAgentAdapter) or current_learning.host is not controller:
                self.action_router.adapters["learning_workspace"] = LearningWorkspaceAgentAdapter(controller)
        if name in {"settings_window", "settings_main_window", "main_window"}:
            self._refresh_settings_dependencies_adapter()
            self._refresh_runtime_dependencies_adapter()
            self._refresh_account_crash_support_adapters()
            self._refresh_voice_adapter()
            llm_adapter = self.action_router.adapters.get("llm_diagnostics")
            attach_llm_host = getattr(llm_adapter, "attach_host_main_window", None)
            if callable(attach_llm_host):
                attach_llm_host(controller)
        if name in {"agent_workspace_opener", "selector_main_window"}:
            self._refresh_voice_adapter()

    def _agent_event_ingestion_enabled(self, _event: AgentEvent) -> bool:
        """Reject passive agent activity while the agent is disabled."""
        settings = self.settings_access.load()
        self.settings = settings
        self.action_router.policy = settings.policy
        return settings.enabled

    def attach_signal_source(self, name: str, source: object) -> None:
        self.signal_bridge.attach_source(name, source)

    def bind_signal(
        self,
        *,
        source_name: str,
        signal_name: str,
        event_kind: str,
        payload_builder=None,
        subject: str = "",
        project_ref: str = "",
        ui_ref: str = "",
        metadata=None,
    ) -> AgentSignalBinding:
        return self.signal_bridge.bind_signal(
            source_name=source_name,
            signal_name=signal_name,
            event_kind=event_kind,
            payload_builder=payload_builder,
            subject=subject,
            project_ref=project_ref,
            ui_ref=ui_ref,
            metadata=metadata,
        )

    def publish_event(
        self,
        *,
        kind: str,
        source: str,
        payload=None,
        subject: str = "",
        project_ref: str = "",
        ui_ref: str = "",
        metadata=None,
        event_id: str = "",
        timestamp: str = "",
    ) -> AgentEvent:
        event = normalize_event(
            kind,
            source,
            payload,
            subject=subject,
            project_ref=project_ref,
            ui_ref=ui_ref,
            metadata=metadata,
            event_id=event_id,
            timestamp=timestamp,
        )
        self.signal_bridge.publish(event)
        return event

    def recent_events(self, *, limit: int | None = None) -> tuple[AgentEvent, ...]:
        return self.signal_bridge.events(limit=limit)

    def recent_event_errors(self, *, limit: int | None = None) -> tuple[dict, ...]:
        return self.signal_bridge.errors(limit=limit)

    def recent_hint_queue_errors(
        self,
        *,
        limit: int | None = None,
    ) -> tuple[dict[str, str], ...]:
        items = tuple(self._hint_queue_errors)
        if limit is None:
            return items
        return items[-max(0, int(limit)) :]

    def build_hint_for_event(
        self,
        event: AgentEvent | None = None,
    ) -> AgentResponse:
        target = event
        if target is None:
            events = self.recent_events(limit=1)
            target = events[-1] if events else None
        if target is None:
            return AgentResponse(
                diagnostics={
                    "code": "agent.hint_no_event",
                }
            )
        self.settings = self.settings_access.load()
        self.action_router.policy = self.settings.policy
        if target.kind == CODEGEN_ACTION_REQUEST_EVENT:
            response = build_codegen_request_hint_response(
                target,
                registry=self.action_router.registry,
                policy=self.action_router.policy,
            )
            return self._preview_codegen_request_response(response)
        return build_event_hint_response(
            target,
            registry=self.action_router.registry,
            policy=self.action_router.policy,
            proactive_enabled=self.settings.proactive_enabled,
        )

    def _preview_codegen_request_response(
        self,
        response: AgentResponse,
    ) -> AgentResponse:
        actions = tuple(response.proposed_actions or ())
        if not actions:
            return response
        previewed: list[ProposedAction] = []
        for action in actions:
            result = self.preview_action(
                ActionRequest(
                    kind=action.kind,
                    input_payload=dict(action.input_payload or {}),
                    request_id=action.action_id,
                )
            )
            if result.status is not ActionStatus.PREVIEW:
                return replace(
                    response,
                    answer=translate(
                        "AgentMessages", "{answer}\n\nПредпросмотр заблокирован: {reason}"
                    ).format(answer=response.answer, reason=result.message or result.error_code),
                    proposed_actions=(),
                    diagnostics={
                        **dict(response.diagnostics or {}),
                        "code": "agent.codegen.action_request_preview_failed",
                        "preview_status": result.status.value,
                        "preview_error_code": result.error_code,
                    },
                )
            previewed.append(
                replace(
                    action,
                    human_summary=result.message or action.human_summary,
                    preview_payload=dict(result.preview_payload or {}),
                    preview_token=result.preview_token,
                )
            )
        return replace(response, proposed_actions=tuple(previewed))

    def queue_hint_for_event(
        self,
        event: AgentEvent | None = None,
    ) -> AgentHintCandidate | None:
        target = event
        if target is None:
            events = self.recent_events(limit=1)
            target = events[-1] if events else None
        if target is None:
            return None
        response = self.build_hint_for_event(target)
        candidate = build_hint_candidate(target, response)
        if candidate is None:
            return None
        if candidate.hint_id in self._queued_hint_ids:
            return None
        coalesced = self._coalesce_similar_hint(candidate)
        if coalesced is not None:
            self._notify_hint_queue_changed()
            return coalesced
        if len(self._hint_queue) == self._hint_queue.maxlen and self._hint_queue:
            evicted = self._hint_queue[0]
            self._queued_hint_ids.discard(evicted.hint_id)
            self._queued_hint_group_keys.discard(evicted.group_key)
        self._hint_queue.append(candidate)
        self._queued_hint_ids.add(candidate.hint_id)
        self._queued_hint_group_keys.add(candidate.group_key)
        self._notify_hint_queue_changed()
        return candidate

    def pending_hints(
        self,
        *,
        limit: int | None = None,
    ) -> tuple[AgentHintCandidate, ...]:
        self.sync_codegen_action_requests()
        items = tuple(self._hint_queue)
        if limit is None:
            return items
        return items[-max(0, int(limit)) :]

    def pending_hint_digest(self) -> dict[str, Any]:
        hints = tuple(self._hint_queue)
        categories: dict[str, int] = {}
        sources: dict[str, int] = {}
        max_priority = 0
        repeated_count = 0
        escalated_count = 0
        for hint in hints:
            category = str(hint.category or "general")
            source = str(hint.source or "agent")
            categories[category] = categories.get(category, 0) + 1
            sources[source] = sources.get(source, 0) + 1
            priority = _safe_int(hint.priority, default=50)
            max_priority = max(max_priority, priority)
            occurrence_count = max(1, _safe_int(hint.occurrence_count, default=1))
            if occurrence_count > 1:
                repeated_count += 1
            diagnostics = dict(hint.response.diagnostics or {})
            if diagnostics.get("repeated_hint") is True:
                escalated_count += 1
        return {
            "total": len(hints),
            "categories": dict(sorted(categories.items())),
            "sources": dict(sorted(sources.items())),
            "max_priority": max_priority,
            "repeated_count": repeated_count,
            "escalated_count": escalated_count,
        }

    def consume_hint(self, hint_id: str) -> AgentHintCandidate | None:
        target = str(hint_id or "").strip()
        if not target:
            return None
        kept: deque[AgentHintCandidate] = deque(maxlen=self._hint_queue.maxlen)
        consumed: AgentHintCandidate | None = None
        for candidate in self._hint_queue:
            if candidate.hint_id == target and consumed is None:
                consumed = AgentHintCandidate(
                    hint_id=candidate.hint_id,
                    event_id=candidate.event_id,
                    event_kind=candidate.event_kind,
                    source=candidate.source,
                    response=candidate.response,
                    created_at=candidate.created_at,
                    status="consumed",
                    category=candidate.category,
                    priority=candidate.priority,
                    group_key=candidate.group_key,
                    occurrence_count=candidate.occurrence_count,
                    last_event_id=candidate.last_event_id,
                    last_seen_at=candidate.last_seen_at,
                )
                continue
            kept.append(candidate)
        if consumed is not None:
            self._hint_queue = kept
            self._queued_hint_ids.discard(target)
            self._queued_hint_group_keys.discard(consumed.group_key)
            self._notify_hint_queue_changed()
        return consumed

    def prune_stale_hints(
        self,
        *,
        max_age_seconds: int,
        now: datetime | str | None = None,
    ) -> tuple[AgentHintCandidate, ...]:
        max_age = max(0, int(max_age_seconds))
        reference = _coerce_datetime(now) if now is not None else _utc_now_datetime()
        kept: deque[AgentHintCandidate] = deque(maxlen=self._hint_queue.maxlen)
        pruned: list[AgentHintCandidate] = []
        for candidate in self._hint_queue:
            created_at = _coerce_datetime(candidate.created_at)
            age_seconds = max(0.0, (reference - created_at).total_seconds())
            if age_seconds > max_age:
                pruned.append(candidate)
                self._queued_hint_ids.discard(candidate.hint_id)
                self._queued_hint_group_keys.discard(candidate.group_key)
                continue
            kept.append(candidate)
        if pruned:
            self._hint_queue = kept
            self._notify_hint_queue_changed()
        return tuple(pruned)

    def clear_hints(self) -> None:
        had_items = bool(self._hint_queue or self._queued_hint_ids)
        self._hint_queue.clear()
        self._queued_hint_ids.clear()
        self._queued_hint_group_keys.clear()
        if had_items:
            self._notify_hint_queue_changed()

    def add_hint_queue_listener(self, listener: Callable[[], None]) -> None:
        if not callable(listener):
            raise TypeError("Agent hint queue listener must be callable")
        if listener not in self._hint_queue_listeners:
            self._hint_queue_listeners.append(listener)

    def remove_hint_queue_listener(self, listener: Callable[[], None]) -> None:
        if listener in self._hint_queue_listeners:
            self._hint_queue_listeners.remove(listener)

    def _notify_hint_queue_changed(self) -> None:
        for listener in tuple(self._hint_queue_listeners):
            try:
                listener()
            except Exception as exc:
                self._hint_queue_errors.append(
                    {
                        "code": "agent.runtime.hint_queue_listener_failed",
                        "message": str(exc),
                        "listener": repr(listener),
                    }
                )
                logger.exception("agent.runtime.hint_queue_listener_failed")

    def _coalesce_similar_hint(
        self,
        candidate: AgentHintCandidate,
    ) -> AgentHintCandidate | None:
        group_key = str(candidate.group_key or "").strip()
        if not group_key or group_key not in self._queued_hint_group_keys:
            return None
        kept: deque[AgentHintCandidate] = deque(maxlen=self._hint_queue.maxlen)
        updated: AgentHintCandidate | None = None
        for existing in self._hint_queue:
            if existing.group_key == group_key and updated is None:
                occurrence_count = max(1, int(existing.occurrence_count)) + 1
                updated = replace(
                    existing,
                    occurrence_count=occurrence_count,
                    last_event_id=candidate.event_id,
                    last_seen_at=candidate.created_at,
                )
                updated = self._escalate_repeated_hint_if_needed(updated)
                kept.append(updated)
                continue
            kept.append(existing)
        if updated is not None:
            self._hint_queue = kept
            return updated
        return None

    def _escalate_repeated_hint_if_needed(
        self,
        candidate: AgentHintCandidate,
    ) -> AgentHintCandidate:
        try:
            settings = self.settings_access.load()
            threshold = max(
                1,
                int(settings.proactive_repeat_escalation_count),
            )
            boost = max(
                0,
                min(100, int(settings.proactive_repeat_priority_boost)),
            )
        except Exception:
            logger.exception("agent.runtime.repeat_hint_settings_failed")
            threshold = 3
            boost = 15
        occurrence_count = max(1, int(candidate.occurrence_count))
        if occurrence_count < threshold:
            return candidate
        priority = max(
            int(candidate.priority),
            min(100, int(candidate.priority) + boost),
        )
        diagnostics = dict(candidate.response.diagnostics or {})
        diagnostics.update(
            {
                "repeated_hint": True,
                "repeat_escalation_threshold": threshold,
                "repeat_priority_boost": boost,
                "occurrence_count": occurrence_count,
                "last_event_id": candidate.last_event_id,
            }
        )
        response = replace(candidate.response, diagnostics=diagnostics)
        return replace(
            candidate,
            response=response,
            priority=priority,
        )

    def _queue_hint_from_event_sink(self, event: AgentEvent) -> None:
        self.queue_hint_for_event(event)

    def _refresh_capture_adapter(self) -> None:
        from .adapters.capture import CaptureAgentAdapter

        main_window = (
            self._attachments.get("main_window")
            or self._attachments.get("selector_main_window")
        )
        capture_widget = (
            self._attachments.get("capture")
            or self._attachments.get("screen_capture_widget")
            or getattr(main_window, "screen_capture_widget", None)
        )
        if capture_widget is None and main_window is None:
            return
        self.action_router.adapters["capture"] = CaptureAgentAdapter(
            capture_widget,
            host_main_window=main_window,
        )
        from .adapters.timeline_authoring import TimelineAuthoringAgentAdapter

        self.action_router.adapters["timeline_authoring"] = TimelineAuthoringAgentAdapter(
            self.action_router.adapters["capture"])

    def _refresh_settings_dependencies_adapter(self) -> None:
        from .adapters.settings_dependencies import SettingsDependenciesAgentAdapter

        main_window = (
            self._attachments.get("settings_main_window")
            or self._attachments.get("settings_window")
            or self._attachments.get("main_window")
        )
        current = self.action_router.adapters.get("settings_dependencies")
        if (isinstance(current, SettingsDependenciesAgentAdapter)
                and current.settings_manager is self.settings_manager
                and current.host_main_window is main_window):
            return
        self.action_router.adapters["settings_dependencies"] = (
            SettingsDependenciesAgentAdapter(
                settings_manager=self.settings_manager,
                host_main_window=main_window,
            )
        )

    def _refresh_runtime_dependencies_adapter(self) -> None:
        from .adapters.runtime_dependencies import RuntimeDependenciesAgentAdapter

        main_window = (
            self._attachments.get("settings_main_window")
            or self._attachments.get("settings_window")
            or self._attachments.get("main_window")
        )
        self.action_router.adapters["runtime_dependencies"] = (
            RuntimeDependenciesAgentAdapter(
                settings_manager=self.settings_manager,
                host_main_window=main_window,
            )
        )

    def _refresh_automation_adapter(self) -> None:
        from .adapters.automation_runtime import AutomationRuntimeAgentAdapter

        main_window = (
            self._attachments.get("selector_main_window")
            or self._attachments.get("main_window")
        )
        self.action_router.adapters["automation_runtime"] = (
            AutomationRuntimeAgentAdapter(
                settings_manager=self.settings_manager,
                host_main_window=main_window,
            )
        )

    def _refresh_voice_adapter(self) -> None:
        from .adapters.voice import VoiceAgentAdapter

        main_window = (
            self._attachments.get("settings_main_window")
            or self._attachments.get("settings_window")
            or self._attachments.get("selector_main_window")
            or self._attachments.get("main_window")
        )
        self.action_router.adapters["voice"] = VoiceAgentAdapter(
            settings_manager=self.settings_manager,
            host_main_window=main_window,
            agent_workspace_opener=self._attachments.get(
                "agent_workspace_opener"
            ),
        )

    def _refresh_account_crash_support_adapters(self) -> None:
        from .adapters.account_crash_support import (
            CrashSupportAgentAdapter,
            I18nDocsAgentAdapter,
            UpdatesAgentAdapter,
        )

        main_window = (
            self._attachments.get("settings_main_window")
            or self._attachments.get("settings_window")
            or self._attachments.get("main_window")
        )
        self.action_router.adapters["updates"] = UpdatesAgentAdapter(
            settings_manager=self.settings_manager,
            host_main_window=main_window,
        )
        self.action_router.adapters["crash_support"] = CrashSupportAgentAdapter(
            settings_manager=self.settings_manager,
            host_main_window=main_window,
        )
        self.action_router.adapters["i18n_docs"] = I18nDocsAgentAdapter(
            settings_manager=self.settings_manager,
            host_main_window=main_window,
        )

    def preview_action(self, request: ActionRequest) -> ActionResult:
        result = self._tool_settings_error(request) or self.action_router.preview(codegen_owner_request(request))
        self._record_action_history("preview", request, result)
        return result

    def apply_action(self, request: ActionRequest) -> ActionResult:
        result = self._tool_settings_error(request) or self.action_router.apply(codegen_owner_request(request))
        try:
            resolve_codegen_action_result(request, result)
        except Exception as exc:
            logger.exception(
                "agent.codegen.action_resolution_failed kind=%s",
                request.kind,
            )
            result = replace(
                result,
                output_payload={
                    **dict(result.output_payload or {}),
                    "codegen_action_resolution": {
                        "status": "failed",
                        "error": str(exc),
                    },
                },
                warnings=tuple(result.warnings or ())
                + ("agent.codegen.action_resolution_failed",),
            )
        self._record_action_history("apply", request, result)
        return result

    def _tool_settings_error(self, request: ActionRequest) -> ActionResult | None:
        """Recheck mutation opt-in at confirmation, including older plans.

        Hosts can inspect their read-only diagnostics while Agent is off.
        Reads of Screph's own model separately require opt-in in AgentToolSession.
        """
        spec = self.action_router.registry.get(request.kind)
        if spec is not None:
            from .ui.application_bindings import unavailable_application_owner
            if unavailable_application_owner(self, spec.adapter_key):
                from PySide6.QtCore import QCoreApplication
                return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                    code="agent.application.owner_closed", message=QCoreApplication.translate(
                        "AgentApplication", "Окно закрыто. Отправьте запрос заново после открытия окна."))
        if spec is None or spec.input_schema is None:
            return None
        from PySide6.QtCore import QCoreApplication

        settings = self.settings_access.load()
        self.settings = settings
        self.action_router.policy = settings.policy
        details = {}
        if not settings.policy.is_action_enabled(spec.kind):
            code = "agent.action_disabled"
            message = QCoreApplication.translate("AgentToolSession", "Это действие отключено пользователем в настройках агента.")
        elif spec.risk_level == ActionRiskLevel.READ_ONLY:
            return None
        elif code := (agent_refusal(settings, request.context)
                      or (agent_refusal(settings) if spec.needs_screph_agent else "")):
            message, details = agent_refusal_text(code), refusals.explanation(code)
        elif not self.settings_access.competence_enabled(spec.competence):
            code = "agent.competence_disabled"
            message = QCoreApplication.translate("AgentToolSession", "Эта компетенция отключена в настройках.")
        else:
            return None
        if request.preview_token:
            adapter = self.action_router.adapters.get(spec.adapter_key)
            discard = getattr(adapter, "discard_preview_token", None)
            if callable(discard):
                discard(request.preview_token)
        return ActionResult.blocked(kind=spec.kind, competence=spec.competence, code=code, message=message,
                                    details=details)

    def reject_codegen_agent_action(self, request: ActionRequest) -> bool:
        return reject_codegen_action_request(request) is not None

    def reject_codegen_action_request_hint(self, event_id: str) -> bool:
        target = str(event_id or "").strip()
        for event in reversed(self.recent_events(limit=200)):
            if event.event_id != target or event.kind != CODEGEN_ACTION_REQUEST_EVENT:
                continue
            request = event.payload.get("request")
            if not isinstance(request, Mapping):
                raise ValueError("Codegen action request event has no request payload")
            reject_codegen_request_payload(request)
            return True
        return False

    def resolve_codegen_consultation_answer(
        self,
        context_payload: Mapping[str, Any],
        *,
        answer: str,
    ) -> bool:
        return (
            resolve_codegen_consultation(context_payload, answer=answer) is not None
        )

    # Listing the requests starts the Pro Agent process and waits for it on
    # the calling (GUI) thread. Passive readers of the hint queue, such as the
    # launcher button repainted with a panel, must not do that every step.
    CODEGEN_ACTION_REQUEST_POLL_SECONDS = 10.0

    def sync_codegen_action_requests(self, *, force: bool = False) -> int:
        self.settings = self.settings_access.load()
        if not self.settings.enabled:
            return 0
        now = monotonic()
        if (not force and now - self._last_codegen_action_request_sync
                < self.CODEGEN_ACTION_REQUEST_POLL_SECONDS):
            return 0
        self._last_codegen_action_request_sync = now
        try:
            requests = load_pending_codegen_requests(limit=200)
        except Exception as exc:
            logger.exception("agent.codegen.action_request_sync_failed")
            self._hint_queue_errors.append(
                {
                    "event_id": "",
                    "event_kind": CODEGEN_ACTION_REQUEST_EVENT,
                    "error": str(exc),
                }
            )
            return 0

        active_ids = {
            str(request.get("request_id") or "").strip()
            for request in requests
            if str(request.get("request_id") or "").strip()
        }
        self._remove_terminal_codegen_request_hints(active_ids)
        queued = 0
        for request in requests:
            request_id = str(request.get("request_id") or "").strip()
            if not request_id or request_id in self._known_codegen_action_request_ids:
                continue
            self._known_codegen_action_request_ids.add(request_id)
            try:
                self.publish_event(
                    kind=CODEGEN_ACTION_REQUEST_EVENT,
                    source="codegen.agent",
                    payload={"request": dict(request)},
                    subject=f"codegen_action_request:{request_id}",
                    project_ref=str(request.get("project_path") or ""),
                    ui_ref="codegen.requests",
                    event_id=request_id,
                    timestamp=str(request.get("created_at") or ""),
                )
                queued += 1
            except Exception:
                self._known_codegen_action_request_ids.discard(request_id)
                raise
        return queued

    def _remove_terminal_codegen_request_hints(self, active_ids: set[str]) -> None:
        terminal_ids = self._known_codegen_action_request_ids - active_ids
        if not terminal_ids:
            return
        kept: deque[AgentHintCandidate] = deque(maxlen=self._hint_queue.maxlen)
        changed = False
        for candidate in self._hint_queue:
            if (
                candidate.event_kind == CODEGEN_ACTION_REQUEST_EVENT
                and candidate.event_id in terminal_ids
            ):
                self._queued_hint_ids.discard(candidate.hint_id)
                self._queued_hint_group_keys.discard(candidate.group_key)
                changed = True
                continue
            kept.append(candidate)
        self._hint_queue = kept
        self._known_codegen_action_request_ids.difference_update(terminal_ids)
        if changed:
            self._notify_hint_queue_changed()

    def discard_preview_token(
        self,
        preview_token: str,
        *,
        adapter_key: str = "cv",
    ) -> bool:
        adapter = self.action_router.adapters.get(str(adapter_key or "").strip())
        discard = getattr(adapter, "discard_preview_token", None)
        if not callable(discard):
            return False
        return bool(discard(preview_token))

    def revert_action(
        self,
        revert_token,
        *,
        context=None,
        confirmed: bool = True,
        request_id: str = "",
    ) -> ActionResult:
        token = dict(revert_token or {})
        kind = str(token.get("kind") or "agent.revert")
        adapter_key = str(token.get("adapter_key") or token.get("adapter") or "")
        adapter = self.action_router.adapters.get(adapter_key)
        if adapter is None:
            logger.error(
                "agent.runtime.revert_adapter_missing kind=%s adapter_key=%s competence=%s",
                kind,
                adapter_key or "unknown",
                str(token.get("competence") or "agent"),
            )
            result = ActionResult.not_implemented(
                kind=kind,
                competence=str(token.get("competence") or "agent"),
                adapter_key=adapter_key or "unknown",
            )
        else:
            revert = getattr(adapter, "revert", None)
            if not callable(revert):
                logger.error(
                    "agent.runtime.revert_not_supported kind=%s adapter_key=%s competence=%s",
                    kind,
                    adapter_key or getattr(adapter, "key", "unknown"),
                    str(getattr(adapter, "competence", "agent")),
                )
                result = ActionResult(
                    status=ActionStatus.FAILED,
                    kind=kind,
                    competence=str(getattr(adapter, "competence", "agent")),
                    message=(
                        "Agent action cannot be reverted because the adapter "
                        "does not implement revert."
                    ),
                    output_payload={
                        "adapter_key": adapter_key,
                        "failure_reason": "revert_not_implemented",
                    },
                    error_code="agent.revert_not_implemented",
                )
            else:
                result = revert(token, context=context)
        request = ActionRequest(
            kind=kind,
            input_payload={"revert_token": token},
            context=context,
            confirmed=confirmed,
            request_id=request_id,
        )
        self._record_action_history("revert", request, result)
        return result

    def accept_user_task(self, text: str, *, source: str, context=None) -> AgentResponse:
        cleaned = str(text or "").strip()
        if not cleaned:
            return AgentResponse(
                answer="",
                warnings=("Empty agent task was ignored.",),
                diagnostics={"code": "agent.empty_task", "source": source},
            )
        deterministic = route_user_task(
            self, cleaned,
            source=source,
            context=context,
        )
        if deterministic is not None:
            return deterministic
        return _unsupported_task_response(cleaned, source=source, context=context)

    def create_tool_session(self, request, context):
        from .chat.tool_session import AgentToolSession

        session = AgentToolSession(self, request, context)
        return session if session.catalog else None

    def register_tool_preview(self, request, **authority):
        from .chat.pending_previews import require_preview_gui_thread
        require_preview_gui_thread()
        self._pending_tool_previews.register(request, **authority)

    def accept_preview_first_save(self, *, session_id, turn_id, task_id, path):
        from .chat.pending_previews import require_preview_gui_thread
        require_preview_gui_thread()
        self._pending_tool_previews.accept_first_save(
            self.action_router.adapters, session_id=session_id, turn_id=turn_id, task_id=task_id, path=path)

    def take_tool_preview(self, token, request, *, turn_id, task_id, context):
        from .chat.pending_previews import require_preview_gui_thread
        require_preview_gui_thread()
        pending = self._pending_tool_previews.take(token, request, turn_id=turn_id, task_id=task_id)
        if pending is not None:
            try:
                pending.require_current(self, context)
            except (ValueError, RuntimeError, LookupError):
                self._pending_tool_previews._release(pending)
                raise
            return replace(pending.request, confirmed=request.confirmed, preview_token=token)
        return None

    def discard_tool_previews(self, *, token="", session_id=""):
        from .chat.pending_previews import require_preview_gui_thread
        require_preview_gui_thread()
        self._pending_tool_previews.discard(token=token, session_id=session_id)

    def _require_image_policy(self, competence=""):
        """What the person allows to be sent. Who may receive it is checked at delivery, in AgentToolSession."""
        from .chat.transient_images import IMAGE_MODES, AgentImageError

        settings = self.settings_access.load()
        if competence and not self.settings_access.competence_enabled(competence):
            raise AgentImageError("agent.competence_disabled")
        if not settings.allow_images or settings.context_payload_mode not in IMAGE_MODES:
            raise AgentImageError("agent.images_disabled")

    def _require_canvas_image_policy(self):
        from .chat.transient_images import AgentImageError

        self._require_image_policy("canvas")
        if self.canvas_frame_attachment is None:
            raise AgentImageError("canvas.frame_source_unavailable")

    def capture_canvas_frame(self):
        self._require_canvas_image_policy()
        return self.canvas_frame_attachment.capture()

    def require_delivered_image(self, image):
        """What the agent was given. A frame of Canvas stays valid while the person looks at another one."""
        if image.source.get("kind") == "canvas":
            return self._require_canvas_image_policy()
        self.require_current_canvas_frame(image)

    def require_current_canvas_frame(self, image):
        from .chat.transient_images import MESSAGE_PICTURE

        if image.source.get("kind") == MESSAGE_PICTURE:  # the person saw it like this; it follows no owner
            return self._require_image_policy()
        if image.source.get("kind") == "camera_equipment":
            from .chat.transient_images import AgentImageError
            self._require_image_policy("camera_calibration")
            adapter = self.action_router.adapters.get("camera_calibration")
            if adapter is None:
                raise AgentImageError("agent.images_disabled")
            try:
                adapter.require_current_image(image)
            except (ValueError, RuntimeError) as exc:
                raise AgentImageError("camera.equipment_image_stale") from exc
            return
        if image.source.get("kind") == "sequence_frame":
            self._require_image_policy("cv")
            from .chat.transient_images import AgentImageError
            try:
                self.action_router.adapters["cv"].sequence.require_current_image(image)
            except (ValueError, RuntimeError, AttributeError, KeyError) as exc:
                raise AgentImageError("agent.sequence.image_stale") from exc
            return
        self._require_canvas_image_policy()
        self.canvas_frame_attachment.require_current(image)

    def prepare_sequence_frames(self):
        """GUI-only frozen sample preparation; decoding belongs to a worker."""
        self._require_image_policy("cv")
        return self.action_router.adapters["cv"].sequence.prepare_images()

    def accept_sequence_frames(self, images):
        self._require_image_policy("cv")
        return self.action_router.adapters["cv"].sequence.accept_images(images)

    def canvas_frame_after_project_save(self, image):
        self._require_canvas_image_policy()
        return self.canvas_frame_attachment.after_project_save(image)

    @property
    def selector_canvas(self):
        return self._attachments.get("selector_canvas")

    @property
    def selector_window(self):
        return self._attachments.get("selector_main_window")

    def _shown_selector_window(self):
        from .ui.application_integration import shown_selector_window

        return shown_selector_window(self)

    def refresh_chat_context(self, context, *, adopt_selection=True):
        """Bring the project, the sequence and the subject of a question up to date before it is sent."""
        from .conversations.subject import concerns_canvas, refresh_subject

        if concerns_canvas(context) and self.selector_canvas is not None:
            context = refresh_subject(context, self.selector_canvas, adopt_selection=adopt_selection)
        if context is None or context.source not in {"selector", "cv"}:
            return context
        panel = getattr(self.action_router.adapters.get("cv"), "cv", None)
        if panel is not None:
            from .adapters.cv_state import _sequence_workspace_context_state

            # The GUI owns this snapshot before dispatch. Both the tool preview
            # and its later confirmation must start from the same context; a
            # ToolSession-only refresh cannot authorize a workspace apply.
            sequence = _sequence_workspace_context_state(panel)
            metadata = dict(context.metadata)
            if sequence.get("active"):
                metadata["sequence_context"] = sequence
            else:
                metadata.pop("sequence_context", None)
            state = metadata.get("cv_state")
            if isinstance(state, Mapping) and isinstance(state.get("workspace"), Mapping):
                workspace = dict(state["workspace"])
                if sequence.get("active"):
                    workspace["sequence"] = sequence
                else:
                    workspace.pop("sequence", None)
                metadata["cv_state"] = {**state, "workspace": workspace}
            context = replace(context, metadata=metadata)
        return context

    def run_chat_request(
        self,
        request,
        *,
        context_override=None,
        progress_callback=None,
        stream_delta_callback=None,
        usage_callback=None,
        should_stop=None,
        tool_dispatcher=None,
    ):
        if code := agent_refusal(self.settings_access.load()):
            return AgentResponse(answer=agent_refusal_text(code), diagnostics={"code": code})
        # Workspace chat runs on an LLM worker. Legacy synchronous command
        # parsing invokes live UI adapters and must not run on this thread.
        from .backends.registry import backend_for

        return backend_for(request).run(
            request, runtime=self, context=context_override,
            progress_callback=progress_callback,
            stream_delta_callback=stream_delta_callback,
            usage_callback=usage_callback,
            should_stop=should_stop,
            tool_dispatcher=tool_dispatcher,
        )


    def _record_action_history(
        self,
        phase: str,
        request: ActionRequest,
        result: ActionResult,
    ) -> None:
        try:
            self.history_store.append_action(
                phase=phase,
                request=request,
                result=result,
            )
        except Exception:
            logger.exception(
                "agent.history.write_failed phase=%s kind=%s",
                phase,
                request.kind,
            )


def _utc_now_datetime() -> datetime:
    return datetime.now(timezone.utc)


def _coerce_datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value or "").strip()
        if not text:
            raise ValueError("Agent hint timestamp must not be empty")
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
