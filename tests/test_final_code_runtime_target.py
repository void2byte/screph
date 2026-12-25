from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from ide_interaction.codegen.runtime_launch import (
    FinalCodeLaunchSpecError,
    build_python_final_code_launch_spec,
)
from runtime.process_host import (
    ProcessLaunchSpec,
    ProcessProtocolMode,
    ProcessSubjectRef,
)
from runtime.workbench import (
    RuntimeCatalogContext,
    RuntimeTargetCatalog,
    RunInspectionController,
    WorkbenchLifecycle,
)
from ide_interaction.codegen.runtime_target import (
    FINAL_CODE_RECEIPT_CHANNEL,
    FINAL_CODE_REPORT_CHANNEL,
    FINAL_CODE_STDERR_CHANNEL,
    FINAL_CODE_STDOUT_CHANNEL,
    FINAL_CODE_TARGET_ID,
    FinalCodeRuntimeTargetProvider,
)
from ide_interaction.codegen.final_code_reporting import (
    FINAL_CODE_ASSERTION_OWNER,
    FINAL_CODE_ASSERTION_VERSION,
    FINAL_CODE_STDOUT_CONTAINS_ASSERTION,
    FinalCodeReportPublisher,
)
from ide_interaction.codegen.final_code_scenarios import (
    FinalCodeScenarioProjectService,
)
from project_core import ArtifactStore
from runtime.scenarios import (
    RuntimeAssertionSpec,
    RuntimeScenarioUnresolvedError,
)
from runtime.scenarios.store import RuntimeReportStore
from runtime.workbench.composition import (
    build_final_code_target_configuration,
    build_run_inspection_controller,
)


def _launch_spec(script: Path, *, timeout_seconds: float | None = None):
    digest = "sha256:" + hashlib.sha256(script.read_bytes()).hexdigest()
    inherited = tuple(
        name
        for name in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP")
        if name in os.environ
    )
    return ProcessLaunchSpec(
        launch_id=f"final-code:{script.stem}",
        executable=str(Path(sys.executable).resolve()),
        argv=("-I", "-u", str(script.resolve())),
        cwd=str(script.parent.resolve()),
        subject=ProcessSubjectRef(
            subject_id=f"generated-code:{script.name}",
            subject_revision=digest,
            file_path=str(script.resolve()),
            digest=digest,
        ),
        inherited_environment=inherited,
        environment={
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        },
        protocol_mode=ProcessProtocolMode.RAW,
        timeout_seconds=timeout_seconds,
        stop_grace_seconds=0.2,
        stdout_limit_bytes=4096,
        stderr_limit_bytes=4096,
    )


def _controller(script: Path, *, timeout_seconds: float | None = None):
    provider = FinalCodeRuntimeTargetProvider(
        _launch_spec(script, timeout_seconds=timeout_seconds),
        project_id="project:test",
        project_revision="revision:7",
    )
    return RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        RuntimeCatalogContext(
            program_mode="general",
            project_id="project:test",
            project_revision="revision:7",
        ),
    )


