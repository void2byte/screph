"""Root hotkeys page integration and stable search routing."""

from types import ModuleType
from unittest.mock import Mock, call

import pytest
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QTabWidget, QWidget

import gui.main_window as window_module
from gui.main_window import MainWindow
from gui.search import PAGE_ATTRS
from gui.search.index import SettingsSearchIndex
from settings_modules.settings_manager import SettingsManager
from gui.shortcut_catalog import shortcut_rows
from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service
from ui_common.shortcut_settings import SHORTCUT_BINDINGS_KEY


class _AccountWidget(QWidget):
    def __init__(self, parent=None, **_kwargs):
        super().__init__(parent)


def test_account_search_opens_the_requested_inner_section(monkeypatch, tmp_path, qtbot):
    window = _window(monkeypatch, tmp_path, qtbot, support_available=True)
    try:
        window._select_search_page(15)
        assert window.pages.currentWidget() is window.account_page
        assert window.account_page.tabs.currentWidget() is window.account_page.updates_widget
        window._select_search_page(16)
        assert window.account_page.tabs.currentWidget() is window.account_page.support_widget
        window._select_search_page(0)
        assert window.account_page.tabs.currentWidget() is window.account_widget
        settings = window._page_widget_for_attr("settings_tab")
        assert settings.updates_widget.controller is window.account_page.updates_controller
    finally:
        window.cleanup()


def test_support_navigation_reuses_account_chat(monkeypatch, tmp_path, qtbot):
    window = _window(monkeypatch, tmp_path, qtbot, support_available=True)
    try:
        support_row = next(
            row for row, (item, _index) in enumerate(window._nav_items)
            if item.data(Qt.ItemDataRole.UserRole) == "support"
        )
        account_row = support_row - 1
        account_index = window._page_index_for_attr("account_page")
        assert window._nav_items[support_row][1] == account_index

        window.nav_list.setCurrentRow(support_row)
        assert window.pages.currentWidget() is window.account_page
        chat = window.account_page.support_widget
        assert chat is not None
        assert window.account_page.tabs.currentWidget() is chat

        window.nav_list.setCurrentRow(account_row)
        assert window.account_page.tabs.currentWidget() is window.account_widget
        assert window.account_page.open_section("support")
        window.nav_list.setCurrentRow(support_row)
        assert window.account_page.tabs.currentWidget() is chat
        assert window.account_page.support_widget is chat

        assert window.account_page.open_section("profile")
        window.nav_list.itemClicked.emit(window.nav_list.item(support_row))
        assert window.account_page.tabs.currentWidget() is chat
    finally:
        window.cleanup()


def _window(
    monkeypatch, tmp_path, qtbot, *, support_available=None, docs_available=None
):
    if support_available is not None:
        binding = ModuleType("account_binding")
        binding.available = support_available
        binding.cls = _AccountWidget
        binding.reason = ""
        monkeypatch.setattr(
            window_module,
            "get_optional_feature_registry",
            lambda: type("Registry", (), {"account_widget": binding})(),
        )
    if docs_available is not None:
        monkeypatch.setattr(window_module, "_DOCS_AVAILABLE", docs_available)
    manager = SettingsManager(str(tmp_path / "settings.json"))
    monkeypatch.setattr(SettingsManager, "_instance", manager)
    window = MainWindow()
    qtbot.addWidget(window)
    return window


@pytest.mark.parametrize(
    "support_available, docs_available",
    [
        (False, False),
        (False, True),
        (True, False),
        (True, True),
    ],
)
def test_navigation_page_order_matches_specs_with_optional_support_and_docs(
    monkeypatch, tmp_path, qtbot, support_available, docs_available
):
    window = _window(
        monkeypatch,
        tmp_path,
        qtbot,
        support_available=support_available,
        docs_available=docs_available,
    )
    navigation_attrs = [
        window._page_specs[page_index]["attr"]
        for _item, page_index in window._nav_items
        if page_index is not None
    ]
    expected = [
        "account_page",
        "settings_tab",
        "hotkeys_settings_tab",
        "runtime_dependencies_tab",
        "tray_app_tab",
    ]
    if support_available:
        expected.insert(1, "account_page")
    expected.extend(
        [
            "llm_settings_tab",
            "cv_settings_tab",
            "training_execution_settings_tab",
            "yolo_models_tab",
            "selector_settings_widget",
            "input_emulation_tab",
            "ide_interaction_tab",
            "ros_settings_tab",
            "voice_recognition_tab",
            "logging_settings_tab",
            "agent_settings_tab",
            "project_storage_tab",
        ]
    )
    if docs_available:
        expected.append("documentation_tab")

    assert navigation_attrs == expected


