from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QMenu

from application_test_lab.learning_flows import _with_quick_handoff_choices
from application_test_lab.contracts import decode_message, encode_message
from application_test_lab.catalog import scenario_catalog
from application_test_lab.runner import ScenarioPlanRunner
from application_test_lab.execution import ScenarioExecution
from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.plans import RunPlan, profile_scenarios
from application_test_lab.window import ApplicationTestLabWindow
from learning_workspace.workflows import canvas_handoff as learning_canvas_handoff

BLUE_ACCENTS = {
    "#1666a8",
    "#2481ca",
    "#2184c6",
    "#315d8f",
    "#58a6ff",
    "#243f5b",
    "#8cc8ff",
}


def test_application_test_protocol_is_utf8_versioned_json_lines() -> None:
    payload = encode_message(
        {
            "type": "event",
            "event": "scenario_progress",
            "message": "Проверяем ROI и обучение",
        }
    )

    assert payload.endswith(b"\n")
    assert decode_message(payload.rstrip(b"\n"))["message"] == (
        "Проверяем ROI и обучение"
    )
    assert json.loads(payload.decode("utf-8"))["protocol_version"] == 2


def test_scenario_opens_workspace_without_requesting_a_screenshot(tmp_path):
    from unittest.mock import Mock
    from application_test_lab.context import ScenarioContext

    canvas = object()
    selector = SimpleNamespace(centralWidget=lambda: canvas)
    tray = SimpleNamespace(
        show_selector_window=Mock(return_value=selector),
        select_elements=Mock(side_effect=AssertionError("Implicit screenshot requested")),
    )
    context = ScenarioContext(SimpleNamespace(tray_app=tray), workspace_root=tmp_path)

    assert context.ensure_selector() is selector
    assert context.ensure_selector() is selector
    assert context.central_canvas is canvas
    tray.show_selector_window.assert_called_once_with(learning_workspace_root=tmp_path.resolve())
    tray.select_elements.assert_not_called()


def test_scenario_catalog_has_unique_extensible_capability_groups() -> None:
    catalog = scenario_catalog()
    ids = [item.scenario_id for item in catalog]

    assert len(ids) == len(set(ids))
    assert {
        "app.icon-motion",
        "app.settings.navigation",
        "app.program-mode.projection",
        "voice.runtime.contract",
        "selector.canvas.contract",
        "selector.annotation.tools",
        "selector.dataset-visibility",
        "selector.selection-autosave-canny",
        "roi.workspace.contract",
        "cv.image-workflow.coffee",
        "cv.image-workflow.camera",
        "learning.demo.dataset",
        "learning.canvas-region-to-dataset",
        "learning.roi-result-to-dataset",
        "learning.model.integration-ui",
        "learning.training.f8-suite",
        "learning.training-candidate.automation-runtime",
        "learning.training-evaluation.classification",
        "learning.training-evaluation.detection",
        "learning.training-evaluation.segmentation",
    }.issubset(ids)
    assert {item.capability for item in catalog}.issuperset(
        {"speech", "element-selection", "roi-analysis", "ml", "ml-runtime"}
    )


def test_learning_handoff_scenario_selects_and_closes_the_real_class_menu(
    qtbot,
) -> None:
    class TrackingMenu(QMenu):
        def __init__(self) -> None:
            super().__init__()
            self.was_closed = False

        def close(self) -> bool:
            self.was_closed = True
            return super().close()

    class Coordinator:
        def _choose_dataset_for_quick_handoff(self, **_kwargs):
            return False

        def choose_class(self) -> str:
            menu = TrackingMenu()
            qtbot.addWidget(menu)
            action = menu.addAction("Target")
            action.setData("class:target")
            selected = learning_canvas_handoff._exec_quick_class_menu(
                menu,
                QPoint(10, 10),
            )
            assert menu.was_closed is True
            return str(selected.data() or "") if selected is not None else ""

    coordinator = Coordinator()
    original_dataset_choice = coordinator._choose_dataset_for_quick_handoff
    selected_classes = []

    _with_quick_handoff_choices(
        coordinator,
        class_id="class:target",
        callback=lambda: selected_classes.append(coordinator.choose_class()),
    )

    assert selected_classes == ["class:target"]
    assert coordinator._choose_dataset_for_quick_handoff == original_dataset_choice


