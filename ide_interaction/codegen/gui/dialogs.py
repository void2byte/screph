from __future__ import annotations

from ui_common.icons import set_icon_text

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


class _HistoryDetailsBody(QWidget):
    """Keep one selection and detail view across responsive presentations."""

    def __init__(self, parent, rows: QListWidget, details: QTextEdit):
        super().__init__(parent)
        self.rows = rows
        self.details = details
        self._narrow = None
        self._last_tab = 0
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName(parent.objectName() + "Tabs")
        self._layout.addWidget(self.tabs)
        self.rows.itemActivated.connect(self._open_details)
        self._set_narrow(True)

    def _translate(self):
        list_text = QCoreApplication.translate("CodegenDialogs", "Список")
        detail_text = QCoreApplication.translate("CodegenDialogs", "Подробности")
        self.rows.setAccessibleName(list_text)
        self.details.setAccessibleName(detail_text)
        if self._narrow:
            self.tabs.setTabText(0, list_text)
            self.tabs.setTabText(1, detail_text)

    def _set_narrow(self, narrow):
        if narrow == self._narrow:
            return
        focused = QApplication.focusWidget()
        self._narrow = narrow
        if narrow:
            self._layout.removeWidget(self.rows)
            self._layout.removeWidget(self.details)
            self.tabs.addTab(self.rows, "")
            self.tabs.addTab(self.details, "")
            self.tabs.setCurrentIndex(1 if focused is self.details else self._last_tab)
            self.tabs.show()
        else:
            self._last_tab = self.tabs.currentIndex()
            while self.tabs.count():
                self.tabs.removeTab(0)
            self.tabs.hide()
            self._layout.addWidget(self.rows, 1)
            self._layout.addWidget(self.details, 2)
            self.rows.show()
            self.details.show()
        self._translate()
        if focused in (self.rows, self.details) and focused.isVisible():
            focused.setFocus()

    def _open_details(self, _item):
        if self._narrow:
            self.tabs.setCurrentIndex(1)
            self.details.setFocus()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Enough room for a useful list beside the larger diagnostic report.
        self._set_narrow(self.width() < self.fontMetrics().horizontalAdvance("M") * 95)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._translate()

