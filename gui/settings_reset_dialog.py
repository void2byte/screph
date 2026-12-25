"""Review an explicit settings reset and retain its persistence receipt."""

import json
import sqlite3

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QPushButton,
    QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _compact(value):
    text = json.dumps(value, ensure_ascii=False, default=str).replace("\n", " ")
    return text if len(text) <= 160 else text[:157] + "…"


class SettingsResetDialog(QDialog):
    def __init__(self, manager, host=None, parent=None, *, service=None):
        super().__init__(parent)
        if service is None:
            from settings_modules.application_reset import ApplicationSettingsReset
            service = ApplicationSettingsReset(manager, host=host)
        self.service = service
        self.host = host
        self.preview = None
        self.result = None
        self.last_result = None
        self._error = None
        self.setObjectName("settingsResetDialog")
        self.setModal(False)
        self.resize(1000, 700)
        layout = QVBoxLayout(self)
        self.scope_label = QLabel(self)
        self.scope_label.setWordWrap(True)
        layout.addWidget(self.scope_label)
        splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.review_tabs = QTabWidget(splitter)
        self.review_tabs.setObjectName("settingsResetReviewTabs")
        self.changes_tree = QTreeWidget(self.review_tabs)
        self.changes_tree.setObjectName("settingsResetChanges")
        self.changes_tree.setColumnCount(5)
        self.scope_tree = QTreeWidget(self.review_tabs)
        self.scope_tree.setObjectName("settingsResetScope")
        self.scope_tree.setColumnCount(5)
        self.review_tabs.addTab(self.changes_tree, "")
        self.review_tabs.addTab(self.scope_tree, "")
        for tree in (self.changes_tree, self.scope_tree):
            tree.setUniformRowHeights(True)
            tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            tree.currentItemChanged.connect(self._show_details)
        self.details = QPlainTextEdit(splitter)
        self.details.setObjectName("settingsResetExactDetails")
        self.details.setReadOnly(True)
        splitter.addWidget(self.review_tabs)
        splitter.addWidget(self.details)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)
        self.status_label = QLabel(self)
        self.status_label.setObjectName("settingsResetStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status_label)
        actions = QHBoxLayout()
        self.refresh_button = QPushButton(self)
        self.refresh_button.setObjectName("settingsResetRefreshPreview")
        self.history_button = QPushButton(self)
        self.history_button.setObjectName("settingsResetOpenHistory")
        self.details_button = QPushButton(self)
        self.details_button.setObjectName("settingsResetShowExactDetails")
        self.receipt_button = QPushButton(self)
        self.receipt_button.setObjectName("settingsResetShowLastReceipt")
        self.confirm_button = QPushButton(self)
        self.confirm_button.setObjectName("settingsResetConfirm")
        self.cancel_button = QPushButton(self)
        self.cancel_button.setObjectName("settingsResetCancel")
        for button in (self.refresh_button, self.history_button, self.details_button,
                       self.receipt_button, self.confirm_button, self.cancel_button):
            button.setAutoDefault(False)
            button.setDefault(False)
        self.confirm_button.installEventFilter(self)
        inspection = QHBoxLayout()
        inspection.addWidget(self.history_button)
        inspection.addWidget(self.details_button)
        inspection.addWidget(self.receipt_button)
        inspection.addStretch()
        layout.addLayout(inspection)
        actions.addWidget(self.refresh_button)
        actions.addStretch()
        actions.addWidget(self.confirm_button)
        actions.addWidget(self.cancel_button)
        layout.addLayout(actions)
        self.refresh_button.clicked.connect(self.refresh_preview)
        self.history_button.clicked.connect(self._open_history)
        self.details_button.clicked.connect(self._show_all_details)
        self.receipt_button.clicked.connect(self._show_last_receipt)
        self.confirm_button.clicked.connect(self._confirm)
        self.cancel_button.clicked.connect(self.reject)
        self.retranslate_ui()
        self.refresh_preview()

    def refresh_preview(self):
        self.preview = None
        self.confirm_button.setEnabled(False)
        self.changes_tree.clear()
        self.scope_tree.clear()
        self.details.clear()
        self._error = None
        try:
            self.preview = self.service.prepare_reset()
        except (ValueError, OSError, KeyError, sqlite3.Error) as error:
            self._error = ("preview", str(error))
            self._render_status()
            return
        self.result = None
        self.cancel_button.setText(self.tr("Отмена"))
        self._render_preview()
        self.confirm_button.setEnabled(bool(self.preview.get("changes")))
        self.details.setPlainText(_json(self.preview))
        self._render_status()

    def _boundary(self, boundary):
        return {
            "owner_notification": self.tr("Уведомление владельца; применение проверяется отдельно"),
            "live": self.tr("Сразу"),
            "next_request": self.tr("Со следующего запроса или новой сессии"),
            "next_session": self.tr("В новой сессии"),
            "next_voice_session": self.tr("В следующей голосовой сессии"),
            "next_input_operation": self.tr("Со следующей операции ввода"),
            "timeline_recreation": self.tr("После пересоздания таймлайна"),
            "restart_required": self.tr("После перезапуска приложения"),
        }.get(boundary, str(boundary or self.tr("Применение не проверено")))

    def _exclusion_reason(self, reason):
        return {
            "local_state": self.tr("Локальное состояние интерфейса"),
            "secret": self.tr("Учётные данные и секреты"),
            "runtime_override": self.tr("Параметр среды исполнения"),
            "cache": self.tr("Кэш"),
            "project_state": self.tr("Состояние проекта"),
            "sensitive": self.tr("Секретное или чувствительное значение"),
            "owner_controlled": self.tr("Управляется владельцем модуля"),
            "navigation_observation": self.tr("Запомненная навигация интерфейса"),
            "registered_children": self.tr("Составное значение с отдельными настройками"),
            "account_connection": self.tr("Учётная запись или подключение"),
            "access_or_credential_policy": self.tr("Учётные данные или предпочтения прав доступа"),
            "retention_policy": self.tr("Политика хранения и удаления данных"),
            "user_progress": self.tr("Сохранённый прогресс пользователя"),
            "standalone_owner": self.tr("Отдельная конфигурация автономного модуля"),
            "user_data": self.tr("Проекты, файлы, установленные пакеты, модели, кэши и журналы"),
            "unregistered_legacy_or_external": self.tr("Незарегистрированный или внешний параметр"),
            "window_choice_requires_capture_owner": self.tr("Выбранное окно захвата; выбор принадлежит Capture"),
            "native_google_owner_disables_backend": self.tr("Параметр управляется модулем Google; серверный маршрут отключён"),
            "native_yandex_owner_disables_backend": self.tr("Параметр управляется модулем Yandex; серверный маршрут отключён"),
            "signed_punctuation_adapter_required": self.tr("Требуется подписанный адаптер пунктуации"),
            "google_owner_has_no_interim_control": self.tr("Модуль Google не предоставляет настройку промежуточных результатов"),
            "permission_preference_requires_user_ui": self.tr("Предпочтения прав доступа меняются пользователем в отдельном интерфейсе"),
            "network_exposure_requires_user": self.tr("Доступ к серверу распознавания из сети настраивает только пользователь"),
            "contains_owner_controlled_preference": self.tr("Составное значение содержит параметры, управляемые владельцем"),
        }.get(reason, str(reason))

    def _render_preview(self):
        if self.preview is None:
            return
        self.changes_tree.clear()
        self.scope_tree.clear()
        for row in self.preview.get("changes", []):
            item = QTreeWidgetItem(self.changes_tree, [str(row.get("store_id", "")),
                self._setting_label(row), _compact(row.get("before")),
                _compact(row.get("after")), self._boundary(row.get("apply_boundary"))])
            item.setData(0, Qt.ItemDataRole.UserRole, row)
        for row in self.preview.get("coverage", []):
            item = QTreeWidgetItem(self.scope_tree, [self.tr("Включено"),
                str(row.get("store_id", "")), str(row.get("key", "")),
                str(row.get("owner", "")), _compact(row.get("default"))])
            item.setData(0, Qt.ItemDataRole.UserRole, row)
        for row in self.preview.get("exclusions", []):
            item = QTreeWidgetItem(self.scope_tree, [self.tr("Исключено"),
                str(row.get("store_id", "")), str(row.get("key", "")), str(row.get("owner", "")),
                self._exclusion_reason(row.get("reason", ""))])
            item.setData(0, Qt.ItemDataRole.UserRole, row)
        for tree in (self.changes_tree, self.scope_tree):
            for index in range(tree.topLevelItemCount()):
                item = tree.topLevelItem(index)
                for column in range(tree.columnCount()):
                    item.setToolTip(column, item.text(column))
            for column, width in enumerate((120, 200, 200, 170, 250)):
                tree.setColumnWidth(column, width)

    def _setting_label(self, row):
        key = str(row.get("key", ""))
        label = str(row.get("label") or key)
        return self.tr("{} ({})").format(label, key) if label != key else key

    def _show_details(self, current, _previous):
        if current is not None:
            self.details.setPlainText(_json(current.data(0, Qt.ItemDataRole.UserRole)))

    def _show_all_details(self):
        value = self.preview if self.preview is not None else self.result
        self.details.setPlainText(_json(value) if value is not None else "")

    def _show_last_receipt(self):
        self.details.setPlainText(_json(self.last_result) if self.last_result is not None else "")

    def _confirm(self):
        if self.preview is None or not self.confirm_button.isEnabled():
            return
        preview, self.preview = self.preview, None
        self.confirm_button.setEnabled(False)
        try:
            self.result = self.service.apply_reset(preview)
        except (ValueError, OSError, KeyError, sqlite3.Error) as error:
            self._error = ("apply", str(error))
            self._render_status()
            return
        self._error = None
        self.last_result = self.result
        self.details.setPlainText(_json(self.result))
        self.cancel_button.setText(self.tr("Закрыть"))
        self._render_status()

    def _result_text(self):
        result = self.result
        headline = {
            "applied": self.tr("Сброс завершён."),
            "partial": self.tr("Сброс выполнен частично."),
            "failed": self.tr("Сброс не завершён."),
            "no_changes": self.tr("Изменений для сброса нет."),
        }.get(result.get("status"), self.tr("Результат сброса неизвестен."))
        receipts = result.get("receipts", [])
        saved = [row for row in receipts if row.get("persisted") is True]
        count = sum(sum(before.get(key) != value or key not in before
                        for key, value in row.get("after", {}).items())
                    for row in saved for before in [row.get("before", {})])
        planned = result.get("planned_stores", [])
        storage = self.tr("Сохранено изменений: {}; хранилищ: {} из {}.").format(count, len(saved), len(planned))
        if result.get("persisted") is not True and saved:
            storage += " " + self.tr("Общее сохранение не подтверждено полностью; проверьте квитанции.")
        if result.get("persisted") is not True and not saved:
            storage += " " + self.tr("Сохранение настроек не подтверждено.")
        pending = result.get("pending_boundaries", {})
        boundaries = pending or result.get("apply_boundaries", {})
        timing = ""
        if boundaries:
            timing = self.tr("Момент применения: {}.").format("; ".join(
                self._boundary(value) for value in sorted(set(boundaries.values()))))
        checkpoint = result.get("checkpoint") or {}
        point = self.tr("Контрольная точка перед сбросом: «{}».").format(checkpoint.get("name", checkpoint.get("id", ""))) if checkpoint else ""
        errors = self.tr("Ошибок: {}. Подробности в квитанции.").format(len(result.get("errors", []))) if result.get("errors") else ""
        dirty = self.tr("В памяти остались несохранённые значения; перезапустите приложение перед восстановлением контрольной точки.") if any(row.get("session_dirty") for row in receipts) else ""
        return " ".join(part for part in (headline, storage, timing, point, errors, dirty,
            self.tr("Для повторной попытки обновите предпросмотр.")) if part)

    def _render_status(self):
        self.history_button.setEnabled(bool(self.last_result and self.last_result.get("checkpoint") and self.host))
        self.receipt_button.setEnabled(self.last_result is not None)
        if self._error:
            kind, value = self._error
            if value.startswith("settings.reset.invalid_saved_value:"):
                self.status_label.setText(self.tr("Сохранённое значение «{}» не проходит проверку владельца. Исправьте его в настройках модуля и обновите предпросмотр.").format(
                    value.split(":", 1)[1]))
                return
            value = {
                "settings.reset.preview_stale": self.tr("Настройки или черновики изменились после предпросмотра"),
                "settings.reset.stale": self.tr("Настройки или черновики изменились после предпросмотра"),
                "settings.history.owner_state_stale": self.tr("Сохранённые настройки изменились; текущая сессия не синхронизирована с хранилищем"),
                "ui_draft_conflict": self.tr("В настройках модуля есть несохранённые правки"),
            }.get(value, value)
            message = (self.tr("Предпросмотр недоступен: {}. После устранения причины обновите предпросмотр.")
                       if kind == "preview" else self.tr("Сброс не завершён: {}. Требуется новый предпросмотр; автоматического повтора нет."))
            self.status_label.setText(message.format(value))
        elif self.result is not None:
            self.status_label.setText(self._result_text())
        elif self.preview is not None:
            text = self.tr("Будет изменено настроек: {}. Проверьте значения и область перед подтверждением.").format(len(self.preview.get("changes", [])))
            warnings = self.preview.get("warnings", [])
            if warnings:
                text += "\n" + "\n".join(str(warning) for warning in warnings)
            self.status_label.setText(text)

    def _open_history(self):
        if self.host is not None and self.last_result and self.last_result.get("checkpoint"):
            self.host.open_settings_history()

    def eventFilter(self, watched, event):
        if watched is self.confirm_button and event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "changes_tree"):
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Сброс настроек по умолчанию"))
        self.scope_label.setText(self.tr("Сброс охватывает обычные пользовательские настройки центрального хранилища, Input и Timeline, включая выбор провайдера и назначения ролей. Учётные данные, аккаунты и сохранённые профили подключений, проекты и файлы, пакеты и модели, кэши и журналы, локальный вид окон, предпочтения прав доступа, политики хранения данных и выбранное окно захвата исключены. Перед записью сохраняется контрольная точка. Полный список ключей и причин исключения доступен в области сброса."))
        self.review_tabs.setTabText(0, self.tr("Изменения"))
        self.review_tabs.setTabText(1, self.tr("Область сброса и исключения"))
        self.changes_tree.setHeaderLabels([self.tr("Хранилище"), self.tr("Настройка"), self.tr("Сейчас"), self.tr("По умолчанию"), self.tr("Момент применения")])
        self.scope_tree.setHeaderLabels([self.tr("Участие"), self.tr("Хранилище"), self.tr("Ключ"), self.tr("Владелец"), self.tr("Исходное значение / причина")])
        self.details.setAccessibleName(self.tr("Точные сведения предпросмотра или квитанции"))
        self.refresh_button.setText(self.tr("Обновить предпросмотр"))
        self.history_button.setText(self.tr("Контрольная точка в истории…"))
        self.details_button.setText(self.tr("Полные сведения"))
        self.receipt_button.setText(self.tr("Последняя квитанция"))
        self.confirm_button.setText(self.tr("Подтвердить сброс"))
        self.confirm_button.setToolTip(self.tr("Сбросить показанные настройки. Enter не подтверждает сброс."))
        self.cancel_button.setText(self.tr("Закрыть") if self.result is not None else self.tr("Отмена"))
        self._render_preview()
        self._render_status()