def test_hotkeys_page_is_lazy_and_search_resolves_stable_page_ids(
    monkeypatch, tmp_path, qtbot
):
    # Placeholder pages exercise navigation, not the separately tested bindings.
    monkeypatch.setattr("gui.agent_setting_bindings.register_page", lambda *_: None)
    window = _window(monkeypatch, tmp_path, qtbot)
    hotkeys_index = window._page_index_for_attr("hotkeys_settings_tab")
    tray_index = window._page_index_for_attr("tray_app_tab")

    assert hotkeys_index == window._page_index_for_attr("settings_tab") + 1
    assert window._page_widget_for_attr("hotkeys_settings_tab", create=False) is None
    assert PAGE_ATTRS[2] == "tray_app_tab"
    assert PAGE_ATTRS[11] == "hotkeys_settings_tab"
    assert PAGE_ATTRS == {
        0: "account_page",
        1: "settings_tab",
        2: "tray_app_tab",
        3: "llm_settings_tab",
        4: "cv_settings_tab",
        5: "yolo_models_tab",
        6: "selector_settings_widget",
        7: "input_emulation_tab",
        8: "ide_interaction_tab",
        9: "voice_recognition_tab",
        10: "logging_settings_tab",
        11: "hotkeys_settings_tab",
        12: "runtime_dependencies_tab",
        13: "training_execution_settings_tab",
        14: "agent_settings_tab",
        15: "account_page",
        16: "account_page",
        17: "agent_settings_tab",
        18: "ros_settings_tab",
    }
    assert all(window._page_index_for_attr(attr) >= 0 for attr in PAGE_ATTRS.values())
    assert any(
        result.entry.page_index == 11
        for result in SettingsSearchIndex().search("горячие")
    )

    tray_page = QWidget()
    created = QWidget()
    window._page_specs[tray_index]["factory"] = lambda: tray_page
    window._page_specs[hotkeys_index]["factory"] = lambda: created
    window._select_search_page(2)
    assert window.pages.currentIndex() == tray_index
    window._select_search_page(11)

    assert window._page_widget_for_attr("hotkeys_settings_tab", create=False) is created
    assert window.pages.currentIndex() == hotkeys_index
    assert window.pages.currentIndex() != tray_index
    assert any(
        item.text() == window.tr("Горячие клавиши")
        for item, page_index in window._nav_items
        if page_index == hotkeys_index
    )


@pytest.mark.parametrize(
    ("query", "page_attr"),
    [
        ("Подключения к моделям", "llm_settings_tab"),
        ("Настройки разметки", "selector_settings_widget"),
        ("Код и IDE", "ide_interaction_tab"),
        ("Компоненты и среды", "runtime_dependencies_tab"),
        ("Настройки обучения", "training_execution_settings_tab"),
        ("Агенты", "agent_settings_tab"),
        ("Подключённые агенты", "agent_settings_tab"),
        ("Навыки агентов", "agent_settings_tab"),
    ],
)
def test_named_page_search_opens_its_lazy_page(
    monkeypatch, tmp_path, qtbot, query, page_attr
):
    monkeypatch.setattr("gui.agent_setting_bindings.register_page", lambda *_: None)
    window = _window(monkeypatch, tmp_path, qtbot)
    page_index = window._page_index_for_attr(page_attr)
    class SettingsPage(QWidget):
        llm_settings_requested = Signal()
        settings_committed = Signal(dict)

    created = SettingsPage()
    window._page_specs[page_index]["factory"] = lambda: created
    result = next(
        result for result in SettingsSearchIndex().search(query)
        if PAGE_ATTRS[result.entry.page_index] == page_attr
    )

    window._select_search_page(result.entry.page_index)

    assert window.pages.currentWidget() is created
    assert window._page_widget_for_attr(page_attr, create=False) is created


def test_hotkeys_factory_uses_catalog_service_contract(monkeypatch, tmp_path, qtbot):
    window = _window(monkeypatch, tmp_path, qtbot)
    service = object()
    rows_provider = Mock(return_value=())
    labels_provider = Mock(return_value={})
    get_service = Mock(return_value=service)
    import gui.shortcut_catalog as gui_catalog
    from screen_selector.selector.ui.tools import shortcut_catalog as selector_catalog

    monkeypatch.setattr(selector_catalog, "get_shortcut_service", get_service)
    monkeypatch.setattr(gui_catalog, "shortcut_rows", rows_provider)
    monkeypatch.setattr(gui_catalog, "reserved_labels", labels_provider)

    import gui.hotkeys_settings_tab as hotkeys_module

    tab = QWidget()
    constructor = Mock(return_value=tab)
    monkeypatch.setattr(hotkeys_module, "HotkeysSettingsTab", constructor)

    assert window._create_hotkeys_settings_tab() is tab
    get_service.assert_called_once_with(window.settings_manager)
    constructor.assert_called_once_with(
        window.settings_manager,
        service,
        rows_provider,
        reserved_labels=labels_provider,
        global_controller=None,
    )