def _wait_terminal(controller, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = controller.refresh_state()
        target_state = str(state.control_snapshot.state["state"])
        if target_state not in {"idle", "starting", "running", "stopping"}:
            return state
        time.sleep(0.02)
    raise AssertionError("final-code target did not reach a terminal state")


def _wait_report(controller, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = controller.refresh_state()
        if state.control_snapshot.state["report_id"]:
            return state
        if state.control_snapshot.state["report_error"]:
            return state
        time.sleep(0.02)
    raise AssertionError("final-code target did not publish a report")


def test_final_code_target_streams_logs_and_terminal_receipt(tmp_path):
    script = tmp_path / "final_success.py"
    script.write_text(
        "import sys\nprint('final stdout')\nprint('final stderr', file=sys.stderr)\n",
        encoding="utf-8",
    )
    controller = _controller(script)
    descriptor = controller.state.targets[0]

    assert descriptor.target_id == FINAL_CODE_TARGET_ID
    assert descriptor.ready
    assert descriptor.metadata["subject_digest"] == _launch_spec(script).subject.digest
    controller.open_selected(configuration={})
    controller.submit_action("start")
    state = _wait_terminal(controller)

    assert state.control_snapshot.state["state"] == "completed"
    assert state.control_snapshot.state["exit_code"] == 0
    assert state.control_snapshot.state["project_revision"] == "revision:7"
    samples = {
        sample.channel_id: sample
        for sample in state.inspection_snapshot.latest_samples
    }
    assert "final stdout" in samples[FINAL_CODE_STDOUT_CHANNEL].inline_payload["tail"]
    assert "final stderr" in samples[FINAL_CODE_STDERR_CHANNEL].inline_payload["tail"]
    receipt = samples[FINAL_CODE_RECEIPT_CHANNEL].inline_payload
    assert receipt["receipt"]["state"] == "completed"
    assert receipt["receipt"]["exit_code"] == 0
    assert receipt["issues"] == ()
    assert "stdout_tail" not in receipt["receipt"]

    controller.close()


def test_protocol_readiness_is_visible_while_child_is_still_running(tmp_path):
    from dataclasses import replace
    script = tmp_path / 'protocol_ready.py'
    script.write_text("import json,sys\nprint(json.dumps({'protocol':'screph.process.v1','type':'ready','payload':{}}),flush=True)\nsys.stdin.readline()\n",encoding='utf-8')
    spec=replace(_launch_spec(script),protocol_mode=ProcessProtocolMode.NDJSON_V1)
    controller=RunInspectionController(RuntimeTargetCatalog((FinalCodeRuntimeTargetProvider(spec,project_id='project:test',project_revision='revision:7'),)),RuntimeCatalogContext(program_mode='general',project_id='project:test',project_revision='revision:7'))
    try:
        controller.open_selected(configuration={})
        controller.submit_action('start')
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            state=controller.refresh_state().control_snapshot.state
            if state['protocol_event_count']>=1:break
            time.sleep(.02)
        assert state['running'] is True
        assert state['protocol_event_count']==1
        controller.submit_action('stop')
        _wait_terminal(controller)
    finally:
        controller.close()


def test_final_code_target_publishes_durable_assertion_report(
    tmp_path,
    qt_application,
    qtbot,
):
    script = tmp_path / "reported_target.py"
    script.write_text("print('expected-output')\n", encoding="utf-8")
    report_store = RuntimeReportStore(ArtifactStore(tmp_path / "artifacts"))
    publisher = FinalCodeReportPublisher(
        report_store,
        scenario_id="scenario:final-code",
        assertions=(
            RuntimeAssertionSpec(
                assertion_id="stdout.expected",
                owner_id=FINAL_CODE_ASSERTION_OWNER,
                assertion_type=FINAL_CODE_STDOUT_CONTAINS_ASSERTION,
                version=FINAL_CODE_ASSERTION_VERSION,
                expected={"text": "expected-output"},
            ),
        ),
    )
    provider = FinalCodeRuntimeTargetProvider(
        _launch_spec(script),
        project_id="project:test",
        project_revision="revision:7",
        report_publisher=publisher,
    )
    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        RuntimeCatalogContext(
            program_mode="general",
            project_id="project:test",
            project_revision="revision:7",
        ),
    )

    assert controller.state.targets[0].metadata["durable_reporting"] is True
    controller.open_selected(configuration={})
    controller.submit_action("start")
    state = _wait_report(controller)
    samples = {
        sample.channel_id: sample
        for sample in state.inspection_snapshot.latest_samples
    }
    report_sample = samples[FINAL_CODE_REPORT_CHANNEL]
    document = report_store.load_document(report_sample.payload_ref)

    assert state.control_snapshot.state["report_status"] == "passed"
    assert state.control_snapshot.state["report_error"] == ""
    assert report_sample.inline_payload["status"] == "passed"
    assert report_sample.inline_payload["issues"] == ()
    assert document["report_id"] == state.control_snapshot.state["report_id"]
    assert document["assertion_outcomes"][0]["status"] == "passed"
    assert report_sample.payload_ref.artifact_id == (
        state.control_snapshot.state["report_artifact_id"]
    )
    from runtime.workbench.ui import RunInspectionWindow

    window = RunInspectionWindow(controller)
    assert window.assertion_tree.topLevelItemCount() == 1
    assertion_item = window.assertion_tree.topLevelItem(0)
    assert [assertion_item.text(column) for column in range(3)] == [
        "stdout.expected",
        "passed",
        "process.stdout_contains passed",
    ]
    assert '"matched": true' in assertion_item.text(3)
    window.assertion_tree.itemClicked.emit(assertion_item, 0)
    assert window.inspector_tabs.currentIndex() == window._channels_tab_index
    assert window.channel_tree.currentItem() is window._channel_items[
        FINAL_CODE_REPORT_CHANNEL
    ]
    window.channel_tree.setCurrentItem(
        window._channel_items[FINAL_CODE_REPORT_CHANNEL]
    )
    qt_application.processEvents()
    detail = window.channel_detail.toPlainText()
    assert '"type": "artifact"' in detail
    assert report_sample.payload_ref.artifact_id in detail
    assert report_sample.payload_ref.digest in detail
    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    qt_application.processEvents()


def test_final_code_failed_assertion_projects_report_problem(tmp_path):
    script = tmp_path / "reported_failure.py"
    script.write_text("print('actual-output')\n", encoding="utf-8")
    publisher = FinalCodeReportPublisher(
        RuntimeReportStore(ArtifactStore(tmp_path / "artifacts")),
        scenario_id="scenario:failed-assertion",
        assertions=(
            RuntimeAssertionSpec(
                assertion_id="stdout.required",
                owner_id=FINAL_CODE_ASSERTION_OWNER,
                assertion_type=FINAL_CODE_STDOUT_CONTAINS_ASSERTION,
                version=FINAL_CODE_ASSERTION_VERSION,
                expected={"text": "missing-output"},
            ),
        ),
    )
    provider = FinalCodeRuntimeTargetProvider(
        _launch_spec(script),
        project_id="project:test",
        project_revision="revision:7",
        report_publisher=publisher,
    )
    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        RuntimeCatalogContext(
            program_mode="general",
            project_id="project:test",
            project_revision="revision:7",
        ),
    )
    controller.open_selected(configuration={})
    controller.submit_action("start")
    state = _wait_report(controller)
    report_sample = next(
        sample
        for sample in state.inspection_snapshot.latest_samples
        if sample.channel_id == FINAL_CODE_REPORT_CHANNEL
    )

    assert state.control_snapshot.state["state"] == "completed"
    assert state.control_snapshot.state["report_status"] == "failed"
    assert report_sample.inline_payload["issues"][0]["code"] == "stdout.required"
    assert report_sample.inline_payload["issues"][0]["severity"] == "error"
    controller.close()


