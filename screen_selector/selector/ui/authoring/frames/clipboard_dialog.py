"""Explicit copy scope and coordinate mapping, without changing the clipboard."""

from ui_common import notifications

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QVBoxLayout,
)

from screen_selector.selector.ui.authoring.frames.clipboard import (
    capture_frames,
    paste_frames,
)


class FramePasteDialog(QDialog):
    def __init__(self, controller, clipboard):
        super().__init__(controller.view)
        self.clipboard = clipboard
        self.setObjectName("framePasteDialog")
        layout = QVBoxLayout(self)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        self.summary.setMinimumWidth(340)
        layout.addWidget(self.summary)
        self.mapping = QComboBox(self)
        self.mapping.setObjectName("frameCopyMapping")
        self.mapping.addItem("", "pixels")
        if clipboard.source_size and controller.image_source:
            self.mapping.addItem("", "relative")
        layout.addWidget(self.mapping)
        self.relations = QCheckBox(self)
        self.relations.setEnabled(bool(clipboard.edges))
        layout.addWidget(self.relations)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(
            QCoreApplication.translate("FrameActions", "Копирование областей")
        )
        self.summary.setText(
            QCoreApplication.translate(
                "FrameActions",
                "Областей: {count}. Копируются форма, назначение, название и описание. Для датасета создаётся новая рамка, которую можно импортировать отдельной командой.",
            ).format(count=len(self.clipboard.items))
        )
        self.mapping.setItemText(
            0,
            QCoreApplication.translate(
                "FrameActions", "Сохранить координаты в пикселях"
            ),
        )
        if self.mapping.count() > 1:
            self.mapping.setItemText(
                1,
                QCoreApplication.translate(
                    "FrameActions", "Масштабировать относительно размеров изображения"
                ),
            )
        self.relations.setText(
            QCoreApplication.translate(
                "FrameActions", "Копировать связи внутри выбранного набора"
            )
        )
        self.relations.setToolTip(
            QCoreApplication.translate(
                "FrameActions",
                "Внешние связи, результаты CV, изображения и записи датасета не копируются.",
            )
        )

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)


def paste_dialog(controller, *, clipboard=None):
    """Explicit coordinates; a copy over a visible frame still steps aside."""
    clipboard = clipboard or controller.frame_action_state.clipboard
    if clipboard is None:
        return
    context = controller._object_marquee_context_token()
    dialog = FramePasteDialog(controller, clipboard)
    if (
        dialog.exec() == QDialog.DialogCode.Accepted
        and context == controller._object_marquee_context_token()
    ):
        try:
            paste_frames(
                controller,
                clipboard,
                mapping=dialog.mapping.currentData(),
                include_relations=dialog.relations.isChecked(),
            )
        except (ValueError, RuntimeError) as error:
            notifications.warning(controller.view, dialog.windowTitle(), str(error))
    dialog.deleteLater()


def paste_at(controller, anchor, *, clipboard=None):
    """Paste in pixels without a dialog, centred on ``anchor`` when it is set."""
    clipboard = clipboard or controller.frame_action_state.clipboard
    if clipboard is None:
        return ()
    try:
        return paste_frames(controller, clipboard, anchor=anchor)
    except (ValueError, RuntimeError) as error:
        notifications.warning(
            controller.view,
            QCoreApplication.translate("FrameActions", "Копирование областей"),
            str(error),
        )
        return ()


def duplicate_frames(controller, subjects):
    clipboard = capture_frames(controller, subjects)
    if clipboard is not None:
        paste_dialog(controller, clipboard=clipboard)
