from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from settings_core.stores import deep_merge, get_nested, set_nested
from settings_modules.selector_settings_dialog import SelectorSettingsDialog
from settings_modules.settings_registry import build_settings_registry, provider_defaults
from ai_agent.settings_schema import AI_AGENT_USER_DEFAULTS
from ai_agent.settings_tab import AIAgentSettingsTab
from selection_semantics.settings_tab import SemanticSelectionSettingsTab


_APP = QApplication.instance() or QApplication([])


def _flatten_keys(data, prefix=""):
    for key, value in data.items():
        dotted_key = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield from _flatten_keys(value, dotted_key)
        else:
            yield dotted_key


class _FakeSettingsManager:
    def __init__(self):
        self.data = provider_defaults(build_settings_registry())

    def get_setting(self, key, default=None, expected_type=None):
        value = get_nested(self.data, key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        set_nested(self.data, key, value)
        return True

    def update_settings(self, payload):
        deep_merge(self.data, payload)
        return True

    def save_settings(self):
        return True

    def is_dirty(self):
        return False


def test_semantic_settings_tab_emits_selection_semantics_subtree():
    manager = _FakeSettingsManager()
    tab = SemanticSelectionSettingsTab(manager)
    emitted = []
    tab.settings_changed.connect(emitted.append)

    try:
        tab.enabled_checkbox.setChecked(False)
        _APP.processEvents()

        assert emitted
        assert get_nested(emitted[-1], "selection_semantics.enabled") is False
        assert "selection_semantics" in tab.get_settings()
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_semantic_settings_tab_persists_custom_rules_catalog_path():
    manager = _FakeSettingsManager()
    tab = SemanticSelectionSettingsTab(manager)
    emitted = []
    tab.settings_changed.connect(emitted.append)

    try:
        tab.rules_catalog_path_edit.setText("C:/tmp/semantic_rules.json")
        _APP.processEvents()

        assert emitted
        assert (
            get_nested(emitted[-1], "selection_semantics.rules.catalog_path")
            == "C:/tmp/semantic_rules.json"
        )
        assert (
            get_nested(tab.get_settings(), "selection_semantics.rules.catalog_path")
            == "C:/tmp/semantic_rules.json"
        )
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_semantic_settings_tab_keeps_internal_controls_in_collapsed_advanced_group():
    manager = _FakeSettingsManager()
    tab = SemanticSelectionSettingsTab(manager)
    emitted = []
    tab.settings_changed.connect(emitted.append)

    try:
        assert tab.advanced_group.isCheckable()
        assert not tab.advanced_group.isChecked()
        assert tab.advanced_content_widget.isHidden()
        assert tab.rule_confidence_control.parent() is tab.advanced_content_widget
        assert tab.store_last_decision_checkbox.parent() is tab.advanced_content_widget

        tab.advanced_group.setChecked(True)
        _APP.processEvents()

        assert not tab.advanced_content_widget.isHidden()

        tab.confirm_conflict_checkbox.setChecked(False)
        tab.store_last_decision_checkbox.setChecked(False)
        _APP.processEvents()

        assert emitted
        assert (
            get_nested(
                emitted[-1],
                "selection_semantics.require_confirmation_on_conflict",
            )
            is False
        )
        assert (
            get_nested(emitted[-1], "selection_semantics.debug.store_last_decision")
            is False
        )
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_semantic_settings_tab_persists_voice_annotation_policy():
    manager = _FakeSettingsManager()
    tab = SemanticSelectionSettingsTab(manager)
    emitted = []
    tab.settings_changed.connect(emitted.append)

    try:
        index = tab.voice_policy_combo.findData("rules_only")
        tab.voice_policy_combo.setCurrentIndex(index)
        _APP.processEvents()

        assert emitted
        assert (
            get_nested(
                emitted[-1],
                "selection_semantics.voice_annotation_semantic_policy",
            )
            == "rules_only"
        )
        assert (
            get_nested(
                tab.get_settings(),
                "selection_semantics.voice_annotation_semantic_policy",
            )
            == "rules_only"
        )
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_semantic_settings_tab_preview_uses_rule_matcher():
    manager = _FakeSettingsManager()
    tab = SemanticSelectionSettingsTab(manager)

    try:
        tab.test_text_edit.setPlainText("Это область выделения элементов")
        tab._analyze_test_text()

        assert "selection_area" in tab.preview_edit.toPlainText()
        assert "set_element_type" in tab.preview_edit.toPlainText()
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_semantic_settings_tab_renders_visual_context_preview():
    manager = _FakeSettingsManager()
    tab = SemanticSelectionSettingsTab(
        manager,
        visual_context_preview_provider=lambda: {
            "visual_context_ref": "selector-context://element/2",
            "visual_summary": {
                "target": {"kind": "element", "id": "2"},
                "current_element_id": "2",
                "previous_element_id": "1",
                "text": "кнопка сохранить; OCR text",
                "detected_labels": ["button", "save"],
                "bbox_descriptions": [
                    {"kind": "element", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}}
                ],
                "elements": [
                    {
                        "id": "2",
                        "element_type": "button",
                        "ocr_text": "Сохранить",
                        "cv_annotations": [{"labels": ["save-button"]}],
                    }
                ],
                "features": [],
                "edges": [],
            },
            "diagnostics": [],
        },
    )

    try:
        tab._refresh_visual_context_preview()
        preview = tab.visual_context_preview_edit.toPlainText()

        assert "selector-context://element/2" in preview
        assert '"previous_element_id": "1"' in preview
        assert '"bbox_count": 1' in preview
        assert "save-button" in preview
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_semantic_settings_tab_visual_context_preview_reports_missing_provider():
    manager = _FakeSettingsManager()
    tab = SemanticSelectionSettingsTab(manager)

    try:
        tab._refresh_visual_context_preview()
        preview = tab.visual_context_preview_edit.toPlainText()

        assert "selection_semantics.visual_context_preview_unavailable" in preview
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_semantic_settings_tab_llm_button_emits_request():
    manager = _FakeSettingsManager()
    tab = SemanticSelectionSettingsTab(manager)
    requests = []
    tab.llm_settings_requested.connect(lambda: requests.append(True))

    try:
        tab.open_llm_settings_btn.click()
        _APP.processEvents()

        assert requests == [True]
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_ai_agent_settings_tab_emits_agent_subtree():
    manager = _FakeSettingsManager()
    tab = AIAgentSettingsTab(manager)
    emitted = []
    tab.settings_changed.connect(emitted.append)

    try:
        tab.enabled_checkbox.setChecked(True)
        _APP.processEvents()

        assert emitted
        assert get_nested(emitted[-1], "ai_agent.enabled") is True
        assert get_nested(tab.get_settings(), "ai_agent.enabled") is True

        index = tab.activation_mode_combo.findData("button_only")
        tab.activation_mode_combo.setCurrentIndex(index)
        _APP.processEvents()

        assert (
            get_nested(emitted[-1], "ai_agent.activation_mode")
            == "button_only"
        )

        tab.proactive_priority_control.primary_widget().setValue(72)
        _APP.processEvents()

        assert (
            get_nested(emitted[-1], "ai_agent.proactive.min_priority")
            == 72
        )

        tab.proactive_cooldown_control.primary_widget().setValue(45)
        _APP.processEvents()

        assert (
            get_nested(emitted[-1], "ai_agent.proactive.cooldown_seconds")
            == 45
        )

        tab.proactive_snooze_control.primary_widget().setValue(15)
        _APP.processEvents()

        assert (
            get_nested(emitted[-1], "ai_agent.proactive.snooze_minutes")
            == 15
        )

        tab.repeat_escalation_control.primary_widget().setValue(5)
        _APP.processEvents()

        assert (
            get_nested(
                emitted[-1],
                "ai_agent.proactive.repeat_escalation_count",
            )
            == 5
        )

        tab.repeat_boost_control.primary_widget().setValue(25)
        _APP.processEvents()

        assert (
            get_nested(
                emitted[-1],
                "ai_agent.proactive.repeat_priority_boost",
            )
            == 25
        )

        index = tab.workspace_default_view_combo.findData("artifacts")
        tab.workspace_default_view_combo.setCurrentIndex(index)
        _APP.processEvents()

        assert (
            get_nested(emitted[-1], "ai_agent.workspace.default_view")
            == "artifacts"
        )

        tab.action_timeline_checkbox.setChecked(False)
        _APP.processEvents()

        assert (
            get_nested(emitted[-1], "ai_agent.workspace.show_action_timeline")
            is False
        )

        index = tab.llm_role_combos["cv"].findData("canvas")
        tab.llm_role_combos["cv"].setCurrentIndex(index)
        _APP.processEvents()

        assert (
            get_nested(emitted[-1], "ai_agent.llm.competence_roles.cv")
            == "canvas"
        )

        tab.cv_export_previews_checkbox.setChecked(True)
        _APP.processEvents()

        assert (
            get_nested(emitted[-1], "ai_agent.cv.export_include_previews")
            is True
        )

        tab.cv_mode_plan_mutation_checkbox.setChecked(True)
        _APP.processEvents()

        assert (
            get_nested(
                emitted[-1],
                "ai_agent.policy.cv_mode_plan_mutation_enabled",
            )
            is True
        )

        tab.cv_mode_review_checkbox.setChecked(True)
        _APP.processEvents()

        assert (
            get_nested(emitted[-1], "ai_agent.policy.cv_mode_review_enabled")
            is True
        )

        tab.cv_mode_export_checkbox.setChecked(True)
        _APP.processEvents()

        assert (
            get_nested(emitted[-1], "ai_agent.policy.cv_mode_export_enabled")
            is True
        )
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_ai_agent_settings_tab_defaults_to_text_context_and_review_off():
    tab = AIAgentSettingsTab(_FakeSettingsManager())

    try:
        settings = tab.get_settings()

        assert (
            get_nested(settings, "ai_agent.context.default_payload_mode")
            == "text_only"
        )
        assert (
            get_nested(settings, "ai_agent.policy.codegen_review_enabled")
            is False
        )
        assert (
            get_nested(settings, "ai_agent.policy.automation_execution_enabled")
            is False
        )
        assert (
            get_nested(
                settings,
                "ai_agent.policy.cv_mode_plan_mutation_enabled",
            )
            is False
        )
        assert (
            get_nested(settings, "ai_agent.policy.cv_mode_review_enabled")
            is False
        )
        assert (
            get_nested(settings, "ai_agent.policy.cv_mode_export_enabled")
            is False
        )
        assert get_nested(settings, "ai_agent.proactive.min_priority") == 50
        assert get_nested(settings, "ai_agent.proactive.cooldown_seconds") == 30
        assert get_nested(settings, "ai_agent.proactive.snooze_minutes") == 10
        assert (
            get_nested(
                settings,
                "ai_agent.proactive.repeat_escalation_count",
            )
            == 3
        )
        assert (
            get_nested(settings, "ai_agent.proactive.repeat_priority_boost")
            == 15
        )
        assert (
            get_nested(settings, "ai_agent.history.mirror_project_history")
            is True
        )
        assert (
            get_nested(settings, "ai_agent.workspace.default_view")
            == "chat_actions"
        )
        assert (
            get_nested(settings, "ai_agent.workspace.show_action_timeline")
            is True
        )
        assert (
            get_nested(settings, "ai_agent.workspace.show_context_chips")
            is True
        )
        assert (
            get_nested(settings, "ai_agent.workspace.show_cost_usage")
            is True
        )
        assert (
            get_nested(settings, "ai_agent.llm.routing_mode")
            == "shared_agent_competence_roles"
        )
        assert get_nested(settings, "ai_agent.llm.default_role") == "agent"
        assert "voice" not in settings["ai_agent"]["llm"]["competence_roles"]
        assert (
            get_nested(settings, "ai_agent.history.auto_save_turn_docs")
            is True
        )
        assert get_nested(settings, "ai_agent.cv.auto_save_turn_docs") is True
        assert (
            get_nested(settings, "ai_agent.cv.export_include_previews")
            is False
        )
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_ai_agent_settings_tab_covers_all_user_schema_keys():
    tab = AIAgentSettingsTab(_FakeSettingsManager())

    try:
        settings = tab.get_settings()
        missing = {
            key
            for key in _flatten_keys(AI_AGENT_USER_DEFAULTS)
            if get_nested(settings, key, None) is None
        }

        # The access is written by its own switch at once, the surface by the command of a dialogue.
        assert missing == {"ai_agent.connected_agents.enabled", "ai_agent.agent.execution_surface"}
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_selector_settings_dialog_contains_semantics_tab(monkeypatch):
    dialog = SelectorSettingsDialog(settings_manager=_FakeSettingsManager())

    try:
        titles = [
            dialog.tab_widget.tabText(index)
            for index in range(dialog.tab_widget.count())
        ]
        assert titles[0] == "Выделение"
        assert "Режимы" not in titles
        assert "Семантика" in titles
        assert "Агенты" in titles
        dialog.tab_widget.setCurrentIndex(3)
        pages = [dialog.tab_widget.widget(i) for i in range(dialog.tab_widget.count())]
        monkeypatch.setattr(dialog, "tr", lambda text: "translated: " + text)

        QCoreApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))

        assert dialog.windowTitle() == "translated: Настройки разметки"
        assert dialog.tab_widget.tabText(2) == "translated: Агент"
        assert dialog.tab_widget.currentIndex() == 3
        assert pages == [dialog.tab_widget.widget(i) for i in range(dialog.tab_widget.count())]
    finally:
        dialog.deleteLater()
        _APP.processEvents()


