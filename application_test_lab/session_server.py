"""Allowlisted scenario server hosted by the standard live Screph process."""

from pathlib import Path
import sys
from uuid import uuid4

from PySide6.QtCore import QTimer

from .catalog import scenario_catalog
from .context import ScenarioContext
from .dialog_guard import LiveDialogGuard
from .diagnostics import RuntimeDiagnostics
from .contracts import SESSION_HELLO_FORMAT
from .plans import RunPlan
from .runner import ScenarioPlanRunner
from .transport import LocalCommandServer
from .thread_snapshot import write_thread_snapshot


class ApplicationTestSessionServer(LocalCommandServer):
    def __init__(self, application, *, server_name: str, workspace_root: str | Path,
                 python_executable: str | Path = sys.executable, parent=None):
        super().__init__(server_name=server_name, parent=parent or application)
        self.application = application
        self.session_id = f"test-session:{uuid4().hex}"
        self.context = ScenarioContext(application, workspace_root=workspace_root,
                                       python_executable=python_executable)
        self._runner: ScenarioPlanRunner | None = None
        self._report: dict | None = None
        self._closed = False
        self.context.dialog_guard = getattr(application, "test_dialog_guard", None)
        if self.context.dialog_guard is None:
            self.context.dialog_guard = LiveDialogGuard(self.context.workspace_root / "test-dialogs", parent=self)
            self.context.dialog_guard.start()
        self.context.diagnostics = RuntimeDiagnostics(
            self, watchdog_path=self.context.workspace_root / "test-diagnostics" / "gui-stall-threads.log")
        self.context.diagnostics.start()
        application.app.aboutToQuit.connect(self.close)
        from .model_budget import install_test_model_budget
        self.context.model_budget = install_test_model_budget()

    @property
    def is_running(self) -> bool:
        return self._runner is not None and self._runner.is_running

    def hello_document(self) -> dict:
        return {"type": "hello", "format": SESSION_HELLO_FORMAT,
                "session_id": self.session_id, "server_name": self.server_name,
                "role": "live-application",
                "application_ready": self.application.main_window is not None and self.application.tray_app is not None}

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            try:
                if self.is_running:
                    self._runner.cancel()
            finally:
                self.context.dialog_guard.close()
        finally:
            try:
                self.context.diagnostics.close()
            finally:
                super().close()

    def _client_disconnected(self) -> None:
        super()._client_disconnected()
        if self.is_running:
            self._runner.cancel()

    def _dispatch(self, document: dict) -> None:
        request_id = document.get("request_id")
        command = document.get("command")
        if not isinstance(request_id, str) or not request_id or not isinstance(command, str):
            raise ValueError("Test command requires request_id and command")
        if command == "ping":
            self._respond(request_id, {"session_id": self.session_id})
        elif command == "catalog":
            self._respond(request_id, {"scenarios": [item.to_document() for item in scenario_catalog()], "running": self.is_running})
        elif command == "status":
            self._respond(request_id, {"running": self.is_running, "requires_restart": self.context.session_tainted, "report": self._report})
        elif command == "thread-snapshot":
            try:
                snapshot = write_thread_snapshot(self.context.workspace_root)
            except (OSError, ValueError) as error:
                snapshot = {"captured": False, "error": str(error)[:240]}
            self._respond(request_id, snapshot)
        elif command == "run":
            plan = RunPlan.from_document(document.get("plan"))
            if self.is_running:
                raise RuntimeError("Another application test plan is running")
            if self.context.session_tainted:
                raise RuntimeError("Restart the test application after a scenario timeout")
            if self._runner is not None:
                self._runner.deleteLater()
            runner = ScenarioPlanRunner(self.context, plan, parent=self)
            self._runner = runner
            runner.event_emitted.connect(self._send)
            runner.completed.connect(self._run_completed)
            self._respond(request_id, {"run_id": runner.run_id})
            runner.start()
        elif command == "cancel":
            if self.is_running:
                self._runner.cancel()
            self._respond(request_id, {"cancel_requested": True})
        elif command == "approve-reviewed-code":
            # Expected stale/mismatched reviews are rejected without aborting
            # the running plan or granting generic command execution.
            try:
                from .journeys.explorer_items import ExplorerItemsExecution
                from .journeys.explorer_items_review import approve_reviewed_code
                active = self._runner._active if self.is_running else None
                if not isinstance(active, ExplorerItemsExecution):
                    raise ValueError("Code review requires the active owned Explorer scenario")
                result = approve_reviewed_code(active, document.get("review") or {})
            except (ValueError, TypeError, KeyError, RuntimeError) as error:
                result = {"approved": False, "error": str(error)}
            self._respond(request_id, result)
        elif command == "demo-editor-document-ack":
            # This admits a saved document or a bounded failure for one pending
            # editor revision, never filesystem paths or executable commands.
            try:
                from .demo_document_protocol import validate_document_ack
                acknowledgement = validate_document_ack(document.get("ack"))
                if self._runner is None:
                    raise ValueError("No demonstration runner owns this acknowledgement")
                result = self._runner.acknowledge_demo_document(acknowledgement)
            except (ValueError, TypeError, KeyError, RuntimeError) as error:
                result = {"accepted": False, "error": str(error)[:2000]}
            self._respond(request_id, result)
        elif command == "shutdown":
            if self.is_running:
                raise RuntimeError("Cancel the active test plan before shutdown")
            from .lifecycle_diagnostics import dump_stacks_of_a_stalled_shutdown, record_test_lifecycle
            record_test_lifecycle(self.context.workspace_root, "shutdown_requested",
                                  application=self.application, snapshot=True)
            dump_stacks_of_a_stalled_shutdown(self.context.workspace_root)
            self._respond(request_id, {"shutdown": True})
            QTimer.singleShot(0, self.application.app.quit)
        else:
            raise ValueError(f"Unsupported application test command: {command}")

    def _run_completed(self, report: object) -> None:
        self._report = report


def install_application_test_session(application, *, server_name: str, workspace_root: str | Path,
                                     python_executable: str | Path = sys.executable) -> ApplicationTestSessionServer:
    import os

    from .window_input import BEHIND_ENV, install_quiet_windows

    if os.environ.get("QT_QPA_PLATFORM", "").startswith("offscreen:"):
        # The screen file is named relative to this process's folder (client.OFFSCREEN_SCREEN);
        # programs started from another folder would not find it.
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    # The user keeps working in other programs: test windows never take their focus.
    install_quiet_windows(behind=os.environ.get(BEHIND_ENV) == "1")
    server = ApplicationTestSessionServer(application, server_name=server_name,
                                           workspace_root=workspace_root, python_executable=python_executable)
    try:
        server.listen()
    except BaseException:
        server.close()
        raise
    return server