def show_validation_error_dialog(parent, error_info: Dict[str, Any], failed_code: str) -> int:
    dialog = QDialog(parent)
    source = str(error_info.get("source") or "").strip().lower()
    is_parser_review = source == "code_parser"
    is_workspace_change_review = source == "workspace_change_validator"
    is_response_review = is_parser_review or is_workspace_change_review
    if is_workspace_change_review:
        dialog.setWindowTitle(
            QCoreApplication.translate("CodegenDialogs", "Изменения не применены")
        )
    elif is_parser_review:
        dialog.setWindowTitle(
            QCoreApplication.translate("CodegenDialogs", "Проверка ответа LLM")
        )
    else:
        dialog.setWindowTitle(
            QCoreApplication.translate("CodegenDialogs", "Ошибка валидации кода")
        )
    dialog.setMinimumSize(900, 650)

    layout = QVBoxLayout(dialog)

    errors = error_info.get("errors")
    if not isinstance(errors, list):
        errors = []
    errors = [str(e) for e in errors if str(e).strip()]

    if is_workspace_change_review:
        headline = QCoreApplication.translate("CodegenDialogs",
            "Screph Code завершил запрос, но целевой файл не обновился:",
        )
    elif is_parser_review:
        headline = QCoreApplication.translate("CodegenDialogs",
            "LLM вернул спорный ответ, который не удалось уверенно распознать как код:",
        )
    else:
        headline = QCoreApplication.translate("CodegenDialogs",
            "LLM сгенерировал код с ошибкой валидации:",
        )
    error_message = error_info.get("error") or QCoreApplication.translate(
        "CodegenDialogs",
        "Unknown error",
    )
    error_label = QLabel(
        # Keep translated fragments outside HTML f-string expressions so lupdate sees them.
        f"<b>{headline}</b><br>"
        f"{error_message}<br><br>"
        + QCoreApplication.translate("CodegenDialogs", "Выберите действие:")
    )
    error_label.setWordWrap(True)
    layout.addWidget(error_label)

    if errors:
        errors_header = QHBoxLayout()
        errors_caption = QCoreApplication.translate("CodegenDialogs", "Ошибки:")
        errors_label = QLabel(f"<b>{errors_caption}</b>")
        errors_header.addWidget(errors_label)
        errors_header.addStretch(1)
        copy_errors_btn = QPushButton(
            QCoreApplication.translate("CodegenDialogs", "Копировать ошибки")
        )
        errors_header.addWidget(copy_errors_btn)
        layout.addLayout(errors_header)

        errors_view = QTextEdit(dialog)
        errors_view.setReadOnly(True)
        errors_view.setFontFamily("Consolas")
        errors_view.setPlainText("\n".join([f"- {e}" for e in errors]))
        errors_view.setMaximumHeight(160)
        layout.addWidget(errors_view)
    else:
        errors_view = None

    codes_label = QLabel(
        "<b>"
        + (
            QCoreApplication.translate("CodegenDialogs", "Ответ Screph Code:")
            if is_response_review
            else QCoreApplication.translate("CodegenDialogs",
                "Сгенерированный код (с ошибкой):",
            )
        )
        + "</b>"
    )
    layout.addWidget(codes_label)

    failed_preview = QTextEdit()
    failed_preview.setPlainText(failed_code)
    failed_preview.setReadOnly(True)
    failed_preview.setFontFamily("Consolas")
    layout.addWidget(failed_preview, 1)

    copy_row = QHBoxLayout()
    copy_row.addStretch(1)
    copy_code_btn = QPushButton(
        QCoreApplication.translate("CodegenDialogs", "Копировать ответ")
        if is_response_review
        else QCoreApplication.translate("CodegenDialogs", "Копировать код")
    )
    copy_row.addWidget(copy_code_btn)
    layout.addLayout(copy_row)

    button_layout = QHBoxLayout()

    retry_btn = QPushButton(
        QCoreApplication.translate("CodegenDialogs", "Повторить генерацию")
    )
    retry_btn.setStyleSheet(
        "background-color: #2196f3; color: white; font-weight: bold; padding: 10px;"
    )
    retry_btn.clicked.connect(lambda: dialog.done(2))
    retry_btn.setDefault(True)
    button_layout.addWidget(retry_btn)

    cancel_btn = QPushButton(
        QCoreApplication.translate("CodegenDialogs", "Отменить")
    )
    cancel_btn.setStyleSheet("background-color: #9e9e9e; color: white; padding: 10px;")
    cancel_btn.clicked.connect(lambda: dialog.done(0))
    button_layout.addWidget(cancel_btn)

    layout.addLayout(button_layout)

    def _copy_text(text: str) -> None:
        app = QApplication.instance()
        if app is None:
            return
        cb = app.clipboard()
        if cb is None:
            return
        cb.setText(text or "")

    def _copy_errors() -> None:
        if not errors:
            return
        _copy_text("\n".join([str(e) for e in errors]))

    def _copy_code() -> None:
        _copy_text(failed_code)

    copy_code_btn.clicked.connect(_copy_code)
    if errors and errors_view is not None:
        copy_errors_btn.clicked.connect(_copy_errors)

    return dialog.exec()


