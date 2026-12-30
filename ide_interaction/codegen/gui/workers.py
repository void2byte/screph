from __future__ import annotations

import logging
import hashlib
import json
import traceback
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QThread, QTimer, Signal, Slot
from runtime.agent_hosts.general_stop import general_stop
from ui_common.application_shutdown import application_shutdown_barrier
from ..agent_core import (
    CodegenChatRequest,
    create_chat_backend,
    get_codegen_llm_status,
    inspect_agent_runtime_selection,
    normalize_chat_result,
)
from ..agent_ide import CodegenWorkerResult
from ..native_result_evidence import native_execution_evidence_from_result

logger = logging.getLogger(__name__)


def _text_fingerprint(value: object) -> dict[str, object]:
    text = str(value or "")
    raw = text.encode("utf-8")
    return {
        "sha256_bytes": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
    }


def _compact_workspace_changes(
    changes: object,
    *,
    limit: int = 64,
) -> list[dict[str, object]]:
    compact: list[dict[str, object]] = []
    for raw_change in list(changes or [])[: max(0, int(limit))]:
        if not isinstance(raw_change, dict):
            continue
        item: dict[str, object] = {
            key: str(raw_change.get(key) or "")[:512]
            for key in (
                "request_id",
                "path",
                "change_kind",
                "change_status",
                "recovery_error",
                "recovery_reason",
            )
            if key in raw_change
        }
        item["operations"] = [
            str(value)[:64]
            for value in list(raw_change.get("operations") or [])[:16]
        ]
        item["before_exists"] = bool(raw_change.get("before_exists"))
        item["after_exists"] = bool(raw_change.get("after_exists"))
        item["before"] = _text_fingerprint(raw_change.get("before_text"))
        item["after"] = _text_fingerprint(raw_change.get("after_text"))
        compact.append(item)
    return compact


