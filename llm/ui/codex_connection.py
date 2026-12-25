"""Primary ChatGPT login with an optional OpenCodex section in the same card."""

from PySide6.QtCore import QEvent, QSignalBlocker, Signal, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from ui_common.information_popover import InformationButton

from runtime.agent_hosts.codex.settings import USE_DESKTOP_KEY, selected_source, use_desktop_ui
from os import PathLike
from settings_modules.change_history import get_settings_history, user_settings_change
from .chatgpt_connection import ChatGPTConnectionCard
from .opencodex_connection import OpenCodexConnectionPanel


class CodexConnectionCard(QGroupBox):
    connection_changed = Signal()
    source_selected = Signal(str)

    def __init__(self, settings, parent=None, *, source=None):
        super().__init__("Codex", parent)
        self.setObjectName("codexConnection")
        self.settings = settings
        layout = QVBoxLayout(self)
        self.source_label = QLabel(self)
        layout.addWidget(self.source_label)
        self.source = QComboBox(self)
        self.source.setObjectName("codexConnectionSource")
        self.source.addItem("ChatGPT", "chatgpt")
        self.source.addItem("OpenCodex", "opencodex")
        self.source.setCurrentIndex(self.source.findData(source or selected_source(settings)))
        layout.addWidget(self.source)
        from runtime.dependencies.codex_widget import CodexRuntimeCard
        self.runtime_card = CodexRuntimeCard(settings, self)
        layout.addWidget(self.runtime_card)
        self.account = ChatGPTConnectionCard(settings, self, runtime_card=self.runtime_card)
        self.account.connection_changed.connect(self.connection_changed)
        layout.addWidget(self.account)
        self.spoiler = QToolButton(self)
        self.spoiler.setObjectName("codexOpenCodexSpoiler")
        self.spoiler.setCheckable(True)
        self.spoiler.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        layout.addWidget(self.spoiler)
        self.opencodex = OpenCodexConnectionPanel(settings, self)
        self.opencodex.connection_changed.connect(self.connection_changed)
        layout.addWidget(self.opencodex)
        self.spoiler.toggled.connect(self._expand)
        self._expand(self.source.currentData() == "opencodex")
        self.account.setVisible(self.source.currentData() == "chatgpt")
        self.source.activated.connect(self._select)
        self.execution_toggle = QToolButton(self)
        self.execution_toggle.setObjectName("codexExecutionOptionsToggle")
        self.execution_toggle.setCheckable(True)
        self.execution_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        layout.addWidget(self.execution_toggle)
        self.execution_options = QWidget(self)
        self.execution_options.setObjectName("codexExecutionOptions")
        execution_layout = QVBoxLayout(self.execution_options)
        execution_layout.setContentsMargins(0, 0, 0, 0)
        from .codex_permissions import CodexPermissionWidget
        self.permissions = CodexPermissionWidget(settings, self.execution_options)
        self.permissions.permission_changed.connect(self.connection_changed)
        execution_layout.addWidget(self.permissions)
        self.desktop_ui = QCheckBox(self.execution_options)
        self.desktop_ui.setObjectName("codexUseDesktopUi")
        self.desktop_ui.setChecked(use_desktop_ui(settings))
        self.desktop_info = InformationButton(self.execution_options)
        self.desktop_info.setObjectName("codexDesktopInformation")
        desktop_row = QHBoxLayout()
        desktop_row.addWidget(self.desktop_ui)
        desktop_row.addWidget(self.desktop_info)
        desktop_row.addStretch(1)
        execution_layout.addLayout(desktop_row)
        self.desktop_settings = QPushButton(self.execution_options)
        self.desktop_settings.setObjectName("codexOpenDesktopSettings")
        self.desktop_settings.clicked.connect(self._open_desktop_settings)
        execution_layout.addWidget(self.desktop_settings)
        self.desktop_ui.toggled.connect(self._select_interface)
        layout.addWidget(self.execution_options)
        self.desktop_notice = QLabel(self)
        self.desktop_notice.setObjectName("codexDesktopNotice")
        self.desktop_notice.setWordWrap(True)
        self.desktop_notice.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.desktop_notice)
        self.desktop_ui.toggled.connect(lambda _: self.desktop_notice.setVisible(self.desktop_ui.isChecked()))
        self.execution_toggle.toggled.connect(self._expand_execution_options)
        self._expand_execution_options(False)
        self.retranslate_ui()

    def _select_interface(self, checked):
        history = get_settings_history(self.settings) if isinstance(getattr(self.settings, "settings_path", None), (str, PathLike)) else None
        with user_settings_change("codex.interface", history=history):
            if self.settings.set_setting(USE_DESKTOP_KEY, checked) is False:
                with QSignalBlocker(self.desktop_ui):
                    self.desktop_ui.setChecked(use_desktop_ui(self.settings))
                return
            self.connection_changed.emit()

    def _open_desktop_settings(self):
        from runtime.agent_hosts.codex.desktop import open_settings
        from runtime.dependencies.codex import CodexRuntimeError
        from ui_common import notifications
        try:
            open_settings()
        except CodexRuntimeError:
            notifications.warning(self, self.tr("Codex Desktop"), self.tr(
                "Не удалось открыть настройки. Проверьте, что официальное приложение Codex Desktop установлено."))

    @property
    def account_state(self):
        return self.account.account_state

    def _expand(self, checked):
        with QSignalBlocker(self.spoiler):
            self.spoiler.setChecked(checked)
        self.spoiler.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        self.opencodex.setVisible(checked)

    def _expand_execution_options(self, checked):
        self.execution_toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        self.execution_options.setVisible(checked)

    def _select(self):
        history = get_settings_history(self.settings) if isinstance(getattr(self.settings, "settings_path", None), (str, PathLike)) else None
        with user_settings_change("codex.source", history=history):
            source = self.source.currentData()
            if self.settings.set_setting("codex_agent.source", source) is False:
                with QSignalBlocker(self.source):
                    self.source.setCurrentIndex(self.source.findData(selected_source(self.settings)))
                return
            if source == "opencodex":
                self._expand(True)
            self.account.setVisible(source == "chatgpt")
            self.source_selected.emit(source)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def retranslate_ui(self):
        self.desktop_notice.setText(self.tr(
            "Codex Desktop: модель выбирается в Codex, сообщения нужно отправлять там вручную. "
            "Для кодовых задач ответ и статус выполнения автоматически в Screph не возвращаются. "
            "Проверьте результат в Codex; при необходимости скопируйте итог вручную."))
        self.desktop_notice.setAccessibleName(self.tr("Ограничения кодовых задач в Codex Desktop"))
        self.desktop_notice.setVisible(self.desktop_ui.isChecked())
        self.execution_toggle.setText(self.tr("Дополнительные параметры исполнения"))
        self.execution_toggle.setToolTip(self.tr("Разрешения агента и кодовых задач, запуск в Codex Desktop."))
        self.execution_toggle.setAccessibleName(self.execution_toggle.text())
        self.desktop_settings.setText(self.tr("Открыть настройки Codex Desktop…"))
        self.desktop_settings.setToolTip(self.tr(
            "Открывает настройки основного Codex. Выбранный в Screph каталог аккаунта не переключает профиль уже запущенного Desktop."))
        self.desktop_ui.setText(
            self.tr("Открывать новые задания в Codex Desktop")
        )
        self.desktop_info.set_content(self.tr("О заданиях в Codex Desktop"), self.tr(
            "Новые задания открываются в Codex Desktop: проверьте запрос и нажмите Send. "
            "Аккаунт, модель и диалоги выбираются в самом Codex Desktop. Выключите переключатель "
            "для Codex в Screph, в том числе через OpenCodex. Агент с инструментами Canvas, CV "
            "и датасетов работает в Screph. Уже открытые задания не переключаются."))
        self.source_label.setText(
            self.tr("Подключение Codex в Screph для новых диалогов и заданий")
        )
        self.source.setItemText(0, self.tr("Аккаунт ChatGPT (основной)"))
        self.source.setItemText(1, self.tr("Аккаунты и поставщики OpenCodex"))
        self.source.setAccessibleName(self.source_label.text())
        self.spoiler.setText(self.tr("Дополнительно: OpenCodex и другие модели"))
        self.account.retranslate_ui()
        self.opencodex.retranslate_ui()
        self.permissions.retranslate_ui()