def test_final_code_report_store_failure_does_not_replace_process_outcome(
    tmp_path,
    monkeypatch,
):
    script = tmp_path / "report_store_failure.py"
    script.write_text("print('process-completed')\n", encoding="utf-8")
    report_store = RuntimeReportStore(ArtifactStore(tmp_path / "artifacts"))

    def fail_publish(_report):
        raise OSError("synthetic report storage failure")

    monkeypatch.setattr(report_store, "publish", fail_publish)
    provider = FinalCodeRuntimeTargetProvider(
        _launch_spec(script),
        project_id="project:test",
        project_revision="revision:7",
        report_publisher=FinalCodeReportPublisher(report_store),
    )
    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        RuntimeCatalogContext(
            program_mode="general",
            project_id="project:test",
            project_revision="revision:7",
        ),
    )
    controller.open_selected(configuration={})
    controller.submit_action("start")
    state = _wait_report(controller)

    assert state.control_snapshot.state["state"] == "completed"
    assert state.control_snapshot.state["exit_code"] == 0
    assert state.control_snapshot.state["report_status"] == ""
    assert "synthetic report storage failure" in (
        state.control_snapshot.state["report_error"]
    )
    assert all(
        sample.channel_id != FINAL_CODE_REPORT_CHANNEL
        for sample in state.inspection_snapshot.latest_samples
    )
    controller.close()