class CodegenChatWorker(QThread):
    progress = Signal(str)  # status
    token = Signal(str)  # live OpenHands LLM delta
    finished_signal = Signal(object)  # CodegenWorkerResult
    # This worker may be in the middle of a direct workspace write.  It must be
    # allowed to observe interruption and execute its request-scoped rollback.
    cooperative_stop_only = True

    def __init__(
        self,
        request: CodegenChatRequest,
        parent=None,
    ):
        barrier = application_shutdown_barrier()
        super().__init__(barrier)
        self._shutdown_barrier = barrier
        if parent is not None:
            parent.destroyed.connect(self.requestInterruption)
        self.finished.connect(self._release_after_native_finish)
        self.request = request
        # Native lifetime belongs to the shutdown barrier; configuration belongs
        # to the logical caller. Capture it before leaving the GUI thread.
        self._settings_manager = getattr(parent, "settings_manager", None)
        self._handoff_phase = "worker_created"

    def start(self, priority=QThread.Priority.InheritPriority):
        self._shutdown_barrier.retain(
            self, request_stop=self.requestInterruption,
            is_stopped=lambda: self.wait(0),
        )
        try:
            super().start(priority)
        except BaseException:
            self._shutdown_barrier.forget(self)
            raise

    @Slot()
    def _release_after_native_finish(self):
        if not self.wait(0):
            QTimer.singleShot(20, self._release_after_native_finish)
            return
        self._shutdown_barrier.forget(self)
        self.deleteLater()

    def _must_stop(self) -> bool:
        """This request was stopped, or the person has stopped all agents, perhaps in another program."""
        if general_stop().active():
            self.requestInterruption()
            # A synchronous run has no running QThread to latch the interruption.
            return True
        return self.isInterruptionRequested()

    def _stage(self, phase: str) -> None:
        self._handoff_phase = phase
        logger.info("codegen.chat_stage request=%s phase=%s", self.request.turn_id, phase)

    def _record_handoff_terminal(
        self,
        *,
        success: bool,
        result: dict,
        details: str = "",
    ) -> None:
        try:
            from ..agent_core.workspace_context import CodegenWorkspaceContext

            # A backend may fail before it can return a delivery ID. Authority
            # comes from the exact immutable request bundle and owner task,
            # never from a backend-supplied ID alone.
            delivery_id = CodegenWorkspaceContext._validated_delivery_id(self.request)
            if not delivery_id:
                return
            result_delivery = str(result.get("handoff_delivery_id") or "").strip()
            if result_delivery and result_delivery != delivery_id:
                raise ValueError("handoff result belongs to another delivery")
            result_request = str(result.get("request_id") or "").strip()
            if result_request and result_request != self.request.turn_id:
                raise ValueError("handoff result belongs to another request")
            if success and not result_delivery:
                raise ValueError("successful handoff result has no delivery identity")
            from ide_interaction.agent_handoff_v2.control_store import ControlStore
            from ide_interaction.agent_handoff_v2.receipts import (
                export_delivery_receipt,
            )

            control_store_path = self.request.handoff_control_store_path
            if control_store_path is None:
                raise ValueError(
                    "validated handoff result has no control-store reference"
                )
            store = ControlStore(control_store_path)
            delivery = store.delivery_snapshot(delivery_id)["delivery"]
            plan = json.loads(delivery["materialization_plan_json"])
            workspace = Path(self.request.workspace_root or self.request.output_dir).resolve(strict=True)
            transport_path = Path(self.request.project_handoff["transport_path"]).resolve(strict=True)
            if (
                delivery["adapter_profile_id"] != "screph_code"
                or Path(plan["workspace"]).resolve(strict=True) != workspace
                or Path(delivery["bundle_path"]).resolve(strict=True) != transport_path.parent
            ):
                raise ValueError("handoff result differs from owner delivery scope")
            raw_recovery = (
                dict(result.get("recovery"))
                if isinstance(result.get("recovery"), dict)
                else {}
            )
            recovery = {
                "checkpointed": bool(raw_recovery.get("checkpointed")),
                "coverage": str(raw_recovery.get("coverage") or "")[:128],
                "tool_policy": str(raw_recovery.get("tool_policy") or "")[:32],
                "terminal_access": bool(raw_recovery.get("terminal_access")),
                "policy_violations": [
                    {
                        "error_code": str(item.get("error_code") or "")[:128],
                        "tool_name": str(item.get("tool_name") or "")[:128],
                        "summary": str(item.get("summary") or "")[:512],
                    }
                    for item in list(
                        raw_recovery.get("policy_violations") or []
                    )[:32]
                    if isinstance(item, dict)
                ],
            }
            compact_changes = _compact_workspace_changes(
                result.get("workspace_changes")
            )
            summary = {
                "success": bool(success),
                "assistant_text": str(result.get("text") or "")[:16000],
                "request_id": self.request.turn_id,
                "runtime_backend": str(
                    result.get("runtime_backend") or self.request.preferred_backend
                ),
                "workspace_changes": compact_changes,
                "recovery": recovery,
                "details": str(details or "")[:4096],
                "host_phase": self._handoff_phase,
            }
            completion_status = "completed" if success else (
                "cancelled" if self.isInterruptionRequested() else "failed"
            )
            native_execution = native_execution_evidence_from_result(result)
            runtime_backend = str(result.get("runtime_backend") or self.request.preferred_backend)
            observability = "runtime" if result_delivery and (
                runtime_backend != "codex" or success or native_execution
            ) else "host"
            if native_execution:
                summary["native_execution"] = native_execution
            for verification in list(
                raw_recovery.get("verification") or []
            )[:16]:
                if not isinstance(verification, dict):
                    continue
                verification_summary = {
                    key: value
                    for key, value in verification.items()
                    if key not in {"stdout", "stderr"}
                }
                verification_summary["stdout_preview"] = str(
                    verification.get("stdout") or ""
                )[:1024]
                verification_summary["stderr_preview"] = str(
                    verification.get("stderr") or ""
                )[:1024]
                store.record_external_evidence(
                    delivery_id=delivery_id,
                    kind="verification_observed",
                    producer="screph_code",
                    strength="verifier",
                    summary=verification_summary,
                )
            if summary["workspace_changes"]:
                store.record_external_evidence(
                    delivery_id=delivery_id,
                    kind="change_observed",
                    producer="screph_code",
                    strength="host",
                    summary={
                        "count": len(summary["workspace_changes"]),
                        "changes": summary["workspace_changes"][:64],
                    },
                )
            if observability == "runtime":
                store.record_external_evidence(
                    delivery_id=delivery_id,
                    kind="turn_completed",
                    producer="screph_code",
                    strength="runtime",
                    summary=summary,
                    delivery_state="terminal",
                )
            store.record_external_evidence(
                delivery_id=delivery_id,
                kind="result_collected",
                producer="screph_code",
                strength=observability,
                summary={
                    "completion_status": completion_status,
                    "host_phase": self._handoff_phase,
                    "workspace_change_count": len(
                        summary["workspace_changes"]
                    ),
                },
            )
            store.record_agent_result(
                delivery_id=delivery_id,
                completion_status=completion_status,
                result_observability=observability,
                result=summary,
            )
            export_delivery_receipt(store, delivery_id)
        except Exception:
            logger.exception("Failed to record Agent Handoff result")

    def run(self):
        try:
            self._stage("worker_started")
            if self._must_stop():
                self._record_handoff_terminal(success=False, result={}, details="Отменено пользователем")
                self.finished_signal.emit(
                    CodegenWorkerResult.failed("Отменено пользователем")
                )
                return

            request = self.request
            mode = (request.mode or "agent").strip().lower() or "agent"
            settings_manager = self._settings_manager
            self._stage("runtime_selection_started")
            diagnostics = inspect_agent_runtime_selection(
                preferred_backend=str(request.preferred_backend or ""),
                settings_manager=settings_manager,
                workspace_root=request.workspace_root or request.output_dir,
            )
            logger.info(
                "codegen.chat_runtime selected=%s requested=%s vendored=%s ready=%s reasons=%s missing=%s import_error=%s",
                diagnostics.selected_backend,
                diagnostics.requested,
                diagnostics.vendored_sdk_present,
                diagnostics.runtime_ready,
                ",".join(diagnostics.reasons),
                ",".join(diagnostics.missing_modules),
                diagnostics.import_error,
            )
            self._stage("backend_creation_started")
            backend = create_chat_backend(
                project_json=request.project_json,
                output_dir=request.output_dir,
                preferred_backend=str(request.preferred_backend or ""),
                settings_manager=settings_manager,
            )
            self._stage("backend_execution_started")
            result = normalize_chat_result(
                backend.execute_chat(
                    request=request,
                    on_progress=self.progress.emit,
                    on_token=self.token.emit,
                    should_stop=self._must_stop,
                )
            )

            if result.get("success"):
                text = str(result.get("text") or "")
                runtime_backend = str(
                    result.get("runtime_backend") or getattr(backend, "backend_name", "openhands")
                )
                if not text.strip():
                    provider = str(result.get("provider") or "").strip()
                    model = str(result.get("model") or "").strip()
                    extra = ""
                    if provider or model:
                        extra = f" (provider={provider or '?'}, model={model or '?'})"
                    details = QCoreApplication.translate(
                        "CodeIntegrationMessages",
                        "Пустой ответ от LLM",
                    ) + extra
                    self._record_handoff_terminal(
                        success=False,
                        result=result,
                        details=details,
                    )
                    self.finished_signal.emit(CodegenWorkerResult.failed(details))
                    return
                steps = result.get("steps")
                if not isinstance(steps, list):
                    steps = []
                timeline = result.get("timeline")
                if not isinstance(timeline, list):
                    timeline = []
                raw_metrics = (
                    dict(result.get("llm_metrics"))
                    if isinstance(result.get("llm_metrics"), dict)
                    else {}
                )
                llm_metrics = {
                    **raw_metrics,
                    "profile_id": str(
                        raw_metrics.get("profile_id") or result.get("profile_id") or ""
                    ),
                    "profile_label": str(
                        raw_metrics.get("profile_label")
                        or result.get("profile_label")
                        or result.get("provider")
                        or ""
                    ),
                    "provider": str(
                        raw_metrics.get("provider")
                        or result.get("provider")
                        or ""
                    ),
                    "model": str(raw_metrics.get("model") or result.get("model") or ""),
                    "model_canonical_name": str(
                        raw_metrics.get("model_canonical_name")
                        or result.get("model_canonical_name")
                        or ""
                    ),
                    "usage": (
                        raw_metrics.get("usage")
                        if isinstance(raw_metrics.get("usage"), dict)
                        else (
                            result.get("usage")
                            if isinstance(result.get("usage"), dict)
                            else {}
                        )
                    ),
                    "cost": (
                        raw_metrics.get("cost")
                        if isinstance(raw_metrics.get("cost"), dict)
                        else (
                            result.get("cost")
                            if isinstance(result.get("cost"), dict)
                            else {}
                        )
                    ),
                }
                payload = {
                    "text": text,
                    "steps": steps,
                    "timeline": timeline,
                    "mode": mode,
                    "llm_metrics": llm_metrics,
                    "runtime_backend": runtime_backend,
                    "context_mode": str(result.get("context_mode") or ""),
                    "context_chips": list(result.get("context_chips") or []),
                    "prompt_chips": list(result.get("prompt_chips") or []),
                    "request_id": str(result.get("request_id") or ""),
                    "handoff_delivery_id": str(
                        result.get("handoff_delivery_id") or ""
                    ),
                    "workspace_changes": list(result.get("workspace_changes") or []),
                    "recovery": (
                        dict(result.get("recovery"))
                        if isinstance(result.get("recovery"), dict)
                        else {}
                    ),
                    "conversation_id": str(result.get("conversation_id") or ""),
                    "pending_action_requests": list(
                        result.get("pending_action_requests") or []
                    ),
                }
                self._record_handoff_terminal(
                    success=True,
                    result=payload,
                )
                self.finished_signal.emit(CodegenWorkerResult.completed(payload))
            else:
                details = str(result.get("details") or result.get("details_full") or "")
                workspace_changes = list(result.get("workspace_changes") or [])
                recovery = (
                    dict(result.get("recovery"))
                    if isinstance(result.get("recovery"), dict)
                    else {}
                )
                failure_payload = {
                    "error": details,
                    "text": str(result.get("text") or ""),
                    "llm_metrics": dict(result.get("llm_metrics") or {}),
                    "details_full": str(result.get("details_full") or ""),
                    "request_id": str(result.get("request_id") or ""),
                    "handoff_delivery_id": str(
                        result.get("handoff_delivery_id") or ""
                    ),
                    "runtime_backend": str(result.get("runtime_backend") or ""),
                    "workspace_changes": workspace_changes,
                    "recovery": recovery,
                    "conversation_id": str(result.get("conversation_id") or ""),
                    "pending_action_requests": list(
                        result.get("pending_action_requests") or []
                    ),
                }
                self._record_handoff_terminal(
                    success=False,
                    result=failure_payload,
                    details=details,
                )
                self.finished_signal.emit(
                    CodegenWorkerResult.failed(details, payload=failure_payload)
                )
        except Exception as e:
            logger.exception("codegen.chat_failed request=%s phase=%s", self.request.turn_id, self._handoff_phase)
            details = f"{e}\n\n{traceback.format_exc()}"
            self._record_handoff_terminal(
                success=False,
                result={},
                details=details,
            )
            self.finished_signal.emit(CodegenWorkerResult.failed(details))

