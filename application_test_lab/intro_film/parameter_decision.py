"""Discard only this film's transient CV edits in the native owner dialog."""
from contextlib import contextmanager
from PySide6.QtCore import QCoreApplication, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from shiboken6 import isValid


@contextmanager
def discard_transient_parameters(ex):
    """Install before the selection gesture, whose handler may enter exec()."""
    timer = QTimer(ex.selector)
    timer.setInterval(25)
    pending, answers = [], []
    title = QCoreApplication.translate("CVPanelParams", "Изменены параметры обработки области")
    text = QCoreApplication.translate("CVPanelParams", "Параметры алгоритма были изменены. Как сохранить результат?")

    def inspect():
        if ex.cancel_requested or ex.done or pending:
            return
        box = QApplication.activeModalWidget()
        if not (isinstance(box, QMessageBox) and box.windowTitle() == title and box.text() == text
                and box.parentWidget() is not None
                and (box.parentWidget() is ex.selector or ex.selector.isAncestorOf(box.parentWidget()))):
            return
        buttons = [button for button in box.buttons() if box.buttonRole(button) == QMessageBox.ButtonRole.DestructiveRole]
        if len(buttons) != 1:
            return
        button = buttons[0]
        ex.context.dialog_guard.defer_dialog(box, 5)
        pending.append(box)
        ex.set_host(box)
        ex.cursor.point(lambda: button, 160, reduced_motion=ex.parameters.get("reduced_motion", False))
        def answer():
            if not isValid(box) or not box.isVisible():
                return
            ex.cursor.finish_point()
            ex.set_host(ex.selector)
            if not ex.cancel_requested and not ex.done:
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                ex.final_evidence.setdefault("transient_cv_decisions", []).append({
                    "dialog": title, "choice": "continue_without_saving", "scope": "owned_film_project"})
            ex.context.dialog_guard.release_dialog(box)
        response = QTimer(ex.selector)
        response.setSingleShot(True)
        response.timeout.connect(answer)
        answers.append(response)
        response.start(180)
    timer.timeout.connect(inspect)
    timer.start()
    try:
        yield
    finally:
        timer.stop()
        timer.deleteLater()
        for response in answers:
            response.stop()
            response.deleteLater()
        for box in pending:
            if isValid(box):
                ex.context.dialog_guard.release_dialog(box)
