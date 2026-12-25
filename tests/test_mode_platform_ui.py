from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QVBoxLayout, QWidget

from mode_plugins.platforms import resolve_platform
from mode_plugins.platform_ui import PlatformPanel
from mode_plugins.project_target import describe_target


class Port:
    def __init__(self):
        self.selection = {"platform_id": "linuxcnc", "custom_name": "", "custom_instructions": ""}
        self.calls = []
        self.identity = "project-a"
    def location(self): return "industrial", "cnc_planar"
    def project_identity(self): return self.identity
    def current(self): return deepcopy(self.selection)
    def select(self, value):
        from mode_plugins.platforms import normalize_selection
        describe_target(*self.location(), value)
        self.selection = normalize_selection(value)
        self.calls.append("select")
    def prepare(self): self.calls.append("prepare"); return True
    def open_code(self): self.calls.append("code"); return True


def test_custom_draft_survives_passive_refresh_and_requires_explicit_save(qtbot):
    parent = QWidget(); qtbot.addWidget(parent)
    port = Port()
    panel = PlatformPanel(SimpleNamespace(parent=parent, service=lambda name: port), *port.location())
    panel.refresh()
    assert port.calls == []
    panel.combo.setCurrentIndex(panel.combo.findData("custom"))
    panel.name.setText("My controller")
    panel.instructions.setPlainText("v4; JSON protocol")
    panel.refresh()
    assert panel.combo.currentData() == "custom"
    assert panel.instructions.toPlainText() == "v4; JSON protocol"
    assert not panel.prepare.isEnabled()
    assert panel.summary.text() == "Подготовка интеграции по требованиям пользователя."
    panel._run("prepare")
    assert not port.calls
    panel._save_custom()
    assert panel.prepare.isEnabled()
    assert port.selection["custom_instructions"] == "v4; JSON protocol"
    panel._run("prepare")
    assert port.calls == ["select", "prepare"]
    panel.instructions.setPlainText("v5")
    assert not panel.code.isEnabled()


def test_removed_platform_has_explicit_recovery_and_never_autoselects(qtbot):
    parent = QWidget(); qtbot.addWidget(parent)
    port = Port()
    port.selection["platform_id"] = "removed"
    panel = PlatformPanel(SimpleNamespace(parent=parent, service=lambda name: port), *port.location())
    panel.refresh()
    assert panel.combo.currentData() == "removed"
    assert not panel.prepare.isEnabled() and not port.calls
    panel.combo.setCurrentIndex(panel.combo.findData("ncstudio"))
    assert port.selection["platform_id"] == "ncstudio"
    assert panel.prepare.isEnabled()


def test_open_other_project_discards_custom_form_from_previous_project(qtbot):
    parent = QWidget(); qtbot.addWidget(parent)
    port = Port()
    panel = PlatformPanel(SimpleNamespace(parent=parent, service=lambda name: port), *port.location())
    panel.refresh()
    panel.combo.setCurrentIndex(panel.combo.findData("custom"))
    panel.name.setText("Project A robot")
    panel.instructions.setPlainText("Private draft A")
    port.identity = "project-b"
    port.selection["platform_id"] = "ncstudio"
    panel._save_custom()  # A stale click cannot write the draft into the new project.
    assert not port.calls
    assert panel.combo.currentData() == "ncstudio"
    assert panel.name.text() == "" and panel.instructions.toPlainText() == ""
    assert panel.prepare.isEnabled()


def test_plugin_default_platforms_and_custom_have_coherent_consumers():
    for mode, context, expected in (
        ("general", "default", "screph_cv"), ("gui_automation", "default", "screph_automate"),
        ("industrial", "default", "ros2"), ("industrial", "cnc_planar", "linuxcnc"),
        ("industrial", "welding", "ros2"), ("uav", "default", "ros2"),
        ("ground_robotics", "default", "ros2"),
    ):
        assert resolve_platform(mode, context).id == expected
        assert resolve_platform(mode, context, {"platform_id": "custom", "custom_name": "My target"}).project_consumer == "internal"
    from mode_plugins.catalog import get_registry
    assert not get_registry().mode("ground_robotics").selectable