def test_tray_runtime_attaches_lazily_and_routes_to_single_global_editor(monkeypatch, tmp_path, qtbot):
    class GlobalState(QObject):
        changed = Signal()

        def snapshot(self):
            return {"pending": False, "error": "", "status": "ready", "backend_status": "ready"}

    class TrayRuntime(QObject):
        state_changed = Signal()
        preferences_changed = Signal()

        def __init__(self):
            super().__init__()
            self.shortcut_controller = GlobalState(self)

        def settings_snapshot(self):
            return {"tray_available": True, "hotkey_state": "ready"}

        def login_startup_status(self):
            return {"available": False}

    window = _window(monkeypatch, tmp_path, qtbot, support_available=False, docs_available=False)
    runtime = TrayRuntime()
    try:
        window.attach_tray_runtime(runtime)
        assert window._page_widget_for_attr("tray_app_tab", create=False) is None
        assert window._page_widget_for_attr("hotkeys_settings_tab", create=False) is None
        window.open_tray_settings()
        tray_page = window._page_widget_for_attr("tray_app_tab", create=False)
        assert tray_page._runtime is runtime
        assert not any(key.startswith("shortcuts.") for key in tray_page.setting_controls)
        window.open_hotkeys_settings(global_only=True)
        page = window._page_widget_for_attr("hotkeys_settings_tab", create=False)
        assert page._global_controller is runtime.shortcut_controller
        assert page.editor.scope_filter.currentData() == "global"
        assert window.pages.currentWidget() is page
        window.attach_tray_runtime(None)
        assert tray_page._runtime is None
        assert page._global_controller is None
        monkeypatch.setattr("gui.agent_setting_bindings.register_page", lambda *_: None)
        selector_settings = QWidget()
        selector_settings.tab_widget = QTabWidget(selector_settings)
        selector_settings.selection_tab = QWidget()
        selector_settings.files_tab = QWidget()
        selector_settings.tab_widget.addTab(selector_settings.selection_tab, "Selection")
        selector_settings.tab_widget.addTab(selector_settings.files_tab, "Files")
        selector_index = window._page_index_for_attr("selector_settings_widget")
        window._page_specs[selector_index]["factory"] = lambda: selector_settings
        window.open_related_settings("files")
        assert selector_settings.tab_widget.currentWidget() is selector_settings.files_tab
        window.open_related_settings("annotation")
        assert selector_settings.tab_widget.currentWidget() is selector_settings.selection_tab
        assert window._page_widget_for_attr("cv_settings_tab", create=False) is None
    finally:
        window.cleanup()


def test_save_config_commits_created_hotkeys_page(monkeypatch, tmp_path, qtbot):
    monkeypatch.setattr("gui.agent_setting_bindings.register_page", lambda *_: None)
    window = _window(monkeypatch, tmp_path, qtbot)
    hotkeys_index = window._page_index_for_attr("hotkeys_settings_tab")
    page = QWidget()
    page.get_config = Mock(return_value={})
    window._page_specs[hotkeys_index]["factory"] = lambda: page
    window.open_hotkeys_settings()

    assert window.save_config() is True
    page.get_config.assert_called_once_with()


