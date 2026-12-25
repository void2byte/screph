"""The functional plan owns its execution and never acquires film machinery."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QPushButton, QWidget

from application_test_lab.ros_film.workflow import SCENARIO_ID, RosWorkflowExecution, definition
from application_test_lab.ros_film.workflow_actions import NativeQtActions


def test_functional_plan_is_separate_from_demonstrations(monkeypatch, tmp_path):
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.demonstrations import DEMONSTRATIONS
    from application_test_lab.program_overview.execution import ProgramOverviewExecution
    from experiments.ros_film.run_workflow import build_plan
    monkeypatch.setenv("SCREPH_ROS_FILM_EXPERIMENTS", "1")
    plan = build_plan(ros_python=tmp_path / "python.exe", input_paths_file=tmp_path / "inputs.json")
    assert plan.scenario_ids == (SCENARIO_ID,)
    names = {item.name for item in definition().parameters}
    assert not names.intersection({"narration_enabled", "record_video", "character_enabled",
                                   "speed_percent", "reduced_motion", "show_hints"})
    assert any(item.scenario_id == SCENARIO_ID for item in scenario_catalog())
    assert all(item.scenario_id != SCENARIO_ID for item in DEMONSTRATIONS)
    assert not issubclass(RosWorkflowExecution, ProgramOverviewExecution)


def test_native_combo_uses_activation_and_has_no_presentation(qtbot):
    combo = QComboBox()
    combo.addItem("One", "one")
    combo.addItem("Two", "two")
    qtbot.addWidget(combo)
    combo.show()
    qtbot.waitExposed(combo)
    activations = []
    combo.activated.connect(activations.append)
    ex = SimpleNamespace(panel_focus=SimpleNamespace(focus=lambda widget: None),
                         wait=lambda predicate, label, seconds: predicate)
    flow = NativeQtActions(ex).choose(combo, "two")
    for predicate in flow:
        qtbot.waitUntil(predicate)
    assert combo.currentData(Qt.ItemDataRole.UserRole) == "two"
    assert activations == [1]
    assert not combo.view().isVisible()


def test_functional_registry_respects_opt_in(monkeypatch):
    from application_test_lab.registry import create_execution
    monkeypatch.delenv("SCREPH_ROS_FILM_EXPERIMENTS", raising=False)
    with pytest.raises(ValueError, match="not enabled"):
        create_execution(SCENARIO_ID, object())


def test_native_checkbox_click_uses_its_actual_hit_area(qtbot):
    checkbox = QCheckBox("L2")
    checkbox.resize(800, 35)
    qtbot.addWidget(checkbox)
    checkbox.show()
    qtbot.waitExposed(checkbox)
    ex = SimpleNamespace(panel_focus=SimpleNamespace(focus=lambda widget: None))
    assert not checkbox.hitButton(checkbox.rect().center())
    assert list(NativeQtActions(ex).click(checkbox)) == []
    assert checkbox.isChecked()


def test_native_foreign_modal_rejects_before_reveal_mutates_layout(qtbot):
    owner = QWidget()
    button = QPushButton("Outside", owner)
    modal = QDialog(owner)
    modal.setModal(True)
    qtbot.addWidget(owner)
    qtbot.addWidget(modal)
    owner.show()
    modal.show()
    qtbot.waitExposed(modal)
    revealed = []
    ex = SimpleNamespace(panel_focus=SimpleNamespace(focus=revealed.append))
    with pytest.raises(RuntimeError, match="active modal"):
        list(NativeQtActions(ex).click(button))
    assert revealed == []


def test_native_click_waits_for_pending_layout_only(qtbot):
    owner = QWidget()
    owner.resize(200, 100)
    button = QPushButton("Ready", owner)
    button.setGeometry(0, 0, 120, 1)
    qtbot.addWidget(owner)
    owner.show()
    qtbot.waitExposed(owner)
    clicked = []
    button.clicked.connect(lambda: clicked.append(True))
    ex = SimpleNamespace(panel_focus=SimpleNamespace(focus=lambda widget: None),
                         wait=lambda predicate, label, seconds: predicate)
    flow = NativeQtActions(ex).click(button)
    predicate = next(flow)
    assert not predicate() and not clicked
    QTimer.singleShot(0, lambda: button.resize(120, 35))
    qtbot.waitUntil(predicate)
    assert list(flow) == []
    assert clicked == [True]
