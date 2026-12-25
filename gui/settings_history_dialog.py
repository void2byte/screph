"""Modeless settings history and explicitly reviewed checkpoint restoration."""

from ui_common.compact_icons import set_compact_icon

import json
import sqlite3
from datetime import datetime

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _local_time(value) -> str:
    """A journal timestamp as local date and time, to the second.

    The journal stores instants as ISO text in UTC with microseconds
    ("2026-12-07T22:17:59.422952+00:00"). Shown raw, the column cut the text
    at the seconds and showed another time zone than the user's clock. A
    value that is not a timestamp is shown unchanged; a timestamp without a
    zone is already local.
    """
    text = str(value or "")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return text
    if moment.tzinfo is not None:
        moment = moment.astimezone()
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def _compact(value):
    text = json.dumps(value, ensure_ascii=False, default=str).replace("\n", " ")
    return text if len(text) <= 160 else text[:157] + "…"


class SettingsHistoryDialog(QDialog):
    def __init__(self, manager, host=None, parent=None, *, service=None):
        super().__init__(parent)
        if service is None:
            from settings_modules.application_history import ApplicationSettingsHistory
            service = ApplicationSettingsHistory(manager, host=host)
        self.service = service
        self._groups = []
        self._groups_by_id = {}
        self._checkpoints = []
        self._status = None
        self.restore_dialog = None
        self.setObjectName("settingsHistoryDialog")
        self.setModal(False)
        self.resize(1000, 680)
        layout = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        self.filter_label = QLabel(self)
        self.actor_filter = QComboBox(self)
        self.actor_filter.setObjectName("settingsHistoryActorFilter")
        for actor in ("all", "agent", "user"):
            self.actor_filter.addItem("", actor)
        self.refresh_button = QPushButton(self)
        self.refresh_button.setObjectName("settingsHistoryRefresh")
        toolbar.addWidget(self.filter_label)
        toolbar.addWidget(self.actor_filter)
        toolbar.addStretch()
        toolbar.addWidget(self.refresh_button)
        layout.addLayout(toolbar)
        self.scope_info = QLabel(self)
        self.scope_info.setWordWrap(True)
        layout.addWidget(self.scope_info)
        splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.history_tree = QTreeWidget(splitter)
        self.history_tree.setObjectName("settingsHistoryChanges")
        self.history_tree.setColumnCount(6)
        self.history_tree.setUniformRowHeights(True)
        self.history_tree.setWordWrap(False)
        self.history_tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.history_tree.header().setStretchLastSection(False)
        self.history_tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.history_tree.viewport().installEventFilter(self)
        self.details = QPlainTextEdit(splitter)
        self.details.setObjectName("settingsHistoryDetails")
        self.details.setReadOnly(True)
        splitter.addWidget(self.history_tree)
        splitter.addWidget(self.details)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)
        self.checkpoints_label = QLabel(self)
        layout.addWidget(self.checkpoints_label)
        self.checkpoints_list = QListWidget(self)
        self.checkpoints_list.setObjectName("settingsHistoryCheckpoints")
        layout.addWidget(self.checkpoints_list)
        checkpoint_actions = QHBoxLayout()
        self.create_button = QPushButton(self)
        self.create_button.setObjectName("settingsHistoryCreateCheckpoint")
        self.restore_button = QPushButton(self)
        self.restore_button.setObjectName("settingsHistoryPreviewRestore")
        self.restore_button.setEnabled(False)
        self.delete_checkpoint_button = QPushButton(self)
        self.delete_checkpoint_button.setObjectName("settingsHistoryDeleteCheckpoint")
        self.delete_checkpoint_button.setEnabled(False)
        checkpoint_actions.addWidget(self.create_button)
        checkpoint_actions.addWidget(self.restore_button)
        checkpoint_actions.addWidget(self.delete_checkpoint_button)
        checkpoint_actions.addStretch()
        layout.addLayout(checkpoint_actions)
        self.status_label = QLabel(self)
        self.status_label.setObjectName("settingsHistoryStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status_label)
        self.close_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.close_buttons.rejected.connect(self.close)
        layout.addWidget(self.close_buttons)
        self.actor_filter.currentIndexChanged.connect(self.refresh)
        self.refresh_button.clicked.connect(self.refresh)
        self.history_tree.currentItemChanged.connect(self._show_details)
        self.checkpoints_list.currentItemChanged.connect(
            lambda current, previous: (self.restore_button.setEnabled(current is not None),
                                      self.delete_checkpoint_button.setEnabled(current is not None)))
        self.create_button.clicked.connect(self._request_checkpoint_name)
        self.restore_button.clicked.connect(self._preview_restore)
        self.delete_checkpoint_button.clicked.connect(self._request_checkpoint_deletion)
        self.retranslate_ui()
        self.refresh()

    def _actor(self, value):
        return {"agent": self.tr("Агент"), "user": self.tr("Пользователь"),
                "system": self.tr("Система"), "unknown": self.tr("Неизвестно")}.get(value, str(value or ""))

    def _outcome(self, group):
        persisted = group.get("persisted")
        storage = (self.tr("Сохранено") if persisted is True else
                   self.tr("Не сохранено") if persisted is False else self.tr("Сохранение неизвестно"))
        if group.get("partial") or (
            (group.get("application") or {}).get("details", {}).get("persisted") is False
            and any(row.get("persisted") is True for row in group.get("writes", []))
        ):
            storage = self.tr("Сохранено частично")
        applied = (group.get("application") or {}).get("applied")
        application = {"owner_notified": self.tr("Владелец уведомлён"),
                       "failed": self.tr("Ошибка применения"),
                       "next_request": self.tr("Со следующего запроса"),
                       "restart_required": self.tr("После перезапуска"),
                       "next_input_operation": self.tr("Со следующей операции ввода"),
                       "timeline_recreation": self.tr("После пересоздания таймлайна"),
                       True: self.tr("Применено"), False: self.tr("Не применено")}.get(
                           applied, self.tr("Применение не проверено"))
        return self.tr("{}; {}").format(storage, application)

    def refresh(self, *_args):
        selected = self.checkpoints_list.currentItem()
        checkpoint_id = selected.data(Qt.ItemDataRole.UserRole) if selected else None
        try:
            self._groups = self.service.list_changes(actor=self.actor_filter.currentData())
            self._checkpoints = self.service.list_checkpoints()
        except (ValueError, OSError, KeyError, sqlite3.Error) as error:
            self._set_status("load_error", str(error))
            return
        self._render_history()
        self.checkpoints_list.clear()
        for checkpoint in self._checkpoints:
            item = QListWidgetItem(self.tr("{} — {}").format(
                checkpoint.get("name", ""), _local_time(checkpoint.get("created_at", ""))))
            item.setToolTip(str(checkpoint.get("created_at", "")))
            item.setData(Qt.ItemDataRole.UserRole, checkpoint["id"])
            self.checkpoints_list.addItem(item)
            if checkpoint["id"] == checkpoint_id:
                self.checkpoints_list.setCurrentItem(item)

    def _render_history(self):
        current = self.history_tree.currentItem()
        selected_id = current.data(0, Qt.ItemDataRole.UserRole) if current else None
        self._groups_by_id = {group["id"]: group for group in self._groups}
        self.history_tree.clear()
        self.details.clear()
        selected = None
        for group in self._groups:
            item = QTreeWidgetItem(self.history_tree, [_local_time(group.get("created_at", "")),
                self._actor(group.get("actor")), str(group.get("label", "")), "", "", self._outcome(group)])
            # A group can include hundreds of exact values and write receipts.
            # Keep it once in Python; copying it into every QVariant is quadratic.
            item.setData(0, Qt.ItemDataRole.UserRole, group["id"])
            if group.get("id") == selected_id:
                selected = item
            for change in group.get("changes", []):
                before = (self.tr("Неизвестно") if change.get("before_known") is False
                          else _compact(change.get("before")))
                child = QTreeWidgetItem(item, ["", "", str(change.get("label") or change.get("key", "")),
                    before, _compact(change.get("after")), str(change.get("apply_boundary", ""))])
                child.setData(0, Qt.ItemDataRole.UserRole, group["id"])
            item.setExpanded(True)
            for row in (item, *(item.child(index) for index in range(item.childCount()))):
                for column in range(6):
                    row.setToolTip(column, row.text(column))
            # The exact stored instant stays available under the pointer.
            item.setToolTip(0, str(group.get("created_at", "")))
        self.history_tree.setCurrentItem(selected or self.history_tree.topLevelItem(0))
        self._size_history_columns()

    def _size_history_columns(self):
        width = self.history_tree.viewport().width()
        used = 0
        for column, weight in enumerate((19, 10, 25, 13, 13, 20)):
            section = width - used if column == 5 else width * weight // 100
            self.history_tree.setColumnWidth(column, section)
            used += section

    def eventFilter(self, watched, event):
        if watched is self.history_tree.viewport() and event.type() == QEvent.Type.Resize:
            self._size_history_columns()
        return super().eventFilter(watched, event)

    def _show_details(self, current, _previous):
        group = self._groups_by_id.get(current.data(0, Qt.ItemDataRole.UserRole)) if current else None
        self.details.setPlainText(_json(group) if group is not None else "")

    def _request_checkpoint_name(self):
        dialog = QInputDialog(self)
        dialog.setObjectName("settingsCheckpointNameDialog")
        dialog.setWindowTitle(self.tr("Создать контрольную точку"))
        dialog.setLabelText(self.tr("Название контрольной точки:"))
        dialog.setInputMode(QInputDialog.InputMode.TextInput)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.textValueSelected.connect(self._create_checkpoint)
        dialog.open()

    def _create_checkpoint(self, name):
        try:
            self.service.create_checkpoint(name)
        except (ValueError, OSError, KeyError, sqlite3.Error) as error:
            self._set_status("create_error", str(error))
            return
        self.refresh()
        self._set_status("created", name)

    def _preview_restore(self):
        selected = self.checkpoints_list.currentItem()
        if selected is None:
            return
        if self.restore_dialog is not None:
            self.restore_dialog.close()
        dialog = _RestorePreviewDialog(self, selected.data(Qt.ItemDataRole.UserRole))
        self.restore_dialog = dialog
        dialog.finished.connect(lambda _result: self._release_preview(dialog))
        dialog.show()

    def _request_checkpoint_deletion(self):
        selected = self.checkpoints_list.currentItem()
        if selected is None:
            return
        checkpoint_id = selected.data(Qt.ItemDataRole.UserRole)
        prompt = QMessageBox(self)
        prompt.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        prompt.setWindowTitle(self.tr("Удаление контрольной точки"))
        prompt.setText(self.tr("Удалить выбранную контрольную точку? Настройки и история изменений сохранятся."))
        prompt.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        prompt.setDefaultButton(QMessageBox.StandardButton.No)
        def confirmed(result):
            if result != QMessageBox.StandardButton.Yes:
                return
            if self.restore_dialog is not None:
                self.restore_dialog.close()
            try:
                self.service.delete_checkpoint(checkpoint_id)
            except (ValueError, OSError, KeyError, sqlite3.Error) as error:
                self._set_status("load_error", str(error))
            self.refresh()
        prompt.finished.connect(confirmed)
        prompt.open()

    def _release_preview(self, dialog):
        if self.restore_dialog is dialog:
            self.restore_dialog = None
        dialog.deleteLater()

    def _restore_completed(self, result):
        self.refresh()
        self._set_status("restored", result)
        self.details.setPlainText(_json(result))

    def _set_status(self, kind, value):
        self._status = (kind, value)
        self._render_status()

    def _render_status(self):
        if self._status is None:
            return
        kind, value = self._status
        messages = {"load_error": self.tr("Не удалось загрузить историю: {}"),
                    "create_error": self.tr("Не удалось создать контрольную точку: {}"),
                    "created": self.tr("Контрольная точка «{}» создана.")}
        if kind != "restored":
            self.status_label.setText(messages[kind].format(value))
            return
        result = value
        status = result.get("status")
        headline = {"applied": self.tr("Восстановление завершено."),
                    "partial": self.tr("Восстановление выполнено частично."),
                    "failed": self.tr("Восстановление не выполнено.")}.get(status, self.tr("Результат восстановления неизвестен."))
        persisted = self.tr("Настройки сохранены.") if result.get("persisted") is True else (
            self.tr("Часть настроек сохранена; смотрите квитанции владельцев.")
            if any(row.get("persisted") for row in result.get("receipts", [])) else self.tr("Настройки не сохранены."))
        self.status_label.setText(self.tr("{} {} Проверьте сведения о применении к работающим модулям.").format(headline, persisted))

    def closeEvent(self, event):
        if self.restore_dialog is not None:
            self.restore_dialog.close()
        super().closeEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "history_tree"):
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("История настроек"))
        self.scope_info.setText(self.tr("История содержит новые изменения с момента включения журнала: до 500 групп и 20 контрольных точек, не более 32 МиБ. Секреты, права исполнения, состояние окон и файлы проектов в контрольные точки не входят. Старые автоматические точки вытесняются; именованные сохраняются."))
        self.filter_label.setText(self.tr("Источник:"))
        for index, label in enumerate((self.tr("Все"), self.tr("Агент"), self.tr("Пользователь"))):
            self.actor_filter.setItemText(index, label)
        self.actor_filter.setAccessibleName(self.tr("Фильтр источника изменений"))
        set_compact_icon(self.refresh_button, self.tr("Обновить"), glyph='refresh')
        self.history_tree.setHeaderLabels([self.tr("Время"), self.tr("Источник"), self.tr("Изменение"),
            self.tr("До"), self.tr("После"), self.tr("Результат / применение")])
        self.checkpoints_label.setText(self.tr("Контрольные точки настроек"))
        self.create_button.setText(self.tr("Создать контрольную точку…"))
        self.restore_button.setText(self.tr("Просмотреть восстановление…"))
        self.delete_checkpoint_button.setText(self.tr("Удалить точку…"))
        self.close_buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Закрыть"))
        self._render_history()
        self._render_status()