def test_save_dialog_shows_managed_target_without_second_conflicting_selector(qtbot):
    from screen_selector.selector.ui.dialogs.save_settings_dialog import SaveSettingsDialog
    dialog = SaveSettingsDialog(program_mode="industrial", managed_target_title="LinuxCNC")
    qtbot.addWidget(dialog)
    assert not dialog.target_combo.isEnabled()
    assert "LinuxCNC" in dialog.managed_target_label.text()
    dialog.retranslate_ui()
    assert not dialog.target_combo.isEnabled()


def test_locale_change_translates_custom_draft_without_saving_or_discarding_it(qtbot, qapp):
    from pathlib import Path
    from PySide6.QtCore import QTranslator

    parent = QWidget(); qtbot.addWidget(parent)
    port = Port()
    panel = PlatformPanel(SimpleNamespace(parent=parent, service=lambda name: port), *port.location())
    parent.show()
    panel.refresh()
    panel.combo.setCurrentIndex(panel.combo.findData("custom"))
    panel.name.setText("My robot")
    panel.instructions.setPlainText("controller v7; source_image_px")
    panel.show_configuration()
    before = deepcopy(port.selection)
    for locale, title, option, status in (
        ("en_US", "Target platform", "Custom platform…", "Save the changed requirements before preparing the result."),
        ("zh_CN", "目标平台", "自定义平台…", "准备结果前，请先保存修改后的要求。"),
    ):
        translator = QTranslator()
        assert translator.load(str(Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm"))
        assert qapp.installTranslator(translator)
        try:
            qapp.processEvents()
            assert panel.configuration_window.windowTitle() == title
            assert panel.configuration_window.isVisible()
            assert panel.combo.currentText() == option
            assert panel.status.text() == status
            assert panel.name.text() == "My robot"
            assert panel.instructions.toPlainText() == "controller v7; source_image_px"
            assert panel.combo.currentData() == "custom"
            assert not panel.prepare.isEnabled() and not panel.code.isEnabled()
            assert port.selection == before and not port.calls
        finally:
            qapp.removeTranslator(translator)
            qapp.processEvents()


def test_configuration_uses_one_modeless_window_and_keeps_closed_draft(qtbot):
    parent = QWidget(); qtbot.addWidget(parent)
    layout = QVBoxLayout(parent)
    port = Port()
    panel = PlatformPanel(SimpleNamespace(parent=parent, service=lambda name: port), *port.location())
    layout.addWidget(panel)
    parent.show()
    panel.refresh()
    assert panel.current_target.text() == "Цель: LinuxCNC"
    assert panel.layout().count() == 2
    assert not panel.configuration_window.isVisible()
    qtbot.mouseClick(panel.configure, Qt.MouseButton.LeftButton)
    window = panel.configuration_window
    assert window.isVisible() and not window.isModal()
    assert window.parentWidget() is panel
    for control in (panel.combo, panel.summary, panel.custom, panel.steps,
                    panel.prepare, panel.code, panel.status):
        assert window.isAncestorOf(control)
    qtbot.mouseClick(panel.configure, Qt.MouseButton.LeftButton)
    assert panel.configuration_window is window
    assert len(panel.findChildren(QDialog)) == 1
    panel.combo.setCurrentIndex(panel.combo.findData("custom"))
    qtbot.keyClicks(panel.name, "My controller")
    panel.instructions.setPlainText("v4; JSON protocol")
    qtbot.mouseClick(panel.close_buttons.button(QDialogButtonBox.StandardButton.Close), Qt.MouseButton.LeftButton)
    assert not window.isVisible() and not port.calls
    panel.refresh()
    qtbot.mouseClick(panel.configure, Qt.MouseButton.LeftButton)
    assert window.isVisible()
    assert panel.combo.currentData() == "custom"
    assert panel.name.text() == "My controller"
    assert panel.instructions.toPlainText() == "v4; JSON protocol"
    assert not panel.prepare.isEnabled()
    qtbot.mouseClick(panel.apply, Qt.MouseButton.LeftButton)
    assert panel.current_target.text() == "Цель: My controller"
    qtbot.mouseClick(panel.prepare, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(panel.code, Qt.MouseButton.LeftButton)
    assert port.calls == ["select", "prepare", "code"]


def test_hidden_contribution_closes_window_and_parent_deletion_owns_it(qtbot, qapp):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid

    parent = QWidget(); qtbot.addWidget(parent)
    container = QWidget(parent)
    QVBoxLayout(parent).addWidget(container)
    port = Port()
    panel = PlatformPanel(SimpleNamespace(parent=parent, service=lambda name: port), *port.location())
    QVBoxLayout(container).addWidget(panel)
    parent.show()
    panel.refresh()
    qtbot.mouseClick(panel.configure, Qt.MouseButton.LeftButton)
    window = panel.configuration_window
    assert window.isVisible()
    # This is the actual host switch path: no refresh of inactive mounts.
    container.hide()
    assert not window.isVisible()
    container.show()
    assert not window.isVisible()
    qtbot.mouseClick(panel.configure, Qt.MouseButton.LeftButton)
    assert window.isVisible()
    panel.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    assert not isValid(window)


def test_plugin_handle_shutdown_closes_window_before_owned_workspace(qtbot):
    from mode_plugins.api import PluginHandle
    from mode_plugins.platform_ui import with_platform_controls

    parent = QWidget(); qtbot.addWidget(parent)
    layout = QVBoxLayout(parent)
    port = Port()
    panels, lifecycles, calls = [], [], []
    def add_widget(widget, *, slot):
        assert slot == "cv.header"
        panels.append(widget)
        layout.addWidget(widget)
    host = SimpleNamespace(parent=parent, service=lambda name: port, add_widget=add_widget,
                           own_lifecycle=lifecycles.append)
    def shutdown():
        assert not panels[0].configuration_window.isVisible()
        calls.append("shutdown")
    handle = with_platform_controls(host, PluginHandle(shutdown=shutdown), *port.location())
    assert lifecycles[-1] is handle
    parent.show()
    handle.refresh()
    qtbot.mouseClick(panels[0].configure, Qt.MouseButton.LeftButton)
    assert panels[0].configuration_window.isVisible()
    handle.shutdown()
    assert calls == ["shutdown"]
    panels[0].show_configuration()
    assert not panels[0].configuration_window.isVisible()


def test_compact_controls_retranslate_without_recreating_window(qtbot, qapp):
    from PySide6.QtCore import QTranslator

    class Translator(QTranslator):
        def isEmpty(self): return False
        def translate(self, context, source, disambiguation=None, n=-1):
            return {
                ("PlatformPanel", "Настроить"): "Configure",
                ("PlatformPanel", "Настроить целевую платформу"): "Configure target platform",
                ("PlatformPanel", "Цель: {name}"): "Target: {name}",
                ("PlatformPanel", "Закрыть"): "Close",
            }.get((context, source), source)

    parent = QWidget(); qtbot.addWidget(parent)
    port = Port()
    panel = PlatformPanel(SimpleNamespace(parent=parent, service=lambda name: port), *port.location())
    QVBoxLayout(parent).addWidget(panel)
    parent.show()
    panel.show_configuration()
    window = panel.configuration_window
    translator = Translator()
    assert qapp.installTranslator(translator)
    try:
        qapp.processEvents()
        assert panel.configure.text() == "Configure"
        assert panel.configure.accessibleName() == "Configure target platform"
        assert panel.current_target.text() == "Target: LinuxCNC"
        assert panel.close_buttons.button(QDialogButtonBox.StandardButton.Close).text() == "Close"
        assert panel.configuration_window is window and window.isVisible()
        assert not port.calls
    finally:
        qapp.removeTranslator(translator)
        qapp.processEvents()