def show_preflight_error_dialog(parent, report: Dict[str, Any]) -> int:
    dialog = QDialog(parent)
    dialog.setWindowTitle(
        QCoreApplication.translate("CodegenDialogs",
            "Проверка перед запуском не пройдена",
        )
    )
    dialog.setMinimumSize(900, 680)

    layout = QVBoxLayout(dialog)

    script_path = str(report.get("script_path") or "").strip()
    errors = [str(e) for e in list(report.get("errors") or []) if str(e).strip()]
    warnings = [str(e) for e in list(report.get("warnings") or []) if str(e).strip()]
    suggestions = [str(e) for e in list(report.get("suggestions") or []) if str(e).strip()]
    preview = str(report.get("script_preview") or "").strip()

    header = QLabel(
        "<b>"
        + QCoreApplication.translate("CodegenDialogs",
            "Проверка перед запуском нашла проблемы в скрипте.",
        )
        + "</b><br><br>"
        + QCoreApplication.translate("CodegenDialogs",
            "Отправьте замечания в Screph Code для исправления кода или отмените запуск.",
        )
    )
    header.setWordWrap(True)
    layout.addWidget(header)

    if script_path:
        path_label = QLabel(
            QCoreApplication.translate("CodegenDialogs", "Файл: ") + script_path
        )
        path_label.setWordWrap(True)
        layout.addWidget(path_label)

    if errors:
        errors_caption = QCoreApplication.translate(
            "CodegenDialogs",
            "Почему запуск остановлен:",
        )
        errors_label = QLabel(f"<b>{errors_caption}</b>")
        layout.addWidget(errors_label)
        errors_view = QTextEdit(dialog)
        errors_view.setReadOnly(True)
        errors_view.setFontFamily("Consolas")
        errors_view.setMaximumHeight(160)
        errors_view.setPlainText("\n".join([f"- {e}" for e in errors]))
        layout.addWidget(errors_view)

    if suggestions:
        suggestions_caption = QCoreApplication.translate(
            "CodegenDialogs",
            "Что нужно исправить:",
        )
        suggestions_label = QLabel(f"<b>{suggestions_caption}</b>")
        layout.addWidget(suggestions_label)
        suggestions_view = QTextEdit(dialog)
        suggestions_view.setReadOnly(True)
        suggestions_view.setFontFamily("Consolas")
        suggestions_view.setMaximumHeight(140)
        suggestions_view.setPlainText("\n".join([f"- {e}" for e in suggestions]))
        layout.addWidget(suggestions_view)

    if warnings:
        warnings_caption = QCoreApplication.translate(
            "CodegenDialogs",
            "Дополнительно:",
        )
        warnings_label = QLabel(f"<b>{warnings_caption}</b>")
        layout.addWidget(warnings_label)
        warnings_view = QTextEdit(dialog)
        warnings_view.setReadOnly(True)
        warnings_view.setFontFamily("Consolas")
        warnings_view.setMaximumHeight(110)
        warnings_view.setPlainText("\n".join([f"- {e}" for e in warnings]))
        layout.addWidget(warnings_view)

    preview_caption = QCoreApplication.translate(
        "CodegenDialogs",
        "Проверяемый текст сценария:",
    )
    preview_label = QLabel(f"<b>{preview_caption}</b>")
    layout.addWidget(preview_label)
    preview_view = QTextEdit(dialog)
    preview_view.setReadOnly(True)
    preview_view.setFontFamily("Consolas")
    preview_view.setPlainText(
        preview
        or QCoreApplication.translate("CodegenDialogs",
            "(файл пуст или не удалось прочитать содержимое)",
        )
    )
    layout.addWidget(preview_view, 1)

    button_row = QHBoxLayout()
    fix_btn = QPushButton(
        QCoreApplication.translate("CodegenDialogs", "Исправить через Screph Code")
    )
    fix_btn.setDefault(True)
    fix_btn.clicked.connect(lambda: dialog.done(2))
    button_row.addWidget(fix_btn)
    button_row.addStretch(1)
    close_btn = QPushButton(
        QCoreApplication.translate("CodegenDialogs", "Отмена")
    )
    close_btn.clicked.connect(lambda: dialog.done(0))
    button_row.addWidget(close_btn)
    layout.addLayout(button_row)

    return dialog.exec()


def show_edit_history_dialog(
    parent, entries: List[Dict[str, Any]]
) -> Optional[int]:
    if not entries:
        return None

    dialog = QDialog(parent)
    dialog.setObjectName("codegenEditHistoryDialog")
    dialog.setWindowTitle(QCoreApplication.translate("CodegenDialogs", "История правок"))
    dialog.setMinimumSize(700, 450)

    layout = QVBoxLayout(dialog)
    layout.addWidget(
        QLabel(
            QCoreApplication.translate("CodegenDialogs",
                "История хранит только правки, применённые через Screph Code.",
            )
        )
    )

    lst = QListWidget(dialog)
    lst.setObjectName("codegenEditHistoryList")
    for i, entry in enumerate(entries):
        ts = entry.get("timestamp") or ""
        msg = (entry.get("edit_message") or "").strip().splitlines()[0:1]
        msg_one = msg[0] if msg else ""
        file_path = entry.get("file_path") or ""
        text = f"{i+1}. {ts} — {msg_one}"
        if file_path:
            text += f" ({Path(file_path).name})"
        item = QListWidgetItem(text)
        item.setData(Qt.ItemDataRole.UserRole, i)
        lst.addItem(item)
    lst.setCurrentRow(len(entries) - 1)
    layout.addWidget(lst, 1)

    btn_row = QHBoxLayout()
    revert_btn = QPushButton(
        QCoreApplication.translate("CodegenDialogs", "↩️ Откатить выбранное")
    )
    set_icon_text(revert_btn, revert_btn.text(), glyph='undo')
    close_btn = QPushButton(QCoreApplication.translate("CodegenDialogs", "Закрыть"))
    btn_row.addWidget(revert_btn)
    btn_row.addStretch()
    btn_row.addWidget(close_btn)
    layout.addLayout(btn_row)

    selected_index: Dict[str, Optional[int]] = {"idx": None}

    def _revert_selected():
        item = lst.currentItem()
        if item is None:
            return
        idx = item.data(Qt.ItemDataRole.UserRole)
        if idx is None:
            return
        selected_index["idx"] = int(idx)
        dialog.accept()

    revert_btn.clicked.connect(_revert_selected)
    close_btn.clicked.connect(dialog.reject)

    dialog.exec()
    return selected_index["idx"]