def test_workbench_composition_runs_exact_reopened_final_code_scenario(tmp_path):
    script = tmp_path / "composed_scenario.py"
    script.write_text("print('composed-scenario')\n", encoding="utf-8")
    spec = _launch_spec(script)
    artifact_root = tmp_path / "artifacts"
    service = FinalCodeScenarioProjectService(ArtifactStore(artifact_root))
    scenario_ref = service.author(
        scenario_id="scenario:composed-final-code",
        project_id="project:test",
        project_revision="revision:7",
        launch_spec=spec,
        assertions=(
            RuntimeAssertionSpec(
                assertion_id="stdout.composed",
                owner_id=FINAL_CODE_ASSERTION_OWNER,
                assertion_type=FINAL_CODE_STDOUT_CONTAINS_ASSERTION,
                version=FINAL_CODE_ASSERTION_VERSION,
                expected={"text": "composed-scenario"},
            ),
        ),
    )
    reopened_service = FinalCodeScenarioProjectService(
        ArtifactStore(artifact_root)
    )
    controller = build_run_inspection_controller(
        program_mode="general",
        initial_script_path=script,
        project_id="project:test",
        project_revision="revision:7",
        final_code_launch_spec=spec,
        final_code_scenario_service=reopened_service,
        final_code_scenario_ref=scenario_ref,
    )
    controller.select_target(FINAL_CODE_TARGET_ID)

    descriptor = next(
        item
        for item in controller.state.targets
        if item.target_id == FINAL_CODE_TARGET_ID
    )
    assert descriptor.metadata["scenario_id"] == "scenario:composed-final-code"
    controller.open_selected(
        configuration={"scenario_id": "scenario:composed-final-code"}
    )
    controller.submit_action("start")
    state = _wait_report(controller)

    assert state.control_snapshot.state["report_status"] == "passed"
    report_sample = next(
        item
        for item in state.inspection_snapshot.latest_samples
        if item.channel_id == FINAL_CODE_REPORT_CHANNEL
    )
    assert report_sample.inline_payload["scenario_id"] == (
        "scenario:composed-final-code"
    )
    assert report_sample.payload_ref is not None
    controller.close()


def test_workbench_composition_rejects_stale_stored_scenario(tmp_path):
    script = tmp_path / "composed_stale.py"
    script.write_text("print('revision-one')\n", encoding="utf-8")
    original = _launch_spec(script)
    service = FinalCodeScenarioProjectService(
        ArtifactStore(tmp_path / "artifacts")
    )
    scenario_ref = service.author(
        scenario_id="scenario:composed-stale",
        project_id="project:test",
        project_revision="revision:7",
        launch_spec=original,
        assertions=(
            RuntimeAssertionSpec(
                assertion_id="exit.zero",
                owner_id=FINAL_CODE_ASSERTION_OWNER,
                assertion_type="process.exit_code",
                version=FINAL_CODE_ASSERTION_VERSION,
                expected={"equals": 0},
            ),
        ),
    )
    script.write_text("print('revision-two')\n", encoding="utf-8")

    with pytest.raises(
        RuntimeScenarioUnresolvedError,
        match="subject_revision_mismatch",
    ):
        build_run_inspection_controller(
            program_mode="general",
            initial_script_path=script,
            project_id="project:test",
            project_revision="revision:7",
            final_code_launch_spec=_launch_spec(script),
            final_code_scenario_service=service,
            final_code_scenario_ref=scenario_ref,
        )


def test_stale_selected_scenario_remains_visible_as_unresolved(tmp_path):
    script = tmp_path / "stale_selection.py"
    script.write_text("print('current')\n", encoding="utf-8")
    launch_spec = _launch_spec(script)
    service = FinalCodeScenarioProjectService(
        ArtifactStore(tmp_path / "artifacts")
    )
    service.author(
        scenario_id="scenario:old-revision",
        project_id="project:test",
        project_revision="revision:6",
        launch_spec=launch_spec,
        assertions=(
            RuntimeAssertionSpec(
                assertion_id="exit.zero",
                owner_id=FINAL_CODE_ASSERTION_OWNER,
                assertion_type="process.exit_code",
                version=FINAL_CODE_ASSERTION_VERSION,
                expected={"equals": 0},
            ),
        ),
    )
    provider = FinalCodeRuntimeTargetProvider(
        launch_spec,
        project_id="project:test",
        project_revision="revision:7",
        scenario_service=service,
    )

    descriptor = provider.descriptors(
        RuntimeCatalogContext(
            program_mode="general",
            project_id="project:test",
            project_revision="revision:7",
            target_configurations={
                FINAL_CODE_TARGET_ID: {
                    "scenario_id": "scenario:old-revision"
                }
            },
        )
    )[0]
    scenario_schema = descriptor.configuration_schema["properties"][
        "scenario_id"
    ]

    assert not descriptor.ready
    assert "project_revision_mismatch" in descriptor.blocking_reason
    assert scenario_schema["enum"] == ("", "scenario:old-revision")
    assert scenario_schema["x-enum-labels"][-1] == (
        "Unresolved — scenario:old-revision"
    )


