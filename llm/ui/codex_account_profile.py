"""Account-home preference; never reads, copies or rewrites authentication data."""

from ui_common.compact_icons import set_compact_icon

from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, Signal, Qt
from PySide6.QtWidgets import QComboBox, QFileDialog, QGridLayout, QLabel, QLineEdit, QPushButton, QWidget

from runtime.agent_hosts.codex.account_profile import existing_account_home, selected_account_profile
from runtime.agent_hosts.codex.settings import ACCOUNT_PROFILE_KEY, account_profile_setting, valid_account_profile


class CodexAccountProfileWidget(QWidget):
    profile_changed = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self.setObjectName("codexAccountProfile")
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.mode = QComboBox(self)
        self.mode.setObjectName("codexAccountProfileMode")
        self.mode.addItem("", "isolated")
        self.mode.addItem("", "existing")
        self.home = QLineEdit(self)
        self.home.setObjectName("codexAccountProfileHome")
        self.browse = QPushButton(self)
        self.browse.setObjectName("codexAccountProfileBrowse")
        self.apply = QPushButton(self)
        self.apply.setObjectName("codexAccountProfileApply")
        self.help = QLabel(self)
        self.help.setWordWrap(True)
        self.help.setTextFormat(Qt.TextFormat.PlainText)
        self.status = QLabel(self)
        self.status.setObjectName("codexAccountProfileStatus")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.mode, 0, 0, 1, 2)
        layout.addWidget(self.home, 1, 0)
        layout.addWidget(self.browse, 1, 1)
        layout.addWidget(self.help, 2, 0, 1, 2)
        layout.addWidget(self.status, 3, 0, 1, 2)
        layout.addWidget(self.apply, 4, 0, 1, 2)
        layout.setColumnStretch(0, 1)
        self.mode.currentIndexChanged.connect(self._update_draft)
        self.home.textChanged.connect(self._update_draft)
        self.browse.clicked.connect(self._browse)
        self.apply.clicked.connect(self._apply)
        self._error = ""
        self._load()
        self.retranslate_ui()

    def _load(self):
        choice = account_profile_setting(self._settings)
        with QSignalBlocker(self.mode), QSignalBlocker(self.home):
            self.mode.setCurrentIndex(self.mode.findData(choice["mode"]))
            self.home.setText(choice["home"])

    def _choice(self):
        return {"mode": self.mode.currentData(), "home": self.home.text().strip()}

    def _update_draft(self):
        existing = self.mode.currentData() == "existing"
        self.home.setVisible(existing)
        self.browse.setVisible(existing)
        profile = selected_account_profile(self._settings)
        self.apply.setEnabled(not profile.environment_override and self._choice() != account_profile_setting(self._settings))
        self.status.setText(self._error or (
            self.tr("Каталог задан средой запуска: {home}") if profile.environment_override else
            self.tr("Текущий каталог аккаунта: {home}")).format(home=str(profile.home)))

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, self.tr("Каталог основного Codex"),
                                                 self.home.text() or str(existing_account_home()))
        if folder:
            self.home.setText(folder)

    def _apply(self):
        choice = self._choice()
        self._error = ""
        if not valid_account_profile(choice):
            self._error = self.tr("Укажите абсолютный путь к каталогу Codex.")
        elif choice["mode"] == "existing" and not (
            Path(choice["home"]).expanduser() if choice["home"] else existing_account_home()).is_dir():
            self._error = self.tr("Каталог не найден. Выберите существующий каталог основного Codex.")
        elif self._settings.set_setting(ACCOUNT_PROFILE_KEY, choice) is False:
            self._error = self.tr("Не удалось сохранить выбранный профиль Codex.")
        else:
            self._load()
            self.profile_changed.emit()
        self._update_draft()

    def retranslate_ui(self):
        self.mode.setItemText(0, self.tr("Отдельный профиль Screph"))
        self.mode.setItemText(1, self.tr("Использовать основной профиль Codex"))
        self.mode.setAccessibleName(self.tr("Профиль аккаунта Codex"))
        self.home.setAccessibleName(self.tr("Каталог основного Codex"))
        self.home.setPlaceholderText(str(existing_account_home()))
        set_compact_icon(self.browse, self.tr("Выбрать каталог профиля Codex"), glyph="folder-open")
        self.apply.setText(self.tr("Применить для новых запросов"))
        self.help.setText(self.tr(
            "Основной профиль использует существующий вход, config.toml и хранилище сессий Codex. "
            "Вход и выход из общего аккаунта действуют и в основном Codex. Настройки не копируются. "
            "Модель, разрешения инструментов и режим выполнения в Screph задаются настройками Screph. "
            "Запущенные задачи сохраняют свой профиль; для другого профиля создайте новый чат."))
        self._update_draft()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