def show_diff_preview_dialog(
    parent,
    before_code: str,
    after_code: str,
    title: str = "",
) -> bool:
    import difflib

    dialog = QDialog(parent)
    dialog.setWindowTitle(
        title or QCoreApplication.translate("CodegenDialogs", "Предпросмотр правок")
    )
    dialog.setMinimumSize(900, 650)

    layout = QVBoxLayout(dialog)

    label = QLabel(
        QCoreApplication.translate("CodegenDialogs", "Ниже показаны изменения. Применить их?")
    )
    label.setWordWrap(True)
    layout.addWidget(label)

    before_lines = before_code.splitlines(keepends=True)
    after_lines = after_code.splitlines(keepends=True)
    diff_text = "".join(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile="before",
            tofile="after",
            lineterm="",
        )
    )

    diff_view = QTextEdit(dialog)
    diff_view.setReadOnly(True)
    diff_view.setFontFamily("Consolas")
    diff_view.setPlainText(
        diff_text or QCoreApplication.translate("CodegenDialogs", "(изменений нет)")
    )
    layout.addWidget(diff_view, 1)

    btn_row = QHBoxLayout()
    apply_btn = QPushButton(QCoreApplication.translate("CodegenDialogs", "✅ Применить"))
    set_icon_text(apply_btn, apply_btn.text(), glyph='check', semantic='success')
    cancel_btn = QPushButton(QCoreApplication.translate("CodegenDialogs", "Отменить"))
    apply_btn.setDefault(True)
    btn_row.addWidget(apply_btn)
    btn_row.addStretch(1)
    btn_row.addWidget(cancel_btn)
    layout.addLayout(btn_row)

    result = {"apply": False}

    def _apply():
        result["apply"] = True
        dialog.accept()

    apply_btn.clicked.connect(_apply)
    cancel_btn.clicked.connect(dialog.reject)

    dialog.exec()
    return bool(result["apply"])