def test_final_code_scenario_dialog_builds_strict_assertions(qt_application):
    from ide_interaction.codegen.gui.final_code_scenario_dialog import (
        FinalCodeScenarioDialog,
    )

    dialog = FinalCodeScenarioDialog(
        default_scenario_id="scenario:ui-smoke"
    )
    dialog.stdout_contains_edit.setText("ready")
    dialog.stderr_not_contains_edit.setText("Traceback")
    dialog.duration_check.setChecked(True)
    dialog.duration_spin.setValue(2_500)

    assertions = dialog.assertions()

    assert dialog.scenario_id() == "scenario:ui-smoke"
    assert [item.assertion_id for item in assertions] == [
        "terminal.state",
        "exit.code",
        "stdout.contains",
        "stderr.not_contains",
        "duration.maximum",
    ]
    assert all(item.owner_id == FINAL_CODE_ASSERTION_OWNER for item in assertions)
    assert dict(assertions[-1].expected) == {"max": 2_500}
    assert dialog.minimumWidth() >= 560
    dialog.close()
    qt_application.processEvents()


def test_runtime_workbench_authors_and_selects_exact_final_code_scenario(
    tmp_path,
    qt_application,
    qtbot,
):
    from runtime.workbench.ui import RunInspectionWindow

    script = tmp_path / "authored_scenario.py"
    script.write_text("print('authored')\n", encoding="utf-8")
    launch_spec = _launch_spec(script)
    service = FinalCodeScenarioProjectService(
        ArtifactStore(tmp_path / "artifacts")
    )
    service.author(
        scenario_id="scenario:older-project-revision",
        project_id="project:test",
        project_revision="revision:6",
        launch_spec=launch_spec,
        assertions=(
            RuntimeAssertionSpec(
                assertion_id="exit.zero",
                owner_id=FINAL_CODE_ASSERTION_OWNER,
                assertion_type="process.exit_code",
                version=FINAL_CODE_ASSERTION_VERSION,
                expected={"equals": 0},
            ),
        ),
    )
    controller = build_run_inspection_controller(
        program_mode="general",
        initial_script_path=script,
        project_id="project:test",
        project_revision="revision:7",
        final_code_launch_spec=launch_spec,
        final_code_scenario_service=service,
    )
    controller.select_target(FINAL_CODE_TARGET_ID)
    calls = []

    def author() -> str:
        calls.append(True)
        scenario_ref = service.author(
            scenario_id="scenario:authored-from-runtime",
            project_id="project:test",
            project_revision="revision:7",
            launch_spec=launch_spec,
            assertions=(
                RuntimeAssertionSpec(
                    assertion_id="exit.zero",
                    owner_id=FINAL_CODE_ASSERTION_OWNER,
                    assertion_type="process.exit_code",
                    version=FINAL_CODE_ASSERTION_VERSION,
                    expected={"equals": 0},
                ),
            ),
        )
        return str(scenario_ref.metadata["scenario_id"])

    window = RunInspectionWindow(
        controller,
        scenario_authoring_callback=author,
    )
    window.show()
    qt_application.processEvents()

    assert not window.author_scenario_button.isHidden()
    window.author_scenario_button.click()
    qt_application.processEvents()

    assert calls == [True]
    assert controller.state.context.configuration_for(
        FINAL_CODE_TARGET_ID
    )["scenario_id"] == "scenario:authored-from-runtime"
    descriptor = next(
        item
        for item in controller.state.targets
        if item.target_id == FINAL_CODE_TARGET_ID
    )
    scenario_schema = descriptor.configuration_schema["properties"][
        "scenario_id"
    ]
    assert scenario_schema["enum"] == (
        "",
        "scenario:authored-from-runtime",
    )
    assert descriptor.ready
    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    qt_application.processEvents()


def test_final_code_failure_is_navigable_problem(tmp_path, qt_application, qtbot):
    from PySide6.QtCore import Qt
    from runtime.workbench.ui import RunInspectionWindow

    script = tmp_path / "final_failure.py"
    script.write_text("raise SystemExit(3)\n", encoding="utf-8")
    controller = _controller(script)
    controller.open_selected(configuration={})
    controller.submit_action("start")
    state = _wait_terminal(controller)
    assert state.control_snapshot.state["state"] == "failed"

    window = RunInspectionWindow(controller)
    qt_application.processEvents()

    assert window.problem_tree.topLevelItemCount() == 1
    problem = window.problem_tree.topLevelItem(0)
    assert problem.text(0) == "ERROR"
    assert problem.text(1) == "Final code · terminal receipt"
    assert "code 3" in problem.text(2)
    assert (
        problem.data(0, Qt.ItemDataRole.UserRole)
        == FINAL_CODE_RECEIPT_CHANNEL
    )
    window.problem_tree.itemClicked.emit(problem, 0)
    qt_application.processEvents()
    assert (
        window.channel_tree.currentItem().data(
            0,
            Qt.ItemDataRole.UserRole,
        )
        == FINAL_CODE_RECEIPT_CHANNEL
    )
    assert '"exit_code": 3' in window.channel_detail.toPlainText()
    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    qt_application.processEvents()


