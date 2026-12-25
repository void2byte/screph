"""Scoped transport seam for one standard ROI Agent conversation.

Only the provider passed into the ordinary tool loop changes. The dispatcher,
preview, permission policy and ROI publication owners remain native.
"""
from dataclasses import asdict
from copy import deepcopy
from hashlib import sha256
import json

import numpy as np
from PySide6.QtCore import QObject

from .agent_recording_runtime import AgentRecordingRuntime
from .auto_tune_recording import USER_GOAL
from .auto_tune_runtime import digest, read_bounded


class ROIRecordingProjection:
    """Finite film semantics, not a second serializer for general Agent history.

    The ordinary handoff is checked against its current request. Volatile history
    metadata remains archived provenance; it never supplies replay authority.
    """
    ROOTS = frozenset({"request_id", "session_id", "agent_role", "invocation_context",
        "context_snapshot", "recent_messages", "recent_actions", "attachment_context",
        "session_summary", "task_memory", "delegated_task", "task_mode", "permission_mode",
        "task", "privacy_constraints", "delivered_images", "selected_skill_instructions"})
    PROVENANCE = frozenset({"request_id", "session_id", "context_snapshot", "recent_messages",
        "recent_actions", "session_summary", "task_memory"})

    def __init__(self, request, handoff, identity, job_id, *, phase, receipt=None,
                 applied_recipe=None, admitted_methods=()):
        self.request, self.expected = request, deepcopy(dict(handoff))
        self.identity, self.job_id, self.phase = dict(identity), job_id, phase
        self.receipt, self.applied_recipe = receipt, applied_recipe
        self.admitted_methods = frozenset(admitted_methods)
        self.paths = {"semantic_contract": "screph.ros-film.roi-agent-semantic.v1",
                      "phase": phase, "history_metadata": "current-owner-validated provenance"}
        self.full_recipe = None

    def comparison_request(self, current, archived):
        if self.phase != "accepted":
            return current, None
        from .agent_recipe_equivalence import project_recipe_hash
        return project_recipe_hash(current, archived, recipe=self.full_recipe,
                                   identity=self.identity, job_id=self.job_id)

    @staticmethod
    def _replace(row, key, current, label):
        if key not in row or type(row[key]) is not type(current) or row[key] != current:
            raise ValueError("Agent prompt differs from current ROI owner: " + key)
        row[key] = {"recording_ephemeral": label}

    def _target(self, value):
        # Identity fields are explicit. Geometry, pixel digests and any new
        # fields survive this projection and must still compare exactly.
        for key in ("project_key", "element_id", "element_uuid", "source_ref", "source_revision"):
            self._replace(value, key, self.identity[key], "roi." + key)

    def _status(self, value):
        self._replace(value, "job_id", self.job_id, "roi.job_id")
        self._replace(value, "element_id", self.identity["element_id"], "roi.element_id")
        if self.receipt is None or value.get("state") != "completed" or value.get("receipt") != self.receipt:
            raise ValueError("Status needs the current accepted ROI receipt")
        self._receipt(value["receipt"])

    def _receipt(self, value):
        if self.receipt is None or value != self.receipt:
            raise ValueError("Foreign or changed ROI receipt")
        for key in ("request_id", "element_id", "element_uuid", "run_id", "artifact_ref"):
            self._replace(value, key, self.receipt[key], "accepted." + key)

    def _describe_arguments(self, args):
        return (isinstance(args, dict) and (not args or (set(args) == {"method"}
                and isinstance(args["method"], str) and args["method"] in self.admitted_methods)))

    def project(self, payload):
        if set(payload) != {"task_context", "tool_conversation"}:
            raise ValueError("Unknown Agent cassette prompt root")
        context = payload["task_context"]
        if set(context) - self.ROOTS or set(context) != set(self.expected):
            raise ValueError("Unknown Agent cassette context root: " + repr({
                "unknown": sorted(set(context) - self.ROOTS),
                "added": sorted(set(context) - set(self.expected)),
                "missing": sorted(set(self.expected) - set(context))}))
        for key, value in context.items():
            if value != self.expected[key]:
                raise ValueError("Agent context differs from current owned request: " + key)
        if context["request_id"] != self.request.request_id or context["session_id"] != self.request.session_id:
            raise ValueError("Agent cassette request owner changed")
        projected = {key: deepcopy(value) for key, value in context.items() if key not in self.PROVENANCE}
        grant = projected.get("delegated_task", {})
        if grant:
            memory = dict(self.request.metadata.get("task_memory") or {})
            task_id = memory.get("task_id") or self.request.request_id
            self._replace(grant, "task_id", task_id, "chat.task_id")
            # This is the current grant's output location, not a saved-result
            # authority. Its allowlist, limits, status and argument digests stay exact.
            self._replace(grant, "output_root", self.expected["delegated_task"]["output_root"], "chat.output_root")
            receipts = grant.get("receipts", {})
            if self.phase == "initial":
                if receipts:
                    raise ValueError("Initial task already has delegated action receipts")
            else:
                action_id = memory["decisions"][0]["action_id"]
                if set(receipts) != {action_id}:
                    raise ValueError("Delegated receipt is not the current approved ROI action")
                grant["receipts"] = {"current_roi_action": receipts[action_id]}
        source = deepcopy(context["context_snapshot"]["payload"])
        self._replace(source, "subject_id", self.identity["element_id"], "roi.element_id")
        # project/session locations are correlation provenance; only the current
        # native context supplies them. ROI pixels/geometry are independently bound.
        source.pop("session_id", None)
        source.pop("project_path", None)
        metadata = source["metadata"]
        if "delegated_output_root" in metadata:
            self._replace(metadata, "delegated_output_root",
                          self.request.context_snapshot["payload"]["metadata"]["delegated_output_root"],
                          "chat.output_root")
        self._target(metadata["roi_target"])
        if metadata.get("selected_element_ids") != [self.identity["element_id"]]:
            raise ValueError("Agent context is not the original single ROI")
        metadata["selected_element_ids"] = [{"recording_ephemeral": "roi.element_id"}]
        projected["roi_context"] = source
        if len(self.request.transient_images) != 1:
            raise ValueError("Agent recording needs exactly one owned ROI image")
        image = self.request.transient_images[0]
        for root, key in (("attachment_context", "image_refs"), ("delivered_images", "items")):
            items = projected[root][key]
            if len(items) != 1:
                raise ValueError("Agent recording needs exactly one delivered ROI image")
            self._replace(items[0], "id", image.image_id, "roi.image_id")
            self._target(items[0]["source"])
        # Content remains exact, but timestamps, stream usage and preview token
        # digests are not a portable model-input contract. They stay in wire evidence.
        projected["transcript"] = [{key: row[key] for key in ("role", "kind", "content")}
                                   for row in self.expected["recent_messages"]]
        projected["phase"] = self.phase
        projected["previous_model_calls"] = dict(self.request.metadata.get("previous_run_usage") or {}).get("llm_calls", 0)
        projected["accepted_receipt"] = deepcopy(self.receipt)
        if self.receipt is not None:
            self._receipt(projected["accepted_receipt"])
        projected["applied_recipe"] = deepcopy(self.applied_recipe)
        conversation = deepcopy(payload["tool_conversation"])
        for row in conversation:
            kind, args = row.get("tool"), row.get("arguments")
            output = row.get("result", {}).get("output", {})
            if kind == "cv.roi.describe" and self.phase == "initial" and self._describe_arguments(args):
                self._replace(output, "job_id", self.job_id, "roi.job_id")
                self._target(output["target"])
                if args:
                    operations = output.get("operations", [])
                    if (len(operations) != 1 or operations[0].get("method") != args["method"]
                            or not isinstance(operations[0].get("parameters"), list)):
                        raise ValueError("ROI description does not contain the requested operation schema")
            elif kind == "cv.roi.status" and self.phase == "accepted" and args == {"job_id": self.job_id}:
                self._replace(row["arguments"], "job_id", self.job_id, "roi.job_id")
                self._status(output)
            else:
                raise ValueError("Unsupported or foreign tool in ROI cassette conversation")
        return {"format": self.paths["semantic_contract"], "task_context": projected,
                "tool_conversation": conversation}

    def describe_response(self, text):
        choice = json.loads(text)
        if choice.get("type") == "answer":
            return None
        kind = choice.get("tool")
        args = json.loads(choice.get("arguments", "{}"))
        if kind == "cv.roi.describe" and not self._describe_arguments(args):
            raise ValueError("Cassette description must use one admitted operation or the index")
        if kind == "cv.roi.status":
            if self.phase != "accepted" or args != {"job_id": self.job_id}:
                raise ValueError("Cassette status must address its accepted current ROI job")
            return {"tool": kind, "argument": "job_id", "value": self.job_id}
        if kind not in {"cv.roi.describe", "cv.roi.propose"} or self.phase != "initial":
            raise ValueError("Unsupported model tool in ROI cassette")
        return None

    def rebind_response(self, text, recorded_binding):
        choice = json.loads(text)
        if choice.get("type") != "tool" or choice.get("tool") != "cv.roi.status":
            if recorded_binding is not None:
                raise ValueError("Unexpected recorded response binding")
            self.describe_response(text)
            return text, None
        args = json.loads(choice["arguments"])
        if (self.phase != "accepted" or self.receipt is None or set(args) != {"job_id"}
                or recorded_binding != {"tool": "cv.roi.status", "argument": "job_id", "value": args["job_id"]}):
            raise ValueError("Recorded status correlation is not an admitted typed binding")
        archived_job = args["job_id"]
        choice["arguments"] = json.dumps({"job_id": self.job_id}, ensure_ascii=False)
        delivered = json.dumps(choice, ensure_ascii=False)
        return delivered, {"tool": "cv.roi.status", "argument": "job_id",
            "recorded_job_id": archived_job, "current_job_id": self.job_id,
            "original_response_sha256": sha256(text.encode()).hexdigest(),
            "delivered_response_sha256": sha256(delivered.encode()).hexdigest()}


