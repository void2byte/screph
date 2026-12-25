"""Point at one control and choose how it should look: the person's own view adjustments."""

from __future__ import annotations

import logging
from weakref import ref

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (QApplication, QButtonGroup, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QRadioButton, QSpinBox, QToolBar, QToolButton, QVBoxLayout, QWidget)
from shiboken6 import isValid

from ui_common.context_picker.picker import ContextPicker
from ui_common.context_picker.widget_lookup import is_stable_path
from ui_common.context_picker.widget_names import action_path
from ui_common.non_blocking_dialogs import show_non_blocking_dialog

from . import view_texts as texts
from .view_operations import AdjustmentRefused, caption_of, locate, make_operation
from .view_page import plain_label
from .window_kinds import is_adjustable, window_kind

logger = logging.getLogger(__name__)

MAX_WIDTH = 600


class _OnePicker(ContextPicker):
    """The common picker for one control: the choice ends with the first click."""

    chosen = None

    def _toggle_current(self) -> None:
        candidate = self._current_candidate()
        super()._toggle_current()
        if self.observations and self.chosen is None:
            self.chosen = candidate
            self._finish_when_released()

    def _finish_when_released(self) -> None:
        # The picker keeps the whole click from the control, also the release of the button.
        if QApplication.mouseButtons() == Qt.MouseButton.NoButton:
            QTimer.singleShot(0, self, self.finish)
        else:
            QTimer.singleShot(20, self, self._finish_when_released)


def address_of(candidate) -> tuple[str, str]:
    """The kind and the path of a picked control. The path may be unusable; the caller checks it."""
    target = {"menu_action": "action", "tab": "tab"}.get(candidate.kind, "widget")
    widget = candidate.live_widget() if candidate.live_widget is not None else None
    if target == "widget" and isinstance(widget, QToolButton) and isinstance(widget.parentWidget(), QToolBar):
        action = widget.defaultAction()
        # Qt creates this button itself, without a name; the command behind it may have one.
        if action is not None and not widget.objectName():
            return "action", action_path(action, widget.parentWidget())
    return target, candidate.key.removeprefix("object:")


def choose_control(window: QWidget, engine) -> bool:
    """Start pointing in this window. False: the window is closed to adjustments or is busy."""
    if not is_adjustable(window) or getattr(window, "_view_picker", None) is not None:
        return False
    picker = window._view_picker = _OnePicker(window)
    picker.register_surface(window, f"view:{window_kind(window)}")
    window_ref = ref(window)

    def end(observations=()) -> None:
        owner = window_ref()
        if owner is None or not isValid(owner):
            return
        owner._view_picker = None
        candidate = picker.chosen if observations else None  # Escape cancels also a made choice
        picker.deleteLater()
        popup = QApplication.activePopupWidget()
        if popup is not None:  # the menu that was opened to point at its command
            popup.close()
        if candidate is not None:
            show_non_blocking_dialog(AdjustmentDialog(owner, engine, *address_of(candidate)), owner=owner)

    picker.finished.connect(end)
    picker.cancelled.connect(end)
    if picker.start(max_observations=1, primary_surface=window):
        return True
    end()
    return False


