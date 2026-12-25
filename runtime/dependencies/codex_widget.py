"""Shared, application-owned Codex installation job for every settings surface."""
from __future__ import annotations

from contextvars import copy_context
from ui_common import notifications
from ui_common.information_popover import InformationButton

from pathlib import Path

from PySide6.QtCore import QObject, QEvent, Signal, Slot, Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QToolButton,
    QWidget,
)

from runtime.qt_jobs import JobStatus, QtJobController
from settings_modules.history_ui_actions import user_settings_action
from . import codex
from .codex_discovery import CodexDiscovery, CodexInstallation, discover_installation
from .manifest import SOURCE_LOCAL, default_runtime_dependency_manifest


class CodexRuntimeController(QObject):
    changed = Signal()
    selection_changed = Signal()
    progress = Signal(int)

    def __init__(self, settings, parent):
        super().__init__(parent)
        self.settings = settings
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._finished)
        self.jobs.started.connect(self.changed)
        self.message = ""
        self.discovery: CodexDiscovery | None = None
        self._report_failure = True
        self.percent = 0
        self.progress.connect(self._progress)

    @Slot(int)
    def _progress(self, percent):
        self.percent = percent
        self.changed.emit()

    def start(self, operation, path="", *, report_failure=True):
        if self.jobs.is_running:
            return
        self.message = ""
        self._report_failure = report_failure
        self.percent = 0
        settings = self.settings
        progress = self.progress

        def execute(_request, token):
            if operation == "discover":
                return {"operation": operation, "discovery": discover_installation(settings, checkpoint=token.checkpoint)}
            if operation in {"install", "remove", "local"}:
                codex._require_managed_platform()
            from llm.core.chatgpt import release_idle_chatgpt_runtimes
            if operation != "probe":
                release_idle_chatgpt_runtimes()
            token.checkpoint()
            if operation == "install":
                def cancelled():
                    token.checkpoint()
                    return False
                result = codex.install(cancelled=cancelled,
                                       progress=lambda _label, done, total: progress.emit(int(done * 100 / total)))
            elif operation == "remove":
                codex.remove()
                result = ""
            elif operation in {"local", "custom", "global", "skip"}:
                result = path
                if operation == "custom":
                    codex.probe(Path(path))
            else:
                result = codex.probe(codex.selected_executable(settings))
            from .service import RuntimeDependencyService
            service = RuntimeDependencyService(settings_manager=settings)
            if operation in {"install", "local", "custom"}:
                codex.choose_source(settings, custom_path=result if operation == "custom" else "")
            elif operation in {"global", "skip"}:
                service.set_component_source(codex.COMPONENT_ID, operation)
                service.set_component_enabled(codex.COMPONENT_ID, operation != "skip")
            snapshot = service.refresh_status(component_ids=(codex.COMPONENT_ID,), notify=False)
            return {"operation": operation, "path": result, "snapshot": snapshot}

        origin = copy_context()
        self.jobs.start(operation, lambda request, token: origin.run(execute, request, token),
                        timeout_seconds=60 if operation == "discover" else 900)

    @Slot(object)
    def _finished(self, result):
        failed = False
        if result.ok:
            operation = result.value["operation"]
            if operation == "discover":
                self.discovery = result.value["discovery"]
                self.changed.emit()
                return
            try:
                from .subscriptions import get_runtime_dependency_subscription_hub
                get_runtime_dependency_subscription_hub().notify(result.value["snapshot"])
                if operation in {"probe", "install", "local", "global", "custom"}:
                    component = next(row for row in result.value["snapshot"].components if row.id == codex.COMPONENT_ID)
                    failed = component.status != "valid"
                    if failed:
                        self.discovery = CodexDiscovery(error_code="runtime_unavailable")
                        self.message = component.last_error or self.tr("Выбранный Codex недоступен. Проверьте путь и версию.")
                    else:
                        self.discovery = CodexDiscovery(CodexInstallation(
                            component.path, component.version, component.selected_source))
                        self.message = self.tr("Codex проверен: {version}").format(version=component.version)
                else:
                    self.message = self.tr("Готово.")
                    self.discovery = CodexDiscovery(error_code="runtime_unavailable")
                if operation != "probe":
                    self.selection_changed.emit()
            except Exception as exc:
                failed = True
                self.message = str(exc) or self.tr("Операция не выполнена.")
        else:
            failed = result.status != JobStatus.CANCELLED
            self.message = result.error.message if result.error else self.tr("Операция не выполнена.")
        self.changed.emit()
        if failed and self._report_failure:
            notifications.warning(QApplication.activeWindow(), self.tr("Не удалось подготовить Codex"), self.message)


def runtime_controller(settings):
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("Codex runtime UI requires QApplication.")
    controllers = getattr(app, "_screph_codex_runtime_controllers", None)
    if controllers is None:
        controllers = app._screph_codex_runtime_controllers = {}
    key = id(settings)
    if key not in controllers:
        controllers[key] = CodexRuntimeController(settings, app)
    return controllers[key]


