"""Real owner UI composition: plugin navigation, presentation and shutdown."""
from PySide6.QtGui import QAction
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QTabWidget, QVBoxLayout, QWidget

from application_plugins.api import PluginContribution, PluginHandle
from tests.test_capture_opening_frame import capture_factory


def _contribution(monkeypatch):
    seen = {}
    def install(host):
        kind = host.describe()["workspace_kind"]
        port = host.service("ui.workspace")
        seen[kind] = (host, port)
        label = QLabel("Conformance")
        label.setObjectName("ownerConformancePanel")
        host.add_widget(label, slot="workspace.panel")
        host.add_action(QAction("Conformance action", host.parent), slot="workspace.toolbar")
        return PluginHandle()
    spec = PluginContribution("test.owner", "Conformance", install)
    monkeypatch.setattr("application_plugins.catalog.load_contributions",
                        lambda kind: [spec] if kind == "workspace" else [])
    return seen


def _hide_restore(port, identity):
    first = port.catalog()
    original = next(row for row in first["surfaces"] if row["id"] == identity)
    hidden = port.set_surface(identity, expected_revision=first["revision"], visible=False)
    assert next(row for row in hidden["surfaces"] if row["id"] == identity)["visible"] is False
    restored = port.reset_surface(identity, expected_revision=hidden["revision"])
    assert next(row for row in restored["surfaces"] if row["id"] == identity)["visible"] == original["visible"]


def test_real_capture_owner_publishes_source_and_retains_capture_ui(capture_factory, monkeypatch):
    seen = _contribution(monkeypatch)
    capture = capture_factory()
    assert not capture.workspace_plugin_host.errors
    _host, port = seen["capture"]
    source = capture.controller.view.ui_manager.source_panel
    _hide_restore(port, "capture.source")
    assert source.parentWidget().objectName() == "pluginSurface_capture_source"
    capture.cleanup()
    assert capture.workspace_plugin_host._drained


def test_real_learning_owner_keeps_canvas_and_training_geometry(qtbot, tmp_path, monkeypatch):
    from learning_workspace.coordinator import LearningWorkspaceCoordinator
    from tests.test_learning_workspace_gui import _main_window
    seen = _contribution(monkeypatch)
    window = _main_window()
    qtbot.addWidget(window)
    window.resize(1200, 900)
    window.show()
    owner = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    try:
        assert not owner.workspace_plugin_host.errors
        owner.activate(open_canvas_sample=False)
        _hide_restore(seen["learning"][1], "learning.training")
        assert window.centralWidget() is window.canvas_workspace
        assert owner.training_panel.minimumWidth() >= 400
        assert owner.learning_splitter.widget(1).isAncestorOf(owner.training_panel)
    finally:
        owner.shutdown()
    assert owner.workspace_plugin_host._drained


