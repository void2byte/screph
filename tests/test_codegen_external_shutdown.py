import uuid
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMainWindow, QMenu, QTabWidget, QDockWidget, QVBoxLayout, QTextEdit, QWidget

from ide_interaction.codegen import agent_runtime as runtime
from ide_interaction.codegen.gui import codegen_window as window_module
from ide_interaction.codegen.gui.codegen_widget import CodegenWidget
from ide_interaction.codegen.feedback import integration as feedback_integration


@pytest.fixture
def isolated_feedback_binding(monkeypatch):
    # These tests replace CodegenWidget to isolate shutdown/docking behavior.
    # The feedback binding owns a separate editor-host lifecycle.
    monkeypatch.setattr(feedback_integration, "install_codegen_feedback", lambda _window: None)
    monkeypatch.setattr("ide_interaction.codegen.plugin_host.install_code_plugins", lambda _window: None)


@pytest.mark.parametrize("request_before_start", [True, False])
def test_window_only_accepts_its_own_shutdown_and_does_not_drop_early_request(
    qtbot, monkeypatch, tmp_path, request_before_start, isolated_feedback_binding,
):
    class MinimalCodegenWidget(QWidget):
        def __init__(self, parent, **kwargs):
            super().__init__(parent)

        def _check_llm_status(self):
            pass

        def _restore_ui_state(self):
            pass

        def stop_background_tasks(self, *, done=None):
            if done is not None:
                done()

        def request_close(self, done):
            done(True)

        def has_open_documents(self):
            return False

    monkeypatch.setattr(window_module, "CodegenWidget", MinimalCodegenWidget)
    monkeypatch.setattr(window_module.CodegenWindow, "_init_theme_menu", lambda self: None)
    monkeypatch.setattr(window_module.CodegenWindow, "_maybe_schedule_flow_smoke", lambda self: None)
    instance = runtime.CodegenInstance(
        pid=4242, process_create_time=1000.0, instance_id=uuid.uuid4().hex,
        session_id="session", shutdown_request_path=str(tmp_path / "shutdown.json"),
    )
    path = tmp_path / "shutdown.json"
    initial_target = instance.instance_id if request_before_start else uuid.uuid4().hex
    runtime.write_codegen_shutdown_request_file(path, runtime.build_codegen_shutdown_request(
        target_instance_ids=(initial_target,), reason="update",
    ))
    window = window_module.CodegenWindow(settings_manager=object(), runtime_instance=instance)
    qtbot.addWidget(window)
    window.show()
    if not request_before_start:
        from PySide6.QtWidgets import QApplication
        QApplication.processEvents()
        assert window.isVisible()
        assert not window._closing_for_external_shutdown
        runtime.write_codegen_shutdown_request_file(path, runtime.build_codegen_shutdown_request(
            target_instance_ids=(instance.instance_id,), reason="update",
        ))
        window._shutdown_timer.timeout.emit()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=1500)
    assert window._closing_for_external_shutdown
    assert not window._shutdown_timer.isActive()


def test_window_keeps_tasks_alive_until_document_close_is_approved(qtbot, monkeypatch, isolated_feedback_binding):
    decisions, stopped, open_documents = [], [], [False]
    class MinimalCodegenWidget(QWidget):
        def __init__(self, parent, **kwargs):
            super().__init__(parent)

        def _check_llm_status(self):
            pass

        def _restore_ui_state(self):
            pass

        def request_close(self, done):
            decisions.append(done)

        def has_open_documents(self):
            return open_documents[0]

        def stop_background_tasks(self, *, done=None):
            stopped.append(True)
            if done is not None:
                done()

    monkeypatch.setattr(window_module, "CodegenWidget", MinimalCodegenWidget)
    monkeypatch.setattr(window_module.CodegenWindow, "_init_theme_menu", lambda self: None)
    monkeypatch.setattr(window_module.CodegenWindow, "_maybe_schedule_flow_smoke", lambda self: None)
    window = window_module.CodegenWindow(settings_manager=object())
    qtbot.addWidget(window)
    window.show()
    window._close_for_external_shutdown("test")
    qtbot.waitUntil(lambda: bool(decisions))
    assert window.isVisible() and not stopped
    window.close()
    assert len(decisions) == 1
    decisions[0](False)
    assert window.isVisible() and not window._closing_for_external_shutdown
    window.close()
    assert len(decisions) == 2
    open_documents[0] = True
    decisions[-1](True)
    qtbot.waitUntil(lambda: len(decisions) == 3)
    assert window.isVisible() and not stopped
    open_documents[0] = False
    decisions[-1](True)
    qtbot.waitUntil(lambda: not window.isVisible())
    assert stopped == [True]


