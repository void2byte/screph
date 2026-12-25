"""Run exact generated CLI bytes through the production Final Code workbench.

The caller owns model authorship, frozen inputs and independent result checks.
This helper supplies only the normal launch/terminal/cleanup evidence.
"""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QThread, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from ide_interaction.codegen.runtime_launch import (
    build_python_final_code_launch_spec, snapshot_python_final_code_environment,
    snapshot_runtime_dependency_settings,
)
from ide_interaction.codegen.runtime_target import (
    FINAL_CODE_TARGET_ID, FINAL_CODE_RECEIPT_CHANNEL,
    FINAL_CODE_STDOUT_CHANNEL, FINAL_CODE_STDERR_CHANNEL, FinalCodeRuntimeTargetProvider,
)
from runtime.workbench import RuntimeCatalogContext, RuntimeTargetCatalog, RunInspectionController
from runtime.workbench.composition import build_final_code_target_configuration
from runtime.workbench.ui import RunInspectionWindow

from .local_tasks import worker
from ..runtime_cleanup import RuntimeWindowCleanup, register_runtime_cleanup


def _plain(value):
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


class GeneratedCodeRuntimeSession:
    """One owned window and one immutable production launch specification."""

    def __init__(self, launch_spec, *, project_id, project_revision, parent=None):
        app = QApplication.instance()
        if app is None or QThread.currentThread() != app.thread():
            raise RuntimeError("Generated Code workbench must be created on the GUI thread")
        self.launch_spec = launch_spec
        self.project_id, self.project_revision = project_id, project_revision
        self.closed = False
        self.evidence = None
        provider = FinalCodeRuntimeTargetProvider(launch_spec, project_id=project_id, project_revision=project_revision)
        context = RuntimeCatalogContext(program_mode="general", project_id=project_id, project_revision=project_revision,
            target_configurations={FINAL_CODE_TARGET_ID: build_final_code_target_configuration(
                initial_script_path=launch_spec.subject.file_path, launch_spec=launch_spec)})
        self.controller = RunInspectionController(RuntimeTargetCatalog((provider,)), context)
        self.window = RunInspectionWindow(self.controller, parent)
        self._cleanup = RuntimeWindowCleanup(self.window)

    def open(self):
        self.window.show()
        self.window.raise_()
        if not self.window.attach_button.isEnabled():
            raise RuntimeError("Final Code is unavailable: " + self.window.attach_button.toolTip())
        QTest.mouseClick(self.window.attach_button, Qt.MouseButton.LeftButton)
        if self.controller.state.active_descriptor is None or self.controller.state.active_descriptor.target_id != FINAL_CODE_TARGET_ID:
            raise RuntimeError("Final Code workbench did not attach the exact target")

    def start(self):
        if not self.window.start_button.isEnabled():
            raise RuntimeError("Final Code cannot start: " + self.window.start_button.toolTip())
        QTest.mouseClick(self.window.start_button, Qt.MouseButton.LeftButton)

    def terminal(self):
        state = self.controller.refresh_state()
        if state.control_snapshot is None:
            return False
        payload = state.control_snapshot.state
        if not payload.get("terminal_state"):
            if payload.get("error"):
                raise RuntimeError(str(payload["error"]))
            return False
        samples = state.inspection_snapshot.latest_samples if state.inspection_snapshot is not None else ()
        receipt = next((sample.inline_payload.get("receipt") for sample in samples
                        if sample.channel_id == FINAL_CODE_RECEIPT_CHANNEL), None)
        if receipt is None:
            return False
        self.evidence = _plain({"target_id": state.active_descriptor.target_id,
            "session_id": state.session.session_id, "state": payload, "receipt": receipt,
            "launch_id": self.launch_spec.launch_id,
            "output": {sample.channel_id: sample.inline_payload for sample in samples
                       if sample.channel_id in {FINAL_CODE_STDOUT_CHANNEL, FINAL_CODE_STDERR_CHANNEL}}})
        return True

    def require_completed(self):
        if self.evidence is None:
            raise RuntimeError("Final Code has no terminal receipt")
        state, receipt = self.evidence["state"], self.evidence["receipt"]
        if (state["subject_digest"] != self.launch_spec.subject.digest
                or receipt["subject_digest"] != self.launch_spec.subject.digest
                or state["argv"] != list(self.launch_spec.argv)
                or state["project_id"] != self.project_id
                or state["project_revision"] != self.project_revision
                or receipt["launch_id"] != f"{self.launch_spec.launch_id}:run:{state['run_generation']}"):
            raise RuntimeError("Final Code terminal receipt belongs to another launch")
        if (state["terminal_state"] != "completed" or state["exit_code"] != 0
                or state["forced_termination"] or not receipt["process_tree_cleanup"]
                or receipt["process_tree_cleanup_error"]):
            raise RuntimeError("Final Code failed or did not drain its owned process: " + json.dumps(self.evidence))

    def terminal_visible(self):
        """The queued UI must display this receipt before evidence is captured."""
        if self.evidence is None or not self.window.isVisible():
            return False
        tree = self.window.state_tree
        rows = {tree.topLevelItem(index).text(0):tree.topLevelItem(index).text(1)
                for index in range(tree.topLevelItemCount())}
        expected = self.evidence["state"]
        for key in ("terminal_state", "run_generation", "subject_digest", "exit_code"):
            try:
                if json.loads(rows.get(key, "null")) != expected[key]:
                    return False
            except (ValueError, KeyError):
                return False
        receipt = self.window._channel_items.get(FINAL_CODE_RECEIPT_CHANNEL)
        return receipt is not None and receipt.text(1).startswith("sample ") and not self.window.stop_button.isEnabled()

    def cleanup_ready(self):
        return self.closed or self._cleanup.settled()

    def request_cleanup(self):
        self._cleanup.request()

    def cleanup_evidence(self):
        return self._cleanup.evidence()

    def close(self):
        if not self.closed:
            self._cleanup.require_complete()
            self.closed = True
            if isValid(self.window):
                self.window.deleteLater()