def test_learning_panel_slot_scrolls_to_lower_button_in_small_dock_and_cleans_up(qtbot, tmp_path, monkeypatch):
    from shiboken6 import isValid
    from learning_workspace.coordinator import LearningWorkspaceCoordinator
    from tests.test_learning_workspace_gui import _main_window
    saved, clicks = {}, []

    def install(host):
        panel = QWidget()
        panel.setObjectName("constrainedLearningContribution")
        layout = QVBoxLayout(panel)
        for index in range(10):
            layout.addWidget(QPushButton("Operation " + str(index), panel))
        bottom = QPushButton("Reviewed operation", panel)
        bottom.setObjectName("constrainedLearningBottomAction")
        bottom.clicked.connect(lambda: clicks.append(True))
        layout.addWidget(bottom)
        layout.addWidget(QPlainTextEdit(panel))
        saved.update(panel=panel, bottom=bottom)
        host.add_widget(panel, slot="workspace.panel")
        return PluginHandle()

    spec = PluginContribution("test.constrained", "Constrained panel", install)
    monkeypatch.setattr("application_plugins.catalog.load_contributions",
                        lambda kind: [spec] if kind == "workspace" else [])
    window = _main_window()
    qtbot.addWidget(window)
    window.resize(1200, 800)
    # This is the real Selector shell policy: Capture pages do not force the
    # dock to expand to every inactive page's full content height.
    window.capture_tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
    window.show()
    owner = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    try:
        owner.activate(open_canvas_sample=False)
        window.resizeDocks([window.capture_dock], [210], Qt.Orientation.Vertical)
        scroll = owner.learning_page.findChild(QScrollArea,
            "workspacePluginPanelScroll_constrainedLearningContribution")
        assert scroll is not None and scroll.widget() is saved["panel"]
        tabs = owner.learning_page.findChild(QTabWidget, "learningPluginWorkspaceTabs")
        tabs.setCurrentWidget(scroll)
        # The real nested Capture page ignores its content minimum. A scrollbar
        # viewport rectangle alone can extend below this clipped ancestor.
        owner.learning_page.setFixedHeight(179)
        qtbot.waitUntil(lambda: scroll.verticalScrollBar().maximum() > 0)
        assert owner.learning_page.height() <= 210
        assert 0 < scroll.viewport().height() < saved["panel"].height()
        assert saved["bottom"].height() >= saved["bottom"].minimumSizeHint().height()
        scroll.ensureWidgetVisible(saved["bottom"])
        saved["bottom"].setFocus(Qt.FocusReason.TabFocusReason)
        qtbot.waitUntil(lambda: saved["bottom"].hasFocus())
        button_rect = saved["bottom"].rect().translated(saved["bottom"].mapTo(scroll.viewport(), QPoint()))
        assert scroll.viewport().rect().contains(button_rect)
        assert saved["bottom"].visibleRegion().contains(saved["bottom"].rect())
        qtbot.mouseClick(saved["bottom"], Qt.MouseButton.LeftButton)
        assert clicks == [True]
    finally:
        owner.shutdown()
    qtbot.waitUntil(lambda: not isValid(scroll) and not isValid(saved["panel"]))
    assert not isValid(tabs)
    assert owner.learning_layout.indexOf(owner.learning_splitter) >= 0
    assert owner.workspace_plugin_host._drained


def test_real_agent_owner_publishes_composer_without_submitting(qtbot, tmp_path, monkeypatch):
    from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
    from ai_agent.chat.workspace_store import AgentWorkspaceStore
    from ai_agent.ui.workspace import AgentWorkspaceWindow
    from tests.test_ai_agent_workspace_gui_flow import _FakeWorkspaceActionRuntime, _build_context_snapshot
    seen = _contribution(monkeypatch)
    runtime = _FakeWorkspaceActionRuntime()
    window = AgentWorkspaceWindow(runtime=runtime, context=_build_context_snapshot(),
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="ui_conformance"),
        state_store=AgentWorkspaceStateStore(tmp_path / "state.json"))
    qtbot.addWidget(window)
    assert not window.workspace_plugin_host.errors
    window.views.task_edit.setPlainText("Unsubmitted draft")
    _hide_restore(seen["agent"][1], "agent.composer")
    assert window.views.task_edit.toPlainText() == "Unsubmitted draft"
    assert not runtime.applied_requests
    old_port = seen["agent"][1]
    old_instance = old_port.catalog()["instance_id"]
    window.close()
    assert window.workspace_plugin_host._drained
    window.show()
    assert not window.workspace_plugin_host.closed and not window.workspace_plugin_host.errors
    assert seen["agent"][1].catalog()["instance_id"] != old_instance
    import pytest
    with pytest.raises(RuntimeError, match="inactive"):
        old_port.catalog()
    assert window.views.task_edit.toPlainText() == "Unsubmitted draft"
    window.close()
    assert window.workspace_plugin_host._drained


def test_real_runtime_owner_publishes_panels_and_native_close(qtbot, monkeypatch):
    from tests.test_runtime_workbench_lifecycle import create_window, finish_window
    seen = _contribution(monkeypatch)
    window, controller, gate = create_window(qtbot)
    try:
        assert not window.workspace_plugin_host.errors
        _hide_restore(seen["runtime"][1], "runtime.inspector")
        assert controller.state.session is not None and controller.state.session.session_id
    finally:
        finish_window(window, gate, qtbot)
    assert window.workspace_plugin_host._drained