def show_runtime_history_dialog(
    parent,
    entries: List[Dict[str, Any]],
    *,
    open_script: Optional[Callable[[Path], None]] = None,
    open_log: Optional[Callable[[Path], None]] = None,
) -> None:
    # Source positions identify this immutable snapshot, including duplicate records.
    entries = tuple(dict(entry) for entry in entries or [])
    dialog = QDialog(parent)
    dialog.setObjectName("codegenRuntimeHistoryDialog")
    dialog.setWindowTitle(QCoreApplication.translate("CodegenDialogs", "История запусков"))
    dialog.setMinimumSize(700, 450)
    dialog.resize(980, 620)

    layout = QVBoxLayout(dialog)
    layout.addWidget(
        QLabel(
            QCoreApplication.translate("CodegenDialogs",
                "История включает запуски, остановки, ошибки перед запуском и завершения."
            )
        )
    )

    filters_row = QHBoxLayout()
    event_combo = QComboBox(dialog)
    event_combo.addItem(QCoreApplication.translate("CodegenDialogs", "Все события"), "")
    events = []
    for entry in entries or []:
        event_name = str(entry.get("event") or "").strip()
        if event_name and event_name not in events:
            events.append(event_name)
    for event_name in sorted(events):
        event_combo.addItem(event_name, event_name)
    filters_row.addWidget(QLabel(QCoreApplication.translate("CodegenDialogs", "Событие:")))
    filters_row.addWidget(event_combo)

    file_combo = QComboBox(dialog)
    file_combo.addItem(QCoreApplication.translate("CodegenDialogs", "Все файлы"), "")
    file_names = []
    for entry in entries or []:
        try:
            raw = str(entry.get("script_path") or "").strip()
            name = Path(raw).name if raw else ""
        except Exception:
            name = ""
        if name and name not in file_names:
            file_names.append(name)
    for name in sorted(file_names):
        file_combo.addItem(name, name)
    filters_row.addWidget(QLabel(QCoreApplication.translate("CodegenDialogs", "Файл:")))
    filters_row.addWidget(file_combo)

    path_filter_edit = QLineEdit(dialog)
    path_filter_edit.setObjectName("codegenRuntimeHistoryFilter")
    path_filter_edit.setPlaceholderText(
        QCoreApplication.translate("CodegenDialogs", "Фильтр по пути или ошибке")
    )
    filters_row.addWidget(path_filter_edit, 1)
    layout.addLayout(filters_row)

    lst = QListWidget(dialog)
    lst.setObjectName("codegenRuntimeHistoryList")
    details = QTextEdit(dialog)
    details.setObjectName("codegenRuntimeHistoryDetails")
    details.setReadOnly(True)
    details.setFontFamily("Consolas")
    body = _HistoryDetailsBody(dialog, lst, details)
    layout.addWidget(body, 1)

    btn_row = QHBoxLayout()
    copy_btn = QPushButton(QCoreApplication.translate("CodegenDialogs", "Копировать запись"))
    copy_btn.setObjectName("codegenRuntimeHistoryCopy")
    open_script_btn = QPushButton(
        QCoreApplication.translate("CodegenDialogs", "Открыть скрипт")
    )
    open_log_btn = QPushButton(QCoreApplication.translate("CodegenDialogs", "Открыть лог"))
    open_log_btn.setObjectName("codegenRuntimeHistoryOpenLog")
    close_btn = QPushButton(QCoreApplication.translate("CodegenDialogs", "Закрыть"))
    btn_row.addWidget(copy_btn)
    btn_row.addWidget(open_script_btn)
    btn_row.addWidget(open_log_btn)
    btn_row.addStretch(1)
    btn_row.addWidget(close_btn)
    layout.addLayout(btn_row)

    filtered: Dict[str, List[Dict[str, Any]]] = {"items": []}

    def _entry_label(entry: Dict[str, Any]) -> str:
        ts = str(entry.get("ts") or "?")
        event_name = str(entry.get("event") or "?")
        script_name = ""
        try:
            raw = str(entry.get("script_path") or "").strip()
            if raw:
                script_name = Path(raw).name
        except Exception:
            script_name = ""
        state = str(entry.get("state") or "").strip()
        parts = [ts, event_name]
        if script_name:
            parts.append(script_name)
        if state:
            parts.append(state)
        return " | ".join(parts)

    def _entry_details(entry: Dict[str, Any]) -> str:
        lines = []
        labels = {
            "ts": QCoreApplication.translate("CodegenDialogs", "Время"),
            "event": QCoreApplication.translate("CodegenDialogs", "Событие"),
            "script_path": QCoreApplication.translate("CodegenDialogs", "Файл"),
            "log_path": QCoreApplication.translate("CodegenDialogs", "Лог"),
            "pid": QCoreApplication.translate("CodegenDialogs", "PID"),
            "state": QCoreApplication.translate("CodegenDialogs", "Состояние"),
            "current_step": QCoreApplication.translate("CodegenDialogs", "Шаг"),
            "exit_code": QCoreApplication.translate("CodegenDialogs", "Код завершения"),
            "duration_s": QCoreApplication.translate("CodegenDialogs", "Длительность, сек"),
            "error_count": QCoreApplication.translate("CodegenDialogs", "Количество ошибок"),
            "last_warning": QCoreApplication.translate("CodegenDialogs", "Последнее предупреждение"),
            "last_error": QCoreApplication.translate("CodegenDialogs", "Последняя ошибка"),
        }
        for key in (
            "ts",
            "event",
            "script_path",
            "log_path",
            "pid",
            "state",
            "current_step",
            "exit_code",
            "duration_s",
            "error_count",
            "last_warning",
            "last_error",
        ):
            if key in entry and entry.get(key) not in (None, ""):
                lines.append(f"{labels.get(key, key)}: {entry.get(key)}")
        return "\n".join(lines) if lines else QCoreApplication.translate("CodegenDialogs", "Данные отсутствуют")

    def _refresh() -> None:
        current = lst.currentItem()
        selected_id = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        source_ids = []
        selected_event = str(event_combo.currentData() or "").strip()
        selected_file = str(file_combo.currentData() or "").strip()
        needle = str(path_filter_edit.text() or "").strip().lower()
        items: List[Dict[str, Any]] = []
        for source_id, entry in enumerate(entries):
            if selected_event and str(entry.get("event") or "").strip() != selected_event:
                continue
            try:
                raw = str(entry.get("script_path") or "").strip()
                script_name = Path(raw).name if raw else ""
            except Exception:
                script_name = ""
            if selected_file and script_name != selected_file:
                continue
            haystack = " ".join(
                [
                    str(entry.get("script_path") or ""),
                    str(entry.get("last_error") or ""),
                    str(entry.get("current_step") or ""),
                ]
            ).lower()
            if needle and needle not in haystack:
                continue
            items.append(entry)
            source_ids.append(source_id)

        filtered["items"] = items
        try:
            lst.blockSignals(True)
            lst.clear()
            for source_id, entry in zip(source_ids, items):
                item = QListWidgetItem(_entry_label(entry))
                item.setData(Qt.ItemDataRole.UserRole, source_id)
                lst.addItem(item)
            if items:
                lst.setCurrentRow(source_ids.index(selected_id) if selected_id in source_ids else 0)
            else:
                details.setPlainText(
                    QCoreApplication.translate("CodegenDialogs",
                        "История по выбранным фильтрам пуста.",
                    )
                )
        finally:
            try:
                lst.blockSignals(False)
            except Exception:
                pass
        _show_selected()
        _update_action_buttons()

    def _show_selected() -> None:
        row = int(lst.currentRow())
        items = filtered["items"]
        if row < 0 or row >= len(items):
            if items:
                details.setPlainText(
                    QCoreApplication.translate("CodegenDialogs", "Запись не выбрана.")
                )
            return
        details.setPlainText(_entry_details(items[row]))

    def _selected_entry() -> Optional[Dict[str, Any]]:
        row = int(lst.currentRow())
        items = filtered["items"]
        if row < 0 or row >= len(items):
            return None
        return items[row]

    def _update_action_buttons() -> None:
        entry = _selected_entry()
        copy_btn.setEnabled(entry is not None)
        script_path = str((entry or {}).get("script_path") or "").strip()
        log_path = str((entry or {}).get("log_path") or "").strip()
        open_script_btn.setEnabled(bool(open_script and script_path))
        open_log_btn.setEnabled(bool(open_log and log_path))

    def _copy_selected() -> None:
        row = int(lst.currentRow())
        items = filtered["items"]
        if row < 0 or row >= len(items):
            return
        app = QApplication.instance()
        if app is None:
            return
        cb = app.clipboard()
        if cb is None:
            return
        cb.setText(_entry_details(items[row]))

    def _open_script_selected() -> None:
        entry = _selected_entry()
        if entry is None or open_script is None:
            return
        raw = str(entry.get("script_path") or "").strip()
        if not raw:
            return
        open_script(Path(raw))

    def _open_log_selected() -> None:
        entry = _selected_entry()
        if entry is None or open_log is None:
            return
        raw = str(entry.get("log_path") or "").strip()
        if not raw:
            return
        open_log(Path(raw))

    event_combo.currentIndexChanged.connect(_refresh)
    file_combo.currentIndexChanged.connect(_refresh)
    path_filter_edit.textChanged.connect(_refresh)
    lst.currentRowChanged.connect(lambda _row: (_show_selected(), _update_action_buttons()))
    copy_btn.clicked.connect(_copy_selected)
    open_script_btn.clicked.connect(_open_script_selected)
    open_log_btn.clicked.connect(_open_log_selected)
    close_btn.clicked.connect(dialog.reject)

    _refresh()
    _show_selected()
    _update_action_buttons()
    from ui_common.non_blocking_dialogs import show_non_blocking_dialog
    show_non_blocking_dialog(dialog, owner=parent)


