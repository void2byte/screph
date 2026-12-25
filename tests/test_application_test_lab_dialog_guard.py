"""Unexpected dialogs fail live tests without blocking Qt or accepting a choice."""

from types import SimpleNamespace

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QProgressDialog
import pytest

from application_test_lab.dialog_guard import LiveDialogGuard
from application_test_lab.execution import ImmediateExecution
from application_test_lab.plans import RunPlan
from application_test_lab.runner import ScenarioPlanRunner
from ui_common import notifications, show_non_blocking_dialog


def test_guard_ignores_foreign_and_deleted_event_wrappers(qapp, tmp_path):
    from shiboken6 import delete

    class ForeignEvent:
        def type(self):
            raise AssertionError("A foreign wrapper must not be queried as QEvent")

    guard = LiveDialogGuard(tmp_path)
    assert guard.eventFilter(qapp, ForeignEvent()) is False
    event = QEvent(QEvent.Type.Show)
    delete(event)
    assert guard.eventFilter(qapp, event) is False
    assert guard.records == []


@pytest.fixture
def guard(qapp, tmp_path):
    value = LiveDialogGuard(tmp_path / "dialogs", grace_ms=30)
    value.start()
    yield value
    value.close()


def test_guard_releases_nested_exec_without_accepting_default_yes(guard, qtbot):
    dialog = QMessageBox(QMessageBox.Icon.Question, "Decision", "Unexpected question",
                         QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    qtbot.addWidget(dialog)
    dialog.setDefaultButton(QMessageBox.StandardButton.Yes)
    assert dialog.exec() != QMessageBox.StandardButton.Yes
    assert not dialog.isVisible()
    assert guard.records[-1]["failure"]
    assert guard.records[-1]["text"] == "Unexpected question"


def test_expected_dialog_answered_by_scenario_is_preserved(guard, qtbot):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    QTimer.singleShot(10, dialog.accept)
    assert dialog.exec() == QDialog.DialogCode.Accepted
    assert guard.records == []


@pytest.mark.parametrize("blocking", [False, True])
def test_dialog_error_cannot_be_reported_as_a_successful_scenario(guard, qtbot, monkeypatch, blocking):
    def callback():
        if blocking:
            dialog = QDialog()
            dialog.setWindowTitle("Unattended dialog")
            dialog.exec()
        else:
            notifications.critical(None, "Save", "Export failed")
        return {"otherwise_successful": True}

    monkeypatch.setattr("application_test_lab.runner.create_execution",
                        lambda *args, parent=None, **kwargs: ImmediateExecution(callback, parent))
    context = SimpleNamespace(dialog_guard=guard, session_tainted=False)
    runner = ScenarioPlanRunner(context, RunPlan(("app.startup.composition",)).validated())
    with qtbot.waitSignal(runner.completed, timeout=3000) as result:
        runner.start()
    report = result.args[0]
    assert report["failed"] == 1 and report["passed"] == 0
    assert "Unexpected dialog" in report["results"][0]["error"]
    assert not any(isinstance(widget, QDialog) and widget.isVisible() for widget in QApplication.topLevelWidgets())
    runner.deleteLater()


def test_guard_restores_native_dialog_policy_and_does_not_affect_normal_windows(qapp, qtbot, tmp_path):
    attribute = Qt.ApplicationAttribute.AA_DontUseNativeDialogs
    before = QApplication.testAttribute(attribute)
    guard = LiveDialogGuard(tmp_path, grace_ms=1)
    guard.start()
    window = QDialog()
    qtbot.addWidget(window)
    window.show()  # Ordinary modeless workspace dialogs are not test failures.
    guard.inspect(force=True)
    assert window.isVisible() and not guard.records
    window.close()
    guard.close()
    assert QApplication.testAttribute(attribute) == before
    window.open()
    qtbot.wait(150)
    assert window.isVisible()  # No watchdog is active after the test session ends.
    window.reject()


def test_progress_dialog_becomes_modeless_without_cancelling_work(guard, qtbot):
    dialog = QProgressDialog("Saving", "Cancel", 0, 100)
    qtbot.addWidget(dialog)
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.setValue(20)
    dialog.show()
    qtbot.waitUntil(lambda: not dialog.isModal())
    assert QApplication.activeModalWidget() is not dialog
    guard.inspect(force=True)
    assert dialog.isVisible() and not dialog.isModal()
    assert not dialog.wasCanceled()
    assert not guard.records[-1]["failure"]
    dialog.setValue(100)


def test_speech_style_action_error_is_modeless_without_a_notification_name(guard, qtbot):
    dialog = QMessageBox()
    # show_non_blocking_dialog owns/deletes this message; qtbot must not close
    # the same C++ widget a second time during teardown.
    dialog.setIcon(QMessageBox.Icon.Critical)
    dialog.setText("Speech recognition failed")
    dialog.addButton("Open settings", QMessageBox.ButtonRole.AcceptRole)
    dialog.addButton(QMessageBox.StandardButton.Close)
    show_non_blocking_dialog(dialog)
    assert dialog.objectName() == ""
    qtbot.waitUntil(lambda: dialog.windowModality() == Qt.WindowModality.NonModal)
    assert dialog.testOption(QMessageBox.Option.DontUseNativeDialog)
    assert QApplication.activeModalWidget() is not dialog
    guard.inspect(force=True)
    assert not dialog.isVisible()
    assert guard.records[-1]["text"] == "Speech recognition failed"
    assert guard.records[-1]["failure"]


def test_teaching_lease_is_instance_scoped_and_cannot_be_extended(guard, qtbot, monkeypatch):
    now = [100.0]
    monkeypatch.setattr("application_test_lab.dialog_guard.monotonic", lambda: now[0])
    expected, unexpected = QDialog(), QDialog()
    for dialog in (expected, unexpected):
        qtbot.addWidget(dialog)
        dialog.open()
        guard._seen[id(dialog)] = 99.0
    guard.defer_dialog(expected, 20)
    now[0] = 110.0
    guard.defer_dialog(expected, 20)
    guard.inspect()
    assert expected.isVisible() and not unexpected.isVisible()
    assert len(guard.records) == 1 and guard.records[0]["failure"]
    now[0] = 121.0
    guard.inspect()
    assert not expected.isVisible()


def test_forced_shutdown_rejects_a_leased_decision(guard, qtbot):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    guard.defer_dialog(dialog, 180)
    dialog.open()
    guard.inspect(force=True)
    assert not dialog.isVisible()
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert guard.records[-1]["failure"]
    guard.release_dialog(dialog)
    assert not guard._dialog_deadlines


@pytest.mark.parametrize("seconds", [True, 0, -1, 181, float("nan"), "10"])
def test_invalid_teaching_lease_is_rejected(guard, qtbot, seconds):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    with pytest.raises(ValueError):
        guard.defer_dialog(dialog, seconds)
