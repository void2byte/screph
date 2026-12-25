"""Drive the real Run and inspect entry point and Final Code target UI."""

from copy import deepcopy
import hashlib
from time import monotonic

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from ..runtime_cleanup import RuntimeWindowCleanup


class RuntimeSearchSession:
    def __init__(self, selector, python, script, *, expected_digest):
        self.selector, self.script = selector, script
        self.expected_digest = expected_digest
        self.window = None
        self.preparation = None
        self.closed = False
        self._cleanup_requested = False
        self._cleanup = None
        self._cleanup_error = None
        self._preparation_thread = None
        self.settings = selector.settings_manager
        self.old_components = deepcopy(self.settings.get_setting("runtime_dependencies.components", {}))
        self.old_script = selector.action_handler.last_exported_script_path
        from runtime.dependencies import RuntimeDependencyService
        components = RuntimeDependencyService(settings_manager=self.settings).load_policy()
        components["script.runtime"].update(enabled=True, selected_source="custom", custom_path=str(python))
        self.test_components = components

    def open(self):
        if not self.settings.set_setting("runtime_dependencies.components", self.test_components):
            raise RuntimeError("Cannot select the Test Lab Python for final-code execution")
        if "sha256:" + hashlib.sha256(self.script.read_bytes()).hexdigest() != self.expected_digest:
            raise AssertionError("Submitted code changed before Run and inspect launch")
        self.selector.action_handler.last_exported_script_path = str(self.script)
        self.selector.action_handler.open_run_inspection()
        self.preparation = getattr(self.selector, "_run_inspection_preparation", None)

    def ready(self):
        self.window = getattr(self.selector, "_run_inspection_window", None)
        preparation = getattr(self.selector, "_run_inspection_preparation", None)
        return self.window is not None and not (preparation and preparation.is_running)

    def select_target(self):
        for row in range(self.window.target_list.count()):
            item = self.window.target_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == "screph.codegen.final_code":
                self.window.target_list.setCurrentItem(item)
                break
        else:
            raise AssertionError("Run and inspect has no Final Code target")

    def start(self):
        if not self.window.attach_button.isEnabled():
            raise RuntimeError("Final Code target is unavailable: " + self.window.attach_button.toolTip())
        QTest.mouseClick(self.window.attach_button, Qt.MouseButton.LeftButton)
        if not self.window.start_button.isEnabled():
            raise RuntimeError("Run and inspect cannot start this script: " + self.window.start_button.toolTip())
        QTest.mouseClick(self.window.start_button, Qt.MouseButton.LeftButton)

    def terminal(self):
        state = self.window.controller.refresh_state()
        snapshot = state.control_snapshot
        if snapshot is None:
            return False
        payload = snapshot.state
        if payload.get("error"):
            raise RuntimeError(str(payload["error"]))
        if not payload.get("terminal_state"):
            return False
        if payload["terminal_state"] != "completed" or payload.get("exit_code") != 0 or payload.get("forced_termination"):
            raise AssertionError(f"Run and inspect did not complete the final script: {dict(payload)}")
        if payload["subject_digest"] != self.expected_digest:
            raise AssertionError("Run and inspect executed another script revision")
        self.evidence = {key: payload.get(key) for key in (
            "state", "terminal_state", "exit_code", "duration_ms", "forced_termination",
            "subject_digest", "subject_path", "executable", "project_id", "project_revision", "report_status")}
        self.evidence["target_id"] = state.active_descriptor.target_id
        return True

    def cleanup_ready(self):
        if self.closed:
            return True
        # The production completion callback discards replaced preparation owners.
        if not self._cleanup_requested:
            self._cleanup_requested = True
            self._preparation_deadline = monotonic() + 35
            if self.preparation is not None:
                self._preparation_thread = getattr(self.preparation, "_thread", None)
                if getattr(self.selector, "_run_inspection_preparation", None) is self.preparation:
                    self.selector._run_inspection_preparation = None
            self.window = self.window or getattr(self.selector, "_run_inspection_window", None)
            if self.window is not None:
                self._cleanup = RuntimeWindowCleanup(self.window)
                self._cleanup.request()
        if self._cleanup_error is not None:
            return True
        if self._preparation_thread is not None and self._preparation_thread.is_alive():
            if monotonic() >= self._preparation_deadline:
                self._cleanup_error = TimeoutError("Final Code preparation did not stop within 35 seconds")
                return True
            return False
        return self._cleanup is None or self._cleanup.settled()

    def cleanup_evidence(self):
        if self._cleanup_error is not None:
            return {"cleanup_complete": False, "worker_busy": True,
                    "error": f"{type(self._cleanup_error).__name__}: {self._cleanup_error}"}
        return self._cleanup.evidence() if self._cleanup is not None else {
            "cleanup_complete": True, "worker_busy": False, "error": ""}

    def close(self):
        if self.closed:
            return
        try:
            if not self.cleanup_ready():
                raise RuntimeError("Run and inspect cleanup is still pending")
            if self._cleanup_error is not None:
                raise self._cleanup_error
            if self._cleanup is not None:
                self._cleanup.require_complete()
            self.closed = True
        finally:
            self.selector.action_handler.last_exported_script_path = self.old_script
            self.settings.set_setting("runtime_dependencies.components", self.old_components)