class LLMStatusWorker(QThread):
    status_ready = Signal(dict)

    def __init__(
        self, *, settings_manager=None, preferred_backend="auto", workspace_root=None,
    ):
        barrier = application_shutdown_barrier()
        super().__init__(barrier)
        self._shutdown_barrier = barrier
        self._settings_manager = settings_manager
        self._preferred_backend = str(preferred_backend)
        self._workspace_root = Path(workspace_root) if workspace_root is not None else None
        self._retained = False
        self._closing = False
        self._close_callbacks = []
        self.finished.connect(self._complete_close)

    def start(self):
        if self._closing:
            raise RuntimeError("Cannot restart a closing LLM status worker.")
        self._shutdown_barrier.retain(
            self, request_stop=self._request_stop, is_stopped=lambda: not self.isRunning(),
        )
        self._retained = True
        super().start()

    def close(self, *, done=None):
        if done is not None:
            self._close_callbacks.append(done)
        if not self.isRunning():
            self._complete_close()
        elif self._retained:
            self._shutdown_barrier.release(self)
        else:
            self._request_stop()

    def _request_stop(self):
        self._closing = True
        self.requestInterruption()
        self.quit()
        if not self.isRunning():
            self._complete_close()

    @Slot()
    def _complete_close(self):
        if self.isRunning():
            return
        self._closing = True
        if self._retained:
            self._shutdown_barrier.forget(self)
            self._retained = False
        callbacks, self._close_callbacks = self._close_callbacks, []
        for callback in callbacks:
            try:
                callback()
            except Exception:
                logger.exception("LLM status close callback failed")
        self.deleteLater()

    def run(self):
        try:
            settings_manager = self._settings_manager
            workspace_root = self._workspace_root
            preferred_backend = self._preferred_backend
            llm_status = get_codegen_llm_status(
                settings_manager=settings_manager,
                preferred_backend=preferred_backend,
            )
            if not llm_status.get("available"):
                # No usable connection: importing the agent runtime cannot make
                # this status ready and may delay a plain editing session.
                self.status_ready.emit(dict(llm_status))
                return
            diagnostics = inspect_agent_runtime_selection(
                preferred_backend=preferred_backend,
                settings_manager=settings_manager,
                workspace_root=workspace_root,
            )
            if diagnostics.selected_backend == "unavailable":
                details_parts: list[str] = ["Requested Codegen backend unavailable."]
                if diagnostics.missing_modules:
                    details_parts.append(
                        "Missing modules: " + ", ".join(diagnostics.missing_modules)
                    )
                if diagnostics.import_error:
                    details_parts.append("Import error: " + diagnostics.import_error)
                details = " ".join(details_parts).strip()
                self.status_ready.emit(
                    {
                        **dict(llm_status or {}),
                        "available": False,
                        "details": details,
                        "details_full": details,
                    }
                )
                return
            self.status_ready.emit(dict(llm_status or {}))
        except Exception as e:
            self.status_ready.emit({"available": False, "details": str(e)})