def test_selector_settings_dialog_passes_visual_context_preview_provider():
    router = SimpleNamespace(
        current_visual_context_payload=lambda source="": {
            "visual_context_ref": "selector-context://element/7",
            "visual_summary": {
                "target": {"kind": "element", "id": "7"},
                "current_element_id": "7",
                "previous_element_id": "6",
                "elements": [{"id": "7", "element_type": "button"}],
            },
            "diagnostics": [],
        }
    )
    dialog = SelectorSettingsDialog(
        settings_manager=_FakeSettingsManager(),
        active_element_selector=SimpleNamespace(semantic_command_router=router),
    )

    try:
        semantic_tab = next(
            tab
            for tab in dialog.settings_tabs
            if isinstance(tab, SemanticSelectionSettingsTab)
        )
        semantic_tab._refresh_visual_context_preview()

        assert "selector-context://element/7" in (
            semantic_tab.visual_context_preview_edit.toPlainText()
        )
    finally:
        dialog.deleteLater()
        _APP.processEvents()


def test_selector_settings_dialog_visual_context_provider_requires_router_api():
    dialog = SelectorSettingsDialog(
        settings_manager=_FakeSettingsManager(),
        active_element_selector=SimpleNamespace(semantic_command_router=SimpleNamespace()),
    )

    try:
        semantic_tab = next(
            tab
            for tab in dialog.settings_tabs
            if isinstance(tab, SemanticSelectionSettingsTab)
        )
        semantic_tab._refresh_visual_context_preview()

        preview = semantic_tab.visual_context_preview_edit.toPlainText()
        assert "selection_semantics.visual_context_preview_failed" in preview
        assert "semantic command router cannot provide visual context payload" in preview
    finally:
        dialog.deleteLater()
        _APP.processEvents()


