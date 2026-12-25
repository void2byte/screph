"""Task-owned Screph Code window cleanup on success, failure and cancellation."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QTimer
from shiboken6 import isValid

from .base import LiveJourneyExecution


def byte_identity(raw: bytes | None) -> dict:
    return {"exists": raw is not None, "size_bytes": len(raw) if raw is not None else 0,
            "sha256": hashlib.sha256(raw).hexdigest() if raw is not None else None}


class CodeWorkspaceRecoveryExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters, parent=None):
        from .code_workspace_recovery import code_workspace_recovery
        super().__init__(context, scenario_id="code.workspace-recovery", parameters=parameters,
                         journey=code_workspace_recovery, parent=parent, prepare=False)
        self.owned_window = None
        self.local_state_path = None
        self.local_state_before = None
        self._terminal = None
        self._close_deadline = None
        self._forced_close = False
        self._close_timer = QTimer(self)
        self._close_timer.setInterval(50)
        self._close_timer.timeout.connect(self._poll_close)
        self.defer(self._save_recovery_evidence)

    def capture_local_state(self, path: Path) -> None:
        self.local_state_path = path
        self.local_state_before = path.read_bytes() if path.exists() else None
        self.final_evidence["local_state"] = {"path": str(path),
            "before": byte_identity(self.local_state_before), "restored": False}
        self.defer(self._restore_local_state)

    def own_window(self, window) -> None:
        if self.owned_window is not None:
            raise RuntimeError("This recovery journey owns exactly one Code window")
        self.owned_window = window

    def _restore_local_state(self) -> None:
        if self.owned_window is not None and isValid(self.owned_window):
            raise RuntimeError("Cannot restore local state before the Code window is destroyed")
        path = self.local_state_path
        if self.local_state_before is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.local_state_before)
        actual = path.read_bytes() if path.exists() else None
        self.final_evidence["local_state"].update(after=byte_identity(actual),
            restored=actual == self.local_state_before)
        if actual != self.local_state_before:
            raise AssertionError("Code local state was not restored byte-for-byte")

    def _save_recovery_evidence(self) -> None:
        path = self.output / "recovery-evidence.json"
        self.final_evidence["recovery_evidence_path"] = str(path)
        payload = {"final_status_authority": "Test Lab report after managed shutdown",
                   **self.final_evidence, "steps": self.journal.steps,
                   "cancel_requested": self.cancel_requested}
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        self.timer.stop()
        if self._terminal is None:
            self._terminal = (error, details, blocked)
            self.final_evidence["termination"] = {
                "error": error, "blocked": blocked, "cancel_requested": self.cancel_requested}
            window = self.owned_window
            if window is not None and isValid(window):
                if error:
                    try:
                        path = self.output / "code-recovery-failure.png"
                        if window.grab().save(str(path)):
                            self.final_evidence["failure_window_screenshot"] = str(path)
                    except RuntimeError:
                        pass
                self._close_deadline = monotonic() + 6
                self._close_timer.start()
                try:
                    window.close()  # Normal acknowledged document-close workflow.
                except Exception as exc:
                    self._terminal = (error or "Code window close failed", details + str(exc), False)
                return
        self._poll_close()

    def _poll_close(self) -> None:
        if self.done or self._terminal is None:
            return
        window = self.owned_window
        if window is not None and isValid(window):
            if monotonic() < self._close_deadline:
                return
            if not self._forced_close:
                self._forced_close = True
                self.context.session_tainted = True
                error, details, _ = self._terminal
                self._terminal = (error or "Code window did not close normally", details, False)
                self.final_evidence["forced_owned_window_cleanup"] = True
                self._close_deadline = monotonic() + 2
                try:
                    window.codegen_widget.stop_background_tasks()
                except Exception as exc:
                    self.final_evidence["owned_window_stop_error"] = str(exc)
                finally:
                    if isValid(window):
                        window.deleteLater()  # Only the disposable, explicitly owned window.
                return
            self.context.session_tainted = True
        self._close_timer.stop()
        self.final_evidence["owned_window_destroyed"] = window is None or not isValid(window)
        error, details, blocked = self._terminal
        if self.cancel_requested and not error:
            error, blocked = "Live journey cancelled", False
        self.final_evidence["termination"].update(error=error, blocked=blocked,
                                                 cancel_requested=self.cancel_requested)
        super()._finish(error, details, blocked=blocked)