class AdjustmentDialog(QDialog):
    """Three choices for one control; a choice that is not possible says why."""

    def __init__(self, window: QWidget, engine, target: str, path: str) -> None:
        super().__init__(window)
        self.setObjectName("viewAdjustmentDialog")
        self.engine = engine
        self._window, self._address = ref(window), {"window": window_kind(window), "target": target, "path": path}
        control = locate(window, target, path) if is_stable_path(path) else None
        self._found = control is not None
        self._caption = caption_of(control) if self._found else ""
        layout = QVBoxLayout(self)
        self.title = plain_label(parent=self)
        self.title.setObjectName("viewAdjustmentTitle")
        layout.addWidget(self.title)
        self.group = QButtonGroup(self)
        self.name_edit = QLineEdit(self)
        self.name_edit.setObjectName("viewAdjustmentName")
        self.name_edit.setMaxLength(80)
        self.name_edit.setText(self._caption[:80])
        self.width_edit = QSpinBox(self)
        self.width_edit.setObjectName("viewAdjustmentWidth")
        self.width_edit.setRange(24, MAX_WIDTH)
        if hasattr(control, "widget"):
            self.width_edit.setValue(round(control.widget.width() * 1.3))
        self.options: dict[str, QRadioButton] = {}
        self.reasons: dict[str, QLabel] = {}
        self._codes: dict[str, str] = {}
        for operation, editor in (("hide", None), ("rename", self.name_edit), ("min_width", self.width_edit)):
            option = self.options[operation] = QRadioButton(self)
            option.setObjectName(f"viewAdjustment_{operation}")
            self.group.addButton(option)
            row = QHBoxLayout()
            row.addWidget(option)
            if editor is not None:
                row.addWidget(editor, 1)
                editor.setEnabled(False)
                option.toggled.connect(editor.setEnabled)
            else:
                row.addStretch(1)
            layout.addLayout(row)
            self._codes[operation] = self._refusal(window, control, operation)
            reason = self.reasons[operation] = plain_label(parent=self)
            reason.setContentsMargins(24, 0, 0, 0)
            layout.addWidget(reason)
            option.setEnabled(not self._codes[operation])
            option.setVisible(self._found)
            if editor is not None:
                editor.setVisible(self._found)
            reason.setVisible(self._found and bool(self._codes[operation]))
        self.note = plain_label(parent=self)
        layout.addWidget(self.note)
        layout.addStretch(1)
        self.buttons = QDialogButtonBox(self)
        self.apply_button = self.buttons.addButton(QDialogButtonBox.StandardButton.Apply)
        self.apply_button.setObjectName("viewAdjustmentApply")
        self.apply_button.setDefault(True)
        self.close_button = self.buttons.addButton(QDialogButtonBox.StandardButton.Close)
        self.apply_button.clicked.connect(self._apply)
        self.buttons.rejected.connect(self.reject)
        self.list_button = QPushButton(self)
        self.list_button.setObjectName("viewAdjustmentOpenList")
        self.list_button.setAutoDefault(False)
        self.list_button.clicked.connect(self._open_list)
        footer = QHBoxLayout()
        footer.addWidget(self.list_button)
        footer.addWidget(self.buttons, 1)
        layout.addLayout(footer)
        first = next((option for option in self.options.values() if option.isEnabled()), None)
        if first is not None:
            first.setChecked(True)
            first.setFocus(Qt.FocusReason.OtherFocusReason)
        self.apply_button.setVisible(first is not None)
        self.note.setVisible(first is not None)
        self.setMinimumWidth(420)
        self.retranslate_ui()

    def _refusal(self, window: QWidget, control, operation: str) -> str:
        if control is None:
            return "missing"
        try:
            # Built only to ask: an operation changes nothing until it is applied.
            make_operation(window, control, self._record(operation))
        except AdjustmentRefused as error:
            return error.code
        return ""

    def _record(self, operation: str) -> dict:
        value = {"rename": self.name_edit.text().strip() or "?", "min_width": self.width_edit.value()}
        return {**self._address, "operation": operation, "value": value.get(operation)}

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Настроить вид"))
        name = self._caption or self._address["path"].rpartition("/")[2]
        self.title.setText(self.tr("Элемент «{}»").format(name) if self._found else self.tr(
            "У этого элемента нет постоянного имени, поэтому программа не сможет найти его после "
            "перезапуска. Выберите соседний элемент или попросите об изменении в чате поддержки."))
        self.options["hide"].setText(self.tr("Скрыть"))
        self.options["rename"].setText(self.tr("Переименовать"))
        self.options["min_width"].setText(self.tr("Сделать шире"))
        self.name_edit.setAccessibleName(self.tr("Новое название"))
        self.width_edit.setAccessibleName(self.tr("Наименьшая ширина"))
        self.width_edit.setSuffix(self.tr(" точек"))
        for operation, code in self._codes.items():
            self.reasons[operation].setText(texts.reason_text(code) if code and self._found else "")
        self.note.setText(self.tr("Вернуть можно в любой момент: «Расширения», раздел «Вид»."))
        self.apply_button.setText(self.tr("Применить"))
        self.list_button.setText(self.tr("Все изменения…"))
        self.close_button.setText(self.tr("Закрыть"))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def _apply(self) -> None:
        operation = next(name for name, option in self.options.items() if option.isChecked())
        if operation == "rename" and not self.name_edit.text().strip():
            self.name_edit.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        try:
            self.engine.add(self._record(operation), self._caption)
        except (OSError, ValueError, RuntimeError) as error:
            logger.warning("A view adjustment is not saved", exc_info=True)
            self.note.setText(self.tr("Можно сохранить не больше 64 изменений вида.")
                              if str(error) == "view_adjustments_limit"
                              else self.tr("Не удалось сохранить. Попробуйте ещё раз."))
            return
        self.accept()

    def _open_list(self) -> None:
        from .launcher import open_plugin_manager

        open_plugin_manager(self._window(), page="view")