def test_real_hotkeys_page_catalog_and_clear_persist_without_implicit_apply(
    monkeypatch, tmp_path, qtbot
):
    window = _window(monkeypatch, tmp_path, qtbot)
    window.open_hotkeys_settings()
    page = window._page_widget_for_attr("hotkeys_settings_tab", create=False)
    service = get_shortcut_service(window.settings_manager)
    rows = shortcut_rows()

    assert page.shortcut_service is service
    global_ids = {"tray.screenshot", "tray.record", "tray.pause", "tray.stop",
                  "tray.open_workspace", "tray.settings"}
    assert {row.action_id for row in rows if row.scope == "global"} == global_ids
    assert len({row.action_id for row in rows}) == len(rows)
    assert sum(row.action_id.startswith("canvas.intent.") for row in rows) == 9
    assert (
        sum(
            row.action_id.startswith("canvas.tool.")
            and row.action_id != "canvas.tool.previous"
            for row in rows
        )
        == 6
    )
    assert sum(row.action_id.startswith("canvas.shape.") for row in rows) == 5
    assert {
        row.action_id
        for row in rows
        if row.action_id in {"canvas.palette.open", "canvas.tool.previous", "canvas.agent.voice_task"}
    } == {"canvas.palette.open", "canvas.tool.previous", "canvas.agent.voice_task"}
    assert (
        sum(
            row.action_id.startswith("selector.")
            or row.action_id.startswith("project.")
            for row in rows
        )
        == 9
    )

    action_id = "canvas.intent.element"
    page.editor.tree.setCurrentItem(page.editor._items[action_id])
    page.editor.key_edit.setKeySequence(QKeySequence("Ctrl+Alt+9"))
    assert service.sequence(action_id) == "Alt+1"
    window.hide()
    assert service.sequence(action_id) == "Alt+1"
    window.show()
    qtbot.mouseClick(page.editor.apply_button, Qt.MouseButton.LeftButton)
    assert service.sequence(action_id) == "Ctrl+Alt+9"
    assert (
        window.settings_manager.get_setting(SHORTCUT_BINDINGS_KEY)[action_id]
        == "Ctrl+Alt+9"
    )

    qtbot.mouseClick(page.editor.clear_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(page.editor.apply_button, Qt.MouseButton.LeftButton)
    assert service.sequence(action_id) == ""
    assert window.settings_manager.get_setting(SHORTCUT_BINDINGS_KEY)[action_id] == ""

    reopened_manager = SettingsManager(str(tmp_path / "settings.json"))
    assert get_shortcut_service(reopened_manager).sequence(action_id) == ""

    assert service.apply(service.defaults) == (True, ())
    assert window.settings_manager.get_setting(SHORTCUT_BINDINGS_KEY) == {}
    assert (
        get_shortcut_service(SettingsManager(str(tmp_path / "settings.json"))).sequence(
            action_id
        )
        == "Alt+1"
    )


def test_agent_skills_search_opens_nested_top_tab_without_an_extra_navigation_row(
    monkeypatch, tmp_path, qtbot
):
    monkeypatch.setenv("SCREPH_CHATGPT_ACCOUNT_HOME", str(tmp_path / "profile"))
    window = _window(monkeypatch, tmp_path, qtbot)
    writes = Mock(wraps=window.settings_manager.set_setting)
    updates = Mock(wraps=window.settings_manager.update_settings)
    monkeypatch.setattr(window.settings_manager, "set_setting", writes)
    monkeypatch.setattr(window.settings_manager, "update_settings", updates)
    try:
        window._select_search_page(17)
        agent = window.agent_settings_tab
        assert window.pages.currentWidget() is agent
        assert agent.tabs.currentWidget() is agent.skills_tab
        assert agent.tabs.objectName() == "agentSettingsTabs"
        assert agent.skills_tab.settings_manager is window.settings_manager
        assert agent.settings_manager is window.settings_manager
        assert agent.tabs.count() == 2
        assert agent.tabs.tabPosition() == agent.tabs.TabPosition.North
        assert "agent_skills_settings_tab" not in {spec["attr"] for spec in window._page_specs}
        assert not hasattr(window, "agent_skills_settings_tab")
        assert not any(item.text() == window.tr("Навыки агентов") for item, _ in window._nav_items)
        assert writes.call_args_list == [call("ui.last_settings_page", window._page_index_for_attr("agent_settings_tab"))]
        updates.assert_not_called()

        window._select_search_page(14)
        assert agent.tabs.currentWidget() is agent.settings_page
        from dataclasses import replace
        from ai_agent import AIAgentRuntime, ActionRequest

        window.settings_manager.set_setting("ai_agent.enabled", True)
        runtime = AIAgentRuntime(settings_manager=window.settings_manager)
        runtime.attach("settings_main_window", window)
        request = ActionRequest(kind="settings.open_page", input_payload={"query": "Навыки агентов"})
        preview = runtime.preview_action(request)
        assert preview.status.value == "preview"
        result = runtime.apply_action(replace(request, preview_token=preview.preview_token))
        assert result.status.value == "applied"
        assert agent.tabs.currentWidget() is agent.skills_tab
        window._select_search_page(14)
        window.show()
        qtbot.mouseClick(agent.tabs.tabBar(), Qt.MouseButton.LeftButton,
                         pos=agent.tabs.tabBar().tabRect(agent.tabs.indexOf(agent.skills_tab)).center())
        assert agent.tabs.currentWidget() is agent.skills_tab
        writes.reset_mock()
        changed = Mock()
        agent.settings_changed.connect(changed)
        combo = agent.skills_tab.policy_editor.combos["agent_policy"]
        combo.setCurrentIndex(combo.findData("specialized"))
        assert window.settings_manager.get_setting("agent_skills.agent_policy") == "specialized"
        assert writes.call_count == 1
        updates.assert_not_called()
        changed.assert_not_called()
        agent.changeEvent(QEvent(QEvent.Type.LanguageChange))
        assert agent.tabs.currentWidget() is agent.skills_tab
        assert agent.tabs.tabText(1) == agent.tr("Навыки")
        assert writes.call_count == 1
        stop = Mock(wraps=agent.skills_tab.cleanup)
        monkeypatch.setattr(agent.skills_tab, "cleanup", stop)
        window.cleanup()
        stop.assert_called_once_with()
        assert agent.skills_tab.browser._closed
        assert not agent.skills_tab.browser._jobs
    finally:
        window.cleanup()
