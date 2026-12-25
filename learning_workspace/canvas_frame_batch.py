"""Canvas entry points to a Learning-owned batch, with a concrete selection preview."""

from ui_common import notifications

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QVBoxLayout,
)

from .canvas_frame_batch_commands import (
    plan_class_change,
    apply_class_change,
    undo_class_change,
)


class CanvasFrameClassDialog(QDialog):
    def __init__(self, canvas, store, count, can_mutate):
        super().__init__(canvas.view)
        self.count = count
        self.setObjectName("canvasBatchClassDialog")
        layout = QVBoxLayout(self)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        self.summary.setMinimumWidth(340)
        layout.addWidget(self.summary)
        self.classes = QComboBox(self)
        self.classes.setObjectName("canvasBatchClassCombo")
        for item in store.list_classes():
            self.classes.addItem(item.name, item.class_id)
        layout.addWidget(self.classes)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            self.classes.count() > 0 and can_mutate
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(
            QCoreApplication.translate(
                "CanvasFrameBatch", "Назначить класс выбранным областям"
            )
        )
        self.summary.setText(
            QCoreApplication.translate(
                "CanvasFrameBatch",
                "Областей: {count}. Изменится разметка датасета. Геометрия рамок сохраняется.",
            ).format(count=self.count)
        )

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)


def assign_class_dialog(owner, canvas, subjects):
    blocked = canvas.frame_document.reason(subjects, geometry=False)
    if blocked:
        notifications.information(
            canvas.view,
            QCoreApplication.translate("CanvasFrameBatch", "Назначение класса"),
            blocked,
        )
        return
    frames = [
        canvas.elements_cache[s.id]
        for s in subjects
        if s.kind.value == "element" and s.id in canvas.elements_cache
    ]
    adapter = owner.canvas_dataset_receipts
    plan = plan_class_change(adapter, frames)
    token = canvas._object_marquee_context_token()
    if plan.conflicts or not plan.dataset_id or len(frames) != len(subjects):
        notifications.information(
            canvas.view,
            QCoreApplication.translate("CanvasFrameBatch", "Назначение класса"),
            QCoreApplication.translate(
                "CanvasFrameBatch",
                "Выберите импортированные области одного датасета. Несовместимых областей: {count}.",
            ).format(
                count=(
                    len(subjects)
                    if not plan.dataset_id
                    else len(plan.conflicts) + len(subjects) - len(frames)
                )
            )
            + "\n"
            + "\n".join(plan.conflicts[:5]),
        )
        return
    store = adapter.store_for(plan.dataset_id)
    dialog = CanvasFrameClassDialog(canvas, store, len(frames), adapter._can_mutate())
    if dialog.exec() == QDialog.DialogCode.Accepted:
        try:
            if token != canvas._object_marquee_context_token() or any(
                canvas.elements_cache.get(f.id) is not f for f in frames
            ):
                raise ValueError(
                    QCoreApplication.translate(
                        "CanvasFrameBatch", "Выбор областей изменился"
                    )
                )
            blocked = canvas.frame_document.reason(subjects, geometry=False)
            if blocked:
                raise ValueError(blocked)
            apply_class_change(
                adapter,
                plan,
                dialog.classes.currentData(),
                current_frames=canvas.elements_cache.values(),
            )
            canvas.update_view()
        except (ValueError, RuntimeError) as error:
            notifications.warning(canvas.view, dialog.windowTitle(), str(error))
    dialog.deleteLater()


def add_batch_actions(menu, owner, canvas, subjects):
    if not any(
        s.kind.value == "element"
        and canvas.elements_cache[s.id].properties.get("learning_dataset_receipt")
        for s in subjects
    ):
        return
    action = menu.addAction(
        QCoreApplication.translate(
            "CanvasFrameBatch", "Назначить класс выбранным областям…"
        )
    )
    action.setObjectName("frameAction_dataset_class")
    action.triggered.connect(lambda: assign_class_dialog(owner, canvas, subjects))
    adapter = owner.canvas_dataset_receipts
    undo = menu.addAction(
        QCoreApplication.translate(
            "CanvasFrameBatch", "Отменить последнее групповое назначение класса"
        )
    )
    undo.setObjectName("frameAction_dataset_undo")
    undo.setEnabled(adapter.last_frame_batch is not None)

    def undo_batch():
        try:
            if adapter.last_frame_batch is not None:
                from screen_selector.selector.domain.selection_subject import (
                    SelectionSubject,
                )

                pending = tuple(
                    SelectionSubject.element(row[0])
                    for row in adapter.last_frame_batch[0].frames
                )
                blocked = canvas.frame_document.reason(pending, geometry=False)
                if blocked:
                    raise ValueError(blocked)
            undo_class_change(adapter, current_frames=canvas.elements_cache.values())
            canvas.update_view()
        except (ValueError, RuntimeError) as error:
            notifications.warning(canvas.view, undo.text(), str(error))

    undo.triggered.connect(undo_batch)