class AgentRecordingSession:
    def __init__(self, window, panel, directory, *, mode, manifest_sha256=None, prefix_directory=None):
        self.window, self.panel, self.directory = window, panel, directory
        self.mode, self.manifest_sha256 = mode, manifest_sha256
        self.prefix_directory = prefix_directory
        self.installed = False
        self.runtime = None
        self.results, self.background_receipts, self.connections = [], {}, []
        self.duplicate_publication = False
        self.background_results = {}
        self.transport_override = None
        self.task_id = None

    def install(self):
        from ai_agent.chat import tool_agent
        from ai_agent.conversations.store import ConversationStore
        window, owner = self.window, self.window.runtime.roi_target
        if self.installed or window.is_chat_busy() or owner.busy or window.store.load_messages(limit=1):
            raise ValueError("Agent cassette requires a fresh idle ROI conversation")
        if ConversationStore(window.store).read()["backend_id"] != "custom":
            raise ValueError("Select Custom visibly in this new demonstration conversation")
        if getattr(tool_agent.run_tool_agent, "_ros_film_cassette", False):
            raise ValueError("Another scoped Agent cassette is active")
        self.session_id = window.store.session_id
        self.identity = dict(owner.identity)
        self.element_id = self.identity["element_id"]
        pixels = np.ascontiguousarray(owner.image)
        self.source_pixels = pixels.copy()
        frozen = owner._frozen
        self.admitted_methods = tuple(frozen.schemas)
        self.binding = {"backend": "custom", "goal": USER_GOAL, "roi": self.identity["roi"],
            "pixels": {"shape": list(pixels.shape), "dtype": str(pixels.dtype),
                       "sha256": sha256(pixels.tobytes()).hexdigest()},
            "initial_method": frozen.mode, "initial_params": json.loads(frozen.params_json),
            "schemas_sha256": digest({k: [asdict(p) for p in v] for k, v in frozen.schemas.items()})}
        self.original_tool_loop = tool_agent.run_tool_agent
        self.original_run = window.runtime.run_chat_request
        self.old_run_override = window.runtime.__dict__.get("run_chat_request")

        def run_guard(request, **kwargs):
            backend = request.backend_context.backend_id if request.backend_context else "custom"
            if request.session_id != self.session_id or backend != "custom":
                raise ValueError("The cassette conversation or its selected backend changed")
            if self.runtime is None and request.text != USER_GOAL:
                raise ValueError("The new Agent conversation does not contain the reviewed plate goal")
            return self.original_run(request, **kwargs)

        def tool_loop(request, *, llm_runtime, **kwargs):
            if request.session_id != self.session_id:
                return self.original_tool_loop(request, llm_runtime=llm_runtime, **kwargs)
            self.chat_request = request
            self.job_id = window.runtime.roi_adapter.request_id
            self.projection = self._projection(request, kwargs["handoff"].payload)
            if self.projection.phase == "accepted":
                processed = self.background_results[self.job_id].value.request
                recipe_factory = getattr(processed, "execution_recipe", None)
                if callable(recipe_factory):
                    self.projection.full_recipe = recipe_factory()
            if self.runtime is None:
                self.runtime = AgentRecordingRuntime(self.directory, mode=self.mode, binding=self.binding,
                    delegate=llm_runtime if self.mode in {"record", "resume"} else None,
                    manifest_sha256=self.manifest_sha256,
                    prefix_directory=self.prefix_directory,
                    bindings_for_request=lambda invoke: self.projection)
            self.runtime.skill_turn = kwargs.get("skill_turn")
            transport = self.transport_override(self.runtime) if self.transport_override else self.runtime
            return self.original_tool_loop(request, llm_runtime=transport, **kwargs)

        tool_loop._ros_film_cassette = True
        self.tool_loop, self.run_guard = tool_loop, run_guard
        tool_agent.run_tool_agent = tool_loop
        window.runtime.run_chat_request = run_guard
        self.connections.append(window._chat_execution.result.connect(self._result))
        self.connections.append(panel_owner(self.panel).completed.connect(self._published))
        self.connections.append(self.panel.mw.cv_execution_scheduler.job_finished.connect(self._processed))
        self.installed = True
        return self

    def _verified_receipt(self):
        if len(self.background_receipts) != 1 or self.duplicate_publication:
            raise ValueError("Continuation needs exactly one current ROI publication")
        receipt = next(iter(self.background_receipts.values()))
        result = self.background_results.get(receipt.request_id)
        request = result.value.request if result is not None and result.ok and result.value is not None else None
        if (not receipt.accepted or receipt.request_id != self.job_id
                or receipt.element_id != self.identity["element_id"]
                or receipt.element_uuid != self.identity["element_uuid"]
                or not receipt.run_id or not receipt.artifact_ref or request is None
                or request.execution_recipe_hash != receipt.execution_recipe_hash
                or tuple(request.roi_rect) != tuple(self.binding["roi"])
                or not np.array_equal(request.image, self.source_pixels)
                or not request.force_save or request.live_preview):
            raise ValueError("Continuation receipt is not the fresh original ROI result")
        return asdict(receipt), {"method": request.mode, "params": json.loads(request.params_json),
            "execution_recipe_hash": request.execution_recipe_hash, "roi": list(request.roi_rect),
            "source_pixels": self.binding["pixels"]}

    def _projection(self, request, handoff):
        """Authorize one original task; never admit a second user turn as replay."""
        window, state = self.window, self.window._task_state
        messages = window.store.load_messages(limit=200)
        users = [row for row in messages if row["role"] == "user"]
        if (request.session_id != self.session_id or window.store.session_id != self.session_id
                or request.text != USER_GOAL or len(users) != 1 or users[0]["content"] != USER_GOAL
                or request.user_message_id != users[0]["id"]
                or any(row["session_id"] != self.session_id for row in messages)
                or state.request is None or state.request.request_id != request.request_id
                or dict(window.runtime.roi_target.identity) != self.identity):
            raise ValueError("Agent cassette is not the single original owned task")
        snapshots = window.store.load_context_snapshots(limit=50)
        snapshot = next((row for row in snapshots if row["id"] == request.context_snapshot_id
                         and row["session_id"] == self.session_id), None)
        if snapshot is None:
            raise ValueError("Agent request snapshot is not owned by this conversation")
        # A manual-confirmation turn also owns an output directory. It lives in
        # the current native snapshot without granting delegated permissions.
        if (request.context_snapshot.get("payload", {}).get("metadata", {}).get("delegated_output_root")
                != snapshot.get("payload", {}).get("metadata", {}).get("delegated_output_root")):
            raise ValueError("Agent task output directory differs from its owned snapshot")
        actions = window.store.load_actions(limit=200)
        if any(row["session_id"] != self.session_id or row["action_kind"] != "cv.roi.propose" for row in actions):
            raise ValueError("ROI cassette contains an unrelated action")
        memory = dict(request.metadata.get("task_memory") or {})
        grant = window._delegated_execution.grant
        if dict(request.metadata.get("delegated_task") or {}) != (grant.summary() if grant else {}):
            raise ValueError("Agent cassette delegation differs from the current native grant")
        if self.task_id is None:
            self.task_id = request.request_id
        if state.task_id != self.task_id:
            raise ValueError("Agent cassette task owner changed")
        receipt = recipe = None
        phase = "initial"
        if memory:
            receipt, recipe = self._verified_receipt()
            decisions = memory.get("decisions", [])
            if (memory.get("task_id") != self.task_id or memory.get("phase") != "ready_to_resume"
                    or memory.get("usage") != state.usage or decisions != state.decisions
                    or len(decisions) != 2):
                raise ValueError("Continuation is not the current accepted task state")
            applied, observed = decisions
            if (applied.get("decision") != "approved" or applied.get("kind") != "cv.roi.propose"
                    or applied.get("status") != "applied"
                    or applied.get("output", {}).get("job_id") != self.job_id
                    or observed.get("decision") != "job_observed" or observed.get("kind") != "cv.roi.status"
                    or observed.get("correlation") != {"job_id": self.job_id}
                    or observed.get("output", {}).get("receipt") != receipt
                    or observed.get("output", {}).get("state") != "completed"):
                raise ValueError("Continuation lacks native approval and accepted ROI observation")
            owned_action_ids = {row.get("metadata", {}).get("action_request", {}).get("request_id") for row in actions}
            if applied.get("action_id") not in owned_action_ids:
                raise ValueError("Continuation approval is not a current owned action")
            phase = "accepted"
        elif request.request_id != self.task_id or self.background_receipts or state.decisions:
            raise ValueError("A new user task cannot reuse this cassette")
        return ROIRecordingProjection(request, handoff, self.identity, self.job_id,
            phase=phase, receipt=receipt, applied_recipe=recipe,
            admitted_methods=self.admitted_methods)

    def _result(self, result):
        if result.session_id == self.session_id:
            self.results.append(result)

    def _published(self, receipt):
        if receipt.element_id == self.element_id:
            if receipt.request_id in self.background_receipts:
                self.duplicate_publication = True
            self.background_receipts[receipt.request_id] = receipt

    def _processed(self, owner, result):
        job_id = str(owner.owner_id).removeprefix("background-roi:")
        if owner.owner_id == "background-roi:" + job_id and job_id == getattr(self, "job_id", None):
            if job_id in self.background_results:
                self.duplicate_publication = True
            self.background_results[job_id] = result

    def cleanup_ready(self):
        return (not self.window.is_chat_busy() and not self.window._delegated_execution.waiter.active
                and self.window._task_state.phase not in {"running", "awaiting_confirmation",
                    "awaiting_job", "ready_to_resume", "awaiting_user_input"}
                and not self.window.runtime.roi_target.busy
                and not (self.runtime and self.runtime.in_flight))

    def request_close(self):
        if self.runtime:
            self.runtime.cancel.set()
        self.window.stop_task()

    def finish(self):
        if not self.cleanup_ready() or self.runtime is None or not self.results:
            raise ValueError("Recorded Agent turn and CV owner have not completed")
        if len(self.background_receipts) != 1 or self.duplicate_publication:
            raise ValueError("Exactly one fresh ROI publication is required")
        receipt = next(iter(self.background_receipts.values()))
        if not receipt.accepted or not receipt.run_id or not receipt.artifact_ref:
            raise ValueError("ROI owner did not accept the actual CV result")
        if (self.results[-1].status != "completed"
                or any(r.status not in {"completed", "awaiting_confirmation"} for r in self.results)):
            raise ValueError("Agent turn failed or was cancelled")
        from screen_selector.cv.methods.core.param_normalization import normalize_external_cv_params
        choices = [json.loads(json.loads(read_bounded(
            self.runtime.directory / f"call-{index:02d}.json", 4_000_000))["response"]["text"])
            for index in range(1, self.runtime.calls + 1)]
        proposed = [json.loads(row["arguments"]) for row in choices if row.get("tool") == "cv.roi.propose"]
        if len(proposed) != 1 or not any(row.get("tool") == "cv.roi.describe" for row in choices):
            raise ValueError("Recorded Agent must inspect ROI and issue exactly one real proposal")
        recommendation = proposed[0]
        result = self.background_results.get(receipt.request_id)
        request = result.value.request if result is not None and result.ok and result.value is not None else None
        normalized = normalize_external_cv_params(recommendation["method"], recommendation["params"])
        if (request is None or request.mode != recommendation["method"]
                or request.execution_recipe_hash != receipt.execution_recipe_hash
                or tuple(request.roi_rect) != tuple(self.binding["roi"])
                or not np.array_equal(request.image, self.source_pixels)
                or not request.force_save or request.live_preview):
            raise ValueError("Fresh ROI publication differs from recorded model recommendation or pixels")
        actual = json.loads(request.params_json)
        if any(actual.get(k) != v for k, v in normalized.items()):
            raise ValueError("Fresh CV parameters differ from the actual recorded proposal")
        element = self.panel.mw.selection_manager.get_element_by_id(self.element_id)
        if element is None or receipt.run_id not in {str(getattr(row, "cv_run_id", "")) for row in element.image_series}:
            raise ValueError("Accepted CV run is absent from the original ROI")
        rows = [r.as_dict() for r in self.results]
        evidence = self.runtime.finish(native_result=rows, owner_receipt=asdict(receipt))
        evidence.update(backend="custom", parsed_recommendation=recommendation,
                        native_result=rows, source_pixels_verified=True,
                        contours_count=len(result.value.frame.contours) if result.value.frame.contours is not None else None)
        return evidence

    def close(self):
        if not self.installed:
            return
        if not self.cleanup_ready():
            self.request_close()
            raise RuntimeError("Drain the ordinary Agent/CV owners before restoring transport")
        from ai_agent.chat import tool_agent
        if tool_agent.run_tool_agent is not self.tool_loop or self.window.runtime.run_chat_request is not self.run_guard:
            raise RuntimeError("The scoped Agent transport owner changed")
        tool_agent.run_tool_agent = self.original_tool_loop
        if self.old_run_override is None:
            del self.window.runtime.run_chat_request
        else:
            self.window.runtime.run_chat_request = self.old_run_override
        for connection in self.connections:
            QObject.disconnect(connection)
        self.connections.clear()
        self.installed = False


def panel_owner(panel):
    return panel.background_auto_tune