def test_window_places_the_single_runtime_console_panel_in_a_bottom_dock(
    qtbot, monkeypatch, isolated_feedback_binding,
):
    class LocalState:
        def __init__(self):
            self.saved = []

        def load_widget_ui_state(self):
            return SimpleNamespace(runtime_console_height=0, runtime_console_visible=True)

        def save_runtime_console_state(self, *, height, visible):
            self.saved.append((height, visible))

    state = LocalState()

    class MinimalCodegenWidget(QWidget):
        def __init__(self, parent, **kwargs):
            super().__init__(parent)
            self.workspace_tools_tabs = QTabWidget(self)
            self.workspace_center_host = QMainWindow(self)
            self.workspace_center_host.setWindowFlags(window_module.Qt.WindowType.Widget)
            self.code_panel = QWidget(self.workspace_center_host)
            self.workspace_center_host.setCentralWidget(self.code_panel)
            QVBoxLayout(self).addWidget(self.workspace_center_host)
            self.workspace_view_menu = QMenu(self)
            self.runtime_console_panel = QWidget(self)
            self.workspace_tools_tabs.addTab(self.runtime_console_panel, "Output")
            layout = QVBoxLayout(self.runtime_console_panel)
            self.runtime_log_text = QTextEdit(self.runtime_console_panel)
            layout.addWidget(self.runtime_log_text)
            self.runtime_dock = None

        def _check_llm_status(self):
            pass

        def _restore_ui_state(self):
            pass

        def _local_state(self):
            return state

        def set_runtime_console_dock(self, dock):
            self.runtime_dock = dock

        def request_close(self, done):
            done(True)

        def has_open_documents(self):
            return False

        def stop_background_tasks(self, *, done=None):
            if done is not None:
                done()

    monkeypatch.setattr(window_module, "CodegenWidget", MinimalCodegenWidget)
    monkeypatch.setattr(window_module.CodegenWindow, "_init_theme_menu", lambda self: None)
    monkeypatch.setattr(window_module.CodegenWindow, "_maybe_schedule_flow_smoke", lambda self: None)
    window = window_module.CodegenWindow(settings_manager=object())
    qtbot.addWidget(window)
    window.show()

    dock = window.runtime_console_dock
    assert window.codegen_widget.workspace_center_host.dockWidgetArea(dock).name == "BottomDockWidgetArea"
    assert dock.widget() is window.codegen_widget.workspace_tools_tabs
    assert window.codegen_widget.runtime_dock is dock
    assert dock.toggleViewAction() is window._runtime_console_toggle
    assert window._runtime_console_toggle.objectName() == "codegenRuntimeConsoleToggle"

    dock.close()
    assert not dock.isVisible()
    window._runtime_console_toggle.trigger()
    assert dock.isVisible()
    assert state.saved
    qtbot.wait(0)
    normal_height = dock.height()
    dock.toggle_maximized()
    qtbot.wait(0)
    window._save_runtime_console_state()
    assert state.saved[-1] == (normal_height, True)
    dock.close()
    assert state.saved[-1] == (normal_height, False)
    window._runtime_console_toggle.trigger()
    window.hide()
    assert state.saved[-1][1] is True


def test_show_execution_reveals_the_runtime_console_dock(qtbot):
    main_window = QMainWindow()
    host = SimpleNamespace(
        _show_workspace_tool=lambda name: None,
        _runtime_console_dock=QDockWidget(),
        runtime_log_text=QTextEdit(),
    )
    host._runtime_console_dock.setWidget(host.runtime_log_text)
    main_window.addDockWidget(
        window_module.Qt.DockWidgetArea.BottomDockWidgetArea,
        host._runtime_console_dock,
    )
    qtbot.addWidget(main_window)
    main_window.show()
    main_window.activateWindow()
    qtbot.waitUntil(main_window.isActiveWindow)
    host._runtime_console_dock.hide()

    CodegenWidget._show_execution_tab(host)

    assert host._runtime_console_dock.isVisible()
    qtbot.waitUntil(host.runtime_log_text.hasFocus)
