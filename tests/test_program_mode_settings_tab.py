from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.settings_access import CV_APP_MODE_KEY
from screen_selector.program_mode_transition_service import ProgramModeTransitionService
from screen_selector.selector.application.mode_transition_service import (
    ModeTransitionService,
)
from screen_selector.selector.application.selector_mode import SelectorMode
from screen_selector.selector.application.selector_mode_settings import (
    SELECTOR_APP_MODE_KEY,
)
from settings_modules.tabs.program_mode_tab import ProgramModeSettingsTab
from screen_selector.selector.application.program_mode_workspace_refresh import ProgramModeWorkspaceProjection


_APP = QApplication.instance() or QApplication([])


class _Settings:
    def __init__(self, values=None):
        self.values = {
            CV_APP_MODE_KEY: AppMode.GENERAL.value,
            SELECTOR_APP_MODE_KEY: SelectorMode.GENERAL.value,
            **dict(values or {}),
        }
        self.writes = []

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type and value is not None else value

    def set_setting(self, key, value):
        self.writes.append((key, value))
        self.values[key] = value
        return True


class _Canvas:
    def cancel_active_operation_for_mode_transition(self):
        return None


class _RefreshProbe:
    def refresh_mode_feature_profile(self):
        return None

    def refresh_element_tree(self):
        return None


class _CvPanel:
    def setEnabled(self, _enabled):
        return None


class _SelectorRollbackFailingService:
    current_mode = SelectorMode.GENERAL

    def __init__(self):
        self.requests = []

    def transition(self, requested_mode):
        self.requests.append(requested_mode)
        requested_value = str(
            getattr(requested_mode, "value", requested_mode) or ""
        ).strip()
        if requested_value == SelectorMode.GENERAL.value:
            self.current_mode = SelectorMode.UAV
            return SimpleNamespace(
                ok=False,
                status="failed",
                previous_mode=SelectorMode.UAV.value,
                requested_mode=SelectorMode.GENERAL.value,
                effective_mode=SelectorMode.UAV.value,
                error="selector_rollback_write_rejected",
            )
        self.current_mode = SelectorMode.UAV
        return SimpleNamespace(
            ok=False,
            status="failed",
            previous_mode=SelectorMode.GENERAL.value,
            requested_mode=requested_value,
            effective_mode=SelectorMode.UAV.value,
            error="selector_apply_failed",
        )


def _owner(settings):
    owner = SimpleNamespace(
        settings_manager=settings,
        canvas_controller=_Canvas(),
        tools_panel=_RefreshProbe(),
        info_panel_controller=_RefreshProbe(),
        cv_panel_widget=_CvPanel(),
        update_status_bar=lambda _message: None,
    )
    owner.mode_transition_service = ModeTransitionService(owner, settings)
    owner.program_mode_transition_service = ProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
        workspace_projection=ProgramModeWorkspaceProjection(owner),
    )
    return owner


def _choose_mode(tab, mode):
    tab._mode_buttons[mode.value].click()
    _APP.processEvents()


def test_program_mode_choices_share_columns_and_row_spacing(qtbot):
    settings = _Settings()
    tab = ProgramModeSettingsTab(settings, active_element_selector=_owner(settings))
    qtbot.addWidget(tab)
    tab.resize(808, 425)
    tab.show()
    qtbot.waitExposed(tab)

    buttons = list(tab._mode_buttons.values())
    descriptions = list(tab._mode_description_labels.values())
    assert len({(button.x(), button.width()) for button in buttons}) == 1
    assert len({label.x() for label in descriptions}) == 1
    assert all(button.sizeHint().width() <= button.width() for button in buttons)
    assert all(
        button.geometry().right() + 12 <= label.geometry().left()
        for button, label in zip(buttons, descriptions)
    )
    assert all(
        min(next_button.y(), next_label.y())
        - max(button.geometry().bottom(), label.geometry().bottom()) >= 8
        for button, label, next_button, next_label in zip(
            buttons, descriptions, buttons[1:], descriptions[1:]
        )
    )
    assert tab.program_mode_status_label.x() == tab.program_mode_intro_label.x()
    assert tab.refresh_status_button.x() > tab.program_mode_status_label.geometry().right()
    assert abs(tab.refresh_status_button.geometry().center().y() -
               tab.program_mode_status_label.geometry().center().y()) <= 1
    assert tab.mode_group.height() < tab.height()


