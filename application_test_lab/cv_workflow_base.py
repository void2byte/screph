"""Shared scheduling, cancellation and evidence for live CV authoring workflows."""
from __future__ import annotations

import json
import sys
from time import monotonic
import traceback
from uuid import uuid4

import PySide6
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication
from .execution import ScenarioExecution
from .journeys.base import PrerequisiteUnavailable


class LiveCVWorkflowExecution(ScenarioExecution):
    def __init__(self, context, *, image_id: str, parent=None):
        super().__init__(parent)
        self.context = context
        self.image_id = image_id
        self.output = context.workspace_root / "cv-image-workflow" / f"{image_id}-{uuid4().hex[:8]}"
        self.records = []
        self.final_evidence = {}
        self.done = False
        self.advancing = False
        self.cancel_requested = False
        self.waiting = None
        self.pool = None
        self.verifications = []
        self.demo_execution = None
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._advance)


    def start(self):
        self.output.mkdir(parents=True, exist_ok=False)
        self.flow = self._workflow()
        self.timer.start()


    def cancel(self):
        if not self.done:
            self.cancel_requested = True
            if hasattr(self, "panel"):
                self.panel.context_ports.jobs.cancel("Test Lab workflow cancelled")
            for service in self.verifications:
                service.cancel()
            if self.demo_execution is not None:
                self.demo_execution.stop("Test Lab workflow cancelled")
            if not self.advancing:
                self._finish("CV image workflow cancelled")

    def suspend_for_model_review(self):
        self._model_review_at = monotonic()
        self._model_review_timer = self.timer.isActive()
        self.timer.stop()

    def resume_from_model_review(self):
        elapsed = monotonic() - self._model_review_at
        if self.waiting is not None:
            predicate, message, deadline = self.waiting
            self.waiting = predicate, message, deadline + elapsed
        if self._model_review_timer and not self.done:
            self.timer.start()


    @property
    def modal_errors(self):
        guard = getattr(self.context, "dialog_guard", None)
        return [record["text"] for record in guard.failures_since(
            getattr(self.context, "dialog_guard_cursor", 0))] if guard is not None else []


    def _advance(self):
        if self.done or self.advancing:
            return
        self.advancing = True
        try:
            from .demo_editor import block_execution
            if block_execution(self):
                return
            if self.modal_errors:
                raise RuntimeError("Screph displayed an error: " + self.modal_errors[-1])
            pending = self._pending_scene_error()
            if pending is not None:
                self.waiting = self.flow.throw(pending)
                return
            if self.waiting is not None:
                predicate, message, deadline = self.waiting
                try:
                    if not predicate():
                        if monotonic() > deadline:
                            raise TimeoutError(message)
                        return
                except Exception as error:
                    self.waiting = self.flow.throw(error)
                else:
                    self.waiting = next(self.flow)
            else:
                self.waiting = next(self.flow)
        except StopIteration:
            self._finish()
        except PrerequisiteUnavailable as exc:
            self._finish(str(exc), blocked=True)
        except Exception as exc:
            self._finish(str(exc), traceback.format_exc())
        finally:
            self.advancing = False
            if self.cancel_requested:
                self._finish("CV image workflow cancelled")

    def _pending_scene_error(self):
        return None


    @staticmethod
    def _wait(predicate, message, seconds=25):
        return predicate, message, monotonic() + seconds


    def _settle(self, seconds=0.25):
        deadline = monotonic() + seconds
        return self._wait(lambda: monotonic() >= deadline, "UI did not settle", seconds + 2)


    @staticmethod
    def _configure_processing_method(panel, key):
        from screen_selector.cv.panel.constants import set_current_algo_mode
        set_current_algo_mode(panel, key)

    @staticmethod
    def _choose(combo, value, *, role=Qt.ItemDataRole.UserRole):
        index = combo.findData(value, role)
        if index < 0:
            raise RuntimeError(f"Required GUI choice is absent: {value}")
        combo.setCurrentIndex(index)
        # Some authoring controls intentionally commit on activation only.
        combo.activated.emit(index)


    def _screenshot(self, name):
        path = self.output / f"{name}.png"
        if not self.selector.grab().save(str(path)):
            raise RuntimeError("Could not capture the live Selector")
        return str(path)


    def _finish(self, error="", detail="", *, blocked=False):
        if self.done:
            return
        from .runtime_cleanup import runtime_cleanup_result
        result = runtime_cleanup_result(self, error, detail, blocked=blocked)
        if result is None:
            return
        error, detail, blocked = result
        if self.cancel_requested and not error:
            error = "CV image workflow cancelled"
        self.done = True
        self.timer.stop()
        if error:
            if hasattr(self, "panel"):
                self.panel.context_ports.jobs.cancel("Test Lab workflow failed")
            for service in self.verifications:
                service.cancel()
            if self.demo_execution is not None:
                self.demo_execution.stop("Test Lab workflow failed")
        if self.pool is not None:
            self.pool.shutdown(wait=False, cancel_futures=True)
        failure_screenshot = ""
        if error and hasattr(self, "selector"):
            try:
                failure_screenshot = self._screenshot("failure")
            except Exception:
                detail += "\nFailure screenshot: " + traceback.format_exc()
        self.finishing.emit()
        try:
            self._cleanup()
        except Exception as cleanup_error:
            blocked = False
            self.context.session_tainted = True
            error = f"{error}; cleanup failed: {cleanup_error}".lstrip("; ")
            detail += "\n" + traceback.format_exc()
        guard = getattr(self.context, "dialog_guard", None)
        if guard is not None:
            guard.inspect(force=True)
            if self.modal_errors and not error:
                error = self.modal_errors[-1]
                blocked = False
        from .demo_errors import completion_error
        error = completion_error(self, error)
        report = {
            "status": "blocked" if blocked else "failed" if error else "passed", "image_id": self.image_id,
            "error": error, "detail": detail, "cases": self.records,
            "project": str(getattr(self, "descriptor", "")),
            "verification": getattr(self, "verification_reports", []),
            "demo_output": str(self.descriptor.parent / "demo-output" / "summary.json")
            if not error and hasattr(self, "descriptor") else "",
            "modal_errors": self.modal_errors,
            "runtime": {"python": sys.version, "pyside": PySide6.__version__,
                        "qt_platform": QApplication.platformName()},
            **self.final_evidence,
        }
        if hasattr(self, "demo"):
            report["image_provenance"] = self.demo.provenance()
        if failure_screenshot:
            report["failure_screenshot"] = failure_screenshot
        report_path = self.output / "workflow-report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        if blocked:
            self.blocked.emit(error, detail + "\nReport: " + str(report_path))
        elif error:
            self.failed.emit(error, detail + "\nReport: " + str(report_path))
        else:
            self.completed.emit({"report": str(report_path), "project": report["project"], "cases": self.records})


    def _cleanup(self):
        """Release scenario-owned application state before reporting completion."""