class CodexRuntimeCard(QGroupBox):
    selection_changed = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings_manager = settings
        self.controller = runtime_controller(settings)
        layout = QGridLayout(self)
        self.info_button = InformationButton(self)
        self.info_button.setObjectName("codexRuntimeInformation")
        self.path = QLineEdit(self)
        self.path.setReadOnly(True)
        self.path.setObjectName("codexSelectedExecutable")
        self.search_button = QPushButton(self)
        self.search_button.setObjectName("codexFindInstallation")
        self.search_button.clicked.connect(lambda: self.controller.start("discover"))
        self.advanced_toggle = QToolButton(self)
        self.advanced_toggle.setObjectName("codexAdvancedToggle")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced = QWidget(self)
        self.advanced.setObjectName("codexAdvancedSettings")
        advanced_layout = QGridLayout(self.advanced)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        self.advanced_toggle.toggled.connect(self._toggle_advanced)
        self._toggle_advanced(False)
        self.source = QComboBox(self)
        self.available_sources = default_runtime_dependency_manifest().component(codex.COMPONENT_ID).available_sources()
        for key in self.available_sources:
            self.source.addItem(key, key)
        self.source.activated.connect(self._source_selected)
        self.install_button = QPushButton(self)
        self.install_button.setObjectName("codexInstallManaged")
        self.browse_button = QPushButton(self)
        self.browse_button.setObjectName("codexSelectInstallation")
        self.check_button = QPushButton(self)
        self.check_button.setObjectName("codexCheckSelected")
        self.remove_button = QPushButton(self)
        self.cancel_button = QPushButton(self)
        managed_available = SOURCE_LOCAL in self.available_sources
        self.install_button.setVisible(managed_available)
        self.remove_button.setVisible(managed_available)
        self.install_button.clicked.connect(lambda: self._start_user_change("install"))
        self.browse_button.clicked.connect(self._browse)
        self.check_button.clicked.connect(lambda: self.controller.start("probe"))
        self.remove_button.clicked.connect(lambda: self._start_user_change("remove"))
        self.cancel_button.clicked.connect(lambda: self.controller.jobs.cancel())
        self.progress = QProgressBar(self)
        self.status = QLabel(self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.version_warning = QLabel(self)
        self.version_warning.setObjectName("codexVersionWarning")
        self.version_warning.setTextFormat(Qt.TextFormat.PlainText)
        self.version_warning.setWordWrap(True)
        layout.addWidget(self.path, 0, 0)
        layout.addWidget(self.search_button, 0, 1)
        layout.addWidget(self.status, 1, 0)
        layout.addWidget(self.info_button, 1, 1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.version_warning, 2, 0, 1, 2)
        layout.addWidget(self.install_button, 3, 0, 1, 2)
        layout.addWidget(self.source, 4, 0)
        layout.addWidget(self.browse_button, 4, 1)
        layout.addWidget(self.progress, 5, 0)
        layout.addWidget(self.cancel_button, 5, 1)
        layout.addWidget(self.advanced_toggle, 6, 0, 1, 2)
        layout.addWidget(self.advanced, 7, 0, 1, 2)
        advanced_layout.addWidget(self.check_button, 0, 0)
        advanced_layout.addWidget(self.remove_button, 0, 1)
        self.controller.changed.connect(self._render)
        self.controller.selection_changed.connect(self.selection_changed)
        self.retranslate_ui()

    def showEvent(self, event):
        super().showEvent(event)
        if self.controller.discovery is None and not self.controller.jobs.is_running:
            self.controller.start("discover", report_failure=False)

    @Slot(bool)
    def _toggle_advanced(self, expanded):
        self.advanced.setVisible(expanded)
        self.advanced_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    @Slot()
    def _browse(self):
        file_filter = self.tr("Codex (codex.exe)") if SOURCE_LOCAL in self.available_sources else self.tr("Все файлы (*)")
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Выберите Codex"), "", file_filter)
        if path:
            self._start_user_change("custom", path)
        else:
            self._render()

    @Slot(int)
    def _source_selected(self, index):
        source = self.source.itemData(index)
        if source == "custom":
            self._browse()
        else:
            self._start_user_change(source)

    @user_settings_action
    def _start_user_change(self, operation, path=""):
        self.controller.start(operation, path)

    def retranslate_ui(self):
        managed_available = SOURCE_LOCAL in self.available_sources
        self.setTitle(self.tr("Codex CLI для Screph"))
        self.search_button.setText(self.tr("Найти Codex"))
        self.search_button.setToolTip(self.tr("Проверить PATH и стандартные папки установки Codex."))
        self.advanced_toggle.setText(self.tr("Проверка и удаление") if managed_available else self.tr("Проверка Codex"))
        if managed_available:
            information = self.tr(
                "Рекомендуется Codex {version}. Загрузка: {size} МиБ. "
                "Отдельная установка в папку Screph: {path}. Другие установки Codex сохраняются. "
                "Приложение Codex Desktop устанавливается отдельно."
            ).format(version=codex.VERSION, size=self.locale().toString(codex.SIZE / 1024 ** 2, "f", 2),
                     path=str(codex.runtime_root()))
        else:
            information = self.tr(
                "Рекомендуется Codex {version}. Выберите установленный Codex в системном PATH "
                "или укажите исполняемый файл. Автоматическая установка на этой платформе недоступна. "
                "Приложение Codex Desktop устанавливается отдельно."
            ).format(version=codex.VERSION)
        self.info_button.set_content(self.tr("Об установке Codex для Screph"), information)
        source_titles = {"local": self.tr("Установка Screph"), "global": self.tr("Системный PATH"),
                         "custom": self.tr("Выбранный файл"), "skip": self.tr("Отключён")}
        for index in range(self.source.count()):
            self.source.setItemText(index, source_titles[self.source.itemData(index)])
        self.install_button.setText(self.tr("Скачать Codex {version} для Screph").format(version=codex.VERSION))
        self.install_button.setToolTip(self.tr(
            "Скачать рекомендуемую версию в отдельную управляемую папку и выбрать её для новых запросов Screph."
        ))
        self.browse_button.setText(self.tr("Выбрать codex.exe…") if managed_available else self.tr("Выбрать Codex…"))
        self.check_button.setText(self.tr("Проверить выбранный Codex"))
        self.remove_button.setText(self.tr("Удалить установку Screph"))
        self.remove_button.setToolTip(self.tr("Аккаунт и история Codex сохраняются."))
        self.cancel_button.setText(self.tr("Отменить"))
        self.path.setAccessibleName(self.tr("Исполняемый файл Codex"))
        self.source.setAccessibleName(self.tr("Источник Codex"))
        self._render()

    @Slot()
    def _render(self):
        from .service import RuntimeDependencyService
        controller = self.controller
        busy = controller.jobs.is_running
        policy = RuntimeDependencyService(settings_manager=controller.settings).load_policy()[codex.COMPONENT_ID]
        source = policy["selected_source"] if policy["enabled"] else "skip"
        self.source.setCurrentIndex(self.source.findData(source))
        discovery = controller.discovery
        installation = discovery.installation if discovery else None
        managed_available = SOURCE_LOCAL in self.available_sources
        warning = ""
        if installation:
            self.path.setText(installation.executable)
            self.path.setCursorPosition(0)
            self.path.setToolTip(installation.executable)
            status = self.tr("Найден Codex {version}.").format(version=installation.version)
            if not codex.is_recommended_version(installation.version):
                warning = self.tr(
                    "Найдена версия Codex {version}; рекомендуется {recommended}. Можно продолжить с выбранной версией, "
                    "но её совместимость со Screph не проверена."
                ).format(version=installation.version, recommended=codex.VERSION)
                warning += " " + (
                    self.tr("При ошибках скачайте рекомендуемую версию.") if managed_available else
                    self.tr("При ошибках выберите установленный Codex рекомендуемой версии."))
        else:
            self.path.clear()
            self.path.setToolTip("")
            if discovery and discovery.error_code == "runtime_incompatible":
                status = (self.tr("Найденный файл Codex нельзя использовать. Скачайте рекомендуемую версию или выберите другой установленный файл.")
                          if managed_available else self.tr("Найденный файл Codex нельзя использовать. Выберите исполняемый файл для архитектуры этого компьютера."))
            else:
                status = (self.tr("Codex не найден. Скачайте рекомендуемую версию или выберите установленный файл.") if managed_available else
                          self.tr("Codex не найден. Повторите поиск или выберите установленный исполняемый файл Codex."))
        self.version_warning.setText(warning)
        self.version_warning.setVisible(bool(warning))
        for widget in (self.search_button, self.source, self.install_button, self.browse_button, self.check_button, self.remove_button):
            widget.setEnabled(not busy)
        self.search_button.setEnabled(not busy and any(item != "skip" for item in self.available_sources))
        self.browse_button.setEnabled(not busy and "custom" in self.available_sources)
        self.check_button.setEnabled(not busy and source in self.available_sources and source != "skip")
        if source not in self.available_sources:
            status = self.tr("Выбранный источник Codex недоступен на этой платформе. Выберите доступный способ подключения.")
        self.cancel_button.setVisible(busy)
        self.progress.setVisible(busy)
        self.progress.setRange(0, 100 if controller.percent < 100 else 0)
        self.progress.setValue(controller.percent)
        searching = busy and controller.jobs.active_request.operation == "discover"
        self.status.setText(self.tr("Поиск установленного Codex…") if searching else
                            self.tr("Подготовка Codex…") if busy else controller.message or status)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
