"""Application slots and close admission use real owner drain, without live input."""
from copy import deepcopy
from pathlib import Path
import threading
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QTranslator, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel
from shiboken6 import isValid

from application_plugins.api import PluginContribution, PluginHandle
from application_plugins.manager_widget import PluginManagerDialog


class Settings:
    def get_setting(self, key, default=None):
        return deepcopy(default)


@pytest.mark.parametrize("locale,title,host_label", [
    ("en_US", "Create a plugin with the Agent", "Application workspaces"),
    ("zh_CN", "与智能体一起创建插件", "应用工作区"),
])
def test_create_dialog_language_change_preserves_draft(qtbot, qapp, locale, title, host_label):
    from application_plugins.manager_widget import _CreateDialog

    dialog = _CreateDialog(None)
    qtbot.addWidget(dialog)
    dialog.identity.setText("personal-plugin")
    dialog.title_edit.setText("My own name")
    dialog.objective.setPlainText("Keep this task draft")
    dialog.host.setCurrentIndex(dialog.host.findData("workspace"))
    changed = []
    dialog.host.currentIndexChanged.connect(changed.append)
    translator = QTranslator()
    catalog = Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm"
    assert translator.load(str(catalog))
    assert qapp.installTranslator(translator)
    try:
        QCoreApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
        assert dialog.windowTitle() == title
        assert dialog.host.currentText() == host_label
        assert dialog.identity_label.text() == translator.translate("_CreateDialog", "Идентификатор")
        assert dialog.note.text() == translator.translate("_CreateDialog",
            "Будет создана личная папка с CDK. Агент получит черновик; отправка задачи и подключение выполняются вами.")
        assert dialog.identity.text() == "personal-plugin"
        assert dialog.title_edit.text() == "My own name"
        assert dialog.objective.toPlainText() == "Keep this task draft"
        assert dialog.host.currentData() == "workspace"
        assert changed == []
    finally:
        qapp.removeTranslator(translator)


def test_manager_mounts_application_slots_and_waits_for_plugin_drain(qtbot):
    state, effects = {"busy": True}, []
    def install(host):
        assert host.describe()["widget_slots"] == ["application.workspace"]
        host.add_widget(QLabel("Example", host.parent), slot="application.workspace")
        host.add_action(QAction("Example", host.parent), slot="application.menu")
        return PluginHandle(shutdown=lambda: effects.append("stop"),
                            transition_blocker=lambda: "busy" if state["busy"] else None)
    dialog = PluginManagerDialog(settings_manager=Settings(), contributions=[PluginContribution("example", "Example", install)])
    # This test owns a WA_DeleteOnClose dialog through its destroyed signal;
    # pytest-qt's addWidget teardown would close an already deleted C++ object.
    dialog.show()
    qtbot.waitUntil(lambda: not dialog._jobs)
    assert dialog.workspace.count() == 1 and len(dialog.plugin_menu.actions()) == 1
    qtbot.mouseClick(dialog.close_button, Qt.MouseButton.LeftButton)
    assert effects == ["stop"] and isValid(dialog) and dialog.isVisible()
    assert dialog.workspace.count() == 1
    state["busy"] = False
    qtbot.waitUntil(lambda: not isValid(dialog))


def test_filesystem_job_runs_off_gui_and_close_waits_for_native_completion(qtbot):
    dialog = PluginManagerDialog(settings_manager=Settings(), contributions=[])
    # Successful close deletes this owner; do not schedule another teardown close.
    dialog.show()
    qtbot.waitUntil(lambda: not dialog._jobs)
    assert dialog.workspace.isHidden() and dialog.menu_bar.isHidden()
    entered, release = threading.Event(), threading.Event()
    ids, callbacks = [], []
    gui_id = threading.get_ident()
    def operation():
        ids.append(threading.get_ident())
        entered.set()
        release.wait(5)
        return {"done": True}
    dialog._submit(operation, callbacks.append)
    qtbot.waitUntil(entered.is_set)
    qtbot.mouseClick(dialog.close_button, Qt.MouseButton.LeftButton)
    assert isValid(dialog) and dialog.isVisible()
    release.set()
    qtbot.waitUntil(lambda: not isValid(dialog))
    assert ids and ids[0] != gui_id
    assert callbacks == []


def test_manager_entry_rejects_worker_before_widget_creation(qapp, monkeypatch):
    from application_plugins import launcher, manager_widget
    created, errors = [], []
    monkeypatch.setattr(manager_widget, "PluginManagerDialog", lambda **kwargs: created.append(kwargs))
    def worker():
        try:
            launcher.open_plugin_manager()
        except RuntimeError as exc:
            errors.append(str(exc))
    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(5)
    assert not thread.is_alive()
    assert errors == ["plugin_manager_requires_gui_thread"]
    assert not created


def test_manager_reports_failures_from_other_live_workspaces_and_clears_drained(qtbot):
    import json
    from pathlib import Path
    from jsonschema import Draft202012Validator
    from PySide6.QtWidgets import QWidget
    from application_plugins import runtime_diagnostics
    from application_plugins.qt_host import QtPluginHost

    owner = QWidget()
    qtbot.addWidget(owner)
    def broken(host):
        raise ValueError("private document C:/private/work.txt")
    host = QtPluginHost(owner, host_kind="workspace", workspace_kind="capture",
        widget_slots={}, action_slots={}, services={},
        contributions=[PluginContribution("audit.capture", "Broken", broken)])
    snapshot = runtime_diagnostics()
    assert any(row["plugin_id"] == "audit.capture" for row in snapshot)
    schema = Path(__file__).resolve().parents[1] / "schemas/screph-plugin-diagnostics-1.0.0.schema.json"
    Draft202012Validator(json.loads(schema.read_text(encoding="utf-8"))).validate(snapshot)
    dialog = PluginManagerDialog(settings_manager=Settings(), contributions=[])
    dialog.show()
    qtbot.waitUntil(lambda: not dialog._jobs)
    text = dialog.diagnostic_details.toPlainText()
    assert "audit.capture [workspace:capture" in text
    assert "install: plugin_install_failed (ValueError)" in text
    assert "private document" not in text and "work.txt" not in text
    assert dialog.diagnostic_details.isVisible()
    host.shutdown()
    dialog.status.setText("operation completed")
    qtbot.mouseClick(dialog.refresh_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not dialog._jobs)
    assert "audit.capture" not in dialog.diagnostic_details.toPlainText()
    assert dialog.status.text() == "operation completed"
    dialog.close()
    qtbot.waitUntil(lambda: not isValid(dialog))