def test_program_mode_settings_tab_uses_program_transition_service(monkeypatch):
    settings = _Settings()
    owner = _owner(settings)
    monkeypatch.setattr(
        "screen_selector.selector.application.program_mode_workspace_refresh."
        "refresh_cv_mode_workspaces",
        lambda _panel, *, context: (),
    )
    tab = ProgramModeSettingsTab(settings, active_element_selector=owner)
    emitted = []
    tab.settings_changed.connect(emitted.append)

    try:
        _choose_mode(tab, AppMode.INDUSTRIAL)

        assert settings.writes == [
            (CV_APP_MODE_KEY, AppMode.INDUSTRIAL.value),
            (SELECTOR_APP_MODE_KEY, SelectorMode.INDUSTRIAL.value),
        ]
        assert settings.values[CV_APP_MODE_KEY] == AppMode.INDUSTRIAL.value
        assert settings.values[SELECTOR_APP_MODE_KEY] == SelectorMode.INDUSTRIAL.value
        assert tab.get_settings() == {}
        assert emitted == [{}]
        assert "industrial_core_workflow_not_ready" in (
            tab.program_mode_details_label.text()
        )
        assert "CV: industrial; selector: industrial" in (
            tab.program_mode_details_label.text()
        )
        assert "maturity: foundation" in tab.program_mode_details_label.text()
        assert "workflow_ready: false" in tab.program_mode_details_label.text()
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_program_mode_settings_tab_rolls_back_when_workspace_refresh_fails(
    monkeypatch,
):
    settings = _Settings()
    owner = _owner(settings)
    refresh_calls = []

    def _refresh(_panel, *, context):
        refresh_calls.append(context)
        if settings.values[CV_APP_MODE_KEY] == "general":
            return ()
        return ("broken.refresh",)

    monkeypatch.setattr(
        "screen_selector.selector.application.program_mode_workspace_refresh."
        "refresh_cv_mode_workspaces",
        _refresh,
    )
    criticals = []
    monkeypatch.setattr(
        'ui_common.notifications.critical',
        lambda parent, title, message: criticals.append((title, message)),
    )
    tab = ProgramModeSettingsTab(settings, active_element_selector=owner)
    emitted = []
    tab.settings_changed.connect(emitted.append)

    try:
        _choose_mode(tab, AppMode.UAV)

        assert settings.values[CV_APP_MODE_KEY] == AppMode.GENERAL.value
        assert settings.values[SELECTOR_APP_MODE_KEY] == SelectorMode.GENERAL.value
        assert settings.writes == [
            (CV_APP_MODE_KEY, AppMode.UAV.value),
            (SELECTOR_APP_MODE_KEY, SelectorMode.UAV.value),
            (CV_APP_MODE_KEY, AppMode.GENERAL.value),
            (SELECTOR_APP_MODE_KEY, SelectorMode.GENERAL.value),
        ]
        assert owner.program_mode_transition_service.last_result.ok is False
        assert owner.program_mode_transition_service.last_result.effective_mode == (
            AppMode.GENERAL.value
        )
        assert tab._current_display_mode() == AppMode.GENERAL.value
        assert "program_mode_workspace_refresh_failed" in tab.program_mode_details_label.text()
        assert emitted == []
        assert refresh_calls == [
            "ProgramModeTransitionService",
            "ProgramModeTransitionService",
        ]
        assert len(criticals) == 1
        assert criticals[0][0] == "Ошибка режима программы"
        assert "program_mode_workspace_refresh_failed:broken.refresh" in (
            criticals[0][1]
        )
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_program_mode_settings_tab_shows_rollback_error_on_partial_transition(
    monkeypatch,
):
    settings = _Settings()
    owner = _owner(settings)
    owner.mode_transition_service = _SelectorRollbackFailingService()
    owner.program_mode_transition_service = ProgramModeTransitionService(
        owner=owner,
        settings_manager=settings,
        selector_transition_service=owner.mode_transition_service,
    )
    criticals = []
    monkeypatch.setattr(
        'ui_common.notifications.critical',
        lambda parent, title, message: criticals.append((title, message)),
    )
    tab = ProgramModeSettingsTab(settings, active_element_selector=owner)
    emitted = []
    tab.settings_changed.connect(emitted.append)

    try:
        _choose_mode(tab, AppMode.UAV)

        assert owner.program_mode_transition_service.last_result.status == (
            "partial_failed"
        )
        assert "selector_apply_failed; rollback=selector:selector_rollback" in (
            tab.program_mode_details_label.text()
        )
        assert "CV: general; selector: uav" in (
            tab.program_mode_details_label.text()
        )
        assert tab.tr("rollback: {rollback}").format(
            rollback="selector:selector_rollback_write_rejected"
        ) in tab.program_mode_details_label.text()
        assert len(criticals) == 1
        assert "selector_apply_failed; rollback=selector:selector_rollback" in (
            criticals[0][1]
        )
        assert emitted == []
        assert settings.values[CV_APP_MODE_KEY] == AppMode.GENERAL.value
        assert settings.values[SELECTOR_APP_MODE_KEY] == SelectorMode.GENERAL.value
        assert settings.writes == [
            (CV_APP_MODE_KEY, AppMode.UAV.value),
            (CV_APP_MODE_KEY, AppMode.GENERAL.value),
        ]
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_program_mode_settings_tab_reports_missing_transition_service(caplog):
    tab = ProgramModeSettingsTab(
        _Settings(),
        active_element_selector=SimpleNamespace(),
    )

    try:
        assert all(not button.isEnabled() for button in tab._mode_buttons.values())
        assert all(not button.isChecked() for button in tab._mode_buttons.values())
        assert tab.refresh_status_button.isEnabled()
        assert "ProgramModeTransitionService" in tab.program_mode_details_label.text()
        assert any(record.levelname == "ERROR" and "ProgramModeTransitionService" in record.message
                   for record in caplog.records)
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_program_mode_settings_tab_keeps_deferred_mode_disabled():
    settings = _Settings()
    owner = _owner(settings)
    tab = ProgramModeSettingsTab(settings, active_element_selector=owner)

    try:
        button = tab._mode_buttons[AppMode.GROUND_ROBOTICS.value]
        assert button.isEnabled() is False
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_program_mode_settings_tab_refresh_rebuilds_program_runtime():
    settings = _Settings()
    owner = _owner(settings)
    tab = ProgramModeSettingsTab(settings, active_element_selector=owner)

    try:
        assert tab.program_mode_status_label.text() == tab.tr(
            "Платформа готова: {mode}"
        ).format(mode=tab._program_mode_label_for(AppMode.GENERAL))

        settings.values[CV_APP_MODE_KEY] = AppMode.INDUSTRIAL.value
        tab.refresh_status_button.click()
        _APP.processEvents()

        assert owner.program_mode_transition_service.last_result.ok is False
        assert owner.program_mode_transition_service.last_result.error == (
            "cv_selector_mode_mismatch"
        )
        assert tab.program_mode_status_label.text() == tab.tr(
            "Не удалось применить платформу. Откройте подробности."
        )
        assert "cv_selector_mode_mismatch" in tab.program_mode_details_label.text()
        assert "CV: industrial; selector: general" in (
            tab.program_mode_details_label.text()
        )
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_program_mode_settings_tab_ignores_deferred_selection():
    settings = _Settings()
    owner = _owner(settings)
    tab = ProgramModeSettingsTab(settings, active_element_selector=owner)

    try:
        tab._mode_buttons[AppMode.GROUND_ROBOTICS.value].click()
        _APP.processEvents()

        assert settings.writes == []
        assert tab._current_display_mode() == AppMode.GENERAL.value
        assert owner.program_mode_transition_service.last_result.ok is True
        assert owner.program_mode_transition_service.last_result.status == "ready"
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_program_mode_settings_tab_resolves_active_selector_lazily(monkeypatch, caplog):
    settings = _Settings()
    owner = _owner(settings)
    active = {"owner": None}
    monkeypatch.setattr(
        "screen_selector.selector.application.program_mode_workspace_refresh."
        "refresh_cv_mode_workspaces",
        lambda _panel, *, context: (),
    )
    tab = ProgramModeSettingsTab(
        settings,
        active_element_selector_provider=lambda: active["owner"],
    )

    try:
        assert all(not button.isEnabled() for button in tab._mode_buttons.values())
        active["owner"] = owner
        tab.refresh_status_button.click()
        _APP.processEvents()
        assert tab._mode_buttons[AppMode.GUI_AUTOMATION.value].isEnabled() is True
        _choose_mode(tab, AppMode.GUI_AUTOMATION)
        assert settings.values[CV_APP_MODE_KEY] == AppMode.GUI_AUTOMATION.value
        # Main settings can remain alive after closing its Selector window.
        active["owner"] = None
        tab.refresh_status_button.click()
        _APP.processEvents()
        assert all(not button.isEnabled() for button in tab._mode_buttons.values())
        assert not any(record.levelname == "ERROR" and "ProgramModeTransitionService" in record.message
                       for record in caplog.records)
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_general_settings_does_not_create_a_second_program_mode_owner():
    from pathlib import Path

    source = Path("gui/settings_tab.py").read_text(encoding="utf-8")

    assert "ModeTransitionService(" not in source
    assert "ProgramModeTransitionService(" not in source
    assert "return active_selector if active_selector is not None else self" not in source


def test_program_mode_details_are_explicit_and_preserve_expansion(qtbot):
    settings = _Settings()
    tab = ProgramModeSettingsTab(settings, active_element_selector=_owner(settings))
    qtbot.addWidget(tab)
    tab.show()
    assert tab.program_mode_details_label.isHidden()
    qtbot.mouseClick(tab.program_mode_details_button, Qt.MouseButton.LeftButton)
    assert not tab.program_mode_details_label.isHidden()
    tab.refresh_status_button.click()
    tab.retranslate_ui()
    assert tab.program_mode_details_button.isChecked()
    assert not tab.program_mode_details_label.isHidden()
