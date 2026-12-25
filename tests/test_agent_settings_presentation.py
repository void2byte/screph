"""Settings navigation reveals a real control without changing its owner value."""
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import (
    QCheckBox, QLabel, QListWidget, QMainWindow, QScrollArea, QStackedWidget,
    QStatusBar, QTabWidget, QVBoxLayout, QWidget,
)

from ai_agent.action_registry import AgentActionRegistry
from ai_agent.adapters.settings_presentation import presentation_steps
from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus, AgentContextSnapshot
from ai_agent.ui.action_presentation import AgentActionPresentationController
from gui.agent_settings_bridge import receipt_target
from gui.agent_settings_presentation import can_reveal_control, reveal_control
from gui.main_window import MainWindow
from gui.ui_helpers import CollapsibleSection
from tests.settings_test_double import MutableSettingsTestDouble


class _Settings(MutableSettingsTestDouble):
    def get_setting(self, key, default=None, *, expected_type=None):
        return {"ai_agent.action_display_mode": "full"}.get(key, default)


class _Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.pages = QStackedWidget()
        self.setCentralWidget(self.pages)
        self.nav_list = QListWidget(self)
        self.nav_list.addItems(["Original", "Target"])
        self.nav_list.hide()
        self._page_specs = [{"attr": "original"}, {"attr": "target"}]
        self._page_widgets = [QWidget(), QTabWidget()]
        self._nav_items = [(self.nav_list.item(i), i) for i in range(2)]
        for page in self._page_widgets:
            self.pages.addWidget(page)
        self.tabs = self._page_widgets[1]
        self.tabs.addTab(QWidget(), "First")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        self.section = CollapsibleSection("Section", expanded=False)
        self.control = QCheckBox("Actual preference")
        self.control.setChecked(True)
        self.section.container_layout.addWidget(self.control)
        QVBoxLayout(content).addWidget(self.section)
        scroll.setWidget(content)
        self.tabs.addTab(scroll, "Second")
        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self.navigation_writes = []
        self.nav_list.currentRowChanged.connect(self.navigation_writes.append)
        self.nav_list.currentRowChanged.connect(self.pages.setCurrentIndex)
        self._select_page_index(0)
        self.navigation_writes.clear()
        self.resize(600, 400)

    def _ensure_page_widget(self, index):
        return self._page_widgets[index]

    def _select_page_index(self, index):
        MainWindow._select_page_index(self, index)

    def resolve_agent_setting_target(self, key, result):
        return receipt_target(self, key, result)


def _fixture(qtbot, monkeypatch):
    window = _Window()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    monkeypatch.setattr("gui.agent_setting_bindings.control_target", lambda *_: window.control)
    workspace = QWidget()
    qtbot.addWidget(workspace)
    registry = AgentActionRegistry()
    kind = "settings.set_non_secret_value"
    registry.register(ActionSpec(kind, "settings_dependencies", "Setting", adapter_key="settings_dependencies"))
    adapter = SimpleNamespace(host_main_window=window)
    adapter.presentation_steps = lambda request, result: presentation_steps(adapter, request, result)
    workspace.runtime = SimpleNamespace(settings_manager=_Settings(),
        action_router=SimpleNamespace(registry=registry, adapters={"settings_dependencies": adapter}))
    workspace.context = AgentContextSnapshot(source="settings")
    workspace.store = SimpleNamespace(session_id="settings-test")
    workspace.views = SimpleNamespace(status_label=QLabel("Agent", workspace))
    controller = AgentActionPresentationController(workspace)
    controller.presenter.reduced_motion = True
    request = ActionRequest(kind, {"key": "example.preference"})
    result = ActionResult(ActionStatus.APPLIED, kind, "settings_dependencies",
                          output_payload={"key": "example.preference", "after": True})
    return window, controller, request, result


def test_cursor_reveals_registered_page_tab_section_and_stop_restores(qtbot, monkeypatch):
    window, controller, request, result = _fixture(qtbot, monkeypatch)
    mutations = []
    window.control.toggled.connect(mutations.append)
    calls = []
    assert controller.execute(request, lambda: (calls.append(1), result)[1]) is result
    qtbot.waitUntil(lambda: controller.presenter.cursor is not None
                    and controller.presenter.cursor.target_rect is not None)
    assert window.pages.currentIndex() == 1 and window.tabs.currentIndex() == 1
    assert window.section.is_expanded() and window.control.isVisible()
    assert controller.presenter._current[1].resolve() is window.control
    assert calls == [1] and mutations == [] and window.navigation_writes == []
    controller.cancel()
    assert window.pages.currentIndex() == 0 and window.tabs.currentIndex() == 0
    assert not window.section.is_expanded()
    assert window.control.isChecked() and window.navigation_writes == []


