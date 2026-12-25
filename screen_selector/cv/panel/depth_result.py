"""UI access to the numeric depth snapshot published by the shared CV runner."""

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QFileDialog, QLineEdit, QPushButton, QStyle

from ..methods.core.types import is_problem_status


def create_depth_result_button(panel):
    button = QPushButton(panel)
    button.setObjectName("cvInspectDepth")
    button.setText(QCoreApplication.translate("DepthCVMethod", "Просмотреть карту глубины…"))
    button.clicked.connect(lambda: open_depth_result(panel))
    button.hide()
    panel.depth_result_button = button
    panel._depth_result_dialog = None
    return button


def depth_payload(panel):
    frame = getattr(panel, "_last_result_frame", None)
    if frame is None or is_problem_status(frame.normalized_status()):
        return None
    payload = dict(frame.artifacts or {}).get("depth_map")
    return payload if isinstance(payload, dict) else None


def refresh_depth_result(panel):
    button = getattr(panel, "depth_result_button", None)
    if button is None:
        return
    # Catalog changes cannot invalidate the viewed subject. Replacement of
    # that subject still closes the old dialog before opening another result.
    dialog = getattr(panel, "_depth_result_dialog", None)
    if dialog is not None and getattr(panel, "_depth_result_dialog_frame", None) is not getattr(panel, "_last_result_frame", None):
        dialog.close()
        panel._depth_result_dialog = None
    button.setVisible(depth_payload(panel) is not None)


def open_depth_result(panel):
    payload = depth_payload(panel)
    if payload is None:
        refresh_depth_result(panel)
        return
    from ..widgets.depth_view import DepthMapDialog
    from ui_common import notifications
    try:
        previous = getattr(panel, "_depth_result_dialog", None)
        if previous is not None:
            previous.raise_()
            previous.activateWindow()
            return
        dialog = DepthMapDialog(payload, panel)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        panel._depth_result_dialog = dialog
        panel._depth_result_dialog_frame = getattr(panel, "_last_result_frame", None)
        dialog.finished.connect(lambda _code: setattr(panel, "_depth_result_dialog", None))
        dialog.show()
    except (ValueError, TypeError) as exc:
        notifications.warning(panel, QCoreApplication.translate("DepthCVMethod", "Карта глубины"), str(exc))


def add_depth_path_picker(editor: QLineEdit, parameter: str):
    """Keep the ordinary text parameter owner and commit selected paths once."""
    icon = editor.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon)
    action = editor.addAction(icon, QLineEdit.ActionPosition.TrailingPosition)
    action.setText(QCoreApplication.translate("DepthCVMethod", "Выбрать…"))
    action.setToolTip(action.text())
    action.setObjectName("cvDepthBrowse_" + parameter)

    def browse():
        if parameter == "model_path":
            path = QFileDialog.getExistingDirectory(editor, QCoreApplication.translate("DepthCVMethod", "Каталог локальной модели"), editor.text())
        else:
            path, _ = QFileDialog.getOpenFileName(editor, QCoreApplication.translate("DepthCVMethod", "Файл карты глубины"), editor.text(), QCoreApplication.translate("DepthCVMethod", "Карты глубины (*.npy *.npz *.png *.tif *.tiff)"))
        if path:
            editor.setText(path)
            editor.editingFinished.emit()

    action.triggered.connect(browse)
