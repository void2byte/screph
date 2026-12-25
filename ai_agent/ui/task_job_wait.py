"""Event-driven waiting for owner jobs, without model polling or GUI sleeps."""

from __future__ import annotations

from dataclasses import replace
from copy import deepcopy
import logging
import time

from PySide6.QtCore import QObject, QTimer, Signal

from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.settings_access import agent_refusal
from runtime.agent_hosts.general_stop import general_stop


class AgentTaskJobWait(QObject):
    completed = Signal(object)
    failed = Signal(str)
    started = Signal(object)
    settled = Signal(object)

    def __init__(self, workspace):
        super().__init__(workspace)
        self.workspace = workspace
        self._request: ActionRequest | None = None
        self._adapter = None
        self._origin_arguments: dict = {}
        self._started_at = 0.0
        self._generation = 0
        self._task_id = ""
        self._plugin_continuation = None
        self._task_request = None
        self._task_context = None
        self._timer = QTimer(self)
        self._timer.setInterval(750)
        self._timer.timeout.connect(self._poll)

    @property
    def active(self):
        return self._request is not None

    @property
    def observation(self) -> dict:
        """A copied UI receipt; reading it never polls or controls the owner."""
        if self._request is None:
            return {}
        return {"generation": self._generation, "task_id": self._task_id,
                "kind": self._request.kind, "correlation": deepcopy(self._origin_arguments),
                "arguments": deepcopy(self._request.input_payload)}

    def start(self, kind: str, arguments: dict, *, origin_request=None):
        self.cancel(cancel_owner=bool(self._request and self._request.kind == "plugins.authoring_status"))
        registry = self.workspace.runtime.action_router.registry
        spec = registry.get(kind)
        if spec is None:
            raise ValueError("agent.job_status_tool_missing")
        self._adapter = self.workspace.runtime.action_router.adapters[spec.adapter_key]
        self._request = ActionRequest(kind=kind, input_payload=arguments,
                                      context=self.workspace.context)
        self._origin_arguments = deepcopy(arguments)
        self._generation += 1
        self._task_id = str(getattr(getattr(self.workspace, "_task_state", None), "task_id", "") or "")
        if kind == "plugins.authoring_status":
            try:
                self.workspace._delegated_execution.require_current()
                self._task_request = self.workspace._task_state.request
                self._task_context = deepcopy(self.workspace.context)
                if not self._task_id or self._task_request is None or origin_request is None:
                    raise ValueError("agent.plugins.originating_task_required")
                self._plugin_continuation = self._adapter.claim_owned_operation(
                    origin_request, arguments["operation_ref"])
            except (ValueError, RuntimeError, KeyError):
                self.cancel(cancel_owner=True)
                raise
        self._started_at = time.monotonic()
        self._timer.start()
        self.started.emit(self.observation)

    def cancel(self, *, cancel_owner: bool = False):
        self._timer.stop()
        request, adapter = self._request, self._adapter
        observation = self.observation
        self._request = None
        self._adapter = None
        self._origin_arguments = {}
        self._plugin_continuation = None
        self._task_request = None
        self._task_context = None
        if observation:
            self.settled.emit(observation)
        if cancel_owner and request is not None:
            try:
                self._cancel_owned(request, adapter)
            except Exception:
                # Revocation and external lease cleanup must continue even if
                # an owner cannot confirm cancellation of its exact operation.
                logging.getLogger(__name__).error("agent.job_cancel_unconfirmed kind=%s", request.kind)

    @staticmethod
    def _cancel_owned(request, adapter):
        if request.kind == "cv.run_status":
            cancel_run = getattr(adapter, "cancel_owned_run", None)
            if callable(cancel_run):
                cancel_run(str(request.input_payload["job_id"]))
        elif request.kind == "cv.sequence.run_status":
            cancel_run = getattr(adapter, "cancel_owned_sequence_run", None)
            if callable(cancel_run):
                cancel_run(str(request.input_payload["job_id"]))
        elif request.kind == "cv.sequence.replay_status":
            adapter.cancel_owned_sequence_replay(str(request.input_payload["job_id"]))
        elif request.kind == "cv.sequence.source_verification_status":
            adapter.cancel_owned_sequence_source_verification(str(request.input_payload["job_id"]))
        elif request.kind == "capture.export_status":
            adapter.cancel_owned_export(str(request.input_payload["job_id"]))
        elif request.kind == "capture.snip_status":
            adapter.cancel_owned_snip(str(request.input_payload["job_id"]))
        elif request.kind == "capture.recording_status":
            adapter.cancel_owned_recording_job(str(request.input_payload["job_id"]))
        elif request.kind == "capture.action_cv_status":
            adapter.cancel_owned_action_cv(str(request.input_payload["job_id"]))
        elif request.kind == "runtime_dependency.job_status":
            adapter.cancel_owned_job(str(request.input_payload["job_id"]))
        elif request.kind == "runtime.workbench.command_status":
            adapter.cancel_owned_command(request.input_payload["command_id"], request.input_payload["correlation_id"])
        elif request.kind == "project.handoff_status":
            cancel_handoff = getattr(adapter, "cancel_owned_handoff", None)
            if callable(cancel_handoff):
                cancel_handoff(dict(request.input_payload))
        elif request.kind == "editor.operation_status":
            adapter.cancel_owned_operation(str(request.input_payload["operation_ref"]))
        elif request.kind == "plugins.authoring_status":
            adapter.cancel_owned_operation(str(request.input_payload["operation_ref"]))
        elif request.kind in {"camera.job_status", "cv.roi.status"}:
            adapter.cancel_owned_job(str(request.input_payload["job_id"]))

    def _poll(self):
        request = self._request
        if request is None:
            return
        window = self.workspace
        try:
            if time.monotonic() - self._started_at > 3600:
                raise ValueError("agent.job_wait_timeout")
            window._delegated_execution.require_current()
            if request.kind == "plugins.authoring_status" and (
                    window._task_state.request is not self._task_request
                    or str(window._task_state.task_id) != self._task_id
                    or window.context != self._task_context):
                raise ValueError("agent.plugins.operation_scope_changed")
            settings = window.runtime.settings_access.load()
            spec = window.runtime.action_router.registry.get(request.kind)
            if code := agent_refusal(settings, request.context, reading=True):
                raise ValueError(code)
            if (spec is None
                    or not window.runtime.settings_access.competence_enabled(spec.competence)
                    or window.runtime.action_router.adapters.get(spec.adapter_key) is not self._adapter):
                raise ValueError("agent.job_owner_unavailable")
            # Read the allowlisted owner directly after checking its identity and
            # opt-in. Unchanged polling is not an application action/history row.
            result = self._adapter.apply(request, spec)
            if result.status != ActionStatus.APPLIED:
                raise ValueError(result.error_code or "agent.job_status_unavailable")
            payload = dict(result.output_payload)
            if request.kind == "plugins.authoring_status":
                if payload.get("state") == "prepared" and not general_stop().active():
                    # Status itself has no effects. Only this exact live task's
                    # nonserializable capability may finish its approved handoff.
                    payload = self._adapter.continue_owned_operation(
                        request.input_payload["operation_ref"],
                        continuation=self._plugin_continuation, context=window.context)
                state = payload.get("state")
                if state in {"failed", "cancelled"}:
                    raise ValueError(payload.get("error_code") or "agent.plugins.authoring_failed")
                terminal = state == "completed"
            elif request.kind == "runtime.workbench.command_status":
                if payload.get("observation_supported") is not True:
                    raise ValueError("runtime.workbench.command_unobserved")
                terminal = payload.get("terminal") is True and payload.get("cleanup_complete") is True
            elif request.kind == "editor.operation_status":
                state = payload.get("state")
                if state in {"failed", "cancelled"}:
                    raise ValueError(payload.get("error_code") or "agent.editor.operation_failed")
                terminal = state == "completed"
            elif request.kind in {"camera.job_status", "cv.roi.status", "cv.run_status", "cv.sequence.run_status", "cv.sequence.replay_status",
                                "cv.sequence.source_verification_status", "capture.export_status", "capture.action_cv_status",
                                "capture.snip_status", "capture.recording_status", "runtime_dependency.job_status"}:
                state = payload.get("state")
                if request.kind == "capture.action_cv_status" and payload.get("source_current") is False:
                    raise ValueError("agent.capture.action_cv_source_changed")
                if state == "stale":
                    raise ValueError("agent.cv.job_source_changed")
                terminal = state in {"completed", "succeeded", "partial", "failed", "cancelled"}
            else:
                terminal = payload.get("observed_state") == "terminal"
                if payload.get("observed_state") == "dispatch_failed":
                    raise ValueError("agent.code_dispatch_failed")
                if "dispatch_token" in request.input_payload and payload.get("delivery_id"):
                    self._request = replace(request, input_payload={
                        "saved_receipt": request.input_payload["saved_receipt"],
                        "delivery_id": payload["delivery_id"],
                    })
                # An unobserved external target is a real handoff boundary.
                if payload.get("observed_state") in {"dispatching", "pending"}:
                    return
                if payload.get("adapter_profile_id") not in {"screph_code", "codex_cli_managed"}:
                    raise ValueError("agent.code_result_unobserved")
            if terminal:
                if request.kind == "editor.operation_status":
                    # Present the acknowledged edit, never the pending launch.
                    window._action_presentation.execute(request, lambda: result)
                origin = self._origin_arguments
                self.cancel()
                self.completed.emit({"kind": request.kind, "correlation": origin, "output": payload})
        except (ValueError, RuntimeError, OSError) as exc:
            self.cancel(cancel_owner=True)
            self.failed.emit(str(exc))