def test_final_code_process_creation_failure_is_explicit_problem(tmp_path):
    script = tmp_path / "never_started.py"
    script.write_text("print('never')\n", encoding="utf-8")

    class BrokenHost:
        def start(self, *args, **kwargs):
            raise OSError("synthetic creation failure")

    provider = FinalCodeRuntimeTargetProvider(
        _launch_spec(script),
        project_id="project:test",
        project_revision="revision:7",
        process_host=BrokenHost(),
    )
    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        RuntimeCatalogContext(
            program_mode="general",
            project_id="project:test",
            project_revision="revision:7",
        ),
    )
    controller.open_selected(configuration={})

    controller.submit_action("start")
    state = _wait_terminal(controller)

    assert state.control_snapshot.state["state"] == "failed"
    receipt = next(
        sample
        for sample in state.inspection_snapshot.latest_samples
        if sample.channel_id == FINAL_CODE_RECEIPT_CHANNEL
    ).inline_payload
    assert receipt["receipt"] == {}
    assert receipt["issues"][0]["code"] == "process.launch_failed"
    assert "synthetic creation failure" in receipt["issues"][0]["message"]
    controller.close()


def test_final_code_stop_terminates_managed_process(tmp_path):
    script = tmp_path / "final_long.py"
    script.write_text(
        "import time\nprint('running', flush=True)\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    controller = _controller(script)
    controller.open_selected(configuration={})
    controller.submit_action("start")

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        state = controller.refresh_state()
        if state.control_snapshot.state["state"] == "running":
            break
        time.sleep(0.02)
    else:
        raise AssertionError("final-code target did not start")
    controller.submit_action("stop")
    state = _wait_terminal(controller)

    assert state.control_snapshot.state["state"] == "cancelled"
    receipt = next(
        sample
        for sample in state.inspection_snapshot.latest_samples
        if sample.channel_id == FINAL_CODE_RECEIPT_CHANNEL
    ).inline_payload["receipt"]
    assert receipt["stop_requested"] is True
    assert receipt["containment"] in {"windows_job", "posix_process_group"}
    controller.close()


def test_final_code_terminal_session_can_restart_same_exact_revision(tmp_path):
    script = tmp_path / "final_restart.py"
    script.write_text("print('restartable')\n", encoding="utf-8")
    controller = _controller(script)
    controller.open_selected(configuration={})

    controller.submit_action("start")
    first = _wait_terminal(controller)
    assert first.control_snapshot.state["state"] == "completed"
    assert first.control_snapshot.state["run_generation"] == 1

    controller.submit_action("start")
    second = _wait_terminal(controller)
    assert second.control_snapshot.state["state"] == "completed"
    assert second.control_snapshot.state["run_generation"] == 2
    assert (
        second.control_snapshot.state["subject_digest"]
        == first.control_snapshot.state["subject_digest"]
    )
    controller.close()


def test_final_code_provider_requires_exact_project_binding(tmp_path):
    script = tmp_path / "bound.py"
    script.write_text("print('bound')\n", encoding="utf-8")
    provider = FinalCodeRuntimeTargetProvider(
        _launch_spec(script),
        project_id="project:a",
        project_revision="revision:1",
    )

    missing = provider.descriptors(RuntimeCatalogContext(program_mode="general"))[0]
    stale = provider.descriptors(
        RuntimeCatalogContext(
            program_mode="general",
            project_id="project:a",
            project_revision="revision:2",
        )
    )[0]

    assert missing.available and not missing.ready
    assert stale.available and not stale.ready
    assert "project binding" in stale.blocking_reason


def test_final_code_runtime_import_stays_lightweight():
    code = """
import sys
from ide_interaction.codegen.runtime_target import FinalCodeRuntimeTargetProvider

assert FinalCodeRuntimeTargetProvider().provider_id == "screph.codegen"
blocked = ("PySide6", "cv2", "numpy", "torch", "automation_runtime")
loaded = sorted(name for name in sys.modules if name.startswith(blocked))
if loaded:
    raise SystemExit("unexpected final-code Runtime imports: " + ", ".join(loaded))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr or result.stdout


def test_final_code_launch_builder_freezes_artifact_runtime_and_environment(tmp_path):
    script = tmp_path / "generated.py"
    script.write_text("print('exact')\n", encoding="utf-8")
    environment = {
        "PATH": "C:\\controlled-path",
        "HOME": "C:\\controlled-home",
        "PYTHONPATH": "C:\\must-not-leak",
        "SCREPH_SECRET": "must-not-leak",
    }

    spec = build_python_final_code_launch_spec(
        script,
        python_command=(str(Path(sys.executable).resolve()), "-I"),
        environment_source=environment,
    )

    expected_digest = "sha256:" + hashlib.sha256(script.read_bytes()).hexdigest()
    assert spec.subject.file_path == str(script.resolve())
    assert spec.subject.subject_revision == expected_digest
    assert spec.subject.digest == expected_digest
    assert spec.executable == str(Path(sys.executable).resolve())
    assert spec.argv[:3] == ("-I", "-u", "-c")
    assert spec.argv[-2:] == (str(script.resolve()), expected_digest)
    assert spec.subject_payload == script.read_bytes()
    assert spec.cwd == str(tmp_path.resolve())
    assert spec.environment["PATH"] == "C:\\controlled-path"
    assert spec.environment["HOME"] == "C:\\controlled-home"
    assert spec.environment["PYTHONUTF8"] == "1"
    assert spec.environment["PYTHONIOENCODING"] == "utf-8"
    assert spec.environment["PYTHONUNBUFFERED"] == "1"
    assert "PYTHONPATH" not in spec.environment
    assert "SCREPH_SECRET" not in spec.environment
    assert spec.inherited_environment == ()


def test_final_code_launch_builder_rejects_ambiguous_runtime_and_non_python(tmp_path):
    script = tmp_path / "generated.txt"
    script.write_text("print('no')\n", encoding="utf-8")

    with pytest.raises(FinalCodeLaunchSpecError, match=r"requires a \.py"):
        build_python_final_code_launch_spec(
            script,
            python_command=(str(Path(sys.executable).resolve()),),
        )

    python_script = tmp_path / "generated.py"
    python_script.write_text("print('no')\n", encoding="utf-8")
    with pytest.raises(FinalCodeLaunchSpecError, match="absolute executable"):
        build_python_final_code_launch_spec(
            python_script,
            python_command=("python",),
        )


def test_final_code_unready_reason_and_context_identity_are_explicit(tmp_path):
    reason = "script.runtime is not ready"
    provider = FinalCodeRuntimeTargetProvider(blocking_reason=reason)

    descriptor = provider.descriptors(
        RuntimeCatalogContext(program_mode="general")
    )[0]
    configuration = build_final_code_target_configuration(
        initial_script_path=tmp_path / "missing.py",
        blocking_reason=reason,
    )

    assert descriptor.available and not descriptor.ready
    assert descriptor.blocking_reason == reason
    assert configuration == {
        "file_path": str((tmp_path / "missing.py").resolve(strict=False)),
        "blocking_reason": reason,
    }


def test_selector_runtime_project_context_uses_exact_temporal_binding():
    from types import SimpleNamespace

    from screen_selector.selector.application.external_tool_service import (
        _runtime_project_context,
    )

    assert _runtime_project_context(
        SimpleNamespace(project_ref="project:exact", project_generation=12)
    ) == ("project:exact", "12")
    with pytest.raises(RuntimeError, match="invalid generation"):
        _runtime_project_context(
            SimpleNamespace(project_ref="project:exact", project_generation=True)
        )


def test_selector_saved_project_binds_final_code_scenario_store(tmp_path):
    from types import SimpleNamespace

    from screen_selector.selector.application.external_tool_service import (
        _project_final_code_scenario_service,
    )

    project_path = tmp_path / "saved.screph"
    project_path.write_text("{}", encoding="utf-8")
    host = SimpleNamespace(
        canvas_controller=SimpleNamespace(
            current_project_file_path=str(project_path),
        )
    )

    service = _project_final_code_scenario_service(host, enabled=True)

    assert isinstance(service, FinalCodeScenarioProjectService)
    assert service.list_refs() == ()


def test_selector_unsaved_project_does_not_invent_scenario_storage():
    from types import SimpleNamespace

    from screen_selector.selector.application.external_tool_service import (
        _project_final_code_scenario_service,
    )

    host = SimpleNamespace(
        canvas_controller=SimpleNamespace(current_project_file_path="")
    )

    assert _project_final_code_scenario_service(host, enabled=True) is None


def test_selector_runtime_preflight_uses_immutable_settings_snapshot():
    from ide_interaction.codegen.runtime_launch import (
        snapshot_runtime_dependency_settings,
    )

    components = {
        "script.runtime": {
            "enabled": True,
            "selected_source": "custom",
            "custom_path": "C:\\exact\\python.exe",
        }
    }

    class Settings:
        def get_setting(self, key, default=None, expected_type=None):
            assert key == "runtime_dependencies.components"
            return components

    snapshot = snapshot_runtime_dependency_settings(Settings())
    components["script.runtime"]["custom_path"] = "C:\\mutated\\python.exe"
    first = snapshot.get_setting(
        "runtime_dependencies.components",
        {},
        expected_type=dict,
    )
    first["script.runtime"]["custom_path"] = "C:\\consumer-mutation\\python.exe"
    second = snapshot.get_setting(
        "runtime_dependencies.components",
        {},
        expected_type=dict,
    )

    assert second["script.runtime"]["custom_path"] == "C:\\exact\\python.exe"


def test_selector_final_code_preflight_runs_outside_gui_thread(
    monkeypatch,
    qt_application,
):
    from PySide6.QtCore import QObject

    from ide_interaction.codegen import runtime_launch
    from screen_selector.selector.application.external_tool_service import (
        _FinalCodePreparation,
    )

    gui_thread_id = threading.get_ident()
    worker_thread_ids = []
    delivered = []
    sentinel = object()

    def build(_path, *, settings_manager, environment_source):
        assert settings_manager == "settings-snapshot"
        assert environment_source is None
        worker_thread_ids.append(threading.get_ident())
        return sentinel

    monkeypatch.setattr(runtime_launch, "build_python_final_code_launch_spec", build)
    owner = QObject()
    preparation = _FinalCodePreparation(
        settings_manager="settings-snapshot",
        completed=lambda spec, reason: delivered.append(
            (spec, reason, threading.get_ident())
        ),
        parent=owner,
    )

    preparation.start("generated.py")
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not delivered:
        qt_application.processEvents()
        time.sleep(0.01)

    assert worker_thread_ids
    assert worker_thread_ids[0] != gui_thread_id
    assert delivered == [(sentinel, None, gui_thread_id)]
    owner.deleteLater()
    qt_application.processEvents()


def test_selector_runtime_entry_binds_async_final_code_to_project_context(
    tmp_path,
    monkeypatch,
    qt_application,
):
    from types import SimpleNamespace

    from PySide6.QtCore import QObject

    from ide_interaction.codegen import runtime_launch
    from screen_selector.selector.application import external_tool_service

    script = tmp_path / "main.py"
    script.write_text("print('runtime entry')\n", encoding="utf-8")
    spec = _launch_spec(script)
    opened = []
    host = QObject()
    host.settings_manager = object()
    host.temporal_provider_registry = object()
    host.temporal_run_service = object()
    binding = SimpleNamespace(
        project_ref="project:selector-exact",
        project_generation=19,
    )
    host.temporal_project_context_provider = lambda: binding
    host.update_status_bar = lambda message: None
    handler = SimpleNamespace(
        main_window_ref=host,
        last_exported_script_path=str(script),
        _current_program_mode=lambda: "gui_automation",
    )

    monkeypatch.setattr(
        runtime_launch,
        "build_python_final_code_launch_spec",
        lambda path, *, settings_manager, environment_source: spec,
    )
    monkeypatch.setattr(
        external_tool_service,
        "_open_prepared_run_inspection",
        lambda request, **kwargs: opened.append((request, kwargs)),
    )

    external_tool_service.open_run_inspection(handler)
    assert host._run_inspection_preparation is not None
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not opened:
        qt_application.processEvents()
        time.sleep(0.01)

    assert len(opened) == 1
    request, kwargs = opened[0]
    assert request.project_id == "project:selector-exact"
    assert request.project_revision == "19"
    assert request.temporal_project_binding is binding
    assert kwargs == {
        "final_code_launch_spec": spec,
        "final_code_blocking_reason": None,
    }
    assert host._run_inspection_preparation is None
    host.deleteLater()
    qt_application.processEvents()
