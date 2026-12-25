from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from screen_selector.program_submode import (
    CONTEXTS_SETTING_KEY, parse_program_submode, program_submode_from_settings,
)
from tests.test_program_mode_transition import _Settings, _owner
from screen_selector.program_mode_transition_service import ProgramModeTransitionService


def service(settings=None, projection=None):
    settings = settings or _Settings()
    owner = _owner(settings)
    return settings, owner, ProgramModeTransitionService(
        owner=owner, settings_manager=settings, workspace_projection=projection)


def test_submode_selection_persists_and_does_not_leak_to_other_modes():
    settings, owner, coordinator = service()
    result = coordinator.transition("industrial", submode="cnc_planar")
    assert result.ok and result.effective_submode == "cnc_planar"
    assert coordinator.publish_current_state().effective_submode == "cnc_planar"
    assert coordinator.transition("general").effective_submode == "default"
    assert coordinator.transition("industrial").effective_submode == "cnc_planar"
    restored = ProgramModeTransitionService(owner=owner, settings_manager=settings)
    assert restored.publish_current_state().effective_submode == "cnc_planar"
    assert restored.transition("industrial", submode="default").ok
    assert program_submode_from_settings(settings, "industrial") == "default"


def test_submode_rejects_invalid_pair_and_busy_without_writing():
    settings, owner, coordinator = service()
    before = dict(settings.values)
    assert not coordinator.transition("general", submode="cnc_planar").ok
    assert settings.values == before
    owner.canvas_controller.program_mode_transition_blocker = lambda: "canvas_busy"
    assert coordinator.transition("industrial", submode="cnc_planar").status == "busy"
    assert settings.values == before
    with pytest.raises(ValueError):
        parse_program_submode("industrial", "unknown")


def test_submode_refresh_failure_rolls_back_setting_and_catalog():
    snapshots = []
    settings = _Settings()
    def refresh(mode, revision):
        current = program_submode_from_settings(settings, mode)
        snapshots.append((mode, current, revision))
        if current == "cnc_planar":
            raise RuntimeError("catalog refresh failure")
    _, owner, coordinator = service(settings, SimpleNamespace(preflight=lambda _: None, refresh=refresh))
    assert coordinator.transition("industrial").ok
    previous = coordinator.projection_revision
    result = coordinator.transition("industrial", submode="cnc_planar")
    assert not result.ok and result.status == "failed_rolled_back"
    assert settings.values.get(CONTEXTS_SETTING_KEY, {}).get("industrial", "default") == "default"
    assert snapshots[-1] == ("industrial", "default", previous)
    assert coordinator.projection_revision == previous
    assert coordinator.publish_current_state().effective_submode == "default"


def test_submode_setting_write_failure_keeps_current_mode():
    settings, _, coordinator = service(_Settings(reject_keys=(CONTEXTS_SETTING_KEY,)))
    assert not coordinator.transition("industrial", submode="cnc_planar").ok
    assert settings.values["cv.app_mode"] == "general"


def test_header_uses_real_nested_menu(qtbot):
    from mode_plugins.qt_picker import ContextPicker, CONTEXT_ROLE
    picker = ContextPicker()
    picker.currentIndexChanged.connect(picker.retranslate_ui)
    qtbot.addWidget(picker)
    picker.show()
    QTest.keyClick(picker, Qt.Key_F4)
    qtbot.waitUntil(picker.mode_menu.isVisible)
    parent = next(a for a in picker.mode_menu.actions() if a.menu().objectName() == "programMode_industrial")
    QTest.mouseClick(picker.mode_menu, Qt.LeftButton, pos=picker.mode_menu.actionGeometry(parent).center())
    menu = parent.menu()
    qtbot.waitUntil(menu.isVisible)
    action = next(a for a in menu.actions() if a.objectName() == "programContext_industrial_cnc_planar")
    QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
    assert picker.currentData() == "industrial"
    assert picker.currentData(CONTEXT_ROLE) == "cnc_planar"
    assert "ЧПУ" in picker.currentText()
    qtbot.wait(50)
    picker.retranslate_ui()


def test_planar_catalogs_and_dispatch_use_same_policy(qtbot):
    from tests.test_cv_program_mode_image_projection import _panel
    from screen_selector.cv.panel.method_catalog import available_single_method_keys
    from screen_selector.cv.extension_policy import filter_graph_catalog, require_step_types, admit_recipe
    from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_catalog
    panel = _panel(qtbot)
    settings = panel.mw.settings_manager
    settings.mode = "industrial"
    assert "Depth" in available_single_method_keys(panel)
    settings.values[CONTEXTS_SETTING_KEY] = {"industrial": "cnc_planar"}
    keys = available_single_method_keys(panel)
    assert "Color" in keys and "Contours" in keys and "PythonCode" in keys
    assert "Depth" not in keys and "Text / OCR" not in keys and "AIRequest" not in keys
    catalog = filter_graph_catalog(panel, get_graph_node_catalog("industrial"))
    assert "hsv_mask" in catalog and "source_image" in catalog and "result_output" in catalog
    assert "depth_estimation" not in catalog
    require_step_types(panel, ("hsv_mask", "morph"))
    with pytest.raises(ValueError, match="depth_estimation"):
        require_step_types(panel, ("hsv_mask", "depth_estimation"))
    recipe = SimpleNamespace(cv_mode="industrial", nodes=(SimpleNamespace(steps=(SimpleNamespace(method_key="Depth"),)),))
    with pytest.raises(ValueError, match="depth_estimation"):
        admit_recipe(panel, recipe)
    settings.values[CONTEXTS_SETTING_KEY] = {"industrial": "default"}
    assert "Depth" in available_single_method_keys(panel)


def test_settings_read_failure_does_not_latch_transition_busy():
    settings, _, coordinator = service()
    settings.values[CONTEXTS_SETTING_KEY] = {"industrial": 123}
    with pytest.raises(ValueError, match="settings_invalid"):
        coordinator.transition("industrial")
    settings.values[CONTEXTS_SETTING_KEY] = {}
    assert coordinator.transition("industrial", submode="welding").ok


def test_settings_provider_retains_uninstalled_context_identity():
    from screen_selector.settings_schema import iter_screen_selector_specs
    spec = next(item for item in iter_screen_selector_specs() if item.key == CONTEXTS_SETTING_KEY)
    preference = {"industrial": "external_not_installed"}
    assert spec.validate(preference) == preference
