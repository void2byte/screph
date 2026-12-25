"""Sequential scenario-plan runner for a live Screph session."""

from __future__ import annotations

from time import monotonic
from dataclasses import replace
from math import ceil
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal, Qt
from PySide6.QtGui import QGuiApplication

from .contracts import RUN_REPORT_FORMAT, ScenarioResult, utc_now
from .context import ScenarioContext
from .execution import ScenarioExecution
from .registry import create_execution
from .catalog import scenario_catalog
from .plans import RunPlan
from .performance_monitor import PerformanceMonitor


class ScenarioPlanRunner(QObject):
    event_emitted = Signal(object)
    completed = Signal(object)

    def __init__(
        self,
        context: ScenarioContext,
        plan: RunPlan,
        *,
        parent: QObject | None = None,
        execution_factory=None,
    ) -> None:
        super().__init__(parent)
        self.context = context
        self._execution_factory = execution_factory or create_execution
        self.plan = plan.validated()
        self.scenario_ids = self.plan.scenario_ids
        self._jobs = tuple(
            (scenario_id, iteration)
            for iteration in range(1, self.plan.repetitions + 1)
            for scenario_id in self.scenario_ids
        )
        self._stop_after_current = False
        self._requires_restart = False
        self.run_id = f"test-run:{uuid4().hex}"
        self._index = -1
        self._active: ScenarioExecution | None = None
        self._performance_monitor = PerformanceMonitor(self)
        self._results: list[ScenarioResult] = []
        self._run_started_at = ""
        self._run_started_clock = 0.0
        self._scenario_started_at = ""
        self._scenario_started_clock = 0.0
        self._scenario_deadline_clock: float | None = None
        self._cancelled = False
        self._finished = False
        self._model_budget = getattr(context, "model_budget", None)
        self._budget_timer = QTimer(self)
        self._budget_timer.setInterval(250)
        self._budget_timer.timeout.connect(self._poll_model_budget)
        self._last_usage = None
        self._model_review_dialog = None
        self._model_review_paused = False
        self._editor_pause_started = None
        self._demo_document_workspaces = {}
        self._model_review_pause_started_clock: float | None = None
        self._budget_close_deadline = None
        self._budget_close_timer = QTimer(self)
        self._budget_close_timer.setSingleShot(True)
        self._budget_close_timer.timeout.connect(self._finish)
        self._definitions = {
            item.scenario_id: item for item in scenario_catalog()
        }
        self._scenario_timeout = QTimer(self)
        self._scenario_timeout.setSingleShot(True)
        self._scenario_timeout.timeout.connect(self._check_scenario_timeout)
        self._dialog_guard = getattr(context, "dialog_guard", None)
        self._dialog_cursor = getattr(context, "dialog_guard_cursor", 0)
        if self._dialog_guard is not None:
            self._dialog_guard.dismissed.connect(self._on_dialog_dismissed)
        self._diagnostics = getattr(context, "diagnostics", None)
        self._diagnostic_cursor = getattr(context, "diagnostic_cursor", 0)
        if self._diagnostics is not None:
            self._diagnostics.fault.connect(self._on_background_fault)

    @property
    def is_running(self) -> bool:
        return bool(self._run_started_at) and not self._finished

    def start(self) -> None:
        if self._run_started_at:
            raise RuntimeError("Application test plan already started")
        self._run_started_at = utc_now()
        self._run_started_clock = monotonic()
        if self._model_budget is not None:
            from threading import get_ident
            self._model_budget.begin(self.run_id, self.plan.model_limits)
            self._model_budget.configure_review(bool(getattr(
                self.context, "interactive_model_limits", QGuiApplication.platformName() == "windows")),
                owner_thread=get_ident())
            self._budget_timer.start()
        self._emit(
            "run_started",
            scenario_ids=list(self.scenario_ids),
            total=len(self._jobs),
        )
        QTimer.singleShot(0, self._start_next)

    def cancel(self) -> None:
        if self._finished:
            return
        self._cancelled = True
        if self._model_budget is not None:
            self._model_budget.cancel()
        self._close_model_review()
        self._resume_model_review()
        self._scenario_timeout.stop()
        if self._active is not None:
            try:
                self._active.cancel()
            except Exception as error:
                import traceback
                self.context.session_tainted = True
                self._record_failure(str(error), traceback.format_exc())
        else:
            self._finish()

    def _start_next(self) -> None:
        if self._finished:
            return
        if self._cancelled or self._stop_after_current:
            self._finish()
            return
        self._index += 1
        if self._index >= len(self._jobs):
            self._finish()
            return
        scenario_id, iteration = self._jobs[self._index]
        if self._diagnostics is not None:
            self._diagnostics.reset_timing()
        self._scenario_started_at = utc_now()
        self._scenario_started_clock = monotonic()
        definition = self._definitions[scenario_id]
        self._editor_allowance_ms = self._authored_allowance_ms(definition, self.plan.parameters[scenario_id])
        self._scenario_deadline_clock = (
            self._scenario_started_clock + self._timeout_ms(definition) / 1000
        )
        try:
            execution = self._execution_factory(
                scenario_id, self.context,
                parameters=self.plan.parameters[scenario_id], parent=self,
            )
            if self.plan.parameters[scenario_id].get("character_enabled", False):
                from screph_character.demos.companion import attach_character
                attach_character(execution)
        except Exception as error:
            import traceback
            self._record(ScenarioResult(
                scenario_id=scenario_id, status="failed",
                started_at=self._scenario_started_at, completed_at=utc_now(),
                duration_ms=max(0, int((monotonic() - self._scenario_started_clock) * 1000)),
                summary=str(error), error=str(error),
                details=traceback.format_exc(), iteration=iteration,
            ))
            return
        self._active = execution
        self._performance_monitor.start(execution.performance)
        execution.progress.connect(self._on_progress)
        execution.completed.connect(self._on_completed)
        execution.failed.connect(self._on_failed)
        execution.blocked.connect(self._on_blocked)
        execution.presentation_event.connect(self._on_presentation_event)
        self._emit(
            "scenario_started",
            scenario_id=scenario_id,
            index=self._index + 1,
            iteration=iteration,
            total=len(self._jobs),
        )
        if self._deadline_expired():
            self._on_scenario_timeout()
            return
        self._arm_scenario_timeout()
        try:
            execution.start()
        except Exception as error:
            import traceback
            from .journeys.base import PrerequisiteUnavailable
            if isinstance(error, PrerequisiteUnavailable):
                self._record_blocked(str(error), "")
            else:
                self._record_failure(str(error), traceback.format_exc())

    def _on_progress(self, value: int, message: str) -> None:
        self._emit(
            "scenario_progress",
            scenario_id=self._jobs[self._index][0],
            iteration=self._jobs[self._index][1],
            value=max(0, min(100, int(value))),
            message=str(message),
        )

    def _on_presentation_event(self, event):
        name = event.get("event")
        if name == "demo_editor_document":
            source = self.sender() or self._active
            workspace = getattr(getattr(source, "demo_editor", None), "workspace", None)
            request_id = event.get("request_id")
            if workspace is not None and isinstance(request_id, str):
                # One in-flight document per workspace, bounded by the plan.
                self._demo_document_workspaces[request_id] = workspace
                while len(self._demo_document_workspaces) > 32:
                    self._demo_document_workspaces.pop(next(iter(self._demo_document_workspaces)))
        if (name == "demo_editor_runtime_applied" and self._active is not None
                and self._editor_pause_started is not None
                and (self.sender() is None or self.sender() is self._active)):
            definition = self._definitions[self._jobs[self._index][0]]
            allowance = self._authored_allowance_ms(definition, self._active.parameters)
            previous = self._editor_allowance_ms
            # Use a high-water mark: removing and readding one pause cannot
            # grow the deadline indefinitely. Operational watchdogs are intact.
            if allowance > previous:
                if self._scenario_deadline_clock is not None:
                    self._scenario_deadline_clock += (allowance - previous) / 1000
                self._editor_allowance_ms = allowance
        if name == "demo_editor_pause":
            if event.get("paused") and self._editor_pause_started is None:
                self._editor_pause_started = monotonic()
                self._scenario_timeout.stop()
            elif not event.get("paused") and self._editor_pause_started is not None:
                if self._scenario_deadline_clock is not None:
                    self._scenario_deadline_clock += monotonic() - self._editor_pause_started
                self._editor_pause_started = None
                if not self._model_review_paused:
                    self._arm_scenario_timeout()
        if name in {"demo_editor_gesture", "demo_editor_document", "demo_editor_error", "demo_editor_pause"}:
            self._emit(name, scenario_id=self._jobs[self._index][0],
                       **{key: value for key, value in event.items() if key not in {"event", "scenario_id"}})

    def acknowledge_demo_document(self, payload):
        from .demo_document_protocol import validate_document_ack
        try:
            ack = validate_document_ack(payload)
            workspace = self._demo_document_workspaces.get(ack["request_id"])
            if workspace is None or workspace.ex.scenario_id != ack["scenario_id"]:
                return {"accepted": False, "error": "No matching pending demonstration document"}
            result = workspace.acknowledge_document(ack)
            if result.get("accepted"):
                self._demo_document_workspaces.pop(ack["request_id"], None)
            return result
        except (ValueError, OSError, RuntimeError) as error:
            return {"accepted": False, "error": str(error)[:2000]}

    def _on_completed(self, evidence: object) -> None:
        if self._finished or self._active is None or (self.sender() is not None and self.sender() is not self._active):
            return
        if not self._cancelled and self._deadline_expired():
            self._on_scenario_timeout()
            return
        if self._model_budget is not None and self._model_budget.stopped:
            self._record_failure(self._model_budget.stopped, "")
            return
        if self._diagnostics is not None and self._diagnostics.failures_since(self._diagnostic_cursor):
            self._record_failure("Background failure", "")
            return
        if self._dialog_guard is not None:
            self._dialog_guard.inspect(force=True)
            if self._dialog_guard.failures_since(self._dialog_cursor):
                self._record_failure("Unexpected dialog", "")
                return
        result = ScenarioResult(
            scenario_id=self._jobs[self._index][0],
            iteration=self._jobs[self._index][1],
            status="cancelled" if self._cancelled else "passed",
            started_at=self._scenario_started_at,
            completed_at=utc_now(),
            duration_ms=max(
                0, int((monotonic() - self._scenario_started_clock) * 1000)
            ),
            summary="Проверка пройдена",
            evidence=dict(evidence) if isinstance(evidence, dict) else {},
        )
        self._record(result)

    def _on_failed(self, message: str, details: str) -> None:
        if self._finished or self._active is None or (self.sender() is not None and self.sender() is not self._active):
            return
        self._record_failure(message, details)

    def _record_failure(self, message: str, details: str) -> None:
        if not self._cancelled and self._model_budget is not None and self._model_budget.stopped:
            message = QCoreApplication.translate(
                "ScenarioPlanRunner", "Обращение к модели остановлено лимитом Test Lab: {reason}").format(
                    reason=self._model_budget.stopped)
        if self._diagnostics is not None:
            failures = self._diagnostics.failures_since(self._diagnostic_cursor)
            if failures:
                import json
                message = "Background failure: " + failures[-1]["message"]
                details += "\nDiagnostics: " + json.dumps(failures, ensure_ascii=False)
        if self._dialog_guard is not None:
            self._dialog_guard.inspect(force=True)
            failures = self._dialog_guard.failures_since(self._dialog_cursor)
            if failures:
                message = "Unexpected dialog: " + failures[-1]["text"]
                import json
                details += "\nDialogs: " + json.dumps(failures, ensure_ascii=False)
        result = ScenarioResult(
            scenario_id=self._jobs[self._index][0],
            iteration=self._jobs[self._index][1],
            status="cancelled" if self._cancelled else "failed",
            started_at=self._scenario_started_at,
            completed_at=utc_now(),
            duration_ms=max(
                0, int((monotonic() - self._scenario_started_clock) * 1000)
            ),
            summary=str(message),
            error=str(message),
            details=str(details),
        )
        self._record(result)

    def _on_background_fault(self, record):
        if (not record["expected"] and self._active is not None and not self._finished
                and record in self._diagnostics.failures_since(self._diagnostic_cursor)):
            self._active.cancel()

    def _on_blocked(self, message, details):
        if self._finished or self._active is None or (self.sender() is not None and self.sender() is not self._active):
            return
        self._record_blocked(message, details)

    def _record_blocked(self, message, details):
        if self._dialog_guard is not None:
            self._dialog_guard.inspect(force=True)
        if ((self._diagnostics is not None and self._diagnostics.failures_since(self._diagnostic_cursor))
                or (self._dialog_guard is not None and self._dialog_guard.failures_since(self._dialog_cursor))):
            self._record_failure(message, details)
            return
        self._record(ScenarioResult(
            scenario_id=self._jobs[self._index][0], iteration=self._jobs[self._index][1],
            status="blocked", started_at=self._scenario_started_at, completed_at=utc_now(),
            duration_ms=int((monotonic()-self._scenario_started_clock)*1000),
            summary=message, error=message, details=details,
        ))

    def _on_dialog_dismissed(self, record):
        if (record["failure"] and self._active is not None and not self._finished
                and record in self._dialog_guard.failures_since(self._dialog_cursor)):
            self._active.cancel()

    def _record(self, result: ScenarioResult) -> None:
        if self._model_budget is not None:
            pending = self._model_budget.snapshot().get("review_pending")
            if pending is not None and self._model_budget.active:
                # A failed native interrupt/tool drain cannot leave an orphan
                # review that would resume inference in a subsequent scenario.
                self._model_budget.resolve_review(pending["review_id"], proceed=False,
                                                   origin="execution_ended")
                self._stop_after_current = True
        self._close_model_review()
        self._resume_model_review()
        self._scenario_timeout.stop()
        self._scenario_deadline_clock = None
        self._editor_pause_started = None
        evidence = dict(result.evidence)
        if self._diagnostics is not None:
            evidence["diagnostics"] = self._diagnostics.records[self._diagnostic_cursor:]
            evidence["max_event_loop_gap_ms"] = round(self._diagnostics.max_event_loop_gap_ms, 2)
            self.context.diagnostic_cursor = len(self._diagnostics.records)
            self._diagnostic_cursor = self.context.diagnostic_cursor
        if self._active is not None:
            evidence.update(getattr(self._active, "final_evidence", {}))
        performance = self._performance_monitor.finish()
        if performance is not None:
            evidence["performance_metrics"] = performance
        result = replace(result, evidence=evidence)
        if self._dialog_guard is not None:
            self.context.dialog_guard_cursor = len(self._dialog_guard.records)
            self._dialog_cursor = self.context.dialog_guard_cursor
        active = self._active
        if active is not None:
            self._disconnect_execution(active)
        self._active = None
        if self.context.session_tainted:
            self._requires_restart = True
            self._stop_after_current = True
        if result.status in {"failed", "blocked"} and self.plan.stop_on_failure:
            self._stop_after_current = True
        self._results.append(result)
        self._emit("scenario_completed", result=result.to_document())
        # Executions remain children of the bounded runner lifetime.  A timed
        # out immediate callback may still unwind from a nested Qt dialog;
        # deleting its QObject here would make its final signal access crash.
        QTimer.singleShot(0, self._start_next)

    def _deadline_expired(self) -> bool:
        return (
            self._scenario_deadline_clock is not None
            and not self._model_review_paused
            and self._editor_pause_started is None
            and monotonic() >= self._scenario_deadline_clock
        )

    def _arm_scenario_timeout(self) -> None:
        deadline = self._scenario_deadline_clock
        if deadline is not None:
            self._scenario_timeout.start(max(1, ceil((deadline - monotonic()) * 1000)))

    def _check_scenario_timeout(self) -> None:
        if (self._finished or self._active is None or self._model_review_paused
                or self._editor_pause_started is not None or self._cancelled):
            return
        if self._deadline_expired():
            self._on_scenario_timeout()
        else:
            # Qt timers may fire slightly early; the monotonic deadline owns
            # the decision, and a delayed timer cannot turn a late success green.
            self._arm_scenario_timeout()

    def _on_scenario_timeout(self) -> None:
        active = self._active
        if self._finished or active is None:
            return
        self._disconnect_execution(active)
        self._requires_restart = True
        self._stop_after_current = True
        self.context.session_tainted = True
        details = "ScenarioPlanRunner terminated the timed-out execution."
        try:
            active.cancel()
        except Exception:
            import traceback
            details += "\nCancellation also failed:\n" + traceback.format_exc()
        self._active = None
        definition = self._definitions[self._jobs[self._index][0]]
        message = (
            "Сценарий превысил лимит времени: "
            f"{self._timeout_ms(definition) // 1000} с"
        )
        self._record(
            ScenarioResult(
                scenario_id=self._jobs[self._index][0],
                iteration=self._jobs[self._index][1],
                status="failed",
                started_at=self._scenario_started_at,
                completed_at=utc_now(),
                duration_ms=max(
                    0, int((monotonic() - self._scenario_started_clock) * 1000)
                ),
                summary=message,
                error=message,
                details=details,
                evidence=dict(getattr(active, "final_evidence", {})),
            )
        )

    def _timeout_ms(self, definition) -> int:
        # A deliberate slow-motion plan must not time out solely because its
        # configured pauses exceed the default estimate (up to 160 gestures).
        delay = self.plan.parameters[definition.scenario_id].get("step_delay_ms", 0)
        base = max(int(definition.estimated_seconds) * 1000, delay * 160)
        authored_ms = self._authored_allowance_ms(definition, self.plan.parameters[definition.scenario_id])
        native_turns = {"code.codex.external": 1, "code.codex-agent.external": 2,
                        "plugins.agent-authoring.external": 1,
                        "demo.project-code": 1, "demo.screen-capture-codex": 1,
                        "agent.annotation-demo.external": 4,
                        "agent.delegated-workflow.external": 2}.get(definition.scenario_id, 0)
        native_budget_ms = native_turns * self.plan.model_limits.native_request_seconds * 1000
        parameters = self.plan.parameters[definition.scenario_id]
        if (definition.scenario_id == "demo.explorer-agent"
                and parameters.get("code_response_mode") == "record"
                and not parameters.get("resume_report")):
            from .journeys.explorer_demo_content import AUTHORING_LIMIT_SECONDS
            native_budget_ms += AUTHORING_LIMIT_SECONDS * 1000
        return max(10_000, base * self.plan.timeout_multiplier, native_budget_ms + base) + authored_ms

    @staticmethod
    def _authored_allowance_ms(definition, parameters):
        from .demo_authoring import presentation_allowance
        base = max(int(definition.estimated_seconds), parameters.get("step_delay_ms", 0) * .16)
        return ceil(presentation_allowance(definition.scenario_id, parameters, base) * 1000)

    def _disconnect_execution(self, active: ScenarioExecution) -> None:
        for signal, callback in (
            (active.progress, self._on_progress),
            (active.completed, self._on_completed),
            (active.failed, self._on_failed),
            (active.blocked, self._on_blocked),
            (active.presentation_event, self._on_presentation_event),
        ):
            signal.disconnect(callback)

    def _finish(self) -> None:
        if self._finished:
            return
        self._close_model_review()
        self._resume_model_review()
        self._scenario_timeout.stop()
        self._budget_timer.stop()
        model_shutdown_error = ""
        if self._model_budget is not None:
            self._model_budget.end()
            if self._model_budget.snapshot()["pending"]:
                if self._budget_close_deadline is None:
                    self._budget_close_deadline = monotonic() + 5
                if monotonic() < self._budget_close_deadline:
                    self._budget_close_timer.start(50)
                    return
                model_shutdown_error = "Model requests did not stop before test cleanup"
                self.context.session_tainted = True
                self._requires_restart = True
        self._finished = True
        self._budget_close_timer.stop()
        statuses = {result.status for result in self._results}
        status = ("cancelled" if self._cancelled else "failed" if "failed" in statuses
                  else "blocked" if "blocked" in statuses else "passed")
        if model_shutdown_error or (self._model_budget is not None and self._model_budget.stopped):
            status = "failed"
        report = {
            "format": RUN_REPORT_FORMAT,
            "run_id": self.run_id,
            "status": status,
            "started_at": self._run_started_at,
            "completed_at": utc_now(),
            "duration_ms": max(
                0, int((monotonic() - self._run_started_clock) * 1000)
            ),
            "scenario_ids": list(self.scenario_ids),
            "plan": self.plan.to_document(),
            "model_usage": self._model_budget.snapshot() if self._model_budget is not None else {},
            "model_shutdown_error": model_shutdown_error,
            "total": len(self._jobs),
            "skipped": len(self._jobs) - len(self._results),
            "requires_restart": self._requires_restart,
            "results": [result.to_document() for result in self._results],
            "passed": sum(result.status == "passed" for result in self._results),
            "failed": sum(result.status == "failed" for result in self._results),
            "blocked": sum(result.status == "blocked" for result in self._results),
            "cancelled": sum(
                result.status == "cancelled" for result in self._results
            ),
        }
        self._emit("model_usage", usage=report["model_usage"])
        self._emit("run_completed", report=report)
        self.completed.emit(report)

    def _poll_model_budget(self):
        if self._finished or self._model_budget is None:
            return
        usage = self._model_budget.snapshot()
        if usage != self._last_usage:
            self._last_usage = usage
            self._emit("model_usage", usage=usage)
        review = usage.get("review_pending")
        if review is not None and usage["active"] and not usage["stopped"]:
            if not self._model_review_paused:
                if self._active is not None and self._deadline_expired():
                    self._on_scenario_timeout()
                    return
                self._model_review_paused = True
                self._model_review_pause_started_clock = monotonic()
                self._scenario_timeout.stop()
                if self._active is not None:
                    self._active.suspend_for_model_review()
            if review["ready"] and self._model_review_dialog is None:
                from .ui.model_limit_dialog import ModelLimitDialog
                from PySide6.QtWidgets import QWidget
                owner = getattr(self.context, "selector", None)
                dialog = ModelLimitDialog(review, self._model_budget.limits,
                                          parent=owner if isinstance(owner, QWidget) else None)
                self._model_review_dialog = dialog
                dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
                if self._dialog_guard is not None:
                    self._dialog_guard.allow_operator_dialog(dialog)
                dialog.decision_made.connect(
                    lambda decision, review_id=review["review_id"]: self._resolve_model_review(review_id, decision))
                dialog.show()
            return
        if usage["stopped"] and not self._stop_after_current:
            self._close_model_review()
            self._resume_model_review()
            self._stop_after_current = True
            if self._active is not None:
                self._active.cancel()

    def _resolve_model_review(self, review_id, decision):
        dialog = self._model_review_dialog
        if dialog is None:
            return
        try:
            self._model_budget.resolve_review(
                review_id, proceed=bool(decision.get("continue")),
                limits=decision.get("limits"), remove_ceilings=bool(decision.get("remove_ceilings")))
        except ValueError:
            dialog.show_error(self.tr("Новый предел всё ещё ниже текущего расхода или требуемого резерва. Увеличьте его или уберите потолок лимитов."))
            return
        self.plan = replace(self.plan, model_limits=self._model_budget.limits)
        self._close_model_review()
        self._resume_model_review()
        self._poll_model_budget()

    def _close_model_review(self):
        dialog = self._model_review_dialog
        self._model_review_dialog = None
        if dialog is not None:
            dialog.blockSignals(True)
            dialog.hide()
            if self._dialog_guard is not None:
                self._dialog_guard.release_dialog(dialog)
            dialog.deleteLater()

    def _resume_model_review(self):
        if not self._model_review_paused:
            return
        self._model_review_paused = False
        paused_at = self._model_review_pause_started_clock
        self._model_review_pause_started_clock = None
        if paused_at is not None and self._scenario_deadline_clock is not None:
            self._scenario_deadline_clock += monotonic() - paused_at
        if self._active is not None:
            self._active.resume_from_model_review()
            self._arm_scenario_timeout()

    def _emit(self, event: str, **payload: object) -> None:
        self.event_emitted.emit(
            {"type": "event", "event": event, "run_id": self.run_id, **payload}
        )


__all__ = ["ScenarioPlanRunner"]
