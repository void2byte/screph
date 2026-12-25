"""Source-level guards for the finite live LLM settings scenario."""

from ui_common.combobox import set_combo_item_enabled
from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QScrollArea, QWidget

from application_test_lab.catalog import scenario_catalog
from application_test_lab.plans import RunPlan
from application_test_lab.llm_settings_evidence import control_state, model_index
from application_test_lab.llm_settings_scenario import LLMSettingsUXExecution, SCENARIO_ID, require_disposable_settings
from application_test_lab.registry import create_execution


class Settings:
    def __init__(self, path):
        self.settings_path = path
        self.values = {"llm.profiles": {}, "llm.roles": {"agent": {"profile_id": "", "model_id": ""}}}

    def get_setting(self, key):
        return deepcopy(self.values[key])

    def set_setting(self, key, value):
        self.values[key] = deepcopy(value)
        return True


def context(tmp_path):
    settings = Settings(str(tmp_path / "config" / "settings.json"))
    main = SimpleNamespace(settings_manager=settings)
    return SimpleNamespace(application=SimpleNamespace(settings_manager=settings, main_window=main), workspace_root=tmp_path / "workspace")


def test_llm_settings_scenario_is_unique_opt_in_and_has_finite_factory(qtbot, tmp_path):
    definitions = [item for item in scenario_catalog() if item.scenario_id == SCENARIO_ID]
    assert len(definitions) == 1
    assert not definitions[0].default_selected and definitions[0].mutates_workspace
    plan = RunPlan((SCENARIO_ID,)).validated()
    execution = create_execution(SCENARIO_ID, context(tmp_path), parameters=plan.parameters[SCENARIO_ID])
    assert isinstance(execution, LLMSettingsUXExecution)
    execution.deleteLater()


@pytest.mark.parametrize("managed,inside", [(False, True), (True, False)])
def test_llm_settings_refuses_non_disposable_owner_without_mutation(qapp, tmp_path, monkeypatch, managed, inside):
    run_context = context(tmp_path)
    if not inside:
        run_context.application.settings_manager.settings_path = str(tmp_path / "ordinary-user-settings.json")
    before = deepcopy(run_context.application.settings_manager.values)
    previous = qapp.property("screph.test_mode")
    qapp.setProperty("screph.test_mode", managed)
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    try:
        with pytest.raises(RuntimeError, match="disposable"):
            require_disposable_settings(run_context)
        execution = LLMSettingsUXExecution(run_context)
        failures = []
        execution.failed.connect(lambda *args: failures.append(args))
        execution.start()
        assert len(failures) == 1 and execution.done
        assert run_context.application.settings_manager.values == before
        assert not execution.output.exists()
        execution.deleteLater()
    finally:
        qapp.setProperty("screph.test_mode", previous)


def test_llm_settings_accepts_the_exact_managed_settings_owner(qapp, tmp_path, monkeypatch):
    run_context = context(tmp_path)
    previous = qapp.property("screph.test_mode")
    qapp.setProperty("screph.test_mode", True)
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    try:
        assert require_disposable_settings(run_context) is run_context.application.settings_manager
        run_context.application.main_window.settings_manager = object()
        with pytest.raises(RuntimeError, match="disposable"):
            require_disposable_settings(run_context)
    finally:
        qapp.setProperty("screph.test_mode", previous)


def test_llm_settings_failure_restores_registered_settings(qtbot, tmp_path):
    run_context = context(tmp_path)
    execution = LLMSettingsUXExecution(run_context)
    execution.settings = run_context.application.settings_manager
    execution.baseline = deepcopy(execution.settings.values)
    execution.cleanup.callback(execution._restore_settings)
    execution.settings.set_setting("llm.profiles", {"fixture": {"model": "local-only"}})
    failures = []
    execution.failed.connect(lambda *args: failures.append(args))
    execution._finish("deliberate UI failure")
    assert len(failures) == 1
    assert execution.settings.values == execution.baseline
    assert execution.settings_restored is True
    execution.deleteLater()


def test_geometry_evidence_omits_line_edit_contents_and_rejects_disabled_models(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    scroll = QScrollArea(window)
    field = QLineEdit("test-only-secret", scroll.viewport())
    state = control_state(field, window, scroll.viewport())
    assert "test-only-secret" not in str(state)
    combo = QComboBox(window)
    combo.addItem("local", {"profile_id": "fixture", "model_id": "model"})
    assert model_index(combo, "fixture", "model") == 0
    set_combo_item_enabled(combo, 0, False)
    with pytest.raises(AssertionError, match="disabled"):
        model_index(combo, "fixture", "model")