@pytest.mark.parametrize("manual", ["page", "tab"])
def test_manual_navigation_during_cue_is_preserved_even_after_away_and_back(qtbot, monkeypatch, manual):
    window, controller, request, result = _fixture(qtbot, monkeypatch)
    controller.execute(request, lambda: result)
    qtbot.waitUntil(lambda: controller.presenter.active)
    if manual == "page":
        window._select_page_index(0)
        window._select_page_index(1)
    else:
        window.tabs.setCurrentIndex(0)
        window.tabs.setCurrentIndex(1)
    controller.cancel()
    assert window.pages.currentIndex() == 1 and window.tabs.currentIndex() == 1
    assert window.section.is_expanded()


def test_hidden_dependent_provider_stack_uses_receipt_without_switching(qtbot, monkeypatch):
    window, controller, request, result = _fixture(qtbot, monkeypatch)
    stack = QStackedWidget()
    stack.addWidget(QWidget())
    hidden = QWidget()
    QVBoxLayout(hidden).addWidget(window.control)
    stack.addWidget(hidden)
    window.section.container_layout.addWidget(stack)
    assert not can_reveal_control(window, window.control)
    controller.execute(request, lambda: result)
    qtbot.waitUntil(lambda: controller.presenter.cursor is not None
                    and controller.presenter.cursor.target_rect is not None)
    assert controller.presenter._current[1].resolve().objectName() == "agentSettingsReceipt"
    assert stack.currentIndex() == 0 and window.pages.currentIndex() == 0
    assert window.control.isChecked()
    controller.cancel()


def test_stop_from_page_visibility_signal_restores_before_new_cue(qtbot, monkeypatch):
    window, controller, request, result = _fixture(qtbot, monkeypatch)
    window.pages.currentChanged.connect(lambda index: controller.cancel() if index == 1 else None)
    controller.execute(request, lambda: result)
    qtbot.waitUntil(lambda: not controller.active)
    assert window.pages.currentIndex() == 0
    assert window.tabs.currentIndex() == 0 and not window.section.is_expanded()
    assert controller.presenter.cursor is None


def test_hidden_window_finish_restores_visibility_and_is_idempotent(qtbot, monkeypatch):
    window, _controller, _request, _result = _fixture(qtbot, monkeypatch)
    window.hide()
    restore = reveal_control(window, window.control)
    assert callable(restore) and window.isVisible() and window.control.isVisible()
    restore()
    restore()
    assert not window.isVisible() and window.pages.currentIndex() == 0


def test_completed_cue_restores_page_tab_and_section(qtbot, monkeypatch):
    window, controller, request, result = _fixture(qtbot, monkeypatch)
    controller.execute(request, lambda: result)
    qtbot.waitUntil(lambda: controller.presenter.active)
    qtbot.waitUntil(lambda: not controller.active, timeout=6000)
    assert window.pages.currentIndex() == 0 and window.tabs.currentIndex() == 0
    assert not window.section.is_expanded() and window.control.isChecked()
    assert window.navigation_writes == []


def test_successive_settings_controls_do_not_mark_agent_navigation_as_manual(qtbot, monkeypatch):
    window, _controller, _request, _result = _fixture(qtbot, monkeypatch)
    second = QCheckBox("Other preference")
    QVBoxLayout(window._page_widgets[0]).addWidget(second)
    qtbot.waitUntil(second.isVisible)
    first_restore = reveal_control(window, window.control)
    assert callable(first_restore) and window.pages.currentIndex() == 1
    second_restore = reveal_control(window, second)
    assert callable(second_restore) and window.pages.currentIndex() == 0
    second_restore()
    first_restore()
    assert window.pages.currentIndex() == 0 and window.tabs.currentIndex() == 0
    assert not window.section.is_expanded()
    assert window._agent_settings_navigation_restore is None
