from PySide6.QtWidgets import QWidget, QCheckBox, QLineEdit

from screen_selector.cv.panel.agent_settings_commit import apply_committed_preferences
from ui_common.application_surfaces import application_surface_registry
from tests.test_agent_application_tools import Settings


def test_committed_cv_preferences_update_live_owner_without_calculation_or_draft_reset(qtbot):
    settings = Settings()
    window, selector = QWidget(), QWidget()
    qtbot.addWidget(window)
    qtbot.addWidget(selector)
    window.settings_manager = settings
    panel = selector.cv_panel_widget = QWidget(selector)
    panel.auto_compute_cost_chk = QCheckBox(panel)
    panel.auto_recalculate_result_chk = QCheckBox(panel)
    panel.auto_recalculate_result_chk.setChecked(True)
    draft = QLineEdit("unsaved algorithm draft", panel)
    called = []
    panel.auto_compute_cost_chk.toggled.connect(called.append)
    panel.auto_recalculate_result_chk.toggled.connect(called.append)
    application_surface_registry().register("selector", selector, settings)
    settings.set_setting("cv.panel.auto_compute_cost", True)
    settings.set_setting("cv.panel.auto_recalculate_result", False)
    applied = apply_committed_preferences(window, {"cv.panel": {
        "auto_compute_cost": True, "auto_recalculate_result": False}})
    assert applied == ["cv.panel.auto_compute_cost", "cv.panel.auto_recalculate_result"]
    assert panel.auto_compute_cost_chk.isChecked()
    assert not panel.auto_recalculate_result_chk.isChecked()
    assert not called and draft.text() == "unsaved algorithm draft"
    # A delayed receipt may not project or verify a later manual change.
    panel.auto_compute_cost_chk.setChecked(False)
    settings.set_setting("cv.panel.auto_compute_cost", False)
    assert apply_committed_preferences(window, {"cv.panel.auto_compute_cost": True}) == []
    assert not panel.auto_compute_cost_chk.isChecked()


def test_cv_projection_ignores_retired_foreign_and_unaffected_owners(qtbot):
    settings = Settings()
    window = QWidget()
    qtbot.addWidget(window)
    window.settings_manager = settings
    settings.set_setting("cv.panel.auto_compute_cost", True)
    controls, owners, scopes = [], [], []
    for state in ("closed", "shutdown", "foreign", "not_registered"):
        selector = QWidget()
        owners.append(selector)
        qtbot.addWidget(selector)
        panel = selector.cv_panel_widget = QWidget(selector)
        controls.append(QCheckBox(panel))
        panel.auto_compute_cost_chk = controls[-1]
        selector._selector_close_accepted = state == "closed"
        panel._cv_shutdown = state == "shutdown"
        if state != "not_registered":
            scope = Settings() if state == "foreign" else settings
            scopes.append(scope)
            application_surface_registry().register("selector", selector, scope)
    assert apply_committed_preferences(window, {"cv.panel.auto_compute_cost": True}) == []
    assert apply_committed_preferences(window, {"cv.ocr.language": "eng"}) == []
    assert not any(control.isChecked() for control in controls)
