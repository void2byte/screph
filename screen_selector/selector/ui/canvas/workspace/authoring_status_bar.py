"""Compact intent and owner status without taking focus from annotation input."""

from ui_common import notifications

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt, Slot
from PySide6.QtWidgets import (
    QLabel,
    QToolBar,
    QToolButton,
    QMenu,
    QSizePolicy,
    QStatusBar,
)

from screen_selector.selector.application.creation_tools import creation_spec_for_mode
from screen_selector.selector.application.mode_status_hints import mode_status_message
from screen_selector.selector.ui.authoring.presentation import cv_state_label
from screen_selector.selector.ui.canvas.interaction.visibility import (
    visibility_explanation,
)


MESSAGE_MS = 10_000


class HeaderMessages(QStatusBar):
    """The messages of the Selector. They share one place of its header row with the hint, which comes back after them."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setSizeGripEnabled(False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._hint = None
        self.messageChanged.connect(self._share_place)

    def set_hint(self, label: QLabel) -> None:
        self._hint = label
        self.addWidget(label, 1)
        self._share_place(self.currentMessage())

    @Slot(str)
    def _share_place(self, message: str) -> None:
        self.setToolTip(message)  # a long message is cut at the edge of its place
        if self._hint is not None:
            # Qt itself hides only a label already on the screen: a message of a loading window would lie over it.
            self._hint.setVisible(not message)

    def showMessage(self, text, timeout=MESSAGE_MS):
        super().showMessage(text, timeout)


class IntentLabel(QLabel):
    """One line of status that takes only the free width of its toolbar row.

    Its preferred width is its minimum: a toolbar never shrinks an item below
    its size hint and would fold the commands after it into the overflow
    instead. The Expanding policy hands the label every free pixel, and the
    text is elided to that width (or hidden when too little is left).
    """

    MAX_HINT_CHARS = 96

    def sizeHint(self):
        hint = super().sizeHint()
        hint.setWidth(self.minimumWidth())
        return hint

    def minimumSizeHint(self):
        return self.sizeHint()

    def set_full_text(self, text):
        from screen_selector.selector.ui.shell.header_strip import HINT_MIN_WIDTH

        self._full_text = text
        self.setToolTip(text)
        self.setAccessibleDescription(text)
        # The layout gives the hint only the free room; too little room shows
        # nothing rather than a few clipped letters.
        self.setText(
            "" if self.width() < HINT_MIN_WIDTH else self.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, max(1, self.width())
            )
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_full_text(getattr(self, "_full_text", ""))


class CanvasAuthoringStatusBar(QToolBar):
    def __init__(self, main_window):
        super().__init__(
            QCoreApplication.translate(
                "CanvasAuthoring", "Создание и состояние областей"
            ),
            main_window,
        )
        self.setObjectName("canvasAuthoringStatusBar")
        self.owner = main_window
        self.canvas = main_window.canvas_controller
        self._command_issue = ""
        from screen_selector.selector.ui.authoring.tooltips import (
            AuthoringInspectorTooltips,
        )

        self.inspector_tooltips = AuthoringInspectorTooltips(main_window, self)
        self.label = IntentLabel(self)
        self.label.setObjectName("canvasAuthoringIntent")
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        # The header hides the hint when it cannot get a readable width.
        self.label.setMinimumWidth(0)
        # The row belongs to this status: it expands, the commands after it
        # keep a stable place at the right edge.
        self.label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.label.setAccessibleName(
            QCoreApplication.translate("CanvasAuthoring", "Назначение области")
        )
        self.messages = main_window.statusBar()
        self.messages.set_hint(self.label)
        self.addWidget(self.messages)
        self.dismiss_issue_button = QToolButton(self)
        self.dismiss_issue_button.setObjectName("canvasDismissCommandIssue")
        self.dismiss_issue_button.setText("×")
        self.dismiss_issue_button.clicked.connect(self.clear_command_issue)
        self.dismiss_issue_action = self.addWidget(self.dismiss_issue_button)
        self.dismiss_issue_action.setVisible(False)
        self.cv_button = QToolButton(self)
        self.cv_button.setText(
            QCoreApplication.translate("CanvasAuthoring", "Расчёты CV")
        )
        self.cv_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.cv_menu = QMenu(self.cv_button)
        self.cv_button.setMenu(self.cv_menu)
        self.cv_menu.aboutToShow.connect(self._fill_cv_menu)
        self.addWidget(self.cv_button)
        from screen_selector.selector.ui.shell.simplified_workflow import SimplifiedWorkflow

        self.simplified_workflow = SimplifiedWorkflow(main_window, self)
        self.simplified_workflow_action = self.addWidget(self.simplified_workflow)
        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.retranslate_ui()
        self.refresh()

    def retranslate_ui(self):
        self.setWindowTitle(
            QCoreApplication.translate(
                "CanvasAuthoring", "Создание и состояние областей"
            )
        )
        self.cv_button.setText(
            QCoreApplication.translate("CanvasAuthoring", "Расчёты CV")
        )
        self.label.setAccessibleName(
            QCoreApplication.translate("CanvasAuthoring", "Назначение области")
        )
        self.dismiss_issue_button.setToolTip(
            QCoreApplication.translate("CanvasAuthoring", "Скрыть сообщение об ошибке")
        )
        self.dismiss_issue_button.setAccessibleName(
            self.dismiss_issue_button.toolTip()
        )
        self.refresh()

    def width_without_hint(self) -> int:
        """Width of the commands of this row: the hint asks for none."""
        from screen_selector.selector.ui.shell.header_strip import toolbar_frame_extent

        spacing = max(0, self.layout().spacing())
        widgets = [self.widgetForAction(action) for action in self.actions() if action.isVisible()]
        widths = [max(widget.sizeHint().width(), widget.minimumWidth())
                  for widget in widgets if widget is not None]
        return toolbar_frame_extent(self) + sum(widths) + spacing * max(0, len(widths) - 1)

    def show_command_issue(self, message: str) -> None:
        self._command_issue = str(message)
        self.dismiss_issue_action.setVisible(True)
        self.refresh()

    def clear_command_issue(self) -> None:
        if self.messages.currentMessage() == self._command_issue:
            self.messages.clearMessage()
        self._command_issue = ""
        self.dismiss_issue_action.setVisible(False)
        self.refresh()

    def refresh(self):
        self.simplified_workflow_action.setVisible(self.simplified_workflow.refresh())
        canvas = self.canvas
        spec = creation_spec_for_mode(canvas.mode)
        parts = []
        priority_parts = []
        if spec is not None:
            shapes = {
                "rect": QCoreApplication.translate("CanvasAuthoring", "Прямоугольник"),
                "ellipse": QCoreApplication.translate("CanvasAuthoring", "Эллипс"),
                "polygon": QCoreApplication.translate(
                    "CanvasAuthoring", "Многоугольник"
                ),
                "path": QCoreApplication.translate("CanvasAuthoring", "Контур"),
                "magnetic_path": QCoreApplication.translate(
                    "CanvasAuthoring", "Магнитный контур"
                ),
                "point": QCoreApplication.translate("CanvasAuthoring", "Точка"),
            }
            purposes = {
                "element": QCoreApplication.translate("CanvasAuthoring", "Элемент"),
                "selection_area": QCoreApplication.translate(
                    "CanvasAuthoring", "Контейнер"
                ),
                "feature": QCoreApplication.translate("CanvasAuthoring", "Признак"),
                "feature_target": QCoreApplication.translate(
                    "CanvasAuthoring", "Целевая точка"
                ),
                "dataset_direct": QCoreApplication.translate(
                    "CanvasAuthoring", "Импорт в датасет"
                ),
                "roi_result_to_dataset": QCoreApplication.translate(
                    "CanvasAuthoring", "CV → датасет"
                ),
            }
            parts.extend(
                (
                    shapes.get(spec.shape, spec.shape),
                    purposes.get(spec.purpose, spec.purpose),
                )
            )
            source = getattr(canvas, "image_source", None)
            parts.append(
                QCoreApplication.translate("CanvasAuthoring", "Текущее изображение")
                if source is not None
                else QCoreApplication.translate("CanvasAuthoring", "Без изображения")
            )
            if spec.purpose in {"dataset_direct", "roi_result_to_dataset"}:
                workspace = getattr(self.owner, "learning_workspace", None)
                store = getattr(workspace, "current_store", None)
                if store is not None:
                    choice = next(
                        (
                            item
                            for item in workspace._dataset_choices
                            if item.draft_id == store.draft_id
                        ),
                        None,
                    )
                    selected = workspace._handoff_classes.get(store.draft_id, "")
                    klass = next(
                        (
                            item
                            for item in store.list_classes()
                            if item.class_id == selected
                        ),
                        None,
                    )
                    priority_parts.extend(
                        (
                            choice.name if choice else store.draft_id,
                            (
                                klass.name
                                if klass
                                else QCoreApplication.translate(
                                    "CanvasAuthoring", "Класс не выбран"
                                )
                            ),
                        )
                    )
            parent = canvas.elements_cache.get(
                getattr(canvas, "_proposed_parent_id", "")
            )
            if parent is not None:
                parts.append(
                    QCoreApplication.translate(
                        "CanvasAuthoring", "Войдёт в контейнер: {name}"
                    ).format(name=parent.name or parent.id)
                )
            if spec.purpose in {"element", "roi_result_to_dataset"}:
                panel = getattr(self.owner, "cv_panel_widget", None)
                mode_combo = getattr(panel, "mode_combo", None)
                if mode_combo is not None:
                    parts.append("CV: " + mode_combo.currentText())
        subject = canvas.selection_subject
        item = (
            canvas.elements_cache.get(subject.id)
            if subject.kind.value == "element"
            else canvas.features_cache.get(subject.id)
        )
        if item is not None:
            parts.append(str(item.name or item.id))
            parts.append(visibility_explanation(canvas, item, kind=subject.kind.value))
            adapter = getattr(self.owner, "deferred_cv_binding", None)
            state = (
                adapter.state_for(item.id)
                if adapter is not None and subject.kind.value == "element"
                else None
            )
            if state is not None:
                parts.append("CV: " + cv_state_label(state.state))
                if state.result_saved:
                    parts.append(
                        QCoreApplication.translate(
                            "CanvasAuthoring", "Результат сохранён"
                        )
                    )
                if state.result_applied:
                    parts.append(
                        QCoreApplication.translate(
                            "CanvasAuthoring", "Разметка применена"
                        )
                    )
            receipt = canvas.frame_status.receipts.get(subject)
            if receipt is not None:
                labels = {
                    "imported": QCoreApplication.translate(
                        "CanvasAuthoring", "Импортировано"
                    ),
                    "frame_changed": QCoreApplication.translate(
                        "CanvasAuthoring", "Рамка изменена · разметка не обновлена"
                    ),
                    "dataset_changed": QCoreApplication.translate(
                        "CanvasAuthoring", "Датасет изменён после импорта"
                    ),
                    "annotation_missing": QCoreApplication.translate(
                        "CanvasAuthoring", "Разметка удалена"
                    ),
                    "sample_missing": QCoreApplication.translate(
                        "CanvasAuthoring", "Изображение датасета удалено"
                    ),
                    "target_missing": QCoreApplication.translate(
                        "CanvasAuthoring", "Датасет недоступен"
                    ),
                }
                status = labels.get(
                    receipt.state,
                    QCoreApplication.translate(
                        "CanvasAuthoring", "Проверьте привязку датасета"
                    ),
                )
                if receipt.state == "imported":
                    parts.append(status)
                else:
                    priority_parts.insert(0, status)
        if getattr(canvas, "image_source", None) is None and item is None:
            parts = [QCoreApplication.translate(
                "CanvasAuthoring", "Откройте изображение или получите кадр через захват."
            )]
        elif spec is not None:
            parts.insert(0, mode_status_message(canvas.mode.value, click_create=canvas.click_create))
        elif item is None:
            parts.insert(0, QCoreApplication.translate(
                "CanvasAuthoring",
                "Выберите элемент на холсте или создайте его: «Создать» → «Элемент», затем протяните рамку.",
            ))
        if self._command_issue:
            priority_parts.insert(0, f"⚠ {self._command_issue}")
        self.label.set_full_text(" · ".join(priority_parts + parts))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def _fill_cv_menu(self):
        self.cv_menu.clear()
        adapter = getattr(self.owner, "deferred_cv_binding", None)
        if adapter is None:
            return
        checked = []
        for element_id in self.canvas.elements_cache:
            state = adapter.state_for(element_id)
            if state is None:
                continue
            item = self.canvas.elements_cache[element_id]
            action = self.cv_menu.addAction(
                f"{item.name or element_id} · {cv_state_label(state.state)}"
            )
            action.setCheckable(True)
            action.setChecked(
                element_id in self.canvas.selection_set_payload()["element_ids"]
                or element_id == self.canvas.selection_subject.id
            )
            checked.append((element_id, action))
        self.cv_menu.addSeparator()
        run = self.cv_menu.addAction(
            QCoreApplication.translate(
                "CanvasAuthoring", "Рассчитать отмеченные последовательно"
            )
        )
        run.setEnabled(bool(checked))

        def start():
            result = adapter.run_selected(
                [key for key, action in checked if action.isChecked()]
            )
            unavailable = (
                result.get("unavailable") if isinstance(result, dict) else None
            )
            if unavailable:
                notifications.information(
                    self,
                    QCoreApplication.translate("CanvasAuthoring", "Расчёты CV"),
                    "\n".join(
                        f"{key}: {reason}" for key, reason in unavailable.items()
                    ),
                )

        run.triggered.connect(start)
        self.cv_menu.addAction(
            QCoreApplication.translate(
                "CanvasAuthoring", "Отменить очередь расчётов CV"
            )
        ).triggered.connect(adapter.cancel_selected_runs)
