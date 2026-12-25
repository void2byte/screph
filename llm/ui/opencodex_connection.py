"""Optional proxy setup. Provider sign-in belongs to the OpenCodex dashboard."""

from ui_common.compact_icons import set_compact_icon

from PySide6.QtCore import QEvent, QUrl, Signal, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from runtime.agent_hosts.opencodex.client import OpenCodexConnection
from runtime.agent_hosts.opencodex.settings import DEFAULT_URL, normalize_url
from runtime.qt_jobs import QtJobController
from os import PathLike
from settings_modules.change_history import get_settings_history, user_settings_change


class OpenCodexConnectionPanel(QWidget):
    connection_changed = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setObjectName("openCodexConnection")
        self.settings = settings
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._finished)
        self.jobs.idle.connect(self._render_busy)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.description = QLabel(self)
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        form = QFormLayout()
        self.mode = QComboBox(self)
        self.mode.setObjectName("openCodexRuntimeMode")
        self.mode.addItem("", "managed")
        self.mode.addItem("", "external")
        self.mode.setCurrentIndex(self.mode.findData(settings.get_setting("codex_agent.opencodex.mode", "managed")))
        self.endpoint = QLineEdit(settings.get_setting("codex_agent.opencodex.base_url", DEFAULT_URL), self)
        self.endpoint.setObjectName("openCodexEndpoint")
        self.api_key = QLineEdit(self)
        self.api_key.setObjectName("openCodexApiKey")
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.mode_label, self.endpoint_label, self.key_label = QLabel(self), QLabel(self), QLabel(self)
        form.addRow(self.mode_label, self.mode)
        form.addRow(self.endpoint_label, self.endpoint)
        form.addRow(self.key_label, self.api_key)
        layout.addLayout(form)
        self.install_button, self.start_button = QPushButton(self), QPushButton(self)
        self.accounts_button, self.refresh_button = QPushButton(self), QPushButton(self)
        self.save_button, self.cancel_button = QPushButton(self), QPushButton(self)
        for button, name in ((self.install_button, "openCodexInstall"), (self.start_button, "openCodexStart"),
                             (self.accounts_button, "openCodexAccounts"), (self.refresh_button, "openCodexRefresh"),
                             (self.save_button, "openCodexSave"), (self.cancel_button, "openCodexCancel")):
            button.setObjectName(name)
        for buttons in ((self.install_button, self.start_button, self.accounts_button),
                        (self.save_button, self.refresh_button, self.cancel_button)):
            row = QHBoxLayout()
            for button in buttons:
                row.addWidget(button)
            row.addStretch(1)
            layout.addLayout(row)
        self.status = QLabel(self)
        self.status.setObjectName("openCodexStatus")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.mode.activated.connect(self._save)
        self.save_button.clicked.connect(self._save)
        self.install_button.clicked.connect(lambda: self._run("install"))
        self.start_button.clicked.connect(lambda: self._run("start"))
        self.accounts_button.clicked.connect(lambda: self._run("accounts"))
        self.refresh_button.clicked.connect(lambda: self._run("refresh"))
        self.cancel_button.clicked.connect(lambda: self.jobs.cancel())
        self._code, self._count = "", None
        self.retranslate_ui()
        self._render_busy()

    def _save(self):
        if self.jobs.is_running:
            return False
        try:
            history = get_settings_history(self.settings) if isinstance(getattr(self.settings, "settings_path", None), (str, PathLike)) else None
            with user_settings_change("opencodex.save", history=history):
                endpoint = normalize_url(self.endpoint.text())
                for key, value in (("codex_agent.opencodex.base_url", endpoint),
                                   ("codex_agent.opencodex.mode", self.mode.currentData())):
                    if self.settings.set_setting(key, value) is False:
                        raise ValueError()
                if self.api_key.text():
                    OpenCodexConnection(self.settings).save_key(self.api_key.text())
                    self.api_key.clear()
                self._code = "saved"
                self.connection_changed.emit()
        except Exception:
            self._code = "settings_failed"
            self._render_status()
            return False
        self._render_busy()
        self._render_status()
        return True

    def _run(self, operation):
        if self.jobs.is_running or not self._save():
            return
        connection = OpenCodexConnection(self.settings)

        def execute(_request, token):
            try:
                if operation == "install":
                    from runtime.dependencies.opencodex import install
                    install(cancelled=lambda: token.is_cancelled)
                    return {"code": "installed"}
                if connection.managed:
                    from runtime.agent_hosts.opencodex.service import ensure_started
                    ensure_started(cancelled=lambda: token.is_cancelled)
                if operation == "accounts":
                    connection.check_health(cancelled=lambda: token.is_cancelled)
                    return {"code": "accounts", "url": connection.base_url.removesuffix("/v1") + "/"}
                models = connection.discover(cancelled=lambda: token.is_cancelled)
                return {"code": "ready", "count": len(models)}
            except Exception as exc:
                return {"code": str(getattr(exc, "code", "opencodex_unavailable"))}

        self._code = "working"
        self.jobs.start("opencodex." + operation, execute)
        self._render_busy()
        self._render_status()

    def _finished(self, result):
        value = result.value if result.ok else {"code": "cancelled"}
        self._code, self._count = value["code"], value.get("count")
        if value.get("url"):
            QDesktopServices.openUrl(QUrl(value["url"]))
        self.connection_changed.emit()
        self._render_status()

    def _render_busy(self):
        busy = self.jobs.is_running
        managed = self.mode.currentData() == "managed"
        for widget in (self.mode, self.save_button, self.accounts_button, self.refresh_button):
            widget.setEnabled(not busy)
        self.endpoint.setEnabled(not busy and not managed)
        self.api_key.setEnabled(not busy and not managed)
        for widget in (self.endpoint, self.endpoint_label, self.api_key, self.key_label):
            widget.setVisible(not managed)
        self.install_button.setVisible(managed)
        self.start_button.setVisible(managed)
        self.install_button.setEnabled(not busy)
        self.start_button.setEnabled(not busy)
        self.cancel_button.setVisible(busy)

    def _render_status(self):
        if self._code == "ready":
            self.status.setText(self.tr("OpenCodex подключён. Доступно моделей: %1. Выберите поставщика и модель в диалоге.").replace("%1", str(self._count)))
        elif self._code == "accounts":
            self.status.setText(self.tr("Добавьте подключение в OpenCodex, затем нажмите «Обновить модели»."))
        elif self._code == "working":
            self.status.setText(self.tr("Выполняется операция OpenCodex…"))
        elif self._code == "installed":
            self.status.setText(self.tr("OpenCodex установлен. Запустите его и добавьте аккаунт или API-ключ."))
        elif self._code == "saved":
            self.status.setText(self.tr("Подключение сохранено."))
        elif self._code:
            self.status.setText(self.tr("Операция OpenCodex не выполнена. Код: %1.").replace("%1", self._code))
        else:
            self.status.setText(self.tr("OpenCodex устанавливается отдельно по вашему выбору."))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def retranslate_ui(self):
        self.description.setText(self.tr(
            "OpenCodex позволяет использовать Codex с API-моделями Claude, Gemini, Kimi, Qwen, DeepSeek, "
            "OpenRouter и локальными моделями. Он переводит протоколы, управляет подключениями, каталогом "
            "моделей и доступными у поставщиков способами входа. В его интерфейсе также доступны маршрутизация, "
            "пулы аккаунтов и статистика. Наличие подписочного входа зависит от поставщика; для Claude в стороннем "
            "приложении используйте API-ключ. Codex ведёт диалог, а инструменты и подтверждения остаются в Screph."
        ))
        self.mode_label.setText(self.tr("Сервис OpenCodex"))
        self.mode.setItemText(0, self.tr("Установить и запускать через Screph"))
        self.mode.setItemText(1, self.tr("Использовать уже запущенный сервис"))
        self.endpoint_label.setText(self.tr("Адрес API /v1"))
        self.key_label.setText(self.tr("Ключ доступа к OpenCodex"))
        self.api_key.setPlaceholderText(self.tr("Пустое поле сохраняет текущий ключ"))
        self.install_button.setText(self.tr("Установить OpenCodex"))
        self.start_button.setText(self.tr("Запустить"))
        self.accounts_button.setText(self.tr("Добавить аккаунт / API-ключ"))
        self.accounts_button.setToolTip(self.tr("Открыть интерфейс OpenCodex для управления аккаунтами и поставщиками моделей."))
        set_compact_icon(self.refresh_button, self.tr("Обновить модели"), glyph="refresh")
        self.save_button.setText(self.tr("Сохранить подключение"))
        self.cancel_button.setText(self.tr("Отмена"))
        self._render_status()
