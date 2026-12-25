"""Visible confirmation of the owned color exercise's catalog replacement."""
from contextlib import contextmanager

from PySide6.QtCore import QCoreApplication, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from shiboken6 import isValid

from screen_selector.cv.pipeline.models import serialize_pipeline_spec
from ..demo_timing import emit_timing
from ..guided_tour.visibility import input_point


def catalog_scope(widget, editor):
    """Bind the response to the selected recipe, parameters and unchanged draft."""
    return {
        "task_id": str(widget.task_box.currentData() or ""),
        "recipe_id": str(widget.recipe_box.currentData() or ""),
        "parameters": dict(widget.parameters_widget.values()),
        "pipeline": serialize_pipeline_spec(editor.get_spec()),
    }


def is_catalog_confirmation(box, widget):
    return (
        isinstance(box, QMessageBox) and box.isVisible()
        and box.parentWidget() is widget
        and box.windowTitle() == QCoreApplication.translate("CVTaskCatalogWidget", "Заменить черновик цепочки?")
        and box.text() == QCoreApplication.translate("CVTaskCatalogWidget",
            "Текущая цепочка обработки будет заменена рецептом «{}». Продолжить?"
        ).format(widget.recipe_box.currentText())
        and box.standardButtons() == (
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
    )


@contextmanager
def confirm_catalog_replacement(presenter, widget, editor):
    """Install before Create enters the catalog's native modal event loop."""
    ex = presenter.ex
    guard = ex.context.dialog_guard
    expected = catalog_scope(widget, editor)
    evidence = {"required": bool(expected["pipeline"]["steps"]), "accepted": False}
    timer = QTimer(ex.selector)
    timer.setInterval(25)
    responses, pending, errors = [], [], []

    def inspect():
        box = QApplication.activeModalWidget()
        if pending or not is_catalog_confirmation(box, widget):
            return
        pending.append(box)
        guard.defer_dialog(box, 30)
        presenter.set_host(box)
        button = box.button(QMessageBox.StandardButton.Yes)
        travel = presenter.cursor.point(
            lambda: button, round(presenter.timing.pointer_move * 1000),
            reduced_motion=presenter.cursor.reduced_motion,
        ) / 1000
        emit_timing(ex, "pointer_start", target="catalog-replace-yes", planned_s=travel)
        response = QTimer(ex.selector)
        response.setSingleShot(True)
        responses.append(response)

        def answer():
            if not isValid(box) or not box.isVisible():
                return
            try:
                presenter.cursor.finish_point()
                emit_timing(ex, "pointer_end", target="catalog-replace-yes")
                if ex.cancel_requested or ex.done:
                    box.reject()
                    return
                if (not is_catalog_confirmation(box, widget)
                        or catalog_scope(widget, editor) != expected):
                    raise ValueError(QCoreApplication.translate(
                        "ApplicationTestLab", "Черновик или рецепт заменяемой цепочки изменён"
                    ))
                position = input_point(button, box)
                presenter.cursor.click_pulse()
                emit_timing(ex, "click", target="catalog-replace-yes")
                QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=position)
                evidence["accepted"] = True
                emit_timing(ex, "click_end", target="catalog-replace-yes")
            except (RuntimeError, ValueError) as error:
                errors.append(str(error))
                if isValid(box) and box.isVisible():
                    box.reject()
            finally:
                guard.release_dialog(box)
                presenter.set_host(ex.selector)

        response.timeout.connect(answer)
        response.start(max(1, round((travel + presenter.timing.before_click) * 1000)))

    timer.timeout.connect(inspect)
    timer.start()
    try:
        yield evidence
        if errors:
            raise RuntimeError(errors[0])
        if evidence["required"] and not evidence["accepted"]:
            raise RuntimeError(QCoreApplication.translate(
                "ApplicationTestLab", "Замена учебной цепочки не подтверждена"
            ))
    finally:
        timer.stop()
        timer.deleteLater()
        for response in responses:
            response.stop()
            response.deleteLater()
        for box in pending:
            if isValid(box):
                if box.isVisible():
                    box.reject()
                guard.release_dialog(box)
        presenter.set_host(ex.selector)