def test_test_lab_window_renders_catalog_and_selection_profiles(qtbot, tmp_path) -> None:
    window = ApplicationTestLabWindow(session_root=tmp_path)
    qtbot.addWidget(window)
    window.show()
    panel = window.scenario_panel
    assert panel.tree.topLevelItemCount() >= 5
    assert len(panel.items) == len(scenario_catalog())
    assert panel.selected_ids() == profile_scenarios("canvas")
    window.resize(window.minimumSizeHint())
    qtbot.wait(10)
    assert panel.tree.width() > 200
    assert window.tabs.width() >= window.tabs.minimumSizeHint().width()
    for button in (
        window.run_button,
        window.single_button,
        window.canvas_button,
        window.cancel_button,
        window.stop_button,
    ):
        assert button.width() >= button.minimumWidth()
        assert button.minimumWidth() >= button.sizeHint().width()
    stylesheet = window.styleSheet().lower()
    assert all(color not in stylesheet for color in BLUE_ACCENTS)
    assert window.run_button.isEnabled() is True  # Run autolaunches the managed application.
    assert window.run_log.maximumBlockCount() == 3_000
    assert window.process_log.maximumBlockCount() == 8_000

    panel.select_profile("ml")
    selected = panel.selected_ids()
    assert "learning.training.f8-suite" in selected
    assert "app.startup.composition" in selected
    assert "voice.runtime.contract" not in selected

    panel.select_profile("ml-runtime")
    assert panel.selected_ids() == (
        "app.startup.composition",
        "selector.canvas.contract",
        "learning.training-candidate.automation-runtime",
    )

    panel.select_profile("none")
    assert panel.selected_ids() == ()
    assert not window.run_button.isEnabled()
    assert window.single_button.isEnabled()
    assert panel.tree.headerItem().text(2) == "Результат"
    assert panel.tree.isEnabled()
    window.close()
    assert not (tmp_path / "control.json").exists()


def test_main_exposes_generic_test_lab_without_legacy_demo_driver() -> None:
    repository_root = Path(__file__).resolve().parents[1]
    startup = repository_root / "runtime" / "startup"
    options = (startup / "arguments.py").read_text(encoding="utf-8")
    source = (startup / "session.py").read_text(encoding="utf-8")

    assert "--application-test-lab" in options
    assert "--application-test-session" in options
    # Both startup paths (with and without the profiler) keep background services
    # off in a test session and in an instance started for an agent.
    background_services = [
        ast.unparse(keyword.value)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "Application"
        for keyword in node.keywords
        if keyword.arg == "startup_background_services_enabled"
    ]
    assert background_services == [
        "not bool(self._lab or self._args.agent_control_dir)"
    ]
    assert "learning-demo-e2e" not in options
    assert not (repository_root / "learning_workspace" / "demo_e2e.py").exists()


def test_scenario_runner_records_and_releases_a_timed_out_execution(
    qtbot,
    monkeypatch,
) -> None:
    class HangingExecution(ScenarioExecution):
        def start(self) -> None:
            pass

    execution = HangingExecution()
    monkeypatch.setattr(
        "application_test_lab.runner.create_execution",
        lambda *_args, **_kwargs: execution,
    )
    runner = ScenarioPlanRunner(
        SimpleNamespace(session_tainted=False),
        RunPlan(("app.startup.composition",)),
    )
    reports = []
    runner.completed.connect(reports.append)

    runner.start()
    qtbot.waitUntil(lambda: runner._active is execution)
    runner._on_scenario_timeout()
    qtbot.waitUntil(lambda: bool(reports))

    assert reports[0]["status"] == "failed"
    assert reports[0]["failed"] == 1
    assert reports[0]["requires_restart"]
    assert "Scenario timed out after" in reports[0]["results"][0]["summary"]


def test_scenario_runner_reports_a_refused_start_as_blocked(qtbot, monkeypatch) -> None:
    class RefusedExecution(ScenarioExecution):
        def start(self) -> None:
            raise PrerequisiteUnavailable("Save the draft first")

    monkeypatch.setattr(
        "application_test_lab.runner.create_execution",
        lambda *_args, **_kwargs: RefusedExecution(),
    )
    runner = ScenarioPlanRunner(
        SimpleNamespace(session_tainted=False),
        RunPlan(("app.startup.composition",)),
    )
    reports = []
    runner.completed.connect(reports.append)

    runner.start()
    qtbot.waitUntil(lambda: bool(reports))

    assert reports[0]["status"] == "blocked"
    assert reports[0]["blocked"] == 1 and reports[0]["failed"] == 0
    assert reports[0]["results"][0]["summary"] == "Save the draft first"
    assert not reports[0]["requires_restart"]


def test_test_lab_close_path_has_no_blocking_process_wait() -> None:
    source = Path("application_test_lab/window.py").read_text(encoding="utf-8")

    assert "waitForFinished" not in source
    assert "self.controller.shutdown()" in source


def test_test_lab_connection_deadline_covers_cold_source_startup() -> None:
    from application_test_lab.client import CONNECT_TIMEOUT_MS

    assert CONNECT_TIMEOUT_MS == 60_000


def test_selection_autosave_scenario_validates_and_forwards_simplified_mode(qtbot, tmp_path):
    import pytest
    from application_test_lab.registry import create_execution

    scenario_id = "selector.selection-autosave-canny"
    assert RunPlan((scenario_id,)).validated().parameters[scenario_id] == {"simplified_mode": False}
    plan = RunPlan((scenario_id,), {scenario_id: {"simplified_mode": True}}).validated()
    execution = create_execution(scenario_id, SimpleNamespace(workspace_root=tmp_path),
                                 parameters=plan.parameters[scenario_id])
    assert execution.simplified_mode is True
    execution.deleteLater()
    with pytest.raises(ValueError, match="simplified_mode"):
        RunPlan((scenario_id,), {scenario_id: {"simplified_mode": "true"}}).validated()
