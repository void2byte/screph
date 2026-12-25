from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from application_test_lab.journeys.catalog import SCENARIOS
from application_test_lab.journeys.registry import create
from application_test_lab.journeys.learning_catalog import LearningCatalogExecution, _click
from learning_workspace.classification_panel import ClassificationDatasetPanel
from learning_workspace.dataset_choice import DatasetChoice


def test_catalog_journey_uses_finite_registry_and_only_local_parameters(qapp, tmp_path):
    definition = next(item for item in SCENARIOS if item.scenario_id == "learning.model-catalog")
    assert not definition.default_selected
    assert {p.name for p in definition.parameters} == {"step_delay_ms", "screenshots"}
    execution = create("learning.model-catalog", SimpleNamespace(workspace_root=tmp_path),
                       {"step_delay_ms": 80, "screenshots": False}, None)
    assert isinstance(execution, LearningCatalogExecution) and not execution.prepare_scene
    execution.deleteLater()


def test_real_dataset_combo_population_and_visible_keyboard_replacement(qtbot):
    panel = ClassificationDatasetPanel()
    qtbot.addWidget(panel)
    choices = tuple(DatasetChoice(database_path=f"/{name}/draft.sqlite3", draft_id="dataset:"+name,
                                 name="Catalog fixture "+name, task_ref="classification.single_label.v1",
                                 description="", is_correction=False, correction_sample_count=0)
                    for name in ("A", "B"))
    panel.set_dataset_choices(choices, current_path=choices[0].database_path)
    panel.resize(600, 600)
    panel.show()
    qtbot.waitUntil(lambda: not panel.dataset_combo.visibleRegion().isEmpty())
    selected = []
    panel.dataset_selected.connect(selected.append)
    _click(panel.dataset_combo)
    QTest.keyClick(panel.dataset_combo, Qt.Key.Key_End)
    QTest.keyClick(panel.dataset_combo, Qt.Key.Key_Return)
    assert panel.dataset_combo.currentData() == choices[1].database_path
    assert selected[-1] == choices[1].database_path


def test_cleanup_waits_for_real_catalog_owner_before_restoring_scope(qapp, tmp_path, monkeypatch):
    from application_test_lab.journeys.base import LiveJourneyExecution
    execution = LearningCatalogExecution(SimpleNamespace(workspace_root=tmp_path, session_tainted=False),
                                        parameters={"step_delay_ms": 80, "screenshots": False})
    calls = []
    service = SimpleNamespace(busy=True, invalidate=lambda: calls.append("invalidate"), _reader="temporary")
    execution.before = {"reader": "original", "override": None, "active": False, "page": 0, "tab": 0}
    execution.learning = SimpleNamespace(_model_catalog_refresh=service,
        deactivate=lambda: calls.append("deactivate"), _dispose_training_controller=lambda: None,
        _close_store=lambda: None, _ensure_project_scope=lambda **kwargs: calls.append("restore"),
        training_panel=SimpleNamespace(workspace_tabs=SimpleNamespace(setCurrentIndex=lambda i: None)), current_store=None)
    execution.selector = SimpleNamespace(capture_tabs=SimpleNamespace(setCurrentIndex=lambda i: None))
    monkeypatch.setattr(LiveJourneyExecution, "_finish", lambda *args, **kwargs: calls.append("base-finish"))
    execution._finish("injected cancellation")
    assert calls == ["invalidate"] and service._reader == "temporary"
    service.busy = False
    execution._poll_catalog_cleanup()
    assert calls == ["invalidate", "deactivate", "restore", "base-finish"]
    assert service._reader == "original" and execution.final_evidence["learning_context_restored"]
    execution.deleteLater()