class _RestorePreviewDialog(QDialog):
    def __init__(self, owner, checkpoint_id):
        super().__init__(owner)
        self.owner, self.checkpoint_id = owner, checkpoint_id
        self.preview = None
        self._reason = None
        self.setModal(False)
        self.setObjectName("settingsRestorePreviewDialog")
        self.resize(940, 650)
        layout = QVBoxLayout(self)
        self.scope_label = QLabel(self)
        self.scope_label.setWordWrap(True)
        layout.addWidget(self.scope_label)
        self.changes_tree = QTreeWidget(self)
        self.changes_tree.setObjectName("settingsRestoreChanges")
        self.changes_tree.setColumnCount(5)
        layout.addWidget(self.changes_tree, 1)
        self.affected_label = QLabel(self)
        self.affected_label.setWordWrap(True)
        layout.addWidget(self.affected_label)
        self.affected_tree = QTreeWidget(self)
        self.affected_tree.setObjectName("settingsRestoreAffectedChanges")
        self.affected_tree.setColumnCount(3)
        layout.addWidget(self.affected_tree, 1)
        self.details = QPlainTextEdit(self)
        self.details.setObjectName("settingsRestoreExactDetails")
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        self.reason_label = QLabel(self)
        self.reason_label.setObjectName("settingsRestoreReason")
        self.reason_label.setTextFormat(Qt.TextFormat.PlainText)
        self.reason_label.setWordWrap(True)
        layout.addWidget(self.reason_label)
        actions = QHBoxLayout()
        self.refresh_button = QPushButton(self)
        self.refresh_button.setObjectName("settingsRestoreRefreshPreview")
        self.confirm_button = QPushButton(self)
        self.confirm_button.setObjectName("settingsRestoreConfirm")
        self.cancel_button = QPushButton(self)
        self.cancel_button.setObjectName("settingsRestoreCancel")
        actions.addWidget(self.refresh_button)
        actions.addStretch()
        actions.addWidget(self.confirm_button)
        actions.addWidget(self.cancel_button)
        layout.addLayout(actions)
        self.refresh_button.clicked.connect(self.refresh_preview)
        self.confirm_button.clicked.connect(self._confirm)
        self.cancel_button.clicked.connect(self.reject)
        self.retranslate_ui()
        self.refresh_preview()

    def refresh_preview(self):
        self.preview = None
        self.confirm_button.setEnabled(False)
        self.changes_tree.clear()
        self.affected_tree.clear()
        self.details.clear()
        try:
            self.preview = self.owner.service.prepare_restore(self.checkpoint_id)
        except (ValueError, OSError, KeyError, sqlite3.Error) as error:
            self._reason = ("preview_error", str(error))
            self._render_reason()
            return
        self._render_preview()
        self._reason = ("warnings", "\n".join(str(warning) for warning in self.preview.get("warnings", [])))
        self._render_reason()
        self.confirm_button.setEnabled(True)

    def _render_preview(self):
        if self.preview is None:
            return
        self.scope_label.setText(self.tr("Контрольная точка «{}». Восстановление охватывает все её настройки. Фильтр источника в истории не ограничивает восстановление.").format(
            self.preview.get("checkpoint", {}).get("name", self.checkpoint_id)))
        self.changes_tree.clear()
        self.affected_tree.clear()
        for change in self.preview.get("changes", []):
            QTreeWidgetItem(self.changes_tree, [str(change.get("store_id", "")),
                str(change.get("label") or change.get("key", "")), _compact(change.get("before")),
                _compact(change.get("after")), str(change.get("apply_boundary", ""))])
        for group in self.preview.get("overwritten_changes", []):
            QTreeWidgetItem(self.affected_tree, [_local_time(group.get("created_at", "")),
                self.owner._actor(group.get("actor")), str(group.get("label", ""))])
        self.details.setPlainText(_json(self.preview))
        for tree in (self.changes_tree, self.affected_tree):
            tree.resizeColumnToContents(0)
            tree.resizeColumnToContents(1)

    def _confirm(self):
        if self.preview is None:
            return
        self.confirm_button.setEnabled(False)
        try:
            result = self.owner.service.restore(self.preview)
        except (ValueError, OSError, KeyError, sqlite3.Error) as error:
            self.preview = None
            self._reason = ("restore_error", str(error))
            self._render_reason()
            return
        self.owner._restore_completed(result)
        self.accept()

    def _render_reason(self):
        if self._reason is None:
            return
        kind, value = self._reason
        if kind == "preview_error":
            value = self.tr("Предпросмотр недоступен: {}. Обновите предпросмотр после устранения причины.").format(value)
        elif kind == "restore_error":
            value = self.tr("Восстановление не выполнено: {}. Требуется новый предпросмотр.").format(value)
        self.reason_label.setText(value)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "changes_tree"):
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Подтверждение восстановления настроек"))
        self.scope_label.setText(self.tr("Восстановление охватывает все настройки контрольной точки. Фильтр источника в истории не ограничивает восстановление."))
        self.changes_tree.setHeaderLabels([self.tr("Хранилище"), self.tr("Настройка"), self.tr("Сейчас"),
            self.tr("После восстановления"), self.tr("Момент применения")])
        self.affected_label.setText(self.tr("Более поздние изменения, затронутые восстановлением, включая изменения пользователя:"))
        self.affected_tree.setHeaderLabels([self.tr("Время"), self.tr("Источник"), self.tr("Изменение")])
        set_compact_icon(self.refresh_button, self.tr("Обновить предпросмотр"), glyph='refresh')
        self.confirm_button.setText(self.tr("Подтвердить восстановление"))
        self.cancel_button.setText(self.tr("Отмена"))
        self._render_preview()
        self._render_reason()
