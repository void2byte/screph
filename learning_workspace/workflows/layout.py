"""Layout.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations


from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..display_mode import LearningDisplayMode

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator


def build_learning_tab(workspace: LearningWorkspaceCoordinator) -> None:
    capture_tabs = getattr(workspace._main_window, "capture_tabs", None)
    capture_dock = getattr(workspace._main_window, "capture_dock", None)
    if capture_tabs is None or capture_dock is None:
        raise RuntimeError(
            QCoreApplication.translate(
                "LearningMessages",
                "Learning requires the existing 'Работа с изображениями' dock",
            )
        )

    workspace.learning_page = _LearningPage(capture_tabs)
    workspace.learning_page.setObjectName("learningWorkspaceTab")
    from ..ui_translations import UiTranslations
    workspace._ui_translations = UiTranslations(workspace.learning_page, "LearningWorkspaceCoordinator")
    workspace._learning_viewport_timer = QTimer(workspace)
    workspace._learning_viewport_timer.setSingleShot(True)
    workspace._learning_viewport_timer.setInterval(0)
    workspace._learning_viewport_timer.timeout.connect(
        workspace._ensure_learning_viewport
    )
    workspace.learning_page.shown.connect(workspace._learning_viewport_timer.start)
    workspace.learning_layout = QVBoxLayout(workspace.learning_page)
    workspace.learning_layout.setContentsMargins(6, 6, 6, 6)
    workspace.learning_layout.setSpacing(4)

    workspace.workspace_toolbar = QToolBar(workspace.learning_page)
    workspace.workspace_toolbar.setObjectName("learningWorkspaceToolbar")
    workspace.workspace_toolbar.setMovable(False)
    workspace.workspace_toolbar.setFloatable(False)
    workspace.workspace_toolbar.setToolButtonStyle(
        Qt.ToolButtonStyle.ToolButtonTextOnly
    )
    workspace.learning_layout.addWidget(workspace.workspace_toolbar)

    workspace.learning_splitter = QSplitter(
        Qt.Orientation.Horizontal,
        workspace.learning_page,
    )
    workspace.learning_splitter.setObjectName("learningWorkspaceSplitter")
    workspace.learning_splitter.setChildrenCollapsible(False)

    workspace.dataset_scroll = QScrollArea(workspace.learning_splitter)
    workspace.dataset_scroll.setObjectName("learningDatasetScroll")
    workspace.dataset_scroll.setWidgetResizable(True)
    workspace.dataset_scroll.setHorizontalScrollBarPolicy(
        Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    workspace.dataset_scroll.setVerticalScrollBarPolicy(
        Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )
    workspace.dataset_scroll.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.Expanding,
    )

    workspace.dataset_stack = _CurrentDatasetPage(workspace.dataset_scroll)
    workspace.dataset_stack.setObjectName("learningDatasetTaskStack")
    workspace.dataset_stack.addWidget(workspace.classification_panel)
    workspace.dataset_stack.addWidget(workspace.detection_panel)
    workspace.dataset_stack.addWidget(workspace.segmentation_panel)
    workspace.dataset_scroll.setWidget(workspace.dataset_stack)
    dataset_content_width = max(
        panel.minimumWidth()
        for panel in (
            workspace.classification_panel,
            workspace.detection_panel,
            workspace.segmentation_panel,
        )
    )
    workspace.dataset_scroll.setMinimumWidth(
        dataset_content_width
        + (2 * workspace.dataset_scroll.frameWidth())
        + workspace.dataset_scroll.verticalScrollBar().sizeHint().width()
    )

    workspace.learning_splitter.addWidget(workspace.dataset_scroll)
    workspace.learning_splitter.addWidget(workspace.training_panel)
    workspace.learning_splitter.setStretchFactor(0, 1)
    workspace.learning_splitter.setStretchFactor(1, 1)
    workspace.learning_layout.addWidget(workspace.learning_splitter, 1)

    capture_tabs.addTab(
        workspace.learning_page,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Датасеты и обучение",
        ),
    )
    workspace._ui_translations.bind(capture_tabs, 'tabText', 'Датасеты и обучение', index=capture_tabs.count()-1)
    learning_index = capture_tabs.indexOf(workspace.learning_page)
    from application_test_lab.context_help import DemoHelpButton
    workspace.demonstration_help_button = DemoHelpButton(
        "dataset", workspace._settings_manager, capture_tabs)
    capture_tabs.tabBar().setTabButton(
        learning_index, QTabBar.ButtonPosition.RightSide, workspace.demonstration_help_button)
    capture_tabs.setTabToolTip(
        learning_index,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Создание датасета, разметка на Canvas, обучение и оценка модели",
        ),
    )
    workspace._main_window.learning_workspace_tab = workspace.learning_page


def build_context_toolbar(workspace: LearningWorkspaceCoordinator) -> None:
    workspace.context_toolbar = QToolBar(workspace.learning_page)
    workspace.context_toolbar.setObjectName("learning_context_toolbar")
    workspace.context_toolbar.setMovable(False)
    workspace.context_toolbar.setFloatable(False)
    workspace.context_toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    workspace.context_label = QLabel(workspace.context_toolbar)
    workspace.context_label.setObjectName("learningContextLabel")
    workspace.context_label.setMargin(5)
    workspace.context_toolbar.addWidget(workspace.context_label)
    mode_spacer = QWidget(workspace.context_toolbar)
    mode_spacer.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.Preferred,
    )
    workspace.context_toolbar.addWidget(mode_spacer)
    workspace.display_mode_label = QLabel(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Интерфейс:",
        ),
        workspace.context_toolbar,
    )
    workspace._ui_translations.bind(workspace.display_mode_label, 'text', 'Интерфейс:')
    workspace.display_mode_label.setMargin(5)
    workspace.context_toolbar.addWidget(workspace.display_mode_label)
    workspace.display_mode_combo = QComboBox(workspace.context_toolbar)
    workspace.display_mode_combo.setObjectName("learningDisplayModeCombo")
    workspace.display_mode_combo.setAccessibleName(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Режим отображения обучения моделей",
        )
    )
    workspace._ui_translations.bind(workspace.display_mode_combo, 'accessibleName', 'Режим отображения обучения моделей')
    workspace.display_mode_combo.setToolTip(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Упрощённый режим показывает только текущий шаг; расширенный — все параметры, диагностику и профессиональные действия.",
        )
    )
    workspace._ui_translations.bind(workspace.display_mode_combo, 'toolTip', 'Упрощённый режим показывает только текущий шаг; расширенный — все параметры, диагностику и профессиональные действия.')
    workspace.display_mode_combo.addItem(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Упрощённый",
        ),
        LearningDisplayMode.SIMPLE.value,
    )
    workspace._ui_translations.bind(workspace.display_mode_combo, 'itemText', 'Упрощённый', index=workspace.display_mode_combo.count()-1)
    workspace.display_mode_combo.addItem(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Расширенный",
        ),
        LearningDisplayMode.ADVANCED.value,
    )
    workspace._ui_translations.bind(workspace.display_mode_combo, 'itemText', 'Расширенный', index=workspace.display_mode_combo.count()-1)
    mode_index = workspace.display_mode_combo.findData(workspace._display_mode.value)
    workspace.display_mode_combo.setCurrentIndex(mode_index)
    workspace.display_mode_combo.currentIndexChanged.connect(
        workspace._on_display_mode_changed
    )
    workspace.context_toolbar.addWidget(workspace.display_mode_combo)
    workspace.correction_separator = workspace.context_toolbar.addSeparator()
    workspace.correction_previous_action = QAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "← Предыдущая ошибка",
        ),
        workspace.context_toolbar,
    )
    workspace.correction_previous_action.triggered.connect(
        lambda: workspace._navigate_correction(-1)
    )
    workspace.context_toolbar.addAction(workspace.correction_previous_action)
    workspace.correction_queue_label = QLabel(workspace.context_toolbar)
    workspace.correction_queue_label.setMargin(5)
    workspace.context_toolbar.addWidget(workspace.correction_queue_label)
    workspace.correction_next_action = QAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Следующая ошибка →",
        ),
        workspace.context_toolbar,
    )
    workspace.correction_next_action.triggered.connect(
        lambda: workspace._navigate_correction(1)
    )
    workspace.context_toolbar.addAction(workspace.correction_next_action)
    workspace._sync_correction_navigation()
    workspace.learning_layout.insertWidget(0, workspace.context_toolbar)
    workspace._ui_translations.retranslated.connect(workspace._update_context_label)


def build_actions(workspace: LearningWorkspaceCoordinator) -> None:
    workspace.new_dataset_action = workspace.workspace_toolbar.addAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Новый датасет…",
        ),
        workspace._create_dataset,
    )
    workspace._ui_translations.bind(workspace.new_dataset_action, 'text', 'Новый датасет…')
    workspace.new_dataset_action.setObjectName("learningNewDatasetAction")
    workspace.new_dataset_action.setToolTip(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Создать датасет и задать его задачу, классы и источник данных.",
        )
    )
    workspace._ui_translations.bind(workspace.new_dataset_action, 'toolTip', 'Создать датасет и задать его задачу, классы и источник данных.')
    workspace.import_files_action = workspace.workspace_toolbar.addAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Добавить изображения…",
        ),
        workspace._choose_import_files,
    )
    workspace._ui_translations.bind(workspace.import_files_action, 'text', 'Добавить изображения…')
    workspace.import_files_action.setObjectName("learningImportFilesAction")
    workspace.import_files_action.setToolTip(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Добавить выбранные изображения в открытый датасет.",
        )
    )
    workspace._ui_translations.bind(workspace.import_files_action, 'toolTip', 'Добавить выбранные изображения в открытый датасет.')
    workspace.selector_import_action = workspace.workspace_toolbar.addAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Добавить текущее изображение/разметку…",
        ),
        workspace._import_current_canvas_source,
    )
    workspace._ui_translations.bind(workspace.selector_import_action, 'text', 'Добавить текущее изображение/разметку…')
    workspace.selector_import_action.setObjectName("learningSelectorImportAction")
    workspace.selector_import_action.setToolTip(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Добавить текущее изображение из селектора вместе с доступной разметкой.",
        )
    )
    workspace._ui_translations.bind(workspace.selector_import_action, 'toolTip', 'Добавить текущее изображение из селектора вместе с доступной разметкой.')
    workspace.import_folder_action = workspace.workspace_toolbar.addAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Импортировать папку…",
        ),
        workspace._choose_import_folder,
    )
    workspace._ui_translations.bind(workspace.import_folder_action, 'text', 'Импортировать папку…')
    workspace.import_folder_action.setObjectName("learningImportFolderAction")
    workspace.import_folder_action.setToolTip(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Добавить поддерживаемые изображения из выбранной папки.",
        )
    )
    workspace._ui_translations.bind(workspace.import_folder_action, 'toolTip', 'Добавить поддерживаемые изображения из выбранной папки.')
    workspace.capture_import_action = workspace.workspace_toolbar.addAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Добавить кадры Capture/Timeline…",
        ),
        workspace._choose_capture_timeline_frames,
    )
    workspace._ui_translations.bind(workspace.capture_import_action, 'text', 'Добавить кадры Capture/Timeline…')
    workspace.capture_import_action.setObjectName("learningCaptureImportAction")
    workspace.capture_import_action.setToolTip(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Выбрать кадры из Capture/Timeline и добавить их в открытый датасет.",
        )
    )
    workspace._ui_translations.bind(workspace.capture_import_action, 'toolTip', 'Выбрать кадры из Capture/Timeline и добавить их в открытый датасет.')
    workspace.project_snapshot_action = workspace.workspace_toolbar.addAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Экспортировать снимок проекта…",
        ),
        workspace._request_project_snapshot,
    )
    workspace._ui_translations.bind(workspace.project_snapshot_action, 'text', 'Экспортировать снимок проекта…')
    workspace.project_snapshot_action.setObjectName("learningProjectSnapshotAction")
    workspace.project_snapshot_action.setToolTip(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Сохранить переносимый снимок датасетов, запусков и моделей проекта.",
        )
    )
    workspace._ui_translations.bind(workspace.project_snapshot_action, 'toolTip', 'Сохранить переносимый снимок датасетов, запусков и моделей проекта.')
    workspace.demo_separator = workspace.workspace_toolbar.addSeparator()
    workspace.demo_dataset_action = workspace.workspace_toolbar.addAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Учебный пример",
        ),
        workspace._open_bundled_demo_dataset,
    )
    workspace._ui_translations.bind(workspace.demo_dataset_action, 'text', 'Учебный пример')
    workspace.demo_dataset_action.setObjectName("learningDemoDatasetAction")
    workspace.demo_dataset_action.setToolTip(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Открыть редактируемую рабочую копию 300 размеченных цветных фотографий Flowers mini.",
        )
    )
    workspace._ui_translations.bind(workspace.demo_dataset_action, 'toolTip', 'Открыть редактируемую рабочую копию 300 размеченных цветных фотографий Flowers mini.')
    workspace.demo_training_suite_action = workspace.workspace_toolbar.addAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Учебное сравнение: 2 запуска · F8",
        ),
        workspace._start_demo_training_suite,
    )
    workspace._ui_translations.bind(workspace.demo_training_suite_action, 'text', 'Учебное сравнение: 2 запуска · F8')
    workspace.demo_training_suite_action.setObjectName(
        "learningDemoTrainingSuiteAction"
    )
    workspace.demo_training_suite_action.setShortcut(QKeySequence("F8"))
    workspace.demo_training_suite_action.setShortcutContext(
        Qt.ShortcutContext.WindowShortcut
    )
    workspace.demo_training_suite_action.setToolTip(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Создать или открыть учебный draft и последовательно выполнить два реальных CPU-сценария обучения через этот интерфейс.",
        )
    )
    workspace._ui_translations.bind(workspace.demo_training_suite_action, 'toolTip', 'Создать или открыть учебный draft и последовательно выполнить два реальных CPU-сценария обучения через этот интерфейс.')
    workspace._main_window.addAction(workspace.demo_training_suite_action)
    workspace.add_data_button = QToolButton(workspace.workspace_toolbar)
    workspace.add_data_button.setObjectName("learningAddDataButton")
    workspace.add_data_button.setText(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Добавить данные",
        )
    )
    workspace._ui_translations.bind(workspace.add_data_button, 'text', 'Добавить данные')
    workspace.add_data_button.setAccessibleName(workspace.add_data_button.text())
    workspace.add_data_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    workspace.add_data_menu = QMenu(workspace.add_data_button)

    def add_data_menu_action(
        object_name: str,
        text: str,
        callback,
    ) -> QAction:
        item = workspace.add_data_menu.addAction(text, callback)
        item.setObjectName(object_name)
        return item

    workspace.add_data_files_menu_action = add_data_menu_action(
        "learningAddDataFilesMenuAction",
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Изображения…",
        ),
        workspace._choose_import_files,
    )
    workspace.add_data_folder_menu_action = add_data_menu_action(
        "learningAddDataFolderMenuAction",
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Папка…",
        ),
        workspace._choose_import_folder,
    )
    workspace.add_data_canvas_menu_action = add_data_menu_action(
        "learningAddDataCanvasMenuAction",
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Текущее изображение или разметка…",
        ),
        workspace._import_current_canvas_source,
    )
    workspace.add_data_capture_menu_action = add_data_menu_action(
        "learningAddDataCaptureMenuAction",
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Кадры Capture/Timeline…",
        ),
        workspace._choose_capture_timeline_frames,
    )
    workspace.add_data_button.setMenu(workspace.add_data_menu)
    for target, source in (
        (workspace.add_data_files_menu_action, "Изображения…"),
        (workspace.add_data_folder_menu_action, "Папка…"),
        (workspace.add_data_canvas_menu_action, "Текущее изображение или разметка…"),
        (workspace.add_data_capture_menu_action, "Кадры Capture/Timeline…"),
    ):
        workspace._ui_translations.bind(target, "text", source)
    workspace.add_data_toolbar_action = workspace.workspace_toolbar.insertWidget(
        workspace.import_files_action,
        workspace.add_data_button,
    )

    workspace.more_actions_button = QToolButton(workspace.workspace_toolbar)
    workspace.more_actions_button.setObjectName("learningMoreActionsButton")
    workspace.more_actions_button.setAccessibleName(QCoreApplication.translate(
        "LearningWorkspaceCoordinator", "Дополнительные действия"))
    workspace.more_actions_button.setToolTip(QCoreApplication.translate(
        "LearningWorkspaceCoordinator", "Среда обучения и редкие действия с проектом."))
    workspace._ui_translations.bind_compact(
        workspace.more_actions_button, 'Дополнительные действия', glyph='more',
        tooltip_source='Среда обучения и редкие действия с проектом.',
    )
    workspace.more_actions_button.setPopupMode(
        QToolButton.ToolButtonPopupMode.InstantPopup
    )
    workspace.more_actions_menu = QMenu(workspace.more_actions_button)
    workspace.training_environment_menu_action = workspace.more_actions_menu.addAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Подготовить среду обучения…",
        ),
        lambda: workspace._open_training_runtime_dependencies("ml.runtime"),
    )
    workspace._ui_translations.bind(workspace.training_environment_menu_action, 'text', 'Подготовить среду обучения…')
    workspace.training_environment_menu_action.setObjectName(
        "learningTrainingEnvironmentMenuAction"
    )
    workspace.training_environment_menu_action.setToolTip(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Проверить, установить или восстановить компоненты PyTorch и "
            "TorchVision для обучения моделей.",
        )
    )
    workspace._ui_translations.bind(workspace.training_environment_menu_action, 'toolTip', 'Проверить, установить или восстановить компоненты PyTorch и TorchVision для обучения моделей.')
    workspace.more_actions_menu.addSeparator()
    workspace.project_snapshot_menu_action = workspace.more_actions_menu.addAction(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Экспортировать снимок проекта…",
        ),
        workspace._request_project_snapshot,
    )
    workspace._ui_translations.bind(workspace.project_snapshot_menu_action, 'text', 'Экспортировать снимок проекта…')
    workspace.project_snapshot_menu_action.setObjectName(
        "learningProjectSnapshotMenuAction"
    )
    workspace.more_actions_button.setMenu(workspace.more_actions_menu)
    workspace.more_actions_toolbar_action = workspace.workspace_toolbar.addWidget(
        workspace.more_actions_button
    )
    workspace._build_canvas_annotation_actions()
    from application_test_lab.context_help import DemoHelpButton

    workspace.dataset_agent_help_button = DemoHelpButton(
        "dataset-agent",
        workspace._settings_manager,
        workspace.workspace_toolbar,
    )
    workspace.workspace_toolbar.addWidget(workspace.dataset_agent_help_button)
    from ..model_training_agent import ModelTrainingAgentLauncher

    workspace.model_training_agent_button = ModelTrainingAgentLauncher(workspace.workspace_toolbar)
    workspace.model_training_agent_button.clicked.connect(workspace._open_model_training_agent)
    workspace.workspace_toolbar.addWidget(workspace.model_training_agent_button)


def set_project_snapshot_enabled(
    workspace: LearningWorkspaceCoordinator, enabled: bool
) -> None:
    workspace.project_snapshot_action.setEnabled(bool(enabled))
    workspace.project_snapshot_menu_action.setEnabled(bool(enabled))


class _CurrentDatasetPage(QStackedWidget):
    """Host one task panel without sizing from hidden task panels."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pages: list[QWidget] = []

    def addWidget(self, page: QWidget) -> None:
        if page in self._pages:
            raise ValueError("Dataset page is already registered")
        self._pages.append(page)
        if len(self._pages) == 1:
            super().addWidget(page)
            return
        page.setParent(self)
        page.hide()

    def setCurrentWidget(self, page: QWidget) -> None:
        if page not in self._pages:
            raise ValueError("Dataset page is not registered")
        previous = super().currentWidget()
        if page is previous:
            return
        if previous is not None:
            super().removeWidget(previous)
            previous.hide()
        super().addWidget(page)
        super().setCurrentWidget(page)
        page.show()
        self.updateGeometry()


class _LearningPage(QWidget):
    shown = Signal()

    def minimumSizeHint(self) -> QSize:
        # The lower panel lies between the side panels: a page nobody looks at must not widen the window.
        return super().minimumSizeHint() if self.isVisible() else QSize(0, 0)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.updateGeometry()
        self.shown.emit()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.updateGeometry()
