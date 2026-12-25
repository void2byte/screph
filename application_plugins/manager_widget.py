"""Personal plugin management and the owner-composed application GUI host."""
from __future__ import annotations
from PySide6.QtCore import QEvent, Qt, QTimer, Slot
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMenuBar, QMessageBox, QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from . import authoring, preferences
from .catalog import diagnostics
from .api import runtime_diagnostics
from .delivered import applied_extensions, read_delivered
from .manifest import read_manifest
from .qt_host import QtPluginHost
from .view_page import ViewPage
from runtime.qt_jobs import QtJobController
from ui_common.application_shutdown import application_shutdown_barrier


class _CreateDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        layout = QFormLayout(self)
        self.identity = QLineEdit(self)
        self.identity.setObjectName("pluginCreateId")
        self.identity.setPlaceholderText("my-plugin")
        self.title_edit = QLineEdit(self)
        self.title_edit.setObjectName("pluginCreateTitle")
        self.objective = QPlainTextEdit(self)
        self.objective.setObjectName("pluginCreateObjective")
        self.host = QComboBox(self)
        for identity in ("code", "application", "mode", "workspace"):
            self.host.addItem("", identity)
        self.identity_label = QLabel(self)
        self.title_label = QLabel(self)
        self.host_label = QLabel(self)
        self.objective_label = QLabel(self)
        for label, field in ((self.identity_label, self.identity), (self.title_label, self.title_edit),
                             (self.host_label, self.host), (self.objective_label, self.objective)):
            label.setBuddy(field)
        layout.addRow(self.identity_label, self.identity)
        layout.addRow(self.title_label, self.title_edit)
        layout.addRow(self.host_label, self.host)
        layout.addRow(self.objective_label, self.objective)
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        layout.addRow(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Создать плагин с Агентом"))
        for index, title in enumerate((self.tr("Screph Code"), self.tr("Окно расширений"),
                                       self.tr("Selector: предметный режим"), self.tr("Рабочие области программы"))):
            self.host.setItemText(index, title)
        self.identity_label.setText(self.tr("Идентификатор"))
        self.title_label.setText(self.tr("Название"))
        self.host_label.setText(self.tr("Где появится интерфейс"))
        self.objective_label.setText(self.tr("Задача: Работа с кодом"))
        self.note.setText(self.tr("Будет создана личная папка с CDK. Агент получит черновик; отправка задачи и подключение выполняются вами."))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)