def test_main_selector_settings_widget_contains_semantics_tab_and_forwards_llm_request():
    from gui.main_window import SelectorSettingsWidget

    manager = _FakeSettingsManager()
    widget = SelectorSettingsWidget(settings_manager=manager)
    requests = []
    widget.llm_settings_requested.connect(lambda: requests.append(True))

    try:
        titles = [
            widget.tab_widget.tabText(index)
            for index in range(widget.tab_widget.count())
        ]

        assert titles == [
            "Выделение",
            "Семантика",
            "Интерфейс",
            "Файлы и форматы",
        ]
        widget.semantic_tab.open_llm_settings_btn.click()
        _APP.processEvents()
        assert requests == [True]

        widget.semantic_tab.enabled_checkbox.setChecked(False)
        _APP.processEvents()
        assert get_nested(manager.data, "selection_semantics.enabled") is False
    finally:
        widget.deleteLater()
        _APP.processEvents()


def test_main_window_open_llm_settings_selects_llm_page():
    from gui.main_window import MainWindow

    selected = []
    refreshed = []
    statuses = []
    llm_tab = SimpleNamespace(
        refresh_from_external_config=lambda: refreshed.append(True)
    )
    window = SimpleNamespace(
        _page_widgets=["other", llm_tab],
        llm_settings_tab=llm_tab,
        _select_page_index=selected.append,
        status_bar=SimpleNamespace(showMessage=statuses.append),
        tr=lambda text: text,
    )
    window._page_index_for_attr = lambda attr: window._page_widgets.index(
        getattr(window, attr)
    )
    window._page_widget_for_attr = lambda attr: getattr(window, attr)

    MainWindow.open_llm_settings(window)

    assert selected == [1]
    assert refreshed == [True]
    assert statuses == ["Открыты подключения к моделям"]


def test_main_window_open_ai_agent_settings_selects_agent_page():
    from gui.main_window import MainWindow

    selected = []
    statuses = []
    agent_tab = object()
    window = SimpleNamespace(
        _page_widgets=["other", agent_tab],
        agent_settings_tab=agent_tab,
        _select_page_index=selected.append,
        status_bar=SimpleNamespace(showMessage=statuses.append),
        tr=lambda text: text,
    )
    window._page_index_for_attr = lambda attr: window._page_widgets.index(
        getattr(window, attr)
    )

    MainWindow.open_ai_agent_settings(window)

    assert selected == [1]
    assert statuses == ["Открыты настройки агентов"]
