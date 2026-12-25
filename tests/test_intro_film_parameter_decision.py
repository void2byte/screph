"""A native nested decision is answered before the scene generator resumes."""
from types import SimpleNamespace as NS
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox, QWidget
from application_test_lab.dialog_guard import LiveDialogGuard
from application_test_lab.intro_film.parameter_decision import discard_transient_parameters


def test_owned_transient_cv_dialog_is_answered_inside_exec(qtbot, tmp_path):
    selector = QWidget()
    qtbot.addWidget(selector)
    selector.show()
    guard = LiveDialogGuard(tmp_path)
    ex = NS(selector=selector, context=NS(dialog_guard=guard), cancel_requested=False, done=False,
            parameters={"reduced_motion": True}, final_evidence={}, set_host=lambda host: None,
            cursor=NS(point=lambda *a, **k: None, finish_point=lambda: None))
    box = QMessageBox(selector)
    box.setWindowTitle("Изменены параметры обработки области")
    box.setText("Параметры алгоритма были изменены. Как сохранить результат?")
    keep = box.addButton("Перезаписать", QMessageBox.ButtonRole.AcceptRole)
    discard = box.addButton("Продолжить без сохранения", QMessageBox.ButtonRole.DestructiveRole)
    watchdog = QTimer(box)
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(box.reject)
    watchdog.start(2000)
    with discard_transient_parameters(ex):
        box.exec()
    assert box.clickedButton() is discard and box.clickedButton() is not keep
    assert ex.final_evidence["transient_cv_decisions"][0]["choice"] == "continue_without_saving"
    box.deleteLater()
    guard.close()