class PluginManagerDialog(QDialog):
    def __init__(self, parent=None, *, settings_manager=None, contributions=None):
        super().__init__(parent)
        self.setObjectName("applicationPluginManager")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.settings_manager = preferences._manager(settings_manager)
        self._closing = False
        self._drained = False
        self._host_drained = False
        self._jobs = {}
        self._refresh_generation = 0
        self._pending_result = QDialog.DialogCode.Rejected
        self._connections = []
        outer = QVBoxLayout(self)
        self.menu_bar = QMenuBar(self)
        self.plugin_menu = self.menu_bar.addMenu("")
        outer.setMenuBar(self.menu_bar)
        self.menu_bar.hide()
        self.pages = QTabWidget(self)
        self.pages.setObjectName("applicationPluginPages")
        outer.addWidget(self.pages)
        page = QWidget(self.pages)
        layout = QVBoxLayout(page)
        self.pages.addTab(page, "")
        self.view_page = ViewPage(self.settings_manager, self.pages)
        self.pages.addTab(self.view_page, "")
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.list_widget = QListWidget(self)
        self.list_widget.setObjectName("applicationPluginList")
        self.list_widget.currentRowChanged.connect(self._selection_changed)
        layout.addWidget(self.list_widget)
        self.details = QLabel(self)
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.details)
        row = QHBoxLayout()
        self.create_button = self._button("pluginCreate", self._create)
        self.connect_button = self._button("pluginConnect", self._connect)
        self.toggle_button = self._button("pluginToggle", self._toggle)
        self.disconnect_button = self._button("pluginDisconnect", self._disconnect)
        self.code_button = self._button("pluginOpenCode", self._open_code)
        for button in (self.create_button, self.connect_button, self.toggle_button,
                       self.disconnect_button, self.code_button):
            row.addWidget(button)
        layout.addLayout(row)
        self.status = QLabel(self)
        self.status.setObjectName("applicationPluginStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.diagnostic_details = QPlainTextEdit(self)
        self.diagnostic_details.setObjectName("applicationPluginDiagnostics")
        self.diagnostic_details.setReadOnly(True)
        self.diagnostic_details.setMaximumHeight(120)
        self.diagnostic_details.hide()
        layout.addWidget(self.diagnostic_details)
        self.workspace = QTabWidget(self)
        self.workspace.setObjectName("applicationPluginWorkspace")
        layout.addWidget(self.workspace)
        self.workspace.hide()
        footer = QHBoxLayout()
        self.refresh_button = self._button("pluginRefresh", self.refresh)
        self.close_button = self._button("pluginClose", self.close)
        footer.addWidget(self.refresh_button)
        footer.addStretch()
        footer.addWidget(self.close_button)
        outer.addLayout(footer)
        from gui.settings_plugin_port import build_plugin_services

        self.plugin_host = QtPluginHost(self, host_kind="application",
            widget_slots={"application.workspace": self._mount_widget},
            action_slots={"application.menu": self._mount_action},
            services=build_plugin_services(self.settings_manager),
            port_access={"settings.appearance": "read_only_appearance"},
            contributions=contributions)
        self._shutdown_barrier = application_shutdown_barrier()
        self._shutdown_barrier.retain(self, request_stop=lambda: self.done(QDialog.DialogCode.Rejected),
                                      is_stopped=lambda: self._drained)
        self.retranslate_ui()
        self.refresh()
        self.resize(840, 620)

    def show_page(self, name):
        if name == "view":
            self.pages.setCurrentWidget(self.view_page)

    def _button(self, name, callback):
        button = QPushButton(self)
        button.setObjectName(name)
        button.clicked.connect(callback)
        return button

    def _mount_widget(self, widget, title):
        self.workspace.addTab(widget, title)
        self.workspace.show()
        def undo():
            self.workspace.removeTab(self.workspace.indexOf(widget))
            self.workspace.setVisible(self.workspace.count() > 0)
            widget.deleteLater()
        return undo

    def _mount_action(self, action):
        self.plugin_menu.addAction(action)
        self.menu_bar.show()
        def undo():
            self.plugin_menu.removeAction(action)
            self.menu_bar.setVisible(bool(self.plugin_menu.actions()))
        return undo

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Расширения"))
        for index, title in enumerate((self.tr("Расширения"), self.tr("Вид"))):
            self.pages.setTabText(index, title)
        self.plugin_menu.setTitle(self.tr("Действия плагинов"))
        self.note.setText(self.tr("Подключайте доверенные плагины: они выполняются с правами Screph. Изменения подключения применяются после перезапуска."))
        self.create_button.setText(self.tr("Создать с Агентом…"))
        self.connect_button.setText(self.tr("Подключить папку…"))
        self.disconnect_button.setText(self.tr("Убрать из списка"))
        self.disconnect_button.setToolTip(self.tr("Удалить подключение. Папка плагина сохранится."))
        self.code_button.setText(self.tr("Открыть в Коде"))
        self.refresh_button.setText(self.tr("Обновить"))
        self.diagnostic_details.setAccessibleName(self.tr("Диагностика расширений"))
        self.close_button.setText(self.tr("Закрыть"))
        self._selection_changed()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
            self.refresh()

    def refresh(self):
        if self._closing:
            return
        previous = self._selected()
        previous_path = previous["path"] if previous else None
        self._refresh_generation += 1
        generation = self._refresh_generation
        def collect():
            connections = preferences.list_connections(self.settings_manager)
            rows = []
            for connection in connections:
                reason = ""
                title = connection["id"]
                try:
                    manifest = read_manifest(connection["path"])
                    title = manifest.title
                    if manifest.sha256 != connection["manifest_sha256"]:
                        reason = "plugin_manifest_changed_reconnect_required"
                except Exception as exc:
                    reason = f"{type(exc).__name__}: {exc}"
                rows.append((title, reason))
            received = []
            for change in applied_extensions():
                title, reason = change.extension.id, ""
                try:
                    title = read_delivered(change).title
                except Exception as exc:
                    reason = f"{type(exc).__name__}: {exc}"
                received.append((title, change.request_number, reason))
            return connections, rows, received
        def present(payload):
            if generation != self._refresh_generation:
                return
            self.list_widget.clear()
            self._connections, rows, received = payload
            for connection, (title, reason) in zip(self._connections, rows):
                if reason == "plugin_manifest_changed_reconnect_required":
                    reason = self.tr("Манифест изменён: повторите подключение")
                state = self.tr("Включён") if connection["enabled"] else self.tr("Выключен")
                item = QListWidgetItem(f"{title} — {state}")
                item.setData(Qt.ItemDataRole.UserRole, reason)
                self.list_widget.addItem(item)
            for title, number, reason in received:
                item = QListWidgetItem(self.tr("{} — Получено от разработчика").format(title))
                item.setData(Qt.ItemDataRole.UserRole, "\n".join(filter(None, (self.tr(
                    "Получено от разработчика по запросу № {}. "
                    "Включается и выключается вместе с этим изменением.").format(number), reason))))
                self.list_widget.addItem(item)
            index = next((i for i, item in enumerate(self._connections) if item["path"] == previous_path), 0)
            self.list_widget.setCurrentRow(index if self.list_widget.count() else -1)
            errors = [f"{identity}: {reason}" for identity, reason in diagnostics().items()]
            for issue in runtime_diagnostics():
                errors.append("{plugin_id} [{host_kind}:{workspace_kind} / {instance_id}] "
                              "{stage}: {error_code} ({error_type})".format(**issue))
            self.diagnostic_details.setPlainText("\n".join(errors))
            self.diagnostic_details.setVisible(bool(errors))
            self._selection_changed()
        self._submit(collect, present)
        self.view_page.refresh()

    def _selected(self):
        """The connected folder of the current row; a received extension has none."""
        row = self.list_widget.currentRow()
        return self._connections[row] if 0 <= row < len(self._connections) else None

    def _selection_changed(self, *_):
        selected = self._selected()
        for button in (self.toggle_button, self.disconnect_button, self.code_button):
            button.setEnabled(selected is not None and not self._closing and not self._jobs)
        self.toggle_button.setText(self.tr("Выключить") if selected and selected["enabled"] else self.tr("Включить"))
        item = self.list_widget.currentItem()
        lines = (selected["path"] if selected else "", item.data(Qt.ItemDataRole.UserRole) if item else "")
        self.details.setText("\n".join(filter(None, lines)) or self.tr("Подключённых личных плагинов нет."))

    def _submit(self, operation, callback):
        if self._closing:
            return
        controller = QtJobController(self)
        controller.finished.connect(self._job_finished)
        def execute(_request, token):
            token.checkpoint()
            return operation()
        request = controller.start("application_plugins.filesystem", execute, timeout_seconds=60)
        self._jobs[request.job_id] = (controller, callback)
        self.create_button.setEnabled(False)
        self.connect_button.setEnabled(False)
        self.refresh_button.setEnabled(False)
        self._selection_changed()

    @Slot(object)
    def _job_finished(self, result):
        controller, callback = self._jobs.pop(result.request.job_id)
        controller.deleteLater()
        if self._closing:
            self._finish_close()
            return
        try:
            if not result.ok:
                raise RuntimeError(result.error.message if result.error else result.status.value)
            callback(result.value)
        except Exception as exc:
            self.status.setText(self.tr("Не удалось выполнить действие: {} ").format(f"{type(exc).__name__}: {exc}"))
        self.create_button.setEnabled(not self._jobs)
        self.connect_button.setEnabled(not self._jobs)
        self.refresh_button.setEnabled(not self._jobs)
        self._selection_changed()

    def _run(self, operation):
        def saved(_result):
            self.status.setText(self.tr("Изменения сохранены. Перезапустите Screph для применения."))
            self.refresh()
        self._submit(operation, saved)

    def _connect(self):
        path = QFileDialog.getExistingDirectory(self, self.tr("Папка личного плагина"), str(authoring.default_plugins_root()))
        if not path:
            return
        def inspect():
            manifest = read_manifest(path)
            return {"root": str(manifest.root), "title": manifest.title, "sha256": manifest.sha256}
        self._submit(inspect, self._confirm_connect)

    def _confirm_connect(self, manifest):
        reply = QMessageBox.question(self, self.tr("Доверенный локальный код"),
            self.tr("Подключить «{}» из {}? После перезапуска его Python будет исполняться с правами Screph. Подключайте только проверенный вами код.").format(manifest["title"], manifest["root"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            self._run(lambda: preferences.connect_folder(manifest["root"], trusted=True,
                expected_manifest_sha256=manifest["sha256"], settings_manager=self.settings_manager))

    def _toggle(self):
        item = self._selected()
        if item:
            self._run(lambda: preferences.set_enabled(item["path"], not item["enabled"], settings_manager=self.settings_manager))

    def _disconnect(self):
        item = self._selected()
        if item:
            self._run(lambda: preferences.disconnect_folder(item["path"], settings_manager=self.settings_manager))

    def _create(self):
        dialog = _CreateDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dict(plugin_id=dialog.identity.text().strip(), title=dialog.title_edit.text().strip(),
                      objective=dialog.objective.toPlainText(), host=dialog.host.currentData(),
                      locale=self.settings_manager.get_setting("language", "ru_RU"))
        dialog.deleteLater()
        def prepare():
            receipt = authoring.prepare_authoring(**values)
            return receipt, authoring.authoring_draft(receipt["path"])
        def created(payload):
            receipt, draft = payload
            self.status.setText(self.tr("Создано: {}. Плагин ещё не подключён.").format(receipt["path"]))
            authoring.open_authoring_draft(draft, settings_manager=self.settings_manager)
        self._submit(prepare, created)

    def _open_code(self):
        item = self._selected()
        if item:
            self._submit(lambda: authoring.authoring_draft(item["path"]),
                lambda draft: authoring.open_authoring_draft(draft, settings_manager=self.settings_manager))

    def done(self, result):
        if self._drained:
            super().done(result)
            return
        if self._closing:
            return
        self._closing = True
        self._pending_result = result
        self.setEnabled(False)
        self.status.setText(self.tr("Ожидание завершения работы плагинов…"))
        for controller, _callback in self._jobs.values():
            controller.cancel("Plugin manager is closing")
        self.plugin_host.shutdown(self._host_finished)

    def _host_finished(self):
        self._host_drained = True
        self._finish_close()

    def _finish_close(self):
        if self._jobs or not self._host_drained:
            return
        self._drained = True
        self._shutdown_barrier.forget(self)
        QTimer.singleShot(0, lambda: self.done(self._pending_result))

    def closeEvent(self, event):
        if self._drained:
            super().closeEvent(event)
        else:
            event.ignore()
            self.done(QDialog.DialogCode.Rejected)


__all__ = ["PluginManagerDialog"]
