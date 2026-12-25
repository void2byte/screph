"""PySide6 shell for the cross-target Run and inspect controller."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from ui_common import notifications

from collections.abc import Callable, Mapping, Sequence
import json

from PySide6.QtCore import QEvent, QObject, QRectF, QTimer, Qt, Signal, Slot
from shiboken6 import isValid
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QFont,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application_plugins.window_kinds import mark_window
from runtime.workbench.controller import (
    RunInspectionController,
    RunInspectionState,
    WorkbenchLifecycle,
)
from runtime.inspection import (
    ArtifactPayloadRef,
    EphemeralPayloadHandle,
    RuntimeChannelKind,
)

from .configuration_form import RuntimeConfigurationForm
from .close_owner import RunInspectionCloser, close_destroyed_workbench
from .source_selector import SourceSelector


class _ControllerSignalBridge(QObject):
    state_changed = Signal(object)


class _RuntimeViewportLabel(QLabel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._image = QImage()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)

    def set_message(self, message: str) -> None:
        self._image = QImage()
        self.setPixmap(QPixmap())
        self.setToolTip("")
        self.setText(message)

    def set_frame(self, image: QImage, *, tooltip: str) -> None:
        self._image = image.copy()
        self.setText("")
        self.setToolTip(tooltip)
        self._update_pixmap()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_pixmap()

    def _update_pixmap(self) -> None:
        if self._image.isNull() or self.width() <= 0 or self.height() <= 0:
            return
        pixmap = QPixmap.fromImage(self._image)
        self.setPixmap(
            pixmap.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )


class RunInspectionWindow(QMainWindow):
    """Capability-driven shell; domain forms and rendering stay in adapters."""

    def __init__(
        self,
        controller: RunInspectionController,
        parent: QWidget | None = None,
        *,
        settings_manager=None,
        source_resolver=None,
        scenario_authoring_callback: Callable[[], str | None] | None = None,
        map_project=None,
    ) -> None:
        super().__init__(parent)
        self._static_ui_translations = []
        if not isinstance(controller, RunInspectionController):
            raise TypeError("controller must be a RunInspectionController")
        self.controller = controller
        self.settings_manager = settings_manager
        mark_window(self, "runtime", settings_manager)
        self._rendering = False
        self._form_target_id = ""
        self._last_event_key = None
        self._last_ack_key = None
        self._last_error = ""
        self._selected_channel_id = ""
        self._channel_items: dict[str, QTreeWidgetItem] = {}
        self._source_resolver = source_resolver
        self._map_project = map_project
        self._project_map = None
        if scenario_authoring_callback is not None and not callable(
            scenario_authoring_callback
        ):
            raise TypeError("scenario_authoring_callback must be callable")
        self._scenario_authoring_callback = scenario_authoring_callback
        self._configuration_commit_pending = False
        self._form_state_key = ""
        self._full_close_requested = False
        self._close_after_cleanup = False
        self._shutdown_admitted = False
        self._closer = RunInspectionCloser(controller)
        self._close_owner = self._closer.owner
        self._completion_poll = QTimer(self)
        self._completion_poll.setInterval(20)
        self._completion_poll.timeout.connect(self._poll_model_completion)
        self._build_ui()
        from ..agent_binding import RuntimeAgentBinding
        self._agent_binding = RuntimeAgentBinding(self, settings_manager=settings_manager)
        self._static_ui_translations.append(self._agent_binding.retranslate)
        self.agent_button.clicked.connect(self._open_agent_workspace)

        self._bridge = _ControllerSignalBridge(self._closer)
        self._bridge.state_changed.connect(self._render_state, Qt.ConnectionType.QueuedConnection)
        def publish_state(state, owner=self._close_owner, bridge=self._bridge):
            if owner.ui_retired:
                return
            try:
                if isValid(bridge):
                    bridge.state_changed.emit(state)
            except RuntimeError:
                pass  # The app-owned bridge can retire while a worker notifies.
        self._controller_subscription = controller.subscribe(publish_state)
        self._close_owner.bind_subscription(self._controller_subscription)
        self._closer.changed.connect(self._on_close_progress, Qt.ConnectionType.QueuedConnection)
        self._closer.completed.connect(self._on_close_completed, Qt.ConnectionType.QueuedConnection)
        self._closer.barrier.shutdown_started.connect(self._on_shutdown_admitted)
        self.destroyed.connect(
            lambda *_args, owner=self._close_owner, barrier=self._closer.barrier:
            close_destroyed_workbench(owner, barrier))
        self._render_state(controller.state)
        from ..plugin_host import install_runtime_plugins
        install_runtime_plugins(self)

    def _build_ui(self) -> None:
        self.setWindowTitle(self.tr("Запуск и проверка · Screph"))
        self.setMinimumSize(1100, 700)
        self.resize(1360, 840)

        central = QWidget(self)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)
        self.setCentralWidget(central)

        header = QHBoxLayout()
        self.title_label = QLabel(self.tr("Запуск и проверка"), central)
        self.title_label.setStyleSheet("font-size: 18px; font-weight: 600;")
        self.mode_label = QLabel(central)
        self.mode_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        header.addWidget(self.title_label)
        header.addStretch(1)
        header.addWidget(self.mode_label)
        self.map_button = QPushButton(self.tr("Карта проекта"), central)
        self.map_button.setObjectName("runtimeWorkbenchOpenMap")
        self.map_button.clicked.connect(self._open_project_map)
        header.addWidget(self.map_button)
        self.recognition_server_button = QPushButton(self.tr("Сервер распознавания"), central)
        self.recognition_server_button.setObjectName("runtimeWorkbenchOpenRecognitionServer")
        self.recognition_server_button.setToolTip(self.tr(
            "Панель управления сервером распознавания этого компьютера: состояние, нагрузка, устройства."))
        self.recognition_server_button.clicked.connect(self._open_recognition_server_panel)
        self._static_ui_translations.append(lambda: (
            self.recognition_server_button.setText(self.tr("Сервер распознавания")),
            self.recognition_server_button.setToolTip(self.tr(
                "Панель управления сервером распознавания этого компьютера: состояние, нагрузка, устройства."))))
        header.addWidget(self.recognition_server_button)
        self.agent_button = QPushButton(central)
        self.agent_button.setObjectName("runtimeWorkbenchOpenAgentButton")
        self.agent_button.setEnabled(False)
        header.addWidget(self.agent_button)
        root.addLayout(header)

        self.main_splitter = QSplitter(Qt.Orientation.Vertical, central)
        self.main_splitter.setChildrenCollapsible(False)
        root.addWidget(self.main_splitter, 1)

        self.workspace_splitter = QSplitter(
            Qt.Orientation.Horizontal,
            self.main_splitter,
        )
        self.workspace_splitter.setChildrenCollapsible(False)
        self.workspace_splitter.addWidget(self._build_target_panel())
        self.workspace_splitter.addWidget(self._build_viewport_panel())
        self.workspace_splitter.addWidget(self._build_inspector_panel())
        self.workspace_splitter.setStretchFactor(0, 0)
        self.workspace_splitter.setStretchFactor(1, 1)
        self.workspace_splitter.setStretchFactor(2, 0)
        self.workspace_splitter.setSizes([300, 720, 320])

        self.bottom_tabs = QTabWidget(self.main_splitter)
        self.bottom_tabs.setDocumentMode(True)
        self.event_log = QPlainTextEdit(self.bottom_tabs)
        self.event_log.setReadOnly(True)
        self.event_log.setMinimumHeight(120)
        self.diagnostic_log = QPlainTextEdit(self.bottom_tabs)
        self.diagnostic_log.setReadOnly(True)
        self.diagnostic_log.setMinimumHeight(120)
        self.problem_tree = QTreeWidget(self.bottom_tabs)
        self.problem_tree.setHeaderLabels([self.tr("Важность"), self.tr("Этап"), self.tr("Проблема")])
        self.problem_tree.setRootIsDecorated(False)
        self.problem_tree.setAlternatingRowColors(True)
        self.problem_tree.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.problem_tree.setMinimumHeight(120)
        self.bottom_tabs.addTab(self.event_log, QCoreApplication.translate('RunInspectionWindow', 'События'))
        self._static_ui_translations.append(lambda target=self.bottom_tabs, index=self.bottom_tabs.count() - 1: target.setTabText(index, QCoreApplication.translate('RunInspectionWindow', 'События')))
        self.bottom_tabs.addTab(self.diagnostic_log, QCoreApplication.translate('RunInspectionWindow', 'Диагностика'))
        self._static_ui_translations.append(lambda target=self.bottom_tabs, index=self.bottom_tabs.count() - 1: target.setTabText(index, QCoreApplication.translate('RunInspectionWindow', 'Диагностика')))
        self._problems_tab_index = self.bottom_tabs.addTab(
            self.problem_tree,
            QCoreApplication.translate('RunInspectionWindow', 'Проблемы'),
        )
        self._static_ui_translations.append(lambda target=self.bottom_tabs, index=self.bottom_tabs.count() - 1: target.setTabText(index, QCoreApplication.translate('RunInspectionWindow', 'Проблемы')))
        self.problem_tree.itemClicked.connect(self._on_problem_clicked)
        self.main_splitter.addWidget(self.workspace_splitter)
        self.main_splitter.addWidget(self.bottom_tabs)
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 0)
        self.main_splitter.setSizes([610, 180])

        controls = QHBoxLayout()
        self.attach_button = QPushButton(QCoreApplication.translate('RunInspectionWindow', 'Открыть target'), central)
        self._static_ui_translations.append(lambda target=self.attach_button: target.setText(QCoreApplication.translate('RunInspectionWindow', 'Открыть target')))
        self.detach_button = QPushButton(QCoreApplication.translate('RunInspectionWindow', 'Закрыть session'), central)
        self._static_ui_translations.append(lambda target=self.detach_button: target.setText(QCoreApplication.translate('RunInspectionWindow', 'Закрыть session')))
        self.start_button = QPushButton(QCoreApplication.translate('RunInspectionWindow', 'Запустить'), central)
        self._static_ui_translations.append(lambda target=self.start_button: target.setText(QCoreApplication.translate('RunInspectionWindow', 'Запустить')))
        self.stop_button = QPushButton(QCoreApplication.translate('RunInspectionWindow', 'Остановить'), central)
        self._static_ui_translations.append(lambda target=self.stop_button: target.setText(QCoreApplication.translate('RunInspectionWindow', 'Остановить')))
        self.refresh_button = QPushButton(QCoreApplication.translate('RunInspectionWindow', 'Обновить'), central)
        self._static_ui_translations.append(lambda target=self.refresh_button: target.setText(QCoreApplication.translate('RunInspectionWindow', 'Обновить')))
        self.stop_button.setProperty("riskAction", True)
        controls.addWidget(self.attach_button)
        controls.addWidget(self.detach_button)
        controls.addSpacing(16)
        controls.addWidget(self.start_button)
        controls.addWidget(self.stop_button)
        controls.addStretch(1)
        controls.addWidget(self.refresh_button)
        root.addLayout(controls)

        self.target_list.currentItemChanged.connect(self._on_target_changed)
        self.configuration_form.configuration_changed.connect(
            self._on_configuration_changed
        )
        self.attach_button.clicked.connect(self._open_selected_target)
        self.detach_button.clicked.connect(self._close_active_target)
        self.start_button.clicked.connect(self._start_target)
        self.stop_button.clicked.connect(self._stop_target)
        self.refresh_button.clicked.connect(self._refresh)
        self.author_scenario_button.clicked.connect(self._author_scenario)
        self.channel_tree.currentItemChanged.connect(self._on_channel_changed)
        self.source_selector.source_resolved.connect(self._on_source_resolved)
        self.source_selector.resolution_failed.connect(
            self.diagnostic_log.appendPlainText
        )

    def _build_target_panel(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(280)
        scroll.setSizePolicy(
            QSizePolicy.Policy.Minimum,
            QSizePolicy.Policy.Expanding,
        )
        content = QWidget(scroll)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(10)

        target_group = QGroupBox(self.tr("Цели запуска"), content)
        self._static_ui_translations.append(lambda: target_group.setTitle(self.tr("Цели запуска")))
        target_layout = QVBoxLayout(target_group)
        self.target_list = QListWidget(target_group)
        self.target_list.setMinimumHeight(130)
        self.target_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        target_layout.addWidget(self.target_list)
        layout.addWidget(target_group)

        source_group = QGroupBox(self.tr("Источник"), content)
        self._static_ui_translations.append(lambda: source_group.setTitle(self.tr("Источник")))
        source_layout = QVBoxLayout(source_group)
        self.source_selector = SourceSelector(
            self._source_resolver,
            source_group,
        )
        source_layout.addWidget(self.source_selector)
        layout.addWidget(source_group)

        configuration_group = QGroupBox(QCoreApplication.translate('RunInspectionWindow', 'Конфигурация'), content)
        self._static_ui_translations.append(lambda target=configuration_group: target.setTitle(QCoreApplication.translate('RunInspectionWindow', 'Конфигурация')))
        configuration_layout = QVBoxLayout(configuration_group)
        self.configuration_form = RuntimeConfigurationForm(configuration_group)
        configuration_layout.addWidget(self.configuration_form)
        self.author_scenario_button = QPushButton(
            QCoreApplication.translate('RunInspectionWindow', 'Новый сценарий…'),
            configuration_group,
        )
        self._static_ui_translations.append(lambda target=self.author_scenario_button: target.setText(QCoreApplication.translate('RunInspectionWindow', 'Новый сценарий…')))
        self.author_scenario_button.setObjectName("runtimeAuthorScenarioButton")
        self.author_scenario_button.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.author_scenario_button.setVisible(False)
        configuration_layout.addWidget(self.author_scenario_button)
        layout.addWidget(configuration_group)

        self.target_status = QLabel(content)
        self.target_status.setWordWrap(True)
        self.target_status.setFrameShape(QFrame.Shape.StyledPanel)
        self.target_status.setMargin(8)
        layout.addWidget(self.target_status)
        layout.addStretch(1)
        scroll.setWidget(content)
        return scroll

    def _build_viewport_panel(self) -> QWidget:
        panel = QGroupBox(self.tr("Просмотр кадров"), self)
        self._static_ui_translations.append(lambda: panel.setTitle(self.tr("Просмотр кадров")))
        panel.setMinimumWidth(420)
        panel.setMinimumHeight(320)
        panel.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        layout = QVBoxLayout(panel)
        toolbar = QHBoxLayout()
        self.compare_checkbox = QCheckBox(QCoreApplication.translate('RunInspectionWindow', 'Сравнить с reference frame'), panel)
        self._static_ui_translations.append(lambda target=self.compare_checkbox: target.setText(QCoreApplication.translate('RunInspectionWindow', 'Сравнить с reference frame')))
        self.compare_checkbox.setEnabled(False)
        toolbar.addWidget(self.compare_checkbox)
        toolbar.addStretch(1)
        layout.addLayout(toolbar)

        self.viewport_splitter = QSplitter(Qt.Orientation.Horizontal, panel)
        self.viewport_splitter.setChildrenCollapsible(False)
        primary = QWidget(self.viewport_splitter)
        primary_layout = QVBoxLayout(primary)
        primary_layout.setContentsMargins(0, 0, 0, 0)
        self.viewport_caption = QLabel(self.tr("Выбранный канал"), primary)
        self._static_ui_translations.append(lambda: self.viewport_caption.setText(self.tr("Выбранный канал")))
        self.viewport_caption.setWordWrap(True)
        primary_layout.addWidget(self.viewport_caption)
        self.viewport_title = _RuntimeViewportLabel(primary)
        self.viewport_title.set_message(self.tr("Нет активного канала наблюдения"))
        self.viewport_title.setStyleSheet(
            "color: palette(mid); font-size: 15px; padding: 24px;"
        )
        primary_layout.addWidget(self.viewport_title, 1)

        self.compare_panel = QWidget(self.viewport_splitter)
        compare_layout = QVBoxLayout(self.compare_panel)
        compare_layout.setContentsMargins(0, 0, 0, 0)
        self.compare_caption = QLabel(self.tr("Опорный кадр"), self.compare_panel)
        self._static_ui_translations.append(lambda: self.compare_caption.setText(self.tr("Опорный кадр")))
        self.compare_caption.setWordWrap(True)
        compare_layout.addWidget(self.compare_caption)
        self.compare_viewport = _RuntimeViewportLabel(self.compare_panel)
        self.compare_viewport.set_message(self.tr("Включите сравнение"))
        self.compare_viewport.setStyleSheet(
            "color: palette(mid); font-size: 15px; padding: 24px;"
        )
        compare_layout.addWidget(self.compare_viewport, 1)
        self.viewport_splitter.addWidget(primary)
        self.viewport_splitter.addWidget(self.compare_panel)
        self.viewport_splitter.setStretchFactor(0, 1)
        self.viewport_splitter.setStretchFactor(1, 1)
        self.compare_panel.setVisible(False)
        layout.addWidget(self.viewport_splitter, 1)
        self.compare_checkbox.toggled.connect(self._on_compare_toggled)
        return panel

    def _build_inspector_panel(self) -> QWidget:
        self.inspector_tabs = QTabWidget(self)
        self.inspector_tabs.setMinimumWidth(290)
        self.inspector_tabs.setSizePolicy(
            QSizePolicy.Policy.Minimum,
            QSizePolicy.Policy.Expanding,
        )

        channel_tab = QWidget(self.inspector_tabs)
        channel_layout = QVBoxLayout(channel_tab)
        channel_layout.setContentsMargins(4, 4, 4, 4)
        channel_layout.setSpacing(6)
        self.channel_tree = QTreeWidget(channel_tab)
        self.channel_tree.setHeaderLabels([QCoreApplication.translate('RunInspectionWindow', 'Канал'), QCoreApplication.translate('RunInspectionWindow', 'Состояние')])
        self.channel_tree.setRootIsDecorated(True)
        self.channel_tree.setAlternatingRowColors(True)
        self.channel_tree.setMinimumHeight(180)
        channel_layout.addWidget(self.channel_tree, 2)
        self.channel_detail = QPlainTextEdit(channel_tab)
        self.channel_detail.setReadOnly(True)
        self.channel_detail.setPlaceholderText(
            QCoreApplication.translate('RunInspectionWindow', 'Выберите канал, чтобы увидеть его данные.')
        )
        self._static_ui_translations.append(lambda target=self.channel_detail: target.setPlaceholderText(QCoreApplication.translate('RunInspectionWindow', 'Выберите канал, чтобы увидеть его данные.')))
        self.channel_detail.setMinimumHeight(110)
        channel_layout.addWidget(self.channel_detail, 1)
        self._channels_tab_index = self.inspector_tabs.addTab(
            channel_tab,
            QCoreApplication.translate('RunInspectionWindow', 'Каналы'),
        )
        self._static_ui_translations.append(lambda target=self.inspector_tabs, index=self.inspector_tabs.count() - 1: target.setTabText(index, QCoreApplication.translate('RunInspectionWindow', 'Каналы')))

        self.state_tree = QTreeWidget(self.inspector_tabs)
        self.state_tree.setHeaderLabels([QCoreApplication.translate('RunInspectionWindow', 'Поле'), QCoreApplication.translate('RunInspectionWindow', 'Значение')])
        self.state_tree.setRootIsDecorated(False)
        self.state_tree.setAlternatingRowColors(True)
        self.inspector_tabs.addTab(self.state_tree, QCoreApplication.translate('RunInspectionWindow', 'Состояние'))
        self._static_ui_translations.append(lambda target=self.inspector_tabs, index=self.inspector_tabs.count() - 1: target.setTabText(index, QCoreApplication.translate('RunInspectionWindow', 'Состояние')))

        self.assertion_tree = QTreeWidget(self.inspector_tabs)
        self.assertion_tree.setHeaderLabels(
            [self.tr("Проверка"), self.tr("Статус"), self.tr("Причина"), self.tr("Диагностика")]
        )
        self.assertion_tree.setRootIsDecorated(False)
        self.assertion_tree.setAlternatingRowColors(True)
        self.assertion_tree.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._assertions_tab_index = self.inspector_tabs.addTab(
            self.assertion_tree,
            QCoreApplication.translate('RunInspectionWindow', 'Проверки'),
        )
        self._static_ui_translations.append(lambda target=self.inspector_tabs, index=self.inspector_tabs.count() - 1: target.setTabText(index, QCoreApplication.translate('RunInspectionWindow', 'Проверки')))
        self.assertion_tree.itemClicked.connect(self._on_assertion_clicked)
        return self.inspector_tabs

    def _target_blocking_reason(self, target) -> str:
        if target.blocking_reason == "image_model_runtime_not_configured":
            return self.tr("Выберите среду выполнения ML в модуле обучения и снова откройте проверку модели.")
        return target.blocking_reason or target.description

    @Slot(object)
    def _render_state(self, state: RunInspectionState) -> None:
        if not isinstance(state, RunInspectionState) or state is not self.controller.state:
            return
        self._agent_binding.sync(state, unavailable=self._commands_blocked())
        if self._commands_blocked():
            self._show_closing_controls()
            return
        self._rendering = True
        try:
            self.map_button.setEnabled(True)
            self.mode_label.setText(QCoreApplication.translate('RunInspectionWindow', 'Режим: {program_mode}').format(program_mode=state.context.program_mode))
            selected_id = state.selected_target_id
            current_ids = [
                self.target_list.item(index).data(Qt.ItemDataRole.UserRole)
                for index in range(self.target_list.count())
            ]
            target_ids = [target.target_id for target in state.targets]
            if current_ids != target_ids:
                self.target_list.clear()
                for target in state.targets:
                    suffix = "" if target.ready else QCoreApplication.translate(
                        "ApplicationMessages",
                        " · недоступен",
                    )
                    item = QListWidgetItem(target.display_name + suffix)
                    item.setData(Qt.ItemDataRole.UserRole, target.target_id)
                    item.setToolTip(self._target_blocking_reason(target))
                    self.target_list.addItem(item)
            for index, target in enumerate(state.targets):
                item = self.target_list.item(index)
                item.setToolTip(self._target_blocking_reason(target))
                if item.data(Qt.ItemDataRole.UserRole) == selected_id:
                    self.target_list.setCurrentItem(item)

            selected = next(
                (target for target in state.targets if target.target_id == selected_id),
                None,
            )
            form_state_key = (
                self._configuration_form_state_key(selected, state)
                if selected is not None
                else ""
            )
            if selected is not None and self._form_state_key != form_state_key:
                self.configuration_form.set_descriptor(
                    selected,
                    state.context.configuration_for(selected.target_id),
                )
                self._form_target_id = selected.target_id
                self._form_state_key = form_state_key
                self._schedule_visible_configuration_commit()

            if selected is None:
                status_text = QCoreApplication.translate(
                    "ApplicationMessages",
                    "В текущем composition нет runtime targets.",
                )
            elif selected.ready:
                status_text = (
                    f"{selected.description}\n"
                    f"Risk: {selected.risk_class.value} · version {selected.target_version}"
                )
            else:
                status_text = self._target_blocking_reason(selected)
            self.target_status.setText(status_text)

            attached = state.session is not None and state.active_descriptor is not None
            self.source_selector.set_context_source(
                state.context.source,
                editable=not attached,
            )
            self.attach_button.setEnabled(bool(selected and selected.ready and not attached))
            self.detach_button.setEnabled(attached)
            self.target_list.setEnabled(not attached)
            self.configuration_form.setEnabled(not attached)
            can_author_scenario = bool(
                selected is not None
                and selected.metadata.get("scenario_authoring") is True
                and self._scenario_authoring_callback is not None
            )
            self.author_scenario_button.setVisible(can_author_scenario)
            self.author_scenario_button.setEnabled(
                can_author_scenario and not attached
            )

            action_status = self.controller.action_availability() if attached else {}
            self._set_action_button(self.start_button, action_status.get("start"))
            self._set_action_button(self.stop_button, action_status.get("stop"))
            self.refresh_button.setEnabled(
                state.lifecycle is not WorkbenchLifecycle.CLOSED
            )
            self.compare_checkbox.setEnabled(
                attached and state.inspection_snapshot is not None
            )

            self._render_control_state(state)
            self._render_channels(state)
            self._append_terminal_updates(state)
            pending = bool(
                state.control_snapshot is not None
                and state.active_descriptor is not None
                and state.active_descriptor.target_id == "screph.ml.image_model_preview"
                and state.control_snapshot.state.get("cleanup_pending") is True)
            if pending:
                self._completion_poll.start()
            else:
                self._completion_poll.stop()
        finally:
            self._rendering = False

    def _commands_blocked(self) -> bool:
        return (self._close_owner.status.busy or self._full_close_requested
                or self._close_owner.cleanup_complete is True or self._shutdown_admitted)

    def _show_closing_controls(self) -> None:
        self._agent_binding.invalidate()
        self._completion_poll.stop()
        self.target_status.setText(self.tr("Завершение…"))
        for control in (self.attach_button, self.detach_button, self.start_button,
                        self.stop_button, self.refresh_button, self.target_list,
                        self.configuration_form, self.source_selector,
                        self.author_scenario_button, self.compare_checkbox, self.agent_button, self.map_button):
            control.setEnabled(False)

    @Slot()
    def _poll_model_completion(self) -> None:
        if self._commands_blocked():
            self._completion_poll.stop()
            return
        if self.controller.state.session is None:
            self._completion_poll.stop()
            return
        # This model query only finalizes cached cleanup proofs after reader end.
        try:
            self.controller.refresh_state()
        except Exception as exc:
            self._completion_poll.stop()
            self._show_error(self.tr("Не удалось подтвердить завершение Preview"), exc)

    @Slot()
    def _on_shutdown_admitted(self) -> None:
        self._shutdown_admitted = True
        self.source_selector.shutdown()
        self._show_closing_controls()

    @Slot(object)
    def _on_close_progress(self, _status) -> None:
        if self._commands_blocked():
            self._show_closing_controls()

    @Slot(object)
    def _on_close_completed(self, status) -> None:
        if status is not self._close_owner.status:
            return
        if status.error is not None:
            self._full_close_requested = False
            self._close_after_cleanup = False
            self.source_selector.setEnabled(True)
            self._render_state(self.controller.state)
            self._show_error(self.tr("Сеанс выполнения ещё активен"), status.error)
        elif status.full_close and self._close_owner.cleanup_complete is True:
            if self._close_after_cleanup:
                self.close()  # Finish this local close; never repost global Quit.
        else:
            self.source_selector.setEnabled(True)
            self._render_state(self.controller.state)

    @staticmethod
    def _set_action_button(
        button: QPushButton,
        availability: tuple[bool, str] | None,
    ) -> None:
        available, reason = availability or (False, "Target is not attached")
        button.setEnabled(available)
        button.setToolTip(reason)

    @staticmethod
    def _configuration_form_state_key(
        descriptor,
        state: RunInspectionState,
    ) -> str:
        return json.dumps(
            {
                "target_id": descriptor.target_id,
                "schema": dict(descriptor.configuration_schema),
                "values": dict(
                    state.context.configuration_for(descriptor.target_id)
                ),
            },
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )

    def _render_control_state(self, state: RunInspectionState) -> None:
        self.state_tree.clear()
        items = {
            "workbench": state.lifecycle.value,
            "target": state.selected_target_id or "—",
            "session": state.session.session_id if state.session else "—",
            "revision": (
                state.session.state_revision if state.session is not None else "—"
            ),
        }
        if state.control_snapshot is not None:
            items.update(
                {
                    str(key): json.dumps(
                        self._json_value(value),
                        ensure_ascii=False,
                        default=str,
                    )
                    for key, value in state.control_snapshot.state.items()
                }
            )
        for key, value in items.items():
            self.state_tree.addTopLevelItem(QTreeWidgetItem([str(key), str(value)]))
        self.state_tree.resizeColumnToContents(0)

    def _render_channels(self, state: RunInspectionState) -> None:
        self.channel_tree.clear()
        self._channel_items = {}
        inspection = state.inspection_snapshot
        if inspection is None:
            self._render_problems(None)
            self._render_assertions(None)
            self._selected_channel_id = ""
            self.channel_detail.clear()
            self.viewport_title.set_message(
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Target пока не публикует inspection channels.\n"
                    "Control state остаётся доступен во вкладке «Состояние».",
                )
            )
            self.compare_viewport.set_message(self.tr("Опорный кадр недоступен."))
            return
        latest = {sample.channel_id: sample for sample in inspection.latest_samples}
        channel_items: dict[str, QTreeWidgetItem] = {}
        stage_groups: dict[str, QTreeWidgetItem] = {}
        for channel in inspection.channels:
            sample = latest.get(channel.channel_id)
            sample_state = (
                f"sample {sample.sequence}" if sample is not None else QCoreApplication.translate(
                    "ApplicationMessages",
                    "ожидание",
                )
            )
            item = QTreeWidgetItem([channel.display_name, sample_state])
            item.setData(
                0,
                Qt.ItemDataRole.UserRole,
                channel.channel_id,
            )
            item.setToolTip(
                0,
                f"{channel.channel_id}\nkind: {channel.kind.value}",
            )
            if channel.stage_id:
                group = stage_groups.get(channel.stage_id)
                if group is None:
                    stage_type = str(channel.metadata.get("stage_type") or "")
                    stage_order = channel.metadata.get("stage_order")
                    order_label = (
                        f"{int(stage_order) + 1}. "
                        if isinstance(stage_order, int)
                        and not isinstance(stage_order, bool)
                        else ""
                    )
                    group_label = f"{order_label}{channel.stage_id}"
                    if stage_type:
                        group_label += f" · {stage_type}"
                    group = QTreeWidgetItem(
                        [
                            group_label,
                            str(channel.metadata.get("status") or ""),
                        ]
                    )
                    group.setToolTip(0, f"Exact stage_id: {channel.stage_id}")
                    self.channel_tree.addTopLevelItem(group)
                    stage_groups[channel.stage_id] = group
                group.addChild(item)
            else:
                self.channel_tree.addTopLevelItem(item)
            channel_items[channel.channel_id] = item
        self._channel_items = channel_items
        self._render_problems(inspection)
        self._render_assertions(inspection)
        self.channel_tree.resizeColumnToContents(0)
        for group in stage_groups.values():
            group.setExpanded(True)

        selected_id = self._selected_channel_id
        if selected_id not in channel_items:
            selected_id = self._default_channel_id(
                inspection.channels,
                latest,
            )
        self._selected_channel_id = selected_id
        selected_item = channel_items.get(selected_id)
        if selected_item is None:
            self.channel_detail.clear()
            self.viewport_title.set_message(
                f"Inspection channels: {len(inspection.channels)} · "
                f"revision {inspection.revision}"
            )
            return
        self.channel_tree.setCurrentItem(selected_item)
        self._render_selected_channel(state, selected_id)

    def _render_problems(self, inspection) -> None:
        self.problem_tree.clear()
        if inspection is None:
            self.bottom_tabs.setTabText(self._problems_tab_index, QCoreApplication.translate('RunInspectionWindow', 'Проблемы'))
            return
        problems = self._inspection_problems(inspection)
        for severity, stage_label, message, channel_id in problems:
            item = QTreeWidgetItem(
                [severity.upper(), stage_label, message]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, channel_id)
            item.setToolTip(2, message)
            self.problem_tree.addTopLevelItem(item)
        self.problem_tree.resizeColumnToContents(0)
        self.problem_tree.resizeColumnToContents(1)
        self.bottom_tabs.setTabText(
            self._problems_tab_index,
            QCoreApplication.translate('RunInspectionWindow', 'Проблемы ({count})').format(count=len(problems)),
        )

    def _render_assertions(self, inspection) -> None:
        self.assertion_tree.clear()
        if inspection is None:
            self.inspector_tabs.setTabText(
                self._assertions_tab_index,
                QCoreApplication.translate('RunInspectionWindow', 'Проверки'),
            )
            return
        count = 0
        latest = {
            sample.channel_id: sample
            for sample in inspection.latest_samples
        }
        for channel in inspection.channels:
            sample = latest.get(channel.channel_id)
            if sample is None:
                continue
            outcomes = sample.inline_payload.get("assertion_outcomes")
            if not isinstance(outcomes, Sequence) or isinstance(
                outcomes,
                (str, bytes, bytearray),
            ):
                continue
            for outcome in outcomes:
                if not isinstance(outcome, Mapping):
                    continue
                assertion_id = str(outcome.get("assertion_id") or "").strip()
                status = str(outcome.get("status") or "").strip()
                reason = str(outcome.get("reason") or "").strip()
                diagnostics = outcome.get("diagnostics")
                diagnostic_text = (
                    json.dumps(
                        self._json_value(diagnostics),
                        ensure_ascii=False,
                        sort_keys=True,
                        default=str,
                    )
                    if isinstance(diagnostics, Mapping)
                    else ""
                )
                if not assertion_id or not status:
                    continue
                item = QTreeWidgetItem(
                    [assertion_id, status, reason, diagnostic_text]
                )
                item.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    channel.channel_id,
                )
                item.setToolTip(2, reason)
                item.setToolTip(3, diagnostic_text)
                self.assertion_tree.addTopLevelItem(item)
                count += 1
        self.inspector_tabs.setTabText(
            self._assertions_tab_index,
            QCoreApplication.translate('RunInspectionWindow', 'Проверки ({count})').format(count=count) if count else QCoreApplication.translate('RunInspectionWindow', 'Проверки'),
        )
        for column in range(3):
            self.assertion_tree.resizeColumnToContents(column)

    @staticmethod
    def _inspection_problems(inspection) -> tuple[tuple[str, str, str, str], ...]:
        latest = {
            sample.channel_id: sample for sample in inspection.latest_samples
        }
        stage_routes: dict[str, tuple[int, str]] = {}
        for channel in inspection.channels:
            if not channel.stage_id:
                continue
            sample = latest.get(channel.channel_id)
            score = 0
            if sample is not None:
                score = 1
                projection = channel.problem_projection
                if (
                    "status" in sample.inline_payload
                    or projection is not None
                    and projection.collection_field in sample.inline_payload
                ):
                    score = 3
            if channel.kind is RuntimeChannelKind.TABLE:
                score = max(score, 2)
            current = stage_routes.get(channel.stage_id)
            if current is None or score > current[0]:
                stage_routes[channel.stage_id] = (score, channel.channel_id)

        problems: list[tuple[str, str, str, str]] = []
        seen: set[tuple[str, str, str]] = set()

        def add_problem(
            severity: str,
            stage_label: str,
            message: str,
            channel_id: str,
        ) -> None:
            normalized_message = str(message or "").strip()
            if not normalized_message:
                return
            key = (severity, stage_label, normalized_message)
            if key in seen:
                return
            seen.add(key)
            problems.append(
                (severity, stage_label, normalized_message, channel_id)
            )

        error_statuses = {"error", "failed", "failure"}
        warning_statuses = {
            "warning",
            "warn",
            "blocked",
            "missing",
            "partial",
            "skipped",
            "cancelled",
            "canceled",
        }
        for channel in inspection.channels:
            sample = latest.get(channel.channel_id)
            stage_label = channel.stage_id or channel.display_name
            status = str(channel.metadata.get("status") or "").strip()
            normalized_status = status.lower()
            route = stage_routes.get(channel.stage_id or "")
            is_stage_route = channel.stage_id is None or (
                route is not None and route[1] == channel.channel_id
            )
            if is_stage_route and normalized_status in error_statuses:
                add_problem(
                    "error",
                    stage_label,
                    f"Stage status: {status}",
                    channel.channel_id,
                )
            elif is_stage_route and normalized_status in warning_statuses:
                add_problem(
                    "warning",
                    stage_label,
                    f"Stage status: {status}",
                    channel.channel_id,
                )
            if sample is None:
                continue
            inline = sample.inline_payload
            projection = channel.problem_projection
            if projection is not None:
                values = inline.get(projection.collection_field)
                if not isinstance(values, Sequence) or isinstance(
                    values,
                    (str, bytes, bytearray),
                ):
                    values = ()
                for value in values:
                    severity, message = RunInspectionWindow._problem_value(
                        value,
                        projection=projection,
                    )
                    add_problem(
                        severity,
                        stage_label,
                        message,
                        channel.channel_id,
                    )
            if inline.get("truncated") is True:
                published = inline.get(
                    "published_issue_count",
                    inline.get("shown_count"),
                )
                total = inline.get("issue_count", inline.get("total_count"))
                suffix = (
                    f": published {published} of {total}"
                    if isinstance(published, int) and isinstance(total, int)
                    else ""
                )
                add_problem(
                    "warning",
                    stage_label,
                    f"Channel projection truncated{suffix}",
                    channel.channel_id,
                )
            projection = inline.get("projection")
            if isinstance(projection, Mapping) and projection.get("truncated") is True:
                reason = str(projection.get("reason") or "").strip()
                add_problem(
                    "warning",
                    stage_label,
                    "Payload projection truncated"
                    + (f": {reason}" if reason else ""),
                    channel.channel_id,
                )
        return tuple(problems)

    @staticmethod
    def _problem_value(
        value: object,
        *,
        projection,
    ) -> tuple[str, str]:
        if not isinstance(value, Mapping):
            return projection.default_severity, str(value or "").strip()
        raw_severity = str(
            value.get(projection.severity_field)
            or projection.default_severity
        ).strip().lower()
        if raw_severity in {"error", "fatal", "critical", "blocker"}:
            severity = "error"
        elif raw_severity in {"warning", "warn"}:
            severity = "warning"
        elif raw_severity in {"info", "notice", "debug"}:
            severity = "info"
        else:
            severity = projection.default_severity
        code = str(value.get(projection.code_field) or "").strip()
        message = str(value.get(projection.message_field) or "").strip()
        if code and message and message != code:
            return severity, f"{code}: {message}"
        return severity, message or code

    @staticmethod
    def _default_channel_id(channels, latest: dict) -> str:
        for channel in channels:
            sample = latest.get(channel.channel_id)
            if (
                sample is not None
                and isinstance(sample.payload_ref, EphemeralPayloadHandle)
                and RunInspectionWindow._sample_has_image(sample)
            ):
                return channel.channel_id
        for channel in channels:
            if latest.get(channel.channel_id) is not None:
                return channel.channel_id
        return channels[0].channel_id if channels else ""

    @staticmethod
    def _sample_has_image(sample) -> bool:
        inline = sample.inline_payload
        try:
            width = int(inline["width"])
            height = int(inline["height"])
            stride = int(inline["stride"])
            pixel_format = str(inline["pixel_format"])
        except (KeyError, TypeError, ValueError):
            return False
        return (
            width > 0
            and height > 0
            and stride >= width * 4
            and pixel_format == "bgra8"
        )

    @staticmethod
    def _json_value(value: object) -> object:
        if isinstance(value, Mapping):
            return {
                str(key): RunInspectionWindow._json_value(item)
                for key, item in value.items()
            }
        if isinstance(value, (tuple, list)):
            return [
                RunInspectionWindow._json_value(item) for item in value
            ]
        return value

    def _render_selected_channel(
        self,
        state: RunInspectionState,
        channel_id: str,
    ) -> None:
        inspection = state.inspection_snapshot
        if inspection is None:
            return
        channel = next(
            (
                item
                for item in inspection.channels
                if item.channel_id == channel_id
            ),
            None,
        )
        sample = next(
            (
                item
                for item in reversed(inspection.latest_samples)
                if item.channel_id == channel_id
            ),
            None,
        )
        if channel is None:
            return
        self.viewport_caption.setText(
            self.tr("Выбранный канал · {name} · {channel_id}").format(
                name=channel.display_name, channel_id=channel.channel_id,
            )
        )
        detail = {
            "channel_id": channel.channel_id,
            "display_name": channel.display_name,
            "kind": channel.kind.value,
            "durability": channel.durability.value,
            "stage_id": channel.stage_id,
            "coordinate_space": channel.coordinate_space,
            "metadata": self._json_value(channel.metadata),
            "sample": (
                {
                    "sequence": sample.sequence,
                    "frame_id": (
                        sample.frame_ref.frame_id
                        if sample.frame_ref is not None
                        else None
                    ),
                    "inline_payload": self._json_value(sample.inline_payload),
                    "payload_ref": self._payload_ref_document(sample.payload_ref),
                }
                if sample is not None
                else None
            ),
        }
        self.channel_detail.setPlainText(
            json.dumps(detail, ensure_ascii=False, indent=2, default=str)
        )
        if sample is None:
            self.viewport_title.set_message(
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Канал «{display_name}» пока не опубликовал sample.",
                ).format(display_name=channel.display_name)
            )
            self._render_compare_source(state, None)
            return
        frame_id = (
            sample.frame_ref.frame_id
            if sample.frame_ref is not None
            else "unbound"
        )
        self.viewport_caption.setText(
            self.tr("Выбранный канал · {name} · {channel_id} · кадр {frame_id}").format(
                name=channel.display_name, channel_id=channel.channel_id, frame_id=frame_id,
            )
        )
        if not isinstance(sample.payload_ref, EphemeralPayloadHandle) or not (
            self._sample_has_image(sample)
        ):
            if not self._render_selected_overlay(
                inspection,
                channel,
                sample,
            ):
                self.viewport_title.set_message(
                    QCoreApplication.translate(
                        "ApplicationMessages",
                        "Канал «{display_name}» публикует данные без visual payload.",
                    ).format(display_name=channel.display_name)
                )
            self._render_compare_source(state, sample)
            return
        try:
            image = self._image_from_sample(sample)
            width = image.width()
            height = image.height()
            overlay_count = 0
            rendered = image
            if channel.kind is RuntimeChannelKind.BASE_FRAME:
                rendered, overlay_count = self._render_prediction_overlays(
                    image,
                    inspection.channels,
                    inspection.latest_samples,
                    sample.frame_ref,
                )
            frame_id = (
                sample.frame_ref.frame_id
                if sample.frame_ref is not None
                else "unknown"
            )
            overlay_suffix = (
                f" · overlays {overlay_count}" if overlay_count else ""
            )
            self.viewport_title.set_frame(
                rendered,
                tooltip=(
                    f"{channel.display_name} · {frame_id} · "
                    f"{width}×{height}{overlay_suffix}"
                ),
            )
        except Exception as exc:
            self.viewport_title.set_message(QCoreApplication.translate(
                "ApplicationMessages",
                "Кадр недоступен или вытеснен: {exc}",
            ).format(exc=exc))
        self._render_compare_source(state, sample)

    @staticmethod
    def _payload_ref_document(payload_ref) -> dict[str, object] | None:
        if isinstance(payload_ref, ArtifactPayloadRef):
            return {
                "type": "artifact",
                "owner_id": payload_ref.owner_id,
                "artifact_id": payload_ref.artifact_id,
                "artifact_revision": payload_ref.artifact_revision,
                "digest": payload_ref.digest,
                "schema_version": payload_ref.schema_version,
                "media_type": payload_ref.media_type,
                "metadata": RunInspectionWindow._json_value(
                    payload_ref.metadata
                ),
            }
        if isinstance(payload_ref, EphemeralPayloadHandle):
            return {
                "type": "ephemeral",
                "session_id": payload_ref.session_id,
                "channel_id": payload_ref.channel_id,
                "handle_id": payload_ref.handle_id,
                "generation": payload_ref.generation,
                "media_type": payload_ref.media_type,
                "size_bytes": payload_ref.size_bytes,
            }
        return None

    def _render_selected_overlay(self, inspection, channel, sample) -> bool:
        if (
            sample.frame_ref is None
            or channel.kind
            not in {
                RuntimeChannelKind.CLASSIFICATION,
                RuntimeChannelKind.DETECTIONS,
                RuntimeChannelKind.MASK,
                RuntimeChannelKind.OVERLAY,
            }
        ):
            return False
        try:
            base_sample, _reference_label = self._reference_sample(
                inspection.channels,
                inspection.latest_samples,
                sample,
            )
            if base_sample is None:
                return False
            source = self._image_from_sample(base_sample)
            rendered, overlay_count = self._render_overlay_samples(
                source,
                ((channel.kind, sample),),
            )
            self.viewport_title.set_frame(
                rendered,
                tooltip=(
                    f"{channel.display_name} · {sample.frame_ref.frame_id} · "
                    f"selected overlays {overlay_count}"
                ),
            )
            return True
        except Exception as exc:
            self.viewport_title.set_message(
                QCoreApplication.translate(
                    "ApplicationMessages",
                    "Selected overlay не может быть сопоставлен с source: {exc}",
                ).format(exc=exc)
            )
            return True

    def _render_compare_source(self, state, selected_sample) -> None:
        if not self.compare_checkbox.isChecked():
            return
        inspection = state.inspection_snapshot
        frame_ref = (
            selected_sample.frame_ref if selected_sample is not None else None
        )
        if inspection is None or frame_ref is None:
            self.compare_caption.setText(self.tr("Опорный кадр недоступен"))
            self.compare_viewport.set_message(
                self.tr("Выбранный канал не связан с конкретным кадром.")
            )
            return
        try:
            base_sample, reference_label = self._reference_sample(
                inspection.channels,
                inspection.latest_samples,
                selected_sample,
            )
            if base_sample is None:
                raise ValueError("aligned reference image is unavailable")
            image = self._image_from_sample(base_sample)
            self.compare_caption.setText(
                f"{reference_label} · {frame_ref.frame_id} · "
                f"{image.width()}×{image.height()}"
            )
            self.compare_viewport.set_frame(
                image,
                tooltip=(
                    f"{reference_label} · {frame_ref.frame_id} · "
                    f"{image.width()}×{image.height()} · overlays 0"
                ),
            )
        except Exception as exc:
            self.compare_caption.setText(
                self.tr("Опорный кадр · {frame_id}").format(frame_id=frame_ref.frame_id)
            )
            self.compare_viewport.set_message(
                self.tr("Опорный кадр недоступен или вытеснен: {error}").format(error=exc)
            )

    def _image_from_sample(self, sample) -> QImage:
        if not isinstance(sample.payload_ref, EphemeralPayloadHandle) or not (
            self._sample_has_image(sample)
        ):
            raise ValueError("sample has no BGRA image payload")
        payload = self.controller.resolve_inspection_payload(sample.payload_ref)
        image = QImage(
            payload,
            int(sample.inline_payload["width"]),
            int(sample.inline_payload["height"]),
            int(sample.inline_payload["stride"]),
            QImage.Format.Format_ARGB32,
        ).copy()
        if image.isNull():
            raise ValueError("runtime frame could not be represented as QImage")
        return image

    @staticmethod
    def _reference_sample(channels, samples, selected_sample):
        frame_ref = selected_sample.frame_ref
        if frame_ref is None:
            return None, "Reference frame"
        by_id = {channel.channel_id: channel for channel in channels}
        aligned = tuple(
            sample
            for sample in samples
            if sample.frame_ref is not None
            and RunInspectionWindow._logical_frame_identity(sample.frame_ref)
            == RunInspectionWindow._logical_frame_identity(frame_ref)
        )
        base = tuple(
            sample
            for sample in aligned
            if by_id.get(sample.channel_id) is not None
            and by_id[sample.channel_id].kind is RuntimeChannelKind.BASE_FRAME
        )
        if len(base) > 1:
            raise ValueError(
                "multiple base_frame channels publish the same exact frame"
            )
        if base:
            return base[0], "Exact source"
        selected_channel = by_id.get(selected_sample.channel_id)
        selected_order = (
            selected_channel.metadata.get("stage_order")
            if selected_channel is not None
            else None
        )
        if isinstance(selected_order, bool) or not isinstance(selected_order, int):
            selected_order = None
        candidates = []
        for sample in aligned:
            channel = by_id.get(sample.channel_id)
            if (
                channel is None
                or sample.channel_id == selected_sample.channel_id
                or channel.kind is not RuntimeChannelKind.DERIVED_FRAME
                or not isinstance(sample.payload_ref, EphemeralPayloadHandle)
                or not RunInspectionWindow._sample_has_image(sample)
            ):
                continue
            stage_order = channel.metadata.get("stage_order")
            if isinstance(stage_order, bool) or not isinstance(stage_order, int):
                continue
            if selected_order is not None and stage_order >= selected_order:
                continue
            candidates.append((stage_order, channel.channel_id, channel, sample))
        if not candidates:
            return None, "Reference frame"
        _order, _channel_id, channel, sample = sorted(candidates)[0]
        return sample, f"Reference stage · {channel.stage_id or channel.display_name}"

    @staticmethod
    def _logical_frame_identity(frame_ref) -> tuple:
        return (
            frame_ref.session_id,
            frame_ref.source_id,
            frame_ref.frame_id,
            frame_ref.sequence,
        )

    @staticmethod
    def _render_prediction_overlays(
        image: QImage,
        channels,
        samples,
        frame_ref,
    ) -> tuple[QImage, int]:
        if frame_ref is None:
            return image, 0
        channel_kinds = {channel.channel_id: channel.kind for channel in channels}
        aligned = [
            sample
            for sample in samples
            if sample.frame_ref == frame_ref
            and channel_kinds.get(sample.channel_id)
            in {
                RuntimeChannelKind.CLASSIFICATION,
                RuntimeChannelKind.DETECTIONS,
                RuntimeChannelKind.MASK,
                RuntimeChannelKind.OVERLAY,
            }
        ]
        return RunInspectionWindow._render_overlay_samples(
            image,
            tuple((channel_kinds[sample.channel_id], sample) for sample in aligned),
        )

    @staticmethod
    def _render_overlay_samples(image: QImage, aligned) -> tuple[QImage, int]:
        if not aligned:
            return image, 0
        rendered = image.copy()
        painter = QPainter(rendered)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        overlay_count = 0
        try:
            for kind, sample in aligned:
                if kind is RuntimeChannelKind.OVERLAY:
                    overlay_count += RunInspectionWindow._draw_temporal_overlay(
                        painter,
                        rendered,
                        sample.inline_payload,
                    )
                    continue
                predictions = sample.inline_payload.get("predictions")
                if not isinstance(predictions, (list, tuple)):
                    continue
                if kind is RuntimeChannelKind.MASK:
                    overlay_count += RunInspectionWindow._draw_masks(
                        painter,
                        predictions,
                    )
                if kind in {
                    RuntimeChannelKind.DETECTIONS,
                    RuntimeChannelKind.MASK,
                }:
                    overlay_count += RunInspectionWindow._draw_boxes(
                        painter,
                        predictions,
                    )
                elif kind is RuntimeChannelKind.CLASSIFICATION:
                    overlay_count += RunInspectionWindow._draw_classification(
                        painter,
                        rendered,
                        predictions,
                    )
        finally:
            painter.end()
        return rendered, overlay_count

    @staticmethod
    def _draw_temporal_overlay(
        painter: QPainter,
        image: QImage,
        inline_payload,
    ) -> int:
        payload = inline_payload.get("payload")
        if not isinstance(payload, Mapping):
            return 0
        contract = payload.get("spatial_coordinate_contract") or (
            payload.get("bbox_coordinate_contract")
        )
        if not isinstance(contract, Mapping):
            return 0
        size = contract.get("image_size_px")
        if (
            contract.get("space") != "source_image_px"
            or contract.get("units") != "px"
            or contract.get("origin") != "top_left"
            or not isinstance(size, Mapping)
        ):
            return 0
        try:
            if (
                int(size["width"]) != image.width()
                or int(size["height"]) != image.height()
            ):
                return 0
        except (KeyError, TypeError, ValueError):
            return 0

        drawn = 0
        painter.setPen(QPen(QColor(255, 178, 45, 235), 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)

        def draw_bbox(value) -> int:
            if not isinstance(value, (list, tuple)) or len(value) != 4:
                return 0
            try:
                x, y, width, height = (float(item) for item in value)
            except (TypeError, ValueError):
                return 0
            if width <= 0.0 or height <= 0.0:
                return 0
            painter.drawRect(QRectF(x, y, width, height))
            return 1

        drawn += draw_bbox(payload.get("bbox"))
        for region in payload.get("regions") or ():
            if not isinstance(region, Mapping):
                continue
            drawn += draw_bbox(region.get("bbox"))
            outline = region.get("outline")
            if not isinstance(outline, (list, tuple)) or len(outline) < 2:
                continue
            points = []
            for point in outline:
                if not isinstance(point, (list, tuple)) or len(point) < 2:
                    points = []
                    break
                try:
                    points.append((float(point[0]), float(point[1])))
                except (TypeError, ValueError):
                    points = []
                    break
            if len(points) >= 2:
                for index, start in enumerate(points):
                    end = points[(index + 1) % len(points)]
                    painter.drawLine(
                        int(round(start[0])),
                        int(round(start[1])),
                        int(round(end[0])),
                        int(round(end[1])),
                    )
                drawn += 1

        painter.setPen(QPen(QColor(63, 231, 153, 220), 1.5))
        for vector in payload.get("vectors") or ():
            if not isinstance(vector, Mapping):
                continue
            try:
                x = float(vector["x"])
                y = float(vector["y"])
                dx = float(vector["dx"])
                dy = float(vector["dy"])
            except (KeyError, TypeError, ValueError):
                continue
            painter.drawLine(
                int(round(x)),
                int(round(y)),
                int(round(x + dx)),
                int(round(y + dy)),
            )
            drawn += 1
        return drawn

    @staticmethod
    def _draw_boxes(painter: QPainter, predictions: Sequence[object]) -> int:
        drawn = 0
        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        for prediction in predictions:
            if not isinstance(prediction, Mapping):
                continue
            bbox = prediction.get("bbox")
            if not isinstance(bbox, Mapping):
                continue
            try:
                x = float(bbox["x"])
                y = float(bbox["y"])
                width = float(bbox["w"])
                height = float(bbox["h"])
                if width <= 0 or height <= 0:
                    continue
                label = str(
                    prediction.get("class_name")
                    or prediction.get("class_id")
                    or "prediction"
                )
                confidence = float(prediction.get("confidence", 0.0))
            except (KeyError, TypeError, ValueError):
                continue
            color = QColor(0, 220, 255, 230)
            painter.setPen(QPen(color, 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(x, y, width, height))
            text = f"{label} {confidence:.2f}"
            metrics = painter.fontMetrics()
            text_rect = QRectF(
                x,
                max(0.0, y - metrics.height() - 4.0),
                float(metrics.horizontalAdvance(text) + 8),
                float(metrics.height() + 4),
            )
            painter.fillRect(text_rect, QColor(0, 35, 45, 210))
            painter.setPen(QColor(235, 252, 255))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, text)
            drawn += 1
        return drawn

    @staticmethod
    def _draw_classification(
        painter: QPainter,
        image: QImage,
        predictions: Sequence[object],
    ) -> int:
        rows = []
        for prediction in predictions[:3]:
            if not isinstance(prediction, Mapping):
                continue
            try:
                label = str(
                    prediction.get("class_name")
                    or prediction.get("class_id")
                    or "class"
                )
                confidence = float(prediction["confidence"])
            except (KeyError, TypeError, ValueError):
                continue
            rows.append(f"{label}  {confidence:.3f}")
        if not rows:
            return 0
        painter.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
        metrics = painter.fontMetrics()
        panel_width = min(
            image.width(),
            max(metrics.horizontalAdvance(row) for row in rows) + 20,
        )
        panel_height = len(rows) * (metrics.height() + 4) + 12
        painter.fillRect(8, 8, panel_width, panel_height, QColor(8, 16, 28, 205))
        painter.setPen(QColor(238, 247, 255))
        baseline = 8 + metrics.ascent() + 8
        for index, row in enumerate(rows):
            painter.drawText(16, baseline + index * (metrics.height() + 4), row)
        return len(rows)

    @staticmethod
    def _draw_masks(painter: QPainter, predictions: Sequence[object]) -> int:
        from learning_data import decode_instance_mask_transport

        drawn = 0
        for prediction in predictions:
            if not isinstance(prediction, Mapping):
                continue
            mask_payload = prediction.get("mask")
            if not isinstance(mask_payload, Mapping):
                continue
            try:
                origin_x, origin_y, mask = decode_instance_mask_transport(
                    mask_payload
                )
                pixels = bytearray(mask.width * mask.height * 4)
                for index in mask.foreground_indices():
                    offset = int(index) * 4
                    pixels[offset : offset + 4] = bytes((50, 190, 255, 105))
                overlay = QImage(
                    bytes(pixels),
                    mask.width,
                    mask.height,
                    mask.width * 4,
                    QImage.Format.Format_ARGB32,
                ).copy()
                if overlay.isNull():
                    continue
                painter.drawImage(origin_x, origin_y, overlay)
                drawn += 1
            except Exception:
                continue
        return drawn

    def _append_terminal_updates(self, state: RunInspectionState) -> None:
        event = state.last_event
        if event is not None:
            event_key = (event.session_id, event.sequence)
            if event_key != self._last_event_key:
                self._last_event_key = event_key
                self.event_log.appendPlainText(
                    f"#{event.sequence} {event.event_type} "
                    f"{json.dumps(self._json_value(event.payload), ensure_ascii=False, default=str)}"
                )
        ack = state.last_ack
        if ack is not None:
            ack_key = (ack.command_id, ack.status.value, ack.resulting_state_revision)
            if ack_key != self._last_ack_key:
                self._last_ack_key = ack_key
                self.event_log.appendPlainText(
                    f"ACK {ack.status.value} · revision {ack.resulting_state_revision}"
                )
        if state.error and state.error != self._last_error:
            self._last_error = state.error
            self.diagnostic_log.appendPlainText(state.error)

    def _on_target_changed(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        if self._rendering or current is None or self._commands_blocked():
            return
        target_id = current.data(Qt.ItemDataRole.UserRole)
        try:
            self._form_target_id = ""
            self._form_state_key = ""
            self._selected_channel_id = ""
            self.controller.select_target(str(target_id))
        except Exception as exc:
            self._show_error(QCoreApplication.translate(
                "ApplicationMessages",
                "Не удалось выбрать target",
            ), exc)

    def _on_channel_changed(
        self,
        current: QTreeWidgetItem | None,
        _previous: QTreeWidgetItem | None,
    ) -> None:
        if self._rendering or current is None or self._commands_blocked():
            return
        channel_id = current.data(0, Qt.ItemDataRole.UserRole)
        if not channel_id:
            return
        self._selected_channel_id = str(channel_id)
        self._render_selected_channel(
            self.controller.state,
            self._selected_channel_id,
        )

    def _on_compare_toggled(self, checked: bool) -> None:
        if self._commands_blocked():
            return
        self.compare_panel.setVisible(bool(checked))
        if not checked:
            self.compare_viewport.set_message(self.tr("Включите сравнение"))
            return
        state = self.controller.state
        if self._selected_channel_id:
            self._render_selected_channel(state, self._selected_channel_id)
        else:
            self.compare_viewport.set_message(
                self.tr("Выберите канал наблюдения, связанный с конкретным кадром.")
            )

    def _on_problem_clicked(
        self,
        item: QTreeWidgetItem,
        _column: int,
    ) -> None:
        self._focus_inspection_channel(
            item.data(0, Qt.ItemDataRole.UserRole)
        )

    def _on_assertion_clicked(
        self,
        item: QTreeWidgetItem,
        _column: int,
    ) -> None:
        self._focus_inspection_channel(
            item.data(0, Qt.ItemDataRole.UserRole)
        )

    def _focus_inspection_channel(self, channel_id: object) -> None:
        if self._commands_blocked():
            return
        channel_item = self._channel_items.get(str(channel_id or ""))
        if channel_item is None:
            return
        parent = channel_item.parent()
        if parent is not None:
            parent.setExpanded(True)
        self.inspector_tabs.setCurrentIndex(self._channels_tab_index)
        if self.channel_tree.currentItem() is channel_item:
            self._selected_channel_id = str(channel_id)
            self._render_selected_channel(
                self.controller.state,
                self._selected_channel_id,
            )
        else:
            self.channel_tree.setCurrentItem(channel_item)
        self.channel_tree.scrollToItem(channel_item)

    def _on_configuration_changed(self, values: dict) -> None:
        if self._rendering or self._commands_blocked():
            return
        state = self.controller.state
        target_id = state.selected_target_id
        if (
            target_id is None
            or state.lifecycle is not WorkbenchLifecycle.CATALOG_READY
        ):
            return
        try:
            context = state.context.with_target_configuration(target_id, values)
            self.controller.refresh_catalog(context)
        except Exception as exc:
            self._show_error(QCoreApplication.translate(
                "ApplicationMessages",
                "Некорректная конфигурация target",
            ), exc)

    def _author_scenario(self) -> None:
        if self._commands_blocked():
            return
        callback = self._scenario_authoring_callback
        if callback is None:
            return
        state = self.controller.state
        target_id = state.selected_target_id
        if (
            target_id is None
            or state.lifecycle is not WorkbenchLifecycle.CATALOG_READY
        ):
            return
        try:
            scenario_id = str(callback() or "").strip()
            if not scenario_id:
                return
            configuration = dict(
                state.context.configuration_for(target_id)
            )
            configuration["scenario_id"] = scenario_id
            self._form_state_key = ""
            self.controller.refresh_catalog(
                state.context.with_target_configuration(
                    target_id,
                    configuration,
                )
            )
        except Exception as exc:
            self._show_error(QCoreApplication.translate(
                "ApplicationMessages",
                "Не удалось создать сценарий запуска",
            ), exc)

    def _schedule_visible_configuration_commit(self) -> None:
        if self._configuration_commit_pending or self._commands_blocked():
            return
        self._configuration_commit_pending = True
        QTimer.singleShot(0, self._commit_visible_configuration)

    def _commit_visible_configuration(self) -> None:
        self._configuration_commit_pending = False
        if self._commands_blocked():
            return
        state = self.controller.state
        target_id = state.selected_target_id
        if target_id is None or state.lifecycle is not WorkbenchLifecycle.CATALOG_READY:
            return
        existing = dict(state.context.configuration_for(target_id))
        effective = {**existing, **self.configuration_form.values()}
        if effective == existing:
            return
        try:
            context = state.context.with_target_configuration(
                target_id,
                effective,
            )
            self.controller.refresh_catalog(context)
        except Exception as exc:
            self._show_error(QCoreApplication.translate(
                "ApplicationMessages",
                "Некорректные defaults target",
            ), exc)

    def _on_source_resolved(self, source) -> None:
        if self._commands_blocked():
            return
        state = self.controller.state
        if state.session is not None:
            self._show_error(
                QCoreApplication.translate("ApplicationMessages", "Нельзя изменить source"),
                RuntimeError(QCoreApplication.translate(
                    "ApplicationMessages",
                    "Закройте активный сеанс выполнения.",
                )),
            )
            return
        try:
            self._selected_channel_id = ""
            self.controller.refresh_catalog(state.context.with_source(source))
        except Exception as exc:
            self._show_error(QCoreApplication.translate(
                "ApplicationMessages",
                "Не удалось применить источник данных",
            ), exc)

    def _open_selected_target(self) -> None:
        if self._commands_blocked():
            return
        try:
            self.controller.open_selected(
                configuration=self.configuration_form.values()
            )
        except Exception as exc:
            self._show_error(QCoreApplication.translate(
                "ApplicationMessages",
                "Не удалось открыть runtime target",
            ), exc)

    def _close_active_target(self) -> None:
        if self._commands_blocked():
            return
        self._agent_binding.invalidate()
        self._selected_channel_id = ""
        self._closer.request_close(full=False)
        self._show_closing_controls()

    def _start_target(self) -> None:
        if self._commands_blocked():
            return
        try:
            self.controller.submit_action("start")
        except Exception as exc:
            self._show_error(QCoreApplication.translate(
                "ApplicationMessages",
                "Не удалось запустить target",
            ), exc)

    def _stop_target(self) -> None:
        if self._commands_blocked():
            return
        try:
            self.controller.submit_action("stop")
        except Exception as exc:
            self._show_error(QCoreApplication.translate(
                "ApplicationMessages",
                "Не удалось остановить target",
            ), exc)

    def _refresh(self) -> None:
        if self._commands_blocked():
            return
        try:
            if self.controller.state.session is not None:
                self.controller.refresh_state()
            else:
                self.controller.refresh_catalog()
        except Exception as exc:
            self._show_error(QCoreApplication.translate(
                "ApplicationMessages",
                "Не удалось обновить окно «Запуск и проверка»",
            ), exc)

    def _show_error(self, title: str, error: Exception) -> None:
        self.diagnostic_log.appendPlainText(f"{type(error).__name__}: {error}")
        notifications.warning(self, title, str(error))

    def _open_agent_workspace(self) -> None:
        try:
            self._agent_binding.open()
        except Exception as exc:
            self._show_error(self.tr("Не удалось открыть Агент для сеанса выполнения"), exc)

    def _open_project_map(self) -> None:
        if self._commands_blocked():
            return
        from .project_map import ProjectMapWindow
        if self._project_map is None or not isValid(self._project_map):
            self._project_map = ProjectMapWindow(self, project=self._map_project)
        self._project_map.show()
        self._project_map.raise_()
        self._project_map.activateWindow()

    def _open_recognition_server_panel(self) -> None:
        # The panel is the program's own window: it stays when this one closes.
        from gui.recognition_server_panel import open_recognition_server_panel
        open_recognition_server_panel()

    def retranslate_ui(self) -> None:
        self.map_button.setText(self.tr("Карта проекта"))
        for translate_static in self._static_ui_translations:
            translate_static()
        self.problem_tree.setHeaderLabels([
            QCoreApplication.translate('RunInspectionWindow', 'Важность'),
            QCoreApplication.translate('RunInspectionWindow', 'Этап'),
            QCoreApplication.translate('RunInspectionWindow', 'Проблема'),
        ])
        self.channel_tree.setHeaderLabels([
            QCoreApplication.translate('RunInspectionWindow', 'Канал'),
            QCoreApplication.translate('RunInspectionWindow', 'Состояние'),
        ])
        self.state_tree.setHeaderLabels([
            QCoreApplication.translate('RunInspectionWindow', 'Поле'),
            QCoreApplication.translate('RunInspectionWindow', 'Значение'),
        ])
        self.assertion_tree.setHeaderLabels([
            self.tr("Проверка"),
            QCoreApplication.translate('RunInspectionWindow', 'Статус'),
            QCoreApplication.translate('RunInspectionWindow', 'Причина'),
            QCoreApplication.translate('RunInspectionWindow', 'Диагностика'),
        ])
        self.setWindowTitle(self.tr("Запуск и проверка · Screph"))
        self.title_label.setText(self.tr("Запуск и проверка"))
        if hasattr(self, "target_status"):
            self._render_state(self.controller.state)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "title_label"):
            self.retranslate_ui()
        super().changeEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        from application_plugins.workspace_host import close_workspace_plugins
        if not close_workspace_plugins(self, event):
            return
        self._agent_binding.invalidate()
        if self._close_owner.cleanup_complete is True:
            if self._project_map is not None and isValid(self._project_map):
                self._project_map.close()
            self._close_owner.retire_ui()
            self.source_selector.shutdown()
            event.accept()
            return
        self._full_close_requested = True
        self._close_after_cleanup = True
        self.source_selector.cancel_resolution()
        self._closer.request_close(full=True)
        self._show_closing_controls()
        event.ignore()


__all__ = ["RunInspectionWindow"]
