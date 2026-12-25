from __future__ import annotations

import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QTranslator, Qt
from PySide6.QtWidgets import QComboBox, QVBoxLayout, QWidget

from screen_selector.cv.code_export.panel_ui import CVDeliveryBar, CVCodeInspector
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from screen_selector.selector.application.cv_delivery_state import CVDeliveryState
from tests.test_cv_code_export import _image

pytestmark = pytest.mark.usefixtures("qt_application")


class PreviewPanel(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.mw = owner
        self.execution_context = SimpleNamespace(method_catalog_mode="general")
        self.mode_box = QComboBox(self)
        self.mode_box.addItem("single_method")
        self.mode_box.setItemData(0, "single_method", MODE_KEY_ROLE)
        self.single_method_box = QComboBox(self)
        self.single_method_box.addItem("Edges")
        self.single_method_box.setItemData(0, "Edges", MODE_KEY_ROLE)
        self.method_params_editor = SimpleNamespace(get_params=lambda: {"threshold1": 32, "threshold2": 105})
        self.context_ports = SimpleNamespace(input=SimpleNamespace(capture_selected_roi=lambda _panel:
            CVPanelInputSnapshot(_image(), (0, 0, 64, 48), "canvas:test", 2, 1)))
        self.dialogs = []
        self.connections = []
        QVBoxLayout(self)

    def bind_external_signal(self, signal, slot):
        signal.connect(slot)
        self.connections.append((signal, slot))

    def register_owned_dialog(self, dialog):
        self.dialogs.append(dialog)


def test_shared_panel_switch_and_real_source_inspector_button_with_explicit_verification(qtbot, tmp_path, monkeypatch):
    import utils.app_paths
    import ide_interaction.codegen.workspace_entry as workspace_entry
    monkeypatch.setattr(utils.app_paths, "get_runtime_data_dir", lambda: tmp_path)
    dirty, saves = [], []
    owner = SimpleNamespace(data_manager=SimpleNamespace(cv_delivery_state=CVDeliveryState(), trigger_auto_save=lambda: saves.append(True)),
                            settings_manager=None, mark_dirty=lambda: dirty.append(True))
    panels = [PreviewPanel(owner), PreviewPanel(owner)]
    bars = []
    for panel in panels:
        qtbot.addWidget(panel)
        bar = CVDeliveryBar(panel, owner)
        panel.layout().addWidget(bar)
        panel.show()
        bars.append(bar)
    qtbot.mouseClick(bars[0].code, Qt.MouseButton.LeftButton)
    assert owner.data_manager.cv_delivery_state.profile.mode == "code" and bars[1].code.isChecked()
    assert len(dirty) == len(saves) == 1
    owner.data_manager.cv_delivery_state.restore({"schema_version": "screph.cv_delivery_profile.v1", "mode": "parameters", "revision": 2})
    assert bars[0].parameters.isChecked() and len(dirty) == len(saves) == 1
    qtbot.mouseClick(bars[0].code, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(bars[1].parameters, Qt.MouseButton.LeftButton)
    assert bars[0].parameters.isChecked()
    qtbot.mouseClick(bars[0].open_button, Qt.MouseButton.LeftButton)
    dialog = panels[0].dialogs[-1]
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.bundle is not None and not dialog._jobs.is_running, timeout=15000)
    assert dialog.bundle.ready and dialog.source.isReadOnly() and "def run(image)" in dialog.source.toPlainText()
    assert dialog.report is None and owner.data_manager.cv_delivery_state.profile.mode == "parameters"
    opened = []
    monkeypatch.setattr(workspace_entry, "open_codegen_workspace_file", lambda *args, **kwargs: opened.append(args))
    qtbot.mouseClick(dialog.open_editor, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(opened), timeout=10000)
    assert opened[0][1].endswith("pipeline.py") and dialog.report is None
    dialog.python_path.setText(sys.executable)
    qtbot.mouseClick(dialog.verify_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.report is not None, timeout=20000)
    assert dialog.report["status"] == "passed" and dialog.report["candidate_origin"] == "generated_snapshot"
    assert dialog.file_list.findItems("verification-report.json", Qt.MatchFlag.MatchExactly)
    translator = QTranslator()
    assert translator.load(str(Path(__file__).resolve().parents[1] / "i18n/en_US_auto.qm"))
    app = QCoreApplication.instance()
    app.installTranslator(translator)
    try:
        qtbot.waitUntil(lambda: bars[0].open_button.text() == "Open code")
        assert dialog.verify_button.text() == "Verify equivalence"
        assert bars[0].parameters.isChecked() and owner.data_manager.cv_delivery_state.profile.mode == "parameters"
    finally:
        app.removeTranslator(translator)
    dialog.close()


def test_inspector_close_cancels_existing_verification_service_and_worker(qtbot, tmp_path, monkeypatch):
    import utils.app_paths
    import screen_selector.cv.code_export.panel_ui as ui
    from screen_selector.cv.code_export.panel_capture import capture_panel_preview
    monkeypatch.setattr(utils.app_paths, "get_runtime_data_dir", lambda: tmp_path)
    panel = PreviewPanel(SimpleNamespace(settings_manager=None))
    qtbot.addWidget(panel)
    dialog = CVCodeInspector(capture_panel_preview(panel), parent=panel)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.bundle is not None and not dialog._jobs.is_running, timeout=15000)
    started, cancelled, ended = threading.Event(), threading.Event(), threading.Event()
    class ControlledService:
        def run(self):
            started.set()
            assert cancelled.wait(5)
            ended.set()
            return {"status": "cancelled"}
        def cancel(self):
            cancelled.set()
    monkeypatch.setattr(ui, "create_verification", lambda *args, **kwargs: ControlledService())
    dialog.python_path.setText(sys.executable)
    qtbot.mouseClick(dialog.verify_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(started.is_set, timeout=10000)
    dialog.close()
    assert cancelled.is_set() and ended.is_set()


def test_public_codegen_workspace_opens_existing_window_without_standalone_event_loop(qtbot, tmp_path, monkeypatch):
    from ide_interaction.codegen import workspace_entry
    import ide_interaction.codegen.gui.codegen_window as window_module
    opened = []
    class Window(QWidget):
        def __init__(self, **kwargs):
            assert kwargs["workspace_only"] is True
            assert kwargs["output_dir"] == tmp_path.resolve()
            super().__init__()
            qtbot.addWidget(self)
            self.codegen_widget = SimpleNamespace(_open_code_path=lambda p: opened.append(p))
    monkeypatch.setattr(window_module, "CodegenWindow", Window)
    path = tmp_path / "method.py"
    path.write_text("value = 1")
    first = workspace_entry.open_codegen_workspace_file(tmp_path, path)
    second = workspace_entry.open_codegen_workspace_file(tmp_path, path)
    assert first is second and opened == [path, path]
    first.close()