def show_runtime_diagnostics_dialog(
    parent,
    entries: List[Dict[str, Any]],
    load_bundle,
    *,
    open_bundle: Optional[Callable[[Path], None]] = None,
    open_log_tail: Optional[Callable[[Path], None]] = None,
    send_to_builder: Optional[Callable[[Path], None]] = None,
) -> None:
    # Source positions identify this immutable snapshot, including duplicate records.
    entries = tuple(dict(entry) for entry in entries or [])
    dialog = QDialog(parent)
    dialog.setObjectName("codegenRuntimeDiagnosticsDialog")
    dialog.setWindowTitle(
        QCoreApplication.translate("CodegenDialogs", "Диагностика запуска")
    )
    dialog.setMinimumSize(700, 450)
    dialog.resize(1100, 680)

    layout = QVBoxLayout(dialog)
    layout.addWidget(
        QLabel(
            QCoreApplication.translate("CodegenDialogs",
                "Выберите набор диагностики, чтобы посмотреть сводку, отчёт и связанные файлы."
            )
        )
    )

    filters_row = QHBoxLayout()
    state_combo = QComboBox(dialog)
    state_combo.addItem(QCoreApplication.translate("CodegenDialogs", "Все состояния"), "")
    states = []
    for entry in entries or []:
        state = str(entry.get("state") or "").strip()
        if state and state not in states:
            states.append(state)
    for state in sorted(states):
        state_combo.addItem(state, state)
    filters_row.addWidget(QLabel(QCoreApplication.translate("CodegenDialogs", "Состояние:")))
    filters_row.addWidget(state_combo)

    path_filter_edit = QLineEdit(dialog)
    path_filter_edit.setObjectName("codegenRuntimeDiagnosticsFilter")
    path_filter_edit.setPlaceholderText(
        QCoreApplication.translate("CodegenDialogs",
            "Фильтр по набору, пути или ошибке",
        )
    )
    filters_row.addWidget(path_filter_edit, 1)
    layout.addLayout(filters_row)

    lst = QListWidget(dialog)
    lst.setObjectName("codegenRuntimeDiagnosticsList")
    details = QTextEdit(dialog)
    details.setObjectName("codegenRuntimeDiagnosticsDetails")
    details.setReadOnly(True)
    details.setFontFamily("Consolas")
    body = _HistoryDetailsBody(dialog, lst, details)
    layout.addWidget(body, 1)

    btn_row = QHBoxLayout()
    copy_btn = QPushButton(QCoreApplication.translate("CodegenDialogs", "Копировать сводку"))
    copy_btn.setObjectName("codegenRuntimeDiagnosticsCopy")
    open_bundle_btn = QPushButton(
        QCoreApplication.translate("CodegenDialogs", "Открыть папку")
    )
    open_log_tail_btn = QPushButton(
        QCoreApplication.translate("CodegenDialogs", "Открыть лог")
    )
    send_to_builder_btn = QPushButton(
        QCoreApplication.translate("CodegenDialogs", "Отправить в Screph Code")
    )
    close_btn = QPushButton(QCoreApplication.translate("CodegenDialogs", "Закрыть"))
    btn_row.addWidget(copy_btn)
    btn_row.addWidget(open_bundle_btn)
    btn_row.addWidget(open_log_tail_btn)
    btn_row.addWidget(send_to_builder_btn)
    btn_row.addStretch(1)
    btn_row.addWidget(close_btn)
    layout.addLayout(btn_row)

    filtered: Dict[str, List[Dict[str, Any]]] = {"items": []}
    bundle_cache: Dict[str, Dict[str, Any]] = {}

    def _entry_label(entry: Dict[str, Any]) -> str:
        created_at = str(entry.get("created_at") or entry.get("bundle_name") or "?")
        bundle_name = str(entry.get("bundle_name") or "?")
        state = str(entry.get("state") or "").strip()
        script_name = ""
        try:
            raw = str(entry.get("script_path") or "").strip()
            if raw:
                script_name = Path(raw).name
        except Exception:
            script_name = ""
        parts = [created_at, bundle_name]
        if script_name:
            parts.append(script_name)
        if state:
            parts.append(state)
        return " | ".join(parts)

    def _selected_entry() -> Optional[Dict[str, Any]]:
        row = int(lst.currentRow())
        items = filtered["items"]
        if row < 0 or row >= len(items):
            return None
        return items[row]

    def _load_payload(entry: Dict[str, Any]) -> Dict[str, Any]:
        bundle_dir = str(entry.get("bundle_dir") or "").strip()
        if not bundle_dir:
            return {}
        cached = bundle_cache.get(bundle_dir)
        if cached is not None:
            return cached
        payload = load_bundle(Path(bundle_dir))
        if not isinstance(payload, dict):
            payload = {}
        bundle_cache[bundle_dir] = payload
        return payload

    def _resolve_bundle_file(entry: Dict[str, Any], file_name: str) -> Optional[Path]:
        payload = _load_payload(entry)
        for raw in list(payload.get("file_paths") or []):
            try:
                candidate = Path(str(raw))
            except Exception:
                continue
            if candidate.name.lower() == file_name.lower():
                return candidate
        bundle_dir = str(entry.get("bundle_dir") or "").strip()
        if not bundle_dir:
            return None
        candidate = Path(bundle_dir) / file_name
        if candidate.exists():
            return candidate
        return None

    def _bundle_details(entry: Dict[str, Any]) -> str:
        bundle_dir = str(entry.get("bundle_dir") or "").strip()
        if not bundle_dir:
            return QCoreApplication.translate("CodegenDialogs", "Путь к диагностике отсутствует.")
        payload = _load_payload(entry)
        if not payload:
            return QCoreApplication.translate("CodegenDialogs",
                "Не удалось загрузить диагностику.",
            )
        summary_text = str(payload.get("summary_text") or "").strip()
        report = payload.get("report") or {}
        files = payload.get("files") or []
        lines = [
            QCoreApplication.translate("CodegenDialogs", "Папка диагностики: {path}").format(
                path=payload.get("bundle_dir")
            ),
            QCoreApplication.translate("CodegenDialogs", "Набор: {name}").format(
                name=payload.get("bundle_name")
            ),
            "",
            QCoreApplication.translate("CodegenDialogs", "Файлы:"),
        ]
        for item in files if isinstance(files, list) else []:
            lines.append(f"- {item}")
        if summary_text:
            lines.extend(
                [
                    "",
                    QCoreApplication.translate("CodegenDialogs", "Сводка:"),
                    summary_text,
                ]
            )
        elif report:
            import json

            lines.extend(
                [
                    "",
                    QCoreApplication.translate("CodegenDialogs", "Отчёт:"),
                    json.dumps(report, ensure_ascii=False, indent=2),
                ]
            )
        return "\n".join(lines)

    def _update_action_buttons() -> None:
        entry = _selected_entry()
        copy_btn.setEnabled(entry is not None)
        bundle_dir = str((entry or {}).get("bundle_dir") or "").strip()
        log_tail_path = _resolve_bundle_file(entry, "log_tail.txt") if entry else None
        open_bundle_btn.setEnabled(bool(open_bundle and bundle_dir))
        open_log_tail_btn.setEnabled(bool(open_log_tail and log_tail_path))
        send_to_builder_btn.setEnabled(bool(send_to_builder and bundle_dir))

    def _refresh() -> None:
        current = lst.currentItem()
        selected_id = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        source_ids = []
        selected_state = str(state_combo.currentData() or "").strip()
        needle = str(path_filter_edit.text() or "").strip().lower()
        items: List[Dict[str, Any]] = []
        for source_id, entry in enumerate(entries):
            if selected_state and str(entry.get("state") or "").strip() != selected_state:
                continue
            haystack = " ".join(
                [
                    str(entry.get("bundle_name") or ""),
                    str(entry.get("script_path") or ""),
                    str(entry.get("last_error") or ""),
                ]
            ).lower()
            if needle and needle not in haystack:
                continue
            items.append(entry)
            source_ids.append(source_id)
        filtered["items"] = items
        try:
            lst.blockSignals(True)
            lst.clear()
            for source_id, entry in zip(source_ids, items):
                item = QListWidgetItem(_entry_label(entry))
                item.setData(Qt.ItemDataRole.UserRole, source_id)
                lst.addItem(item)
            if items:
                lst.setCurrentRow(source_ids.index(selected_id) if selected_id in source_ids else 0)
            else:
                details.setPlainText(
                    QCoreApplication.translate("CodegenDialogs",
                        "Наборы диагностики по выбранным фильтрам не найдены.",
                    )
                )
        finally:
            try:
                lst.blockSignals(False)
            except Exception:
                pass
        _show_selected()
        _update_action_buttons()

    def _show_selected() -> None:
        entry = _selected_entry()
        if entry is None:
            if filtered["items"]:
                details.setPlainText(
                    QCoreApplication.translate("CodegenDialogs", "Набор диагностики не выбран.")
                )
            return
        details.setPlainText(_bundle_details(entry))

    def _copy_selected() -> None:
        entry = _selected_entry()
        if entry is None:
            return
        app = QApplication.instance()
        if app is None:
            return
        cb = app.clipboard()
        if cb is None:
            return
        cb.setText(_bundle_details(entry))

    def _open_bundle_selected() -> None:
        entry = _selected_entry()
        if entry is None or open_bundle is None:
            return
        raw = str(entry.get("bundle_dir") or "").strip()
        if not raw:
            return
        open_bundle(Path(raw))

    def _open_log_tail_selected() -> None:
        entry = _selected_entry()
        if entry is None or open_log_tail is None:
            return
        log_tail_path = _resolve_bundle_file(entry, "log_tail.txt")
        if log_tail_path is None:
            return
        open_log_tail(log_tail_path)

    def _send_to_builder_selected() -> None:
        entry = _selected_entry()
        if entry is None or send_to_builder is None:
            return
        raw = str(entry.get("bundle_dir") or "").strip()
        if not raw:
            return
        send_to_builder(Path(raw))

    state_combo.currentIndexChanged.connect(_refresh)
    path_filter_edit.textChanged.connect(_refresh)
    lst.currentRowChanged.connect(lambda _row: (_show_selected(), _update_action_buttons()))
    copy_btn.clicked.connect(_copy_selected)
    open_bundle_btn.clicked.connect(_open_bundle_selected)
    open_log_tail_btn.clicked.connect(_open_log_tail_selected)
    send_to_builder_btn.clicked.connect(_send_to_builder_selected)
    close_btn.clicked.connect(dialog.reject)

    _refresh()
    _show_selected()
    _update_action_buttons()
    from ui_common.non_blocking_dialogs import show_non_blocking_dialog
    show_non_blocking_dialog(dialog, owner=parent)
