"""GUI owner of task-scoped approval, between the model and domain commands."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from dataclasses import replace
from copy import deepcopy
from pathlib import Path
import time

from PySide6.QtCore import QTimer

from ai_agent.adapters.action_recording import JOB_ACTIONS as RECORDING_JOB_ACTIONS
from ai_agent.chat.task_grant import TASK_MODES, DelegatedTaskGrant, full_task_access
from ai_agent.chat.transient_images import MESSAGE_PICTURE
from ai_agent.contracts import ActionStatus
from runtime.agent_hosts.codex.permission_policy import capture_permission_policy
from .task_job_wait import AgentTaskJobWait

# Capture commands which commit the timeline at once and may leave another
# frame under the playhead; its pixels reach Canvas after the command returns.
TIMELINE_EDIT_ACTIONS = frozenset({
    "capture.append_image_files", "capture.remove_clips", "capture.reorder_clips", "capture.set_clip_groups",
    "capture.remove_frames", "capture.edit_clip_text"})
# Commands of the snip owner that return a job: the turn continues once
# capture.snip_status reports it settled, with the frame and its markup shown.
SNIP_JOB_ACTIONS = frozenset({"capture.snip_screen", "capture.attach_image", "capture.edit_frame_layout"})
# Jobs that may change the timeline before they settle.
FRAME_JOB_STATUS = frozenset({"capture.snip_status", "capture.recording_status"})


class DelegatedTaskExecution:
    def __init__(self, workspace):
        self.workspace = workspace
        self.grant: DelegatedTaskGrant | None = None
        self.permission_policy = None
        self._coding_scope_lease = None
        self._owner = None
        self._owner_key = "selector_commands"
        self._revision = None
        self._records: list[dict] = []
        self._source_transition = None
        self._transition_timer = QTimer(workspace)
        self._transition_timer.setSingleShot(True)
        self._transition_timer.setInterval(50)
        self._transition_timer.timeout.connect(self._retry_source_transition)
        self._transition_continuation = None
        self.waiter = AgentTaskJobWait(workspace)
        self.waiter.completed.connect(self._job_completed)
        self.waiter.failed.connect(self._job_failed)

    def begin(self, request, *, mode: str):
        self.revoke("new_task")
        self.grant = None
        self._owner = None
        self._revision = None
        self._records.clear()
        self.permission_policy = None
        if mode not in TASK_MODES:
            raise ValueError("agent.invalid_task_mode")
        window = self.workspace
        from .application_integration import attach_application_surfaces
        attach_application_surfaces(window.runtime)
        self.permission_policy = capture_permission_policy(window._agent_settings_manager())
        request = replace(request, metadata={**dict(request.metadata), "task_mode": mode,
                          "permission_mode": self.permission_policy.mode})
        context = window.context
        if context is None:
            raise ValueError(QCoreApplication.translate('AgentWorkspaceWindow', 'Контекст задачи недоступен.'))
        self._owner_key = ("runtime_workbench" if context.metadata.get("runtime_workbench") else
                           "cv_roi" if context.metadata.get("cv_roi_chat") else
                           "camera_calibration" if context.competence == "camera_calibration" else "selector_commands")
        owner = window.runtime.action_router.adapters.get(self._owner_key)
        if owner is None or not callable(getattr(owner, "capture_turn_revision", None)):
            owner = None
        self._owner = owner
        if self._owner_key == "runtime_workbench":
            if owner is None:
                raise ValueError("runtime.workbench.context_missing")
            owner.require_task_context(context)
        self._revision = owner.capture_turn_revision() if owner else None
        project_path = str(context.project_path or "")
        output_root = (Path(project_path).resolve().parent if project_path else
                       window.store.sessions_root.parent / "projects" / request.request_id)
        # A test/application host may choose a narrower task output directory.
        configured_root = dict(context.metadata).get("delegated_output_root")
        if configured_root:
            output_root = Path(configured_root).resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        metadata = dict(context.metadata)
        metadata.pop("coding_scope_lease", None)
        metadata["delegated_output_root"] = str(output_root.resolve())
        coding_scope = getattr(window, "_controlled_coding_scope", None)
        window._controlled_coding_scope = None
        if coding_scope is not None:
            workflow = window.runtime.action_router.adapters.get("project_workflow")
            if not callable(getattr(workflow, "bind_coding_scope", None)):
                raise ValueError("agent.control.code_scope_owner_unavailable")
            token = workflow.bind_coding_scope(session_id=context.session_id,
                                               output_root=output_root, scope=coding_scope)
            self._coding_scope_lease = (workflow, token)
            metadata["coding_scope_lease"] = token
        window.context = replace(context, metadata=metadata)
        if mode == "manual":
            return request
        from ai_agent.chat.tool_session import available_task_actions
        allowed = frozenset(available_task_actions(window.runtime, request, window.context))
        self.grant = DelegatedTaskGrant(request.request_id, project_path,
                                       str(output_root.resolve()), allowed, mode=mode,
                                       permission_mode=self.permission_policy.mode)
        return self.decorate(request)

    def decorate(self, request):
        if self.permission_policy is not None:
            request = replace(request, metadata={**dict(request.metadata),
                              "permission_mode": self.permission_policy.mode})
        if self.grant is None:
            return request
        return replace(request, metadata={**dict(request.metadata),
                       "task_mode": self.grant.mode, "delegated_task": self.grant.summary()})

    def queue(self, records):
        if not self.grant or not full_task_access(self.grant.mode, self.grant.permission_mode):
            return
        # Owner-declared user answers (including a response after emergency
        # input Stop) cannot be fabricated by an automatic approval.
        for record in records:
            spec = self.workspace.runtime.action_router.registry.get(record.get("action_kind"))
            if spec is not None and not spec.requires_user_response:
                self._records.append(dict(record))

    def accept_user_changes(self):
        """An explicit UI decision may advance markup, never project or pixels."""
        window = self.workspace
        original = dict(window._task_state.origin_turn.get("context_payload") or {})
        if str(window.context.project_path or "") != str(original.get("project_path") or ""):
            raise ValueError("agent.task_project_changed")
        request = window._task_state.request
        for image in request.transient_images if request else ():
            window.runtime.require_current_canvas_frame(image)
        if self.grant and not self.grant.revoked_reason:
            if window.runtime.action_router.adapters.get(self._owner_key) is not self._owner:
                raise ValueError("agent.delegation_owner_changed")
            self._revision = self._owner.capture_turn_revision() if self._owner else None
        self._records.clear()

    def require_current(self):
        window = self.workspace
        request = window._task_state.request
        manual = bool(request and request.metadata.get("task_mode") == "manual")
        if (self.grant is None and not manual) or (self.grant is not None and self.grant.revoked_reason):
            raise ValueError("agent.delegation_revoked")
        import time
        if self.grant and time.monotonic() - self.grant.created_at > self.grant.duration_seconds:
            raise ValueError("agent.delegation_expired")
        current_owner = window.runtime.action_router.adapters.get(self._owner_key)
        if callable(getattr(current_owner, "capture_turn_revision", None)) and current_owner is not self._owner:
            raise ValueError("agent.delegation_owner_changed")
        if self._owner is not None:
            if current_owner is not self._owner:
                raise ValueError("agent.delegation_owner_changed")
            if self._source_transition is not None and not self._consume_source_transition():
                raise ValueError(f"agent.{self._source_transition['kind']}.frame_transition_pending")
            if self._owner_key == "camera_calibration" and self.waiter.active:
                # The owner rechecks the frozen recipe in job_status; its own
                # terminal publication may legitimately advance the revision.
                self._owner.require_owned_job(self.waiter.observation["arguments"]["job_id"])
            elif self._awaiting_frame_job():
                # The task's own snip job replaces the frame image and moves its
                # markup; capture.snip_status names the exact job, and the turn
                # revision and Canvas frame are taken again once it settled.
                return
            else:
                self._owner.require_turn_revision(self._revision)
        # Guard the pixels independently of markup revisions. A source transition
        # consumed above may have replaced the task's Canvas frame.
        request = window._task_state.request
        for image in request.transient_images if request is not None else ():
            window.runtime.require_current_canvas_frame(image)

    def _awaiting_frame_job(self) -> bool:
        return self.waiter.active and self.waiter.observation.get("kind") in FRAME_JOB_STATUS

    @property
    def applying(self) -> bool:
        """The actions that wait are applied without the person."""
        return bool(self._records and self.grant and not self.grant.revoked_reason)

    def apply_pending(self):
        window = self.workspace
        if window.is_chat_busy() or window._task_state.phase != "awaiting_confirmation":
            return
        if not self.grant or self.grant.revoked_reason:
            self._records.clear()
            return
        while self._records and window._task_state.phase == "awaiting_confirmation":
            if self.defer_for_presentation(self.apply_pending):
                return
            record = self._records.pop(0)
            action = dict(dict(record.get("metadata") or {}).get("action_request") or {})
            action_id, kind = str(action.get("request_id") or ""), str(action.get("kind") or "")
            if action_id not in window._task_state.pending_action_ids:
                continue
            try:
                self.require_current()
                from ai_agent.chat.tool_session import available_task_actions
                self.grant.allowed_actions = frozenset(available_task_actions(
                    window.runtime, window._task_state.request, window.context))
                digest = self.grant.require(
                    task_id=window._task_state.task_id,
                    project_path=str(window.context.project_path or ""),
                    action_id=action_id, kind=kind,
                    arguments=dict(action.get("input_payload") or {}),
                )
            except (ValueError, RuntimeError) as exc:
                self.revoke(str(exc))
                window.views.status_label.setText(QCoreApplication.translate('AgentWorkspaceWindow', 'Автоматическое продолжение остановлено: {reason}. Изменение доступно для просмотра.').format(reason=str(exc)))
                window._persist_task_state()
                return
            self.grant.begin_action(action_id, kind, digest)
            # Persist the attempt before effects. A crash is an unknown outcome,
            # never permission to replay the operation from conversation memory.
            window._persist_task_state()
            result = window._approve_action_record(record, delegated=True)
            if result is None:
                self.grant.finish_action(action_id, "failed", "agent.delegation_apply_failed")
            else:
                self.grant.finish_action(action_id, result.status.value, result.error_code)
            window._persist_task_state()

    def defer_for_presentation(self, continuation):
        """Resume the same live task only after its real receipt is shown."""
        window = self.workspace
        presentation = getattr(window, "_action_presentation", None)
        task_id, grant = window._task_state.task_id, self.grant

        def resume():
            if (window._task_state.task_id == task_id and self.grant is grant
                    and not (grant and grant.revoked_reason)):
                continuation()

        if presentation is not None and presentation.defer_until_idle(resume):
            return True
        if self._source_transition is not None:
            try:
                if not self._consume_source_transition():
                    self._transition_continuation = resume
                    self._transition_timer.start()
                    return True
            except (ValueError, RuntimeError, LookupError) as exc:
                self._job_failed(str(exc))
                return True
        return False

    def _retry_source_transition(self):
        continuation = self._transition_continuation
        self._transition_continuation = None
        if continuation is not None:
            continuation()

    def _prepare_sequence_transition(self, request, output):
        sequence = getattr(self.workspace.runtime.action_router.adapters.get("cv"), "sequence", None)
        if sequence is None:
            raise ValueError("agent.sequence.frame_transition_owner_changed")
        identity = output["source_identity"]
        frame = (request.input_payload["frame_index"] if request.kind == "cv.sequence.select_frame"
                 else request.input_payload["anchor_frame"])
        scope = dict(output["scope"])
        if scope.get("anchor_frame") != frame:
            raise ValueError("agent.sequence.frame_transition_receipt_mismatch")
        receipt = {key: deepcopy(output[key]) for key in (
            "source_identity", "scope", "provider_id", "recipe_digest", "selected_run_id",
            "baseline", "experiment_library_digest")}
        token = self._owner.prepare_source_frame_transition(
            self._revision, frame_index=frame, timeline_id=identity["timeline_id"],
            timeline_revision=identity["timeline_revision"])
        self._source_transition = {
            "kind": "sequence", "token": token, "sequence": sequence, "task_id": self.workspace._task_state.task_id,
            "action_id": request.request_id, "deadline": time.monotonic() + 20,
            "receipt": receipt,
        }

    @staticmethod
    def _require_capture_navigation_receipt(binding, receipt):
        if (binding.temporal_source_service.revision_snapshot() != receipt["source"]
                or binding.get_current_frame_number() != receipt["frame_index"]):
            raise ValueError("agent.capture.frame_transition_context_changed")

    def _prepare_capture_transition(self, request, output):
        adapter = self.workspace.runtime.action_router.adapters.get("capture")
        binding = getattr(adapter, "capture_widget", None)
        if binding is None:
            raise ValueError("agent.capture.frame_transition_owner_changed")
        frame = request.input_payload["frame_index"]
        if (output.get("state") != "completed" or output.get("frame_index") != frame
                or output.get("current_frame") != frame):
            raise ValueError("agent.capture.frame_transition_receipt_mismatch")
        receipt = {"source": deepcopy(output["source"]), "frame_index": frame}
        self._require_capture_navigation_receipt(binding, receipt)
        identity = receipt["source"]
        token = self._owner.prepare_source_frame_transition(
            self._revision, frame_index=frame, timeline_id=identity["timeline_id"],
            timeline_revision=identity["timeline_revision"])
        self._source_transition = {
            "kind": "capture", "token": token, "adapter": adapter, "binding": binding,
            "task_id": self.workspace._task_state.task_id, "action_id": request.request_id,
            "deadline": time.monotonic() + 20, "receipt": receipt,
        }

    def _prepare_timeline_edit_transition(self, request, output):
        """Follow the frame the task's own timeline edit left under the playhead.

        The edit is committed and its history step exists, so the task starts
        from the state right after it. Capture may still be publishing that
        frame on Canvas: the next turn waits for exactly this publication, as
        after ``capture.seek_frame``. An edit which left the shown frame as it
        is (clip groups without reordering) has nothing to wait for.
        """
        self._revision = self._owner.capture_turn_revision()
        adapter = self.workspace.runtime.action_router.adapters.get("capture")
        binding = getattr(adapter, "capture_widget", None)
        source = output.get("source")
        if binding is None or output.get("state") != "completed" or not isinstance(source, dict):
            return
        receipt = {"source": deepcopy(source), "frame_index": binding.get_current_frame_number()}
        self._require_capture_navigation_receipt(binding, receipt)
        token = self._owner.prepare_pending_source_frame_transition(
            self._revision, timeline_id=source["timeline_id"], timeline_revision=source["timeline_revision"])
        if token is None:
            self._rebase_canvas_frames_after_navigation()
            return
        self._source_transition = {
            "kind": "capture", "token": token, "adapter": adapter, "binding": binding,
            "task_id": self.workspace._task_state.task_id, "action_id": request.request_id,
            "deadline": time.monotonic() + 20, "receipt": receipt,
        }

    def _prepare_image_edit_transition(self, request, output):
        adapter = self.workspace.runtime.action_router.adapters.get("image_edit")
        controller = getattr(getattr(adapter, "main_window", None), "image_edit_controller", None)
        if controller is None:
            raise ValueError("agent.image_edit.frame_transition_owner_changed")
        dialog = output.get("decision_dialog") == "open"
        self._source_transition = {
            "kind": "image_edit", "token": None, "adapter": adapter, "controller": controller,
            "task_id": self.workspace._task_state.task_id, "action_id": request.request_id,
            # A person may take time to answer the markup dialog.
            "deadline": time.monotonic() + (600 if dialog else 30),
            "dialog": dialog, "commit": None if dialog else controller.last_commit,
            "commit_before": controller.last_commit if dialog else None,
        }

    def _consume_image_edit_transition(self, transition):
        """Advance only after this task's own commit settled on its owner.

        Ready means: no markup dialog is open, and a committed frame is shown
        on Canvas with its markup move finished (or no frame was added).
        """
        adapters = self.workspace.runtime.action_router.adapters
        controller = transition["controller"]
        if (adapters.get("image_edit") is not transition["adapter"]
                or getattr(transition["adapter"].main_window, "image_edit_controller", None) is not controller):
            raise ValueError("agent.image_edit.frame_transition_owner_changed")
        if time.monotonic() > transition["deadline"]:
            raise ValueError("agent.image_edit.frame_transition_timeout")
        if controller.decision_pending:
            return False
        commit = transition["commit"]
        if transition["dialog"]:
            commit = controller.last_commit
            if commit is transition["commit_before"]:
                commit = None  # "Return to editing": nothing was committed
        if commit is not None and commit.get("accepted"):
            if commit.get("markup") == "pending":
                return False
            frame_ref = str(commit.get("frame_ref") or "")
            source = getattr(getattr(self._owner, "canvas", None), "image_source", None)
            if frame_ref and (source is None or source.frame_ref != frame_ref
                              or not source.context.source_image_sha256):
                return False
        self._revision = self._owner.capture_turn_revision()
        self._source_transition = None
        self._rebase_canvas_frames_after_navigation()
        return True

    def _consume_source_transition(self):
        transition = self._source_transition
        task = self.workspace._task_state
        adapters = self.workspace.runtime.action_router.adapters
        kind = transition["kind"]
        if (adapters.get("selector_commands") is not self._owner
                or transition["task_id"] != task.task_id
                or not task.decisions or task.decisions[-1].get("action_id") != transition["action_id"]):
            raise ValueError(f"agent.{kind}.frame_transition_owner_changed")
        if kind == "image_edit":
            return self._consume_image_edit_transition(transition)
        if kind == "sequence":
            sequence = getattr(adapters.get("cv"), "sequence", None)
            if transition["sequence"] is not sequence:
                raise ValueError("agent.sequence.frame_transition_owner_changed")
            _snapshot, current = sequence.snapshot()
            if any(current.get(key) != value for key, value in transition["receipt"].items()):
                raise ValueError("agent.sequence.frame_transition_context_changed")
        else:
            adapter = adapters.get("capture")
            if (adapter is not transition["adapter"]
                    or adapter.capture_widget is not transition["binding"]):
                raise ValueError("agent.capture.frame_transition_owner_changed")
            self._require_capture_navigation_receipt(transition["binding"], transition["receipt"])
        if time.monotonic() > transition["deadline"]:
            raise ValueError(f"agent.{kind}.frame_transition_timeout")
        revision = self._owner.consume_source_frame_transition(transition["token"])
        if revision is None:
            return False
        self._revision = revision
        self._source_transition = None
        self._rebase_canvas_frames_after_navigation()
        return True

    def _rebase_canvas_frames_after_navigation(self):
        """Replace the task's Canvas frame left behind by its own accepted navigation.

        The owner has just published the exact pixels of the requested frame.
        A Canvas frame attached before the seek can no longer pass the pixel
        guard, so the continuation receives a fresh capture with a new image id
        instead of failing with ``canvas.frame_changed``. Sequence and camera
        images keep their own owner guards.
        """
        window = self.workspace
        task = window._task_state
        request = task.request
        if request is None:
            return
        stale = []
        for image in request.transient_images:
            if image.source.get("kind") != "canvas":
                continue
            try:
                window.runtime.require_current_canvas_frame(image)
            except (ValueError, RuntimeError):
                stale.append(image.image_id)
        if not stale:
            return
        try:
            fresh = window.runtime.capture_canvas_frame()
        except (ValueError, RuntimeError):
            # Image policy changed meanwhile: continue without stale pixels.
            fresh = None
        images, attachment, replaced = [], request.as_dict()["attachment_context"], False
        for image in request.transient_images:
            if image.image_id not in stale:
                images.append(image)
            elif fresh is not None and not replaced:
                images.append(fresh)
                replaced = True
        refs = [ref for ref in attachment.get("image_refs", []) if str(ref.get("id")) not in stale]
        if fresh is not None:
            refs.append(fresh.reference())
        attachment["image_refs"] = refs
        task.request = replace(request, transient_images=tuple(images), attachment_context=attachment)

    def follow_project(self, path: str) -> None:
        """The task goes on with the same document in another file; where it may save stays as granted."""
        if self.grant is not None:
            self.grant.project_path = path

    def observe_applied(self, request, result):
        """Both a user's approval and task authorization use the same receipt path."""
        if result.status != ActionStatus.APPLIED:
            return
        window = self.workspace
        # A standalone/history approval can launch an owner job without a live
        # task. Only the action just accepted by this task can resume its model
        # turn or lend Stop authority to the task waiter.
        task = window._task_state
        if (task.request is None or task.phase not in {"awaiting_confirmation", "ready_to_resume"}
                or not task.decisions or task.decisions[-1].get("action_id") != request.request_id):
            return
        try:
            output = dict(result.output_payload)
            if request.kind == "project.save_current":
                saved_path = str(output.get("saved_project_path") or "")
                if not saved_path:
                    raise ValueError("agent.saved_project_receipt_missing")
                if self.grant:
                    self.grant.accept_saved_project(saved_path)
                else:
                    root = Path(window.context.metadata["delegated_output_root"]).resolve()
                    if not Path(saved_path).resolve().is_relative_to(root):
                        raise ValueError("agent.saved_project_outside_task")
                window._task_state.accept_saved_project(saved_path)
                task = window._task_state.request
                if task and task.transient_images:
                    # Capture samples have their own project/timeline identity.
                    # Never feed them into Canvas source rebasing or invent a
                    # new seed provenance; Sequence still rejects stale samples.
                    # A picture of a message stays as the person saw it.
                    images = tuple(image if image.source.get("kind") in ("sequence_frame", MESSAGE_PICTURE)
                                   else window.runtime.canvas_frame_after_project_save(image)
                                   for image in task.transient_images)
                    references = {image.image_id: image.reference() for image in images}
                    attachment = task.as_dict()["attachment_context"]
                    attachment["image_refs"] = [
                        {**ref, **references.get(str(ref.get("id")), {})}
                        for ref in attachment.get("image_refs", [])
                    ]
                    window._task_state.request = replace(
                        task, transient_images=images, attachment_context=attachment)
            if self._owner is not None and request.kind in {"cv.sequence.select_frame", "cv.sequence.select_range"}:
                self._prepare_sequence_transition(request, output)
            elif self._owner_key == "selector_commands" and self._owner is not None and request.kind == "capture.seek_frame":
                # Navigation commits the playhead synchronously, while Capture
                # publishes Canvas pixels later. Advance only the exact owner
                # transition, never an arbitrary post-action source revision.
                self._prepare_capture_transition(request, output)
            elif (self._owner_key == "selector_commands" and self._owner is not None
                    and request.kind in TIMELINE_EDIT_ACTIONS):
                self._prepare_timeline_edit_transition(request, output)
            elif self._owner is not None and request.kind == "image_edit.commit_frame":
                # Capture publishes the derived frame later and the markup
                # moves after that; an open markup dialog waits for an answer.
                self._prepare_image_edit_transition(request, output)
            elif self._owner is not None:
                self._revision = self._owner.capture_turn_revision()
            if request.kind == "cv.roi.propose" and output.get("job_id") and output.get("state") == "processing":
                self.waiter.start("cv.roi.status", {"job_id": output["job_id"]})
            elif request.kind == "cv.run_current" and output.get("job_id"):
                self.waiter.start("cv.run_status", {"job_id": output["job_id"]})
            elif request.kind == "cv.sequence.run" and output.get("job_id"):
                self.waiter.start("cv.sequence.run_status", {"job_id": output["job_id"]})
            elif request.kind == "cv.sequence.prepare_replay_program" and output.get("job_id"):
                self.waiter.start("cv.sequence.replay_status", {"job_id": output["job_id"]})
            elif request.kind == "cv.sequence.verify_source" and output.get("job_id"):
                self.waiter.start("cv.sequence.source_verification_status", {"job_id": output["job_id"]})
            elif request.kind == "capture.export_frames_png" and output.get("job_id"):
                self.waiter.start("capture.export_status", {"job_id": output["job_id"]})
            elif request.kind in SNIP_JOB_ACTIONS and output.get("job_id"):
                # The desktop is frozen, or the frame's image is replaced, and the
                # frame and its markup are published after the call.
                self.waiter.start("capture.snip_status", {"job_id": output["job_id"]})
            elif request.kind in RECORDING_JOB_ACTIONS and output.get("job_id"):
                self.waiter.start("capture.recording_status", {"job_id": output["job_id"]})
            elif request.kind == "capture.create_action_cv_consumer_request" and output.get("job_id"):
                self.waiter.start("capture.action_cv_status", {"job_id": output["job_id"]})
            elif request.kind in {"runtime_dependency.repair", "runtime_dependency.remove_local"} and output.get("job_id"):
                self.waiter.start("runtime_dependency.job_status", {"job_id": output["job_id"]})
            elif (request.kind == "runtime.workbench.execute_action"
                  and output.get("observation_supported") is True and output.get("request_accepted") is True):
                self.waiter.start("runtime.workbench.command_status", {
                    "command_id": output["command_id"], "correlation_id": output["correlation_id"]})
            elif request.kind.startswith("camera.") and output.get("job_id") and output.get("state") == "pending":
                self.waiter.start("camera.job_status", {"job_id": output["job_id"]})
            elif request.kind in {"editor.replace", "editor.save"} and output.get("state") == "pending":
                self.waiter.start("editor.operation_status", {"operation_ref": output["operation_ref"]})
            elif request.kind == "plugins.prepare_authoring" and output.get("state") == "pending":
                self.waiter.start("plugins.authoring_status", {"operation_ref": output["operation_ref"]},
                                  origin_request=request)
            elif request.kind == "project.handoff_to_code":
                correlation = "dispatch_token" if output.get("dispatch_token") else "delivery_id"
                if output.get(correlation):
                    self.waiter.start("project.handoff_status", {
                        "saved_receipt": dict(request.input_payload["saved_receipt"]),
                        correlation: output[correlation],
                    })
            if self.waiter.active:
                window._task_state.phase = "awaiting_job"
                window.views.set_chat_input_enabled(False, can_stop=True)
                window.views.status_label.setText(QCoreApplication.translate('AgentWorkspaceWindow', 'Агент ожидает результат обработки…'))
        except (ValueError, RuntimeError, OSError, LookupError) as exc:
            self._job_failed(str(exc))

    def _job_completed(self, receipt):
        window = self.workspace
        if window._task_state.phase != "awaiting_job" or self.grant and self.grant.revoked_reason:
            return
        window._task_state.decisions.append({"decision": "job_observed", **dict(receipt)})
        window._task_state.phase = "ready_to_resume"
        self._revision = self._owner.capture_turn_revision() if self._owner else None
        if receipt.get("kind") in FRAME_JOB_STATUS and self._owner is not None:
            # The job's frame is shown now: the continuation sees its pixels.
            self._rebase_canvas_frames_after_navigation()
        window._persist_task_state()
        window._resume_after_confirmation()

    def accept_manual_scope(self, request, result):
        """A reviewed out-of-grant action continues under manual task authority.

        This never restores an automatic grant or overrides a source/Stop revoke.
        The explicit approval authorizes observing and cancelling its exact job.
        """
        task = self.workspace._task_state
        if (self.grant is None
                or self.grant.revoked_reason != "agent.delegation_action_outside_scope"
                or result.status != ActionStatus.APPLIED or task.request is None
                or not task.decisions
                or task.decisions[-1].get("action_id") != request.request_id
                or task.decisions[-1].get("decision") != "approved"):
            return
        self.grant = None
        self._records.clear()
        metadata = dict(task.request.metadata)
        metadata.pop("delegated_task", None)
        metadata["task_mode"] = "manual"
        task.request = replace(task.request, metadata=metadata)

    def _job_failed(self, reason):
        self.revoke(reason)
        window = self.workspace
        window._task_state.phase = "blocked"
        window.views.status_label.setText(QCoreApplication.translate('AgentWorkspaceWindow', 'Ожидание результата остановлено: {reason}').format(reason=reason))
        window._persist_task_state()
        window._restore_chat_input_after_terminal_decision()

    def revoke(self, reason: str):
        if self._coding_scope_lease is not None:
            workflow, token = self._coding_scope_lease
            workflow.revoke_coding_scope(token)
            self._coding_scope_lease = None
        self._transition_timer.stop()
        self._transition_continuation = None
        if self._source_transition is not None:
            if self._source_transition["token"] is not None:
                self._owner.discard_source_frame_transition(self._source_transition["token"])
            self._source_transition = None
        presentation = getattr(self.workspace, "_action_presentation", None)
        if presentation is not None:
            presentation.cancel()
        self.waiter.cancel(cancel_owner=True)
        if self.grant is not None:
            self.grant.revoke(reason)
        self._records.clear()

    def summary(self):
        return self.grant.summary() if self.grant is not None else {}
