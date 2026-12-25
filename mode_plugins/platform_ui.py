"""Reusable Qt controls which a plugin explicitly contributes to the host."""
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from .api import PluginHandle
from .platforms import platform_choices, resolve_platform


class PlatformPanel(QWidget):
    def __init__(self, host, mode, context="default", *, prepare=None, open_code=None):
        super().__init__(host.parent)
        self.host, self.mode, self.context = host, mode, context
        self._prepare, self._open_code = prepare, open_code
        self._updating = False
        self._draft = False
        self._project_id = None
        self._status_key = ""
        self._status_error = ""
        self._closed = False
        self.setObjectName("modePlatformPanel")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.current_target = QLabel(self)
        self.current_target.setObjectName("modePlatformCurrentTarget")
        self.current_target.setTextFormat(Qt.TextFormat.PlainText)
        self.current_target.setWordWrap(True)
        self.configure = QPushButton(self)
        self.configure.setObjectName("modePlatformConfigure")
        row.addWidget(self.current_target, 1)
        row.addWidget(self.configure)
        self.configuration_window = QDialog(self, Qt.WindowType.Window)
        self.configuration_window.setObjectName("modePlatformWindow")
        self.configuration_window.setModal(False)
        layout = QVBoxLayout(self.configuration_window)
        self.combo = QComboBox(self.configuration_window)
        self.combo.setObjectName("modeTargetPlatform")
        layout.addWidget(self.combo)
        self.summary = QLabel(self.configuration_window)
        self.summary.setObjectName("modePlatformSummary")
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.summary)
        self.custom = QWidget(self.configuration_window)
        self.custom.setObjectName("modeCustomPlatformForm")
        form = QFormLayout(self.custom)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.name = QLineEdit(self.custom)
        self.name.setObjectName("modeCustomPlatformName")
        self.name.setMaxLength(120)
        self.instructions = QPlainTextEdit(self.custom)
        self.instructions.setObjectName("modeCustomPlatformInstructions")
        self.instructions.setMaximumHeight(100)
        self.name_label, self.instructions_label = QLabel(self.custom), QLabel(self.custom)
        form.addRow(self.name_label, self.name)
        form.addRow(self.instructions_label, self.instructions)
        self.apply = QPushButton(self.custom)
        self.apply.setObjectName("modeCustomPlatformApply")
        form.addRow(self.apply)
        layout.addWidget(self.custom)
        self.steps = QLabel(self.configuration_window)
        self.steps.setObjectName("modePlatformSteps")
        self.steps.setWordWrap(True)
        self.steps.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.steps)
        buttons = QHBoxLayout()
        self.prepare = QPushButton(self.configuration_window)
        self.prepare.setObjectName("modePlatformPrepare")
        self.code = QPushButton(self.configuration_window)
        self.code.setObjectName("modePlatformCode")
        buttons.addWidget(self.prepare)
        buttons.addWidget(self.code)
        layout.addLayout(buttons)
        self.status = QLabel(self.configuration_window)
        self.status.setObjectName("modePlatformStatus")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.close_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self.configuration_window)
        self.close_buttons.setObjectName("modePlatformWindowButtons")
        self.close_buttons.rejected.connect(self.configuration_window.close)
        layout.addWidget(self.close_buttons)
        self.configure.clicked.connect(self.show_configuration)
        self.combo.currentIndexChanged.connect(self._changed)
        self.apply.clicked.connect(self._save_custom)
        self.name.textEdited.connect(self._custom_edited)
        self.instructions.textChanged.connect(self._custom_edited)
        self.prepare.clicked.connect(lambda: self._run("prepare"))
        self.code.clicked.connect(lambda: self._run("open_code"))
        self.retranslate_ui()

    def _service(self):
        return self.host.service("project.target")

    def show_configuration(self):
        self.refresh()
        if self._closed or self.isHidden():
            return
        self.configuration_window.show()
        self.configuration_window.raise_()
        self.configuration_window.activateWindow()
        self.combo.setFocus(Qt.FocusReason.OtherFocusReason)

    def hideEvent(self, event):
        # Inactive mounts are hidden by the host without a refresh callback.
        # A top-level child window must not outlive that visible contribution.
        self.configuration_window.close()
        super().hideEvent(event)

    def shutdown(self):
        self._closed = True
        self.configuration_window.close()
        self.hide()

    def refresh(self):
        if self._closed:
            return
        self._updating = True
        try:
            service = self._service()
            self.setVisible(service.location() == (self.mode, self.context))
            if self.isHidden():
                self.configuration_window.close()
                return
            identity = service.project_identity()
            if identity != self._project_id:
                self._project_id, self._draft = identity, False
                self._show_status("")
            selection = service.current()
            self.current_target.setText(self.tr("Цель: {name}").format(name=selection["platform_id"]))
            # Ordinary image/selection refreshes must not discard a form draft.
            if not self._draft:
                self._populate(selection["platform_id"])
                self.name.setText(selection.get("custom_name", ""))
                self.instructions.setPlainText(selection.get("custom_instructions", ""))
                self.custom.setVisible(selection["platform_id"] == "custom")
            spec = resolve_platform(self.mode, self.context, selection)
            title = spec.title if spec.id == "custom" else QCoreApplication.translate(spec.translation_context, spec.title)
            self.current_target.setText(self.tr("Цель: {name}").format(name=title))
            self.summary.setText(self.tr("Подготовка интеграции по требованиям пользователя.") if self.combo.currentData() == "custom"
                                 else QCoreApplication.translate(spec.translation_context, spec.summary))
            self.prepare.setEnabled(not self._draft)
            self.code.setEnabled(not self._draft)
        except (ValueError, RuntimeError, AttributeError) as exc:
            # Keep the selector usable so an unavailable saved target can be
            # replaced explicitly. A failed read never selects the first row.
            self._show_status("error", exc)
            if str(exc) == "extension_context_inactive":
                self.hide()
                self.configuration_window.close()
            self.prepare.setEnabled(False)
            self.code.setEnabled(False)
            if not self.combo.count():
                try:
                    self._populate("")
                except RuntimeError:
                    self.setVisible(False)
        finally:
            self._updating = False

    def _populate(self, selected):
        self.combo.clear()
        for spec in platform_choices(self.mode, self.context):
            self.combo.addItem(QCoreApplication.translate(spec.translation_context, spec.title), spec.id)
        self.combo.addItem(self.tr("Своя платформа…"), "custom")
        index = self.combo.findData(selected)
        if index < 0:
            self.combo.addItem(self.tr("Недоступно: {name}").format(name=selected) if selected
                               else self.tr("Выберите платформу"), selected)
            index = self.combo.count() - 1
        self.combo.setCurrentIndex(index)

    def _custom_edited(self):
        if self._updating or self.combo.currentData() != "custom":
            return
        self._draft = True
        self.prepare.setEnabled(False)
        self.code.setEnabled(False)
        self._show_status("draft")

    def _changed(self, _index):
        if self._updating:
            return
        selected = self.combo.currentData()
        self.custom.setVisible(selected == "custom")
        if selected == "custom":
            self._draft = True
            self.summary.setText(self.tr("Подготовка интеграции по требованиям пользователя."))
            self.prepare.setEnabled(False)
            self.code.setEnabled(False)
            self._show_status("custom")
        elif selected:
            self._draft = False
            self._select({"platform_id": selected})

    def _save_custom(self):
        self._select({"platform_id": "custom", "custom_name": self.name.text(),
                      "custom_instructions": self.instructions.toPlainText()})

    def _select(self, selection):
        try:
            service = self._service()
            self._check_project(service)
            service.select(selection)
            self._draft = False
            self._show_status("selected")
            self.refresh()
        except (ValueError, RuntimeError) as exc:
            self.refresh()
            self._show_status("error", exc)

    def _run(self, action):
        try:
            service = self._service()
            self._check_project(service)
            if self._draft:
                self._show_status("draft")
                return
            callback = self._prepare if action == "prepare" else self._open_code
            result = callback() if callback is not None else getattr(service, action)()
            if result is False:
                self._show_status("incomplete")
            elif callback is None:
                self._show_status("prepared")
        except (ValueError, RuntimeError, OSError) as exc:
            self._show_status("error", exc)

    def _show_status(self, key, error=""):
        self._status_key, self._status_error = key, str(error)
        self._refresh_status()

    def _refresh_status(self):
        messages = {
            "": "",
            "draft": self.tr("Сохраните изменения требований перед подготовкой результата."),
            "custom": self.tr("Укажите название и требования, затем сохраните выбор."),
            "selected": self.tr("Платформа выбрана. Следующее сохранение подготовит проект для неё."),
            "incomplete": self.tr("Подготовка не завершена. Проверьте сообщение операции или повторите действие."),
            "prepared": self.tr("Проверьте подготовленные материалы. Открытие Code не запускает агента или оборудование."),
            "error": self._error_text(self._status_error),
        }
        self.status.setText(messages[self._status_key])

    def _error_text(self, error):
        text = str(error)
        if text.startswith("mode_platform_unavailable:"):
            return self.tr("Сохранённая платформа недоступна. Выберите доступную платформу или укажите свою.")
        return {
            "platform_custom_name_required": self.tr("Укажите название своей платформы."),
            "platform_selection_too_long": self.tr("Название ограничено 120 символами, требования — 8000 символами."),
            "extension_context_inactive": self.tr("Этот режим сейчас не активен."),
            "project_target_owner_unavailable": self.tr("Владелец проекта недоступен. Откройте проект и повторите действие."),
        }.get(text, text)

    def _check_project(self, service):
        if service.project_identity() != self._project_id:
            self.refresh()
            raise RuntimeError(self.tr("Проект изменился. Проверьте его целевую платформу и повторите действие."))

    def retranslate_ui(self):
        self.configuration_window.setWindowTitle(self.tr("Целевая платформа"))
        self.configure.setText(self.tr("Настроить"))
        self.configure.setAccessibleName(self.tr("Настроить целевую платформу"))
        self.close_buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Закрыть"))
        self.name_label.setText(self.tr("Название"))
        self.instructions_label.setText(self.tr("Формат, версия и требования"))
        self.apply.setText(self.tr("Сохранить выбор"))
        self.prepare.setText(self.tr("Подготовить результат"))
        self.code.setText(self.tr("Открыть в Code"))
        self.combo.setAccessibleName(self.tr("Целевая платформа проекта"))
        self.steps.setText(self.tr("1. Откройте изображение и настройте распознавание.\n"
                                  "2. Проверьте результат и координаты.\n"
                                  "3. Подготовьте материалы для выбранной платформы.\n"
                                  "4. Проверьте программу в целевой среде."))
        self._refresh_status()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
            # A custom draft must keep its values while the selector labels
            # change language; its ordinary refresh deliberately skips populate.
            self._updating = True
            try:
                if self.combo.count():
                    self._populate(self.combo.currentData())
            except RuntimeError:
                pass  # refresh below presents an unavailable plugin context.
            finally:
                self._updating = False
            self.refresh()
        super().changeEvent(event)


def with_platform_controls(host, handle, mode, context="default", *, prepare=None, open_code=None):
    # A later widget-construction error still releases resources already owned
    # by the plugin's workspace through the host's normal rollback path.
    host.own_lifecycle(handle)
    panel = PlatformPanel(host, mode, context, prepare=prepare, open_code=open_code)
    def refresh():
        handle.refresh()
        panel.refresh()
    def shutdown():
        panel.shutdown()
        handle.shutdown()
    combined = PluginHandle(refresh=refresh, transition_blocker=handle.transition_blocker, shutdown=shutdown)
    host.own_lifecycle(combined)
    host.add_widget(panel, slot="cv.header")
    return combined