def run_generated_code(ex, script, *, expected_digest, script_arguments, project_id, project_revision,
                       output, timeout_seconds=90, on_ready=None, on_completed=None, on_close=None):
    """Generator for a Lab journey; interpreter selection stays with its owner."""
    if isinstance(timeout_seconds, bool) or not 0 < timeout_seconds <= 300:
        raise ValueError("Generated program timeout must be in 0..300 seconds")
    expected = str(expected_digest).removeprefix("sha256:")
    if len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
        raise ValueError("Generated program requires an exact lowercase source SHA-256")
    settings = snapshot_runtime_dependency_settings(ex.selector.settings_manager)
    environment = snapshot_python_final_code_environment()
    # Freeze before crossing to the worker; builder owns argument validation.
    arguments = (tuple(script_arguments)
                 if isinstance(script_arguments, Sequence) and not isinstance(script_arguments, (str, bytes))
                 else script_arguments)
    def prepare():
        spec = build_python_final_code_launch_spec(script, settings_manager=settings,
            environment_source=environment, script_arguments=arguments)
        if spec.subject.digest != "sha256:" + expected:
            raise ValueError("Generated program changed before Final Code preflight")
        return replace(spec, timeout_seconds=timeout_seconds)
    spec = yield from worker(ex, prepare, operation="generated_code.final_code_preflight")
    session = GeneratedCodeRuntimeSession(spec, project_id=project_id, project_revision=project_revision, parent=ex.selector)
    register_runtime_cleanup(ex, session)
    ex.defer(session.close)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    try:
        session.open()
        yield ex.settle()
        if on_ready is not None:
            yield from on_ready(session)
        session.start()
        yield ex.wait(session.terminal, "Run and inspect completed the exact generated program", timeout_seconds + 15)
        yield ex.wait(session.terminal_visible, QCoreApplication.translate(
            "ApplicationTestLab", "Run and inspect displays the exact terminal receipt"), 10)
        screenshot = output / "automation-runtime.png"
        evidence = dict(session.evidence, screenshot=str(screenshot), terminal_ui_visible=True)
        if not session.window.grab().save(str(screenshot)):
            raise RuntimeError("Could not retain generated program Run and inspect evidence")
        receipt_path = output / "terminal-receipt.json"
        receipt_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        session.require_completed()
        if on_completed is not None:
            yield from on_completed(session, evidence)
            if not session.window.grab().save(str(screenshot)):
                raise RuntimeError("Could not retain generated program Run and inspect evidence")
            receipt_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        if sha256(Path(script).read_bytes()).hexdigest() != expected:
            raise ValueError("Generated program changed during Final Code execution")
    finally:
        try:
            if on_close is not None:
                on_close(session)
        finally:
            session.request_cleanup()
    yield ex.wait(session.cleanup_ready, "Run and inspect released its owned execution", 35)
    session.close()
    return dict(evidence, receipt_path=str(receipt_path))
