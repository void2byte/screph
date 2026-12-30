from __future__ import annotations

from ui_common import notifications
from ui_common.combobox import set_combo_item_enabled

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.application.save_profile_service import (
    SAVE_TARGET_INTERNAL,
    SAVE_TARGET_ROS2,
    SAVE_SCOPE_ASK,
    SAVE_SCOPE_CURRENT,
    SAVE_SCOPE_SUBPROJECT,
    SaveProfile,
    build_save_profile_preview,
    get_default_save_profile,
    get_save_target_descriptor,
    get_scope_label,
    iter_feature_color_format_options,
    iter_agent_document_detail_options,
    iter_feature_coordinate_space_options,
    iter_feature_output_mode_options,
    iter_code_tool_options,
    iter_project_python_missing_component_action_options,
    iter_project_python_environment_manager_options,
    iter_project_runtime_dependency_version_options,
    iter_save_target_descriptors,
    normalize_save_profile,
    project_target_for_program_mode,
)
from screen_selector.program_mode import ProgramMode, parse_program_mode
from screen_selector.program_mode_presentation import program_mode_display_name
from screen_selector.selector.ui.dialogs.save_settings_tooltips import (
    apply_save_settings_tooltips,
)


class SaveSettingsDialog(QDialog):
    def __init__(
        self,
        profile: SaveProfile | dict | None = None,
        *,
        project_name: str = "project",
        program_mode: ProgramMode | str = ProgramMode.GUI_AUTOMATION,
        parent=None,
        project_owner=None,
        managed_target_title: str = "",
    ) -> None:
        super().__init__(parent)
        self._project_name = str(project_name or "project").strip() or "project"
        self._program_mode = parse_program_mode(program_mode)
        self._project_owner = project_owner
        self._managed_target_title = managed_target_title
        self._save_after_apply = False
        self._profile = normalize_save_profile(profile or get_default_save_profile())

        self.setModal(True)
        self.resize(680, 640)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(10)

        self.tabs = QTabWidget(self)
        self.general_tab = QWidget(self.tabs)
        general_layout = QVBoxLayout(self.general_tab)
        general_layout.setContentsMargins(8, 8, 8, 8)
        general_layout.setSpacing(10)
        self.tabs.addTab(self.general_tab, "")
        root_layout.addWidget(self.tabs, 1)

        form_group = QGroupBox(self.general_tab)
        form_layout = QFormLayout(form_group)
        form_layout.setContentsMargins(10, 10, 10, 10)
        form_layout.setSpacing(8)

        self.program_mode_label = QLabel(form_group)
        self.program_mode_label.setWordWrap(True)
        form_layout.addRow(self.tr("Режим разработки"), self.program_mode_label)

        self.target_combo = QComboBox(form_group)
        for descriptor in iter_save_target_descriptors(self._program_mode):
            label = (
                self.tr("Общий проект")
                if descriptor.id == SAVE_TARGET_INTERNAL
                else self.tr("Узел ROS 2")
                if descriptor.id == SAVE_TARGET_ROS2
                else descriptor.label
            )
            self.target_combo.addItem(label, descriptor.id)
        form_layout.addRow(self.tr("Среда проекта"), self.target_combo)
        self.target_combo.setEnabled(not bool(managed_target_title))
        self.managed_target_label = QLabel(form_group)
        self.managed_target_label.setWordWrap(True)
        self.managed_target_label.setTextFormat(Qt.TextFormat.PlainText)
        self.managed_target_label.setVisible(bool(managed_target_title))
        form_layout.addRow(self.managed_target_label)
        self.ros_settings_button = QPushButton(form_group)
        self.ros_settings_button.setObjectName("SaveRosSettings")
        self.ros_settings_button.setEnabled(project_owner is not None)
        self.ros_settings_button.clicked.connect(self._open_ros_settings)
        form_layout.addRow(self.ros_settings_button)

        self.code_tool_combo = QComboBox(form_group)
        for label, mode in iter_code_tool_options():
            self.code_tool_combo.addItem(label, mode)
        form_layout.addRow(self.tr("Где открывать код"), self.code_tool_combo)

        self.open_code_tool_checkbox = QCheckBox(form_group)
        self.open_code_tool_checkbox.setObjectName("SaveOpenCodeAfterSave")
        form_layout.addRow(self.tr("После сохранения"), self.open_code_tool_checkbox)
        self.auto_start_code_agent_checkbox = QCheckBox(form_group)
        self.auto_start_code_agent_checkbox.setObjectName("SaveAutoStartCodeAgent")
        form_layout.addRow(self.tr("При передаче в Code"), self.auto_start_code_agent_checkbox)

        self.scope_combo = QComboBox(form_group)
        self.scope_combo.addItem(
            get_scope_label(SAVE_SCOPE_CURRENT), SAVE_SCOPE_CURRENT
        )
        self.scope_combo.addItem(
            get_scope_label(SAVE_SCOPE_SUBPROJECT), SAVE_SCOPE_SUBPROJECT
        )
        self.scope_combo.addItem(get_scope_label(SAVE_SCOPE_ASK), SAVE_SCOPE_ASK)
        form_layout.addRow(self.tr("Как сохранять проект"), self.scope_combo)

        general_layout.addWidget(form_group)

        feature_group = QGroupBox(self.general_tab)
        feature_layout = QFormLayout(feature_group)
        feature_layout.setContentsMargins(10, 10, 10, 10)
        feature_layout.setSpacing(8)

        self.feature_output_mode_combo = QComboBox(feature_group)
        for label, mode in iter_feature_output_mode_options():
            self.feature_output_mode_combo.addItem(label, mode)
        feature_layout.addRow(
            self.tr("Формат признаков"), self.feature_output_mode_combo
        )

        self.feature_coordinate_space_combo = QComboBox(feature_group)
        for label, mode in iter_feature_coordinate_space_options():
            self.feature_coordinate_space_combo.addItem(label, mode)
        feature_layout.addRow(
            self.tr("Координаты признаков"),
            self.feature_coordinate_space_combo,
        )

        colors_row = QHBoxLayout()
        colors_row.setContentsMargins(0, 0, 0, 0)
        colors_row.setSpacing(6)
        self.feature_color_format_checkboxes: dict[str, QCheckBox] = {}
        for label, key in iter_feature_color_format_options():
            checkbox = QCheckBox(label, feature_group)
            self.feature_color_format_checkboxes[key] = checkbox
            colors_row.addWidget(checkbox)
        colors_row.addStretch(1)
        feature_layout.addRow(self.tr("Форматы цвета"), colors_row)

        self.feature_include_assets_checkbox = QCheckBox(feature_group)
        feature_layout.addRow(
            self.tr("Crop-файлы признаков"),
            self.feature_include_assets_checkbox,
        )

        self.feature_include_summary_checkbox = QCheckBox(feature_group)
        feature_layout.addRow(
            self.tr("Сводка признаков"),
            self.feature_include_summary_checkbox,
        )

        general_layout.addWidget(feature_group)
        self.feature_group = feature_group

        preview_group = QGroupBox(self.general_tab)
        preview_layout = QVBoxLayout(preview_group)
        preview_layout.setContentsMargins(10, 10, 10, 10)
        preview_layout.setSpacing(6)

        self.preview_label = QLabel(preview_group)
        self.preview_label.setWordWrap(True)
        preview_layout.addWidget(self.preview_label)

        general_layout.addWidget(preview_group)
        general_layout.addStretch(1)

        self.agent_documents_scroll = QScrollArea(self.tabs)
        self.agent_documents_scroll.setWidgetResizable(True)
        self.agent_documents_page = QWidget(self.agent_documents_scroll)
        agent_layout = QVBoxLayout(self.agent_documents_page)
        agent_layout.setContentsMargins(8, 8, 8, 8)
        agent_layout.setSpacing(10)

        self.agent_documents_intro_label = QLabel(self.agent_documents_page)
        self.agent_documents_intro_label.setWordWrap(True)
        agent_layout.addWidget(self.agent_documents_intro_label)

        self.agent_experiment_group = QGroupBox(self.agent_documents_page)
        experiment_layout = QFormLayout(self.agent_experiment_group)
        experiment_layout.setContentsMargins(10, 10, 10, 10)
        experiment_layout.setSpacing(8)

        self.agent_documents_enabled_checkbox = QCheckBox(self.agent_experiment_group)
        experiment_layout.addRow(
            self.tr("Адаптер"),
            self.agent_documents_enabled_checkbox,
        )

        self.agent_documents_handoff_checkbox = QCheckBox(self.agent_experiment_group)
        experiment_layout.addRow(
            self.tr("Agent Handoff"),
            self.agent_documents_handoff_checkbox,
        )

        self.agent_documents_detail_combo = QComboBox(self.agent_experiment_group)
        for label, value in iter_agent_document_detail_options():
            self.agent_documents_detail_combo.addItem(label, value)
        experiment_layout.addRow(
            self.tr("Детализация"),
            self.agent_documents_detail_combo,
        )
        agent_layout.addWidget(self.agent_experiment_group)

        self.agent_contents_group = QGroupBox(self.agent_documents_page)
        contents_layout = QFormLayout(self.agent_contents_group)
        contents_layout.setContentsMargins(10, 10, 10, 10)
        contents_layout.setSpacing(8)

        self.agent_include_geometry_checkbox = QCheckBox(self.agent_contents_group)
        contents_layout.addRow(
            self.tr("Геометрия"), self.agent_include_geometry_checkbox
        )
        self.agent_include_relations_checkbox = QCheckBox(self.agent_contents_group)
        contents_layout.addRow(self.tr("Связи"), self.agent_include_relations_checkbox)
        self.agent_include_resources_checkbox = QCheckBox(self.agent_contents_group)
        contents_layout.addRow(
            self.tr("Ресурсы"), self.agent_include_resources_checkbox
        )
        self.agent_include_cv_checkbox = QCheckBox(self.agent_contents_group)
        contents_layout.addRow(self.tr("Результаты CV"), self.agent_include_cv_checkbox)
        self.agent_include_capture_checkbox = QCheckBox(self.agent_contents_group)
        contents_layout.addRow(
            self.tr("Контекст захвата"), self.agent_include_capture_checkbox
        )
        self.agent_include_ui_state_checkbox = QCheckBox(self.agent_contents_group)
        contents_layout.addRow(
            self.tr("Состояние редактора"), self.agent_include_ui_state_checkbox
        )
        self.agent_include_diagnostics_checkbox = QCheckBox(self.agent_contents_group)
        contents_layout.addRow(
            self.tr("Диагностика"), self.agent_include_diagnostics_checkbox
        )
        self.agent_include_empty_checkbox = QCheckBox(self.agent_contents_group)
        contents_layout.addRow(
            self.tr("Пустые разделы"), self.agent_include_empty_checkbox
        )
        agent_layout.addWidget(self.agent_contents_group)

        self.agent_limits_group = QGroupBox(self.agent_documents_page)
        limits_layout = QFormLayout(self.agent_limits_group)
        limits_layout.setContentsMargins(10, 10, 10, 10)
        limits_layout.setSpacing(8)

        self.agent_archive_json_checkbox = QCheckBox(self.agent_limits_group)
        limits_layout.addRow(self.tr("Архив JSON"), self.agent_archive_json_checkbox)
        self.agent_pretty_print_checkbox = QCheckBox(self.agent_limits_group)
        limits_layout.addRow(self.tr("Формат JSON"), self.agent_pretty_print_checkbox)

        self.agent_max_entities_spin = QSpinBox(self.agent_limits_group)
        self.agent_max_entities_spin.setRange(1, 10_000)
        self.agent_max_entities_spin.setSingleStep(50)
        limits_layout.addRow(
            self.tr("Объектов на раздел"), self.agent_max_entities_spin
        )

        self.agent_max_text_spin = QSpinBox(self.agent_limits_group)
        self.agent_max_text_spin.setRange(128, 65_536)
        self.agent_max_text_spin.setSingleStep(256)
        limits_layout.addRow(self.tr("Текстовое поле"), self.agent_max_text_spin)

        self.agent_archive_note_label = QLabel(self.agent_limits_group)
        self.agent_archive_note_label.setWordWrap(True)
        limits_layout.addRow(self.agent_archive_note_label)
        agent_layout.addWidget(self.agent_limits_group)
        self.agent_documents_scroll.setWidget(self.agent_documents_page)
        self.tabs.addTab(self.agent_documents_scroll, "")

        self.python_environment_page = QWidget(self.agent_documents_page)
        python_environment_layout = QVBoxLayout(self.python_environment_page)
        python_environment_layout.setContentsMargins(8, 8, 8, 8)
        python_environment_layout.setSpacing(10)

        self.python_environment_intro_label = QLabel(self.python_environment_page)
        self.python_environment_intro_label.setWordWrap(True)
        python_environment_layout.addWidget(self.python_environment_intro_label)

        self.python_environment_group = QGroupBox(self.python_environment_page)
        environment_form = QFormLayout(self.python_environment_group)
        environment_form.setContentsMargins(10, 10, 10, 10)
        environment_form.setSpacing(8)

        self.python_environment_enabled_checkbox = QCheckBox(
            self.python_environment_group
        )
        environment_form.addRow(
            self.tr("Подготовка"),
            self.python_environment_enabled_checkbox,
        )

        self.python_environment_manager_combo = QComboBox(self.python_environment_group)
        for label, value in iter_project_python_environment_manager_options():
            self.python_environment_manager_combo.addItem(label, value)
        environment_form.addRow(
            self.tr("Менеджер среды"),
            self.python_environment_manager_combo,
        )

        self.python_environment_python_version_edit = QLineEdit(
            self.python_environment_group
        )
        self.python_environment_python_version_edit.setPlaceholderText("3.12.10")
        environment_form.addRow(
            self.tr("Версия Python"),
            self.python_environment_python_version_edit,
        )

        self.python_environment_missing_action_combo = QComboBox(
            self.python_environment_group
        )
        for label, value in iter_project_python_missing_component_action_options():
            self.python_environment_missing_action_combo.addItem(label, value)
        environment_form.addRow(
            self.tr("Если компонента нет"),
            self.python_environment_missing_action_combo,
        )

        self.python_environment_create_pyproject_checkbox = QCheckBox(
            self.python_environment_group
        )
        environment_form.addRow(
            self.tr("Метаданные"),
            self.python_environment_create_pyproject_checkbox,
        )
        self.python_environment_create_requirements_checkbox = QCheckBox(
            self.python_environment_group
        )
        environment_form.addRow(
            self.tr("Совместимость"),
            self.python_environment_create_requirements_checkbox,
        )
        self.python_environment_sync_checkbox = QCheckBox(self.python_environment_group)
        environment_form.addRow(
            self.tr("Зависимости"),
            self.python_environment_sync_checkbox,
        )
        self.python_environment_allow_network_checkbox = QCheckBox(
            self.python_environment_group
        )
        environment_form.addRow(
            self.tr("Сеть"),
            self.python_environment_allow_network_checkbox,
        )
        python_environment_layout.addWidget(self.python_environment_group)

        self.python_environment_dependencies_group = QGroupBox(
            self.python_environment_page
        )
        dependencies_form = QFormLayout(self.python_environment_dependencies_group)
        dependencies_form.setContentsMargins(10, 10, 10, 10)
        dependencies_form.setSpacing(8)
        self.python_environment_target_dependencies_checkbox = QCheckBox(
            self.python_environment_dependencies_group
        )
        dependencies_form.addRow(
            self.tr("Целевая среда"),
            self.python_environment_target_dependencies_checkbox,
        )
        self.python_environment_ml_dependencies_checkbox = QCheckBox(
            self.python_environment_dependencies_group
        )
        dependencies_form.addRow(
            self.tr("Машинное обучение"),
            self.python_environment_ml_dependencies_checkbox,
        )
        self.python_environment_timeout_spin = QSpinBox(
            self.python_environment_dependencies_group
        )
        self.python_environment_timeout_spin.setRange(30, 3600)
        self.python_environment_timeout_spin.setSingleStep(30)
        dependencies_form.addRow(
            self.tr("Тайм-аут подготовки"),
            self.python_environment_timeout_spin,
        )
        python_environment_layout.addWidget(self.python_environment_dependencies_group)

        self.python_environment_versions_group = QGroupBox(
            self.python_environment_page
        )
        versions_form = QFormLayout(self.python_environment_versions_group)
        versions_form.setContentsMargins(10, 10, 10, 10)
        versions_form.setSpacing(8)
        self.python_environment_dependency_version_edits: dict[str, QLineEdit] = {}
        for package, label, default_version in (
            iter_project_runtime_dependency_version_options()
        ):
            version_edit = QLineEdit(self.python_environment_versions_group)
            version_edit.setPlaceholderText(default_version)
            version_edit.setClearButtonEnabled(True)
            versions_form.addRow(label, version_edit)
            self.python_environment_dependency_version_edits[package] = version_edit
        python_environment_layout.addWidget(self.python_environment_versions_group)

        self.python_environment_storage_label = QLabel(self.python_environment_page)
        self.python_environment_storage_label.setWordWrap(True)
        python_environment_layout.addWidget(self.python_environment_storage_label)
        python_environment_layout.addStretch(1)
        agent_layout.addWidget(self.python_environment_page)
        agent_layout.addStretch(1)

        buttons_layout = QHBoxLayout()
        buttons_layout.addStretch(1)

        self.apply_button = QPushButton(self)
        self.apply_button.clicked.connect(self._accept_apply)
        buttons_layout.addWidget(self.apply_button)

        self.apply_and_save_button = QPushButton(self)
        self.apply_and_save_button.clicked.connect(self._accept_apply_and_save)
        buttons_layout.addWidget(self.apply_and_save_button)

        self.cancel_button = QPushButton(self)
        self.cancel_button.clicked.connect(self.reject)
        buttons_layout.addWidget(self.cancel_button)

        root_layout.addLayout(buttons_layout)

        self.target_combo.currentIndexChanged.connect(self._update_preview)
        self.target_combo.currentIndexChanged.connect(self._update_python_environment_controls_enabled)
        self.code_tool_combo.currentIndexChanged.connect(self._update_preview)
        self.scope_combo.currentIndexChanged.connect(self._update_preview)
        self.open_code_tool_checkbox.toggled.connect(self._update_preview)
        self.auto_start_code_agent_checkbox.toggled.connect(self._update_preview)
        self.feature_output_mode_combo.currentIndexChanged.connect(self._update_preview)
        self.feature_coordinate_space_combo.currentIndexChanged.connect(
            self._update_preview
        )
        self.feature_include_assets_checkbox.toggled.connect(self._update_preview)
        self.feature_include_summary_checkbox.toggled.connect(self._update_preview)
        for checkbox in self.feature_color_format_checkboxes.values():
            checkbox.toggled.connect(self._update_preview)
        self.agent_documents_enabled_checkbox.toggled.connect(
            self._update_agent_controls_enabled
        )
        self.agent_documents_enabled_checkbox.toggled.connect(self._update_preview)
        self.agent_documents_handoff_checkbox.toggled.connect(self._update_preview)
        self.agent_documents_detail_combo.currentIndexChanged.connect(
            self._update_preview
        )
        for checkbox in (
            self.agent_include_geometry_checkbox,
            self.agent_include_relations_checkbox,
            self.agent_include_resources_checkbox,
            self.agent_include_cv_checkbox,
            self.agent_include_capture_checkbox,
            self.agent_include_ui_state_checkbox,
            self.agent_include_diagnostics_checkbox,
            self.agent_include_empty_checkbox,
            self.agent_archive_json_checkbox,
            self.agent_pretty_print_checkbox,
        ):
            checkbox.toggled.connect(self._update_preview)
        self.agent_max_entities_spin.valueChanged.connect(self._update_preview)
        self.agent_max_text_spin.valueChanged.connect(self._update_preview)
        self.python_environment_enabled_checkbox.toggled.connect(
            self._update_python_environment_controls_enabled
        )
        self.python_environment_enabled_checkbox.toggled.connect(self._update_preview)
        self.python_environment_manager_combo.currentIndexChanged.connect(
            self._update_preview
        )
        self.python_environment_missing_action_combo.currentIndexChanged.connect(
            self._update_preview
        )
        self.python_environment_python_version_edit.editingFinished.connect(
            self._update_preview
        )
        for version_edit in self.python_environment_dependency_version_edits.values():
            version_edit.editingFinished.connect(self._update_preview)
        for checkbox in (
            self.python_environment_create_pyproject_checkbox,
            self.python_environment_create_requirements_checkbox,
            self.python_environment_sync_checkbox,
            self.python_environment_allow_network_checkbox,
            self.python_environment_target_dependencies_checkbox,
            self.python_environment_ml_dependencies_checkbox,
        ):
            checkbox.toggled.connect(self._update_preview)
        self.python_environment_timeout_spin.valueChanged.connect(self._update_preview)

        self._apply_profile_to_controls(self._profile)
        self._update_agent_controls_enabled()
        self._update_python_environment_controls_enabled()
        self.retranslate_ui()
        self._update_preview()

    def _open_ros_settings(self) -> None:
        if self._project_owner is None:
            return
        from ros_integration.ui.launcher import open_project_dialog
        try:
            open_project_dialog(self._project_owner, parent=self)
        except ValueError as error:
            notifications.warning(self, self.tr("Настройки ROS"), str(error))

    def retranslate_ui(self) -> None:
        self.managed_target_label.setText(self.tr("Платформа: {name}. Изменить её можно в панели активного режима.").format(name=self._managed_target_title))
        self.setWindowTitle(self.tr("Настройки сохранения"))
        self.ros_settings_button.setText(self.tr("Настройки ROS…"))
        self.tabs.setTabText(
            self.tabs.indexOf(self.general_tab),
            self.tr("Проект и признаки"),
        )
        self.tabs.setTabText(
            self.tabs.indexOf(self.agent_documents_scroll),
            self.tr("Результирующий проект"),
        )
        self.program_mode_label.setText(
            self.tr("Активен режим: {mode}").format(
                mode=program_mode_display_name(self._program_mode)
            )
        )
        for index in range(self.target_combo.count()):
            target_id = self.target_combo.itemData(index)
            try:
                get_save_target_descriptor(target_id, program_mode=self._program_mode)
            except ValueError:
                self.target_combo.setItemText(
                    index, self.tr("Недоступная среда: {}").format(target_id)
                )
        self.feature_group.setTitle(self.tr("Признаки в JSON"))
        self.open_code_tool_checkbox.setText(
            self.tr("Открывать Code после сохранения")
        )
        self.auto_start_code_agent_checkbox.setText(self.tr("Запускать агента при передаче в Code"))
        self.feature_include_assets_checkbox.setText(self.tr("Сохранять crop-файлы"))
        self.feature_include_summary_checkbox.setText(self.tr("Сохранять сводку"))
        self.agent_documents_intro_label.setText(
            self.tr(
                "Полный канонический проект хранится в явно отмеченной папке "
                "SCREPH_SOURCE_PROJECT. Корень проекта пересобирается только из "
                "этих исходников; .venv и пользовательские файлы не удаляются."
            )
        )
        self.agent_experiment_group.setTitle(self.tr("AI-проекция результата"))
        self.agent_contents_group.setTitle(self.tr("Состав упрощённого документа"))
        self.agent_limits_group.setTitle(self.tr("Архив, формат и ограничения"))
        self.agent_documents_enabled_checkbox.setText(
            self.tr("Упрощать документы после сохранения")
        )
        self.agent_documents_handoff_checkbox.setText(
            self.tr("Передавать упрощённую проекцию агенту")
        )
        self.agent_include_geometry_checkbox.setText(self.tr("Включать геометрию"))
        self.agent_include_relations_checkbox.setText(self.tr("Включать связи"))
        self.agent_include_resources_checkbox.setText(
            self.tr("Включать каталог ссылок на ресурсы")
        )
        self.agent_include_cv_checkbox.setText(
            self.tr("Включать краткие сводки CV-результатов")
        )
        self.agent_include_capture_checkbox.setText(
            self.tr("Включать контекст захвата экрана")
        )
        self.agent_include_ui_state_checkbox.setText(
            self.tr("Включать состояние canvas и таймлайна")
        )
        self.agent_include_diagnostics_checkbox.setText(
            self.tr("Включать служебную диагностику сохранения")
        )
        self.agent_include_empty_checkbox.setText(self.tr("Сохранять пустые разделы"))
        self.agent_archive_json_checkbox.setText(
            self.tr("Архивировать связанные JSON-документы")
        )
        self.agent_pretty_print_checkbox.setText(
            self.tr("Форматировать JSON с отступами")
        )
        self.agent_archive_note_label.setText(
            self.tr(
                "Точная версия canonical архивируется всегда. Архив хранится "
                "по SHA-256 внутри каталога artifacts; проекция содержит ссылки "
                "на каждый исходный документ и явный список исключений."
            )
        )
        self.agent_max_text_spin.setSuffix(self.tr(" симв."))
        self.python_environment_intro_label.setText(
            self.tr(
                "После сохранения Screph подготовит общий версионированный "
                "runtime-профиль с Python и базовыми пакетами. В проекте "
                "останется лёгкая .venv для дополнительных зависимостей, "
                "которые установит агент."
            )
        )
        self.python_environment_group.setTitle(self.tr("Автоматическая подготовка"))
        self.python_environment_dependencies_group.setTitle(
            self.tr("Начальный набор зависимостей")
        )
        self.python_environment_versions_group.setTitle(
            self.tr("Версии компонентов общего runtime-профиля")
        )
        self.python_environment_enabled_checkbox.setText(
            self.tr("Создавать готовую Python-среду проекта")
        )
        self.python_environment_create_pyproject_checkbox.setText(
            self.tr("Создавать pyproject.toml и uv.lock, если их нет")
        )
        self.python_environment_create_requirements_checkbox.setText(
            self.tr("Создавать requirements.txt")
        )
        self.python_environment_sync_checkbox.setText(
            self.tr("Создавать общий профиль и устанавливать выбранные зависимости")
        )
        self.python_environment_allow_network_checkbox.setText(
            self.tr("Разрешать загрузку отсутствующих пакетов")
        )
        self.python_environment_target_dependencies_checkbox.setText(
            self.tr("Добавлять зависимости выбранной цели проекта")
        )
        self.python_environment_ml_dependencies_checkbox.setText(
            self.tr("Добавлять общий ML-стек (экспериментально)")
        )
        self.python_environment_timeout_spin.setSuffix(self.tr(" сек."))
        self.python_environment_storage_label.setText(
            self.tr(
                "Python устанавливается один раз в общее хранилище над каталогом "
                "проектов. Набор точных версий образует неизменяемый профиль: "
                "проекты с одинаковыми настройками используют его совместно. "
                "Изменение любой версии создаёт новый профиль и не ломает уже "
                "подготовленные проекты."
            )
        )
        self.apply_button.setText(self.tr("Применить"))
        self.apply_and_save_button.setText(self.tr("Применить и сохранить"))
        self.cancel_button.setText(self.tr("Отмена"))
        apply_save_settings_tooltips(self)
        self._update_preview()

    def result_profile(self) -> SaveProfile:
        return self._build_profile_from_controls()

    def should_save_after_apply(self) -> bool:
        return bool(self._save_after_apply)

    def _apply_profile_to_controls(self, profile: SaveProfile) -> None:
        retained_target = project_target_for_program_mode(profile, self._program_mode)
        target_index = self.target_combo.findData(
            retained_target
        )
        if target_index < 0:
            self.target_combo.addItem(
                self.tr("Недоступная среда: {}").format(retained_target), retained_target
            )
            target_index = self.target_combo.count() - 1
            set_combo_item_enabled(self.target_combo, target_index, False)
        self.target_combo.setCurrentIndex(target_index)

        code_tool_index = self.code_tool_combo.findData(profile.code_tool_mode)
        if code_tool_index >= 0:
            self.code_tool_combo.setCurrentIndex(code_tool_index)

        scope_index = self.scope_combo.findData(profile.save_scope)
        if scope_index >= 0:
            self.scope_combo.setCurrentIndex(scope_index)

        self.open_code_tool_checkbox.setChecked(profile.open_code_tool_after_save)
        self.auto_start_code_agent_checkbox.setChecked(profile.auto_start_code_agent)
        feature_profile = profile.feature_output_profile
        feature_mode_index = self.feature_output_mode_combo.findData(
            feature_profile.mode
        )
        if feature_mode_index >= 0:
            self.feature_output_mode_combo.setCurrentIndex(feature_mode_index)
        coordinate_space_index = self.feature_coordinate_space_combo.findData(
            feature_profile.coordinate_space
        )
        if coordinate_space_index >= 0:
            self.feature_coordinate_space_combo.setCurrentIndex(coordinate_space_index)
        selected_color_formats = set(feature_profile.include_color_formats or ())
        for key, checkbox in self.feature_color_format_checkboxes.items():
            checkbox.setChecked(key in selected_color_formats)
        self.feature_include_assets_checkbox.setChecked(feature_profile.include_assets)
        self.feature_include_summary_checkbox.setChecked(
            feature_profile.include_summary
        )
        agent_profile = profile.result_project.agent_documents
        self.agent_documents_enabled_checkbox.setChecked(agent_profile.enabled)
        self.agent_documents_handoff_checkbox.setChecked(
            agent_profile.use_for_agent_handoff
        )
        detail_index = self.agent_documents_detail_combo.findData(
            agent_profile.detail_level
        )
        if detail_index >= 0:
            self.agent_documents_detail_combo.setCurrentIndex(detail_index)
        self.agent_archive_json_checkbox.setChecked(
            agent_profile.archive_referenced_json
        )
        self.agent_include_geometry_checkbox.setChecked(agent_profile.include_geometry)
        self.agent_include_relations_checkbox.setChecked(
            agent_profile.include_relations
        )
        self.agent_include_resources_checkbox.setChecked(
            agent_profile.include_visual_resource_catalog
        )
        self.agent_include_cv_checkbox.setChecked(agent_profile.include_cv_summaries)
        self.agent_include_capture_checkbox.setChecked(
            agent_profile.include_capture_context
        )
        self.agent_include_ui_state_checkbox.setChecked(agent_profile.include_ui_state)
        self.agent_include_diagnostics_checkbox.setChecked(
            agent_profile.include_diagnostics
        )
        self.agent_include_empty_checkbox.setChecked(
            agent_profile.include_empty_sections
        )
        self.agent_pretty_print_checkbox.setChecked(agent_profile.pretty_print)
        self.agent_max_entities_spin.setValue(agent_profile.max_entities_per_section)
        self.agent_max_text_spin.setValue(agent_profile.max_text_chars)
        environment_profile = profile.result_project.python_environment
        self.python_environment_enabled_checkbox.setChecked(environment_profile.enabled)
        manager_index = self.python_environment_manager_combo.findData(
            environment_profile.manager
        )
        if manager_index >= 0:
            self.python_environment_manager_combo.setCurrentIndex(manager_index)
        self.python_environment_python_version_edit.setText(
            environment_profile.python_version
        )
        missing_action_index = self.python_environment_missing_action_combo.findData(
            environment_profile.missing_component_action
        )
        if missing_action_index >= 0:
            self.python_environment_missing_action_combo.setCurrentIndex(
                missing_action_index
            )
        for package, version_edit in (
            self.python_environment_dependency_version_edits.items()
        ):
            version_edit.setText(
                environment_profile.dependency_versions.get(package, "")
            )
        self.python_environment_create_pyproject_checkbox.setChecked(
            environment_profile.create_pyproject
        )
        self.python_environment_create_requirements_checkbox.setChecked(
            environment_profile.create_requirements
        )
        self.python_environment_sync_checkbox.setChecked(
            environment_profile.sync_dependencies
        )
        self.python_environment_allow_network_checkbox.setChecked(
            environment_profile.allow_network
        )
        self.python_environment_target_dependencies_checkbox.setChecked(
            environment_profile.include_target_dependencies
        )
        self.python_environment_ml_dependencies_checkbox.setChecked(
            environment_profile.include_ml_dependencies
        )
        self.python_environment_timeout_spin.setValue(
            environment_profile.setup_timeout_seconds
        )

    def _build_profile_from_controls(self) -> SaveProfile:
        color_formats = [
            key
            for key, checkbox in self.feature_color_format_checkboxes.items()
            if checkbox.isChecked()
        ]
        project_target_by_mode = dict(self._profile.project_target_by_mode)
        project_target_by_mode[self._program_mode.value] = (
            self.target_combo.currentData()
        )
        return normalize_save_profile(
            {
                "project_target_by_mode": project_target_by_mode,
                "code_tool_mode": self.code_tool_combo.currentData(),
                "open_code_tool_after_save": self.open_code_tool_checkbox.isChecked(),
                "auto_start_code_agent": self.auto_start_code_agent_checkbox.isChecked(),
                "save_scope": self.scope_combo.currentData(),
                "feature_output_profile": {
                    "mode": self.feature_output_mode_combo.currentData(),
                    "coordinate_space": self.feature_coordinate_space_combo.currentData(),
                    "include_color_formats": color_formats,
                    "include_assets": self.feature_include_assets_checkbox.isChecked(),
                    "include_summary": self.feature_include_summary_checkbox.isChecked(),
                    "include_owner_links": True,
                    "include_debug": self.feature_output_mode_combo.currentData()
                    == "debug",
                },
                "result_project": {
                    "agent_documents": {
                        "enabled": self.agent_documents_enabled_checkbox.isChecked(),
                        "use_for_agent_handoff": (
                            self.agent_documents_handoff_checkbox.isChecked()
                        ),
                        "detail_level": self.agent_documents_detail_combo.currentData(),
                        "archive_referenced_json": (
                            self.agent_archive_json_checkbox.isChecked()
                        ),
                        "include_geometry": (
                            self.agent_include_geometry_checkbox.isChecked()
                        ),
                        "include_relations": (
                            self.agent_include_relations_checkbox.isChecked()
                        ),
                        "include_visual_resource_catalog": (
                            self.agent_include_resources_checkbox.isChecked()
                        ),
                        "include_cv_summaries": (
                            self.agent_include_cv_checkbox.isChecked()
                        ),
                        "include_capture_context": (
                            self.agent_include_capture_checkbox.isChecked()
                        ),
                        "include_ui_state": (
                            self.agent_include_ui_state_checkbox.isChecked()
                        ),
                        "include_diagnostics": (
                            self.agent_include_diagnostics_checkbox.isChecked()
                        ),
                        "include_empty_sections": (
                            self.agent_include_empty_checkbox.isChecked()
                        ),
                        "pretty_print": self.agent_pretty_print_checkbox.isChecked(),
                        "max_entities_per_section": (
                            self.agent_max_entities_spin.value()
                        ),
                        "max_text_chars": self.agent_max_text_spin.value(),
                    },
                    "python_environment": {
                        "enabled": (
                            self.python_environment_enabled_checkbox.isChecked()
                        ),
                        "manager": self.python_environment_manager_combo.currentData(),
                        "python_version": (
                            self.python_environment_python_version_edit.text().strip()
                        ),
                        "missing_component_action": (
                            self.python_environment_missing_action_combo.currentData()
                        ),
                        "dependency_versions": {
                            package: version_edit.text().strip()
                            for package, version_edit in (
                                self.python_environment_dependency_version_edits.items()
                            )
                        },
                        "create_pyproject": (
                            self.python_environment_create_pyproject_checkbox.isChecked()
                        ),
                        "create_requirements": (
                            self.python_environment_create_requirements_checkbox.isChecked()
                        ),
                        "sync_dependencies": (
                            self.python_environment_sync_checkbox.isChecked()
                        ),
                        "allow_network": (
                            self.python_environment_allow_network_checkbox.isChecked()
                        ),
                        "include_target_dependencies": (
                            self.python_environment_target_dependencies_checkbox.isChecked()
                        ),
                        "include_ml_dependencies": (
                            self.python_environment_ml_dependencies_checkbox.isChecked()
                        ),
                        "setup_timeout_seconds": (
                            self.python_environment_timeout_spin.value()
                        ),
                    },
                },
            }
        )

    def _update_agent_controls_enabled(self, _checked: bool | None = None) -> None:
        enabled = self.agent_documents_enabled_checkbox.isChecked()
        for widget in (
            self.agent_documents_handoff_checkbox,
            self.agent_documents_detail_combo,
            self.agent_contents_group,
            self.agent_limits_group,
        ):
            widget.setEnabled(enabled)

    def _update_python_environment_controls_enabled(
        self, _checked: bool | None = None
    ) -> None:
        external_ros = self.target_combo.currentData() == "ros2"
        self.python_environment_enabled_checkbox.setEnabled(not external_ros)
        enabled = self.python_environment_enabled_checkbox.isChecked() and not external_ros
        for widget in (
            self.python_environment_manager_combo,
            self.python_environment_python_version_edit,
            self.python_environment_missing_action_combo,
            self.python_environment_create_pyproject_checkbox,
            self.python_environment_create_requirements_checkbox,
            self.python_environment_sync_checkbox,
            self.python_environment_allow_network_checkbox,
            self.python_environment_dependencies_group,
            self.python_environment_versions_group,
        ):
            widget.setEnabled(enabled)

    def _accept_apply(self) -> None:
        self._accept_if_valid(save_after_apply=False)

    def _accept_apply_and_save(self) -> None:
        self._accept_if_valid(save_after_apply=True)

    def _accept_if_valid(self, *, save_after_apply: bool) -> None:
        try:
            profile = self._build_profile_from_controls()
            get_save_target_descriptor(
                project_target_for_program_mode(profile, self._program_mode),
                program_mode=self._program_mode,
            )
        except (TypeError, ValueError) as exc:
            notifications.warning(
                self,
                self.tr("Профиль сохранения недоступен"),
                self.tr(
                    "Выберите совместимую среду проекта и проверьте точные "
                    "версии Python и зависимостей.\n\n{error}"
                ).format(error=str(exc)),
            )
            return
        self._save_after_apply = bool(save_after_apply)
        self.accept()

    def _update_preview(self) -> None:
        try:
            profile = self._build_profile_from_controls()
            preview = build_save_profile_preview(
                profile,
                project_name=self._project_name,
                program_mode=self._program_mode,
            )
        except (TypeError, ValueError) as exc:
            self.preview_label.setText(
                self.tr(
                    "Сохранение заблокировано. Выберите совместимую среду проекта "
                    "или верните прежний режим; проверьте версии компонентов.\n{error}"
                ).format(
                    error=str(exc)
                )
            )
            self.apply_and_save_button.setEnabled(False)
            return
        self.apply_and_save_button.setEnabled(True)
        result_preview = dict(preview.get("result_project") or {})
        agent_preview = dict(result_preview.get("agent_documents") or {})
        environment_preview = dict(result_preview.get("python_environment") or {})
        file_lines = "\n".join(f"- {item}" for item in preview.get("files", []))
        text = self.tr(
            "Будет создано:\n{files}\n\n"
            'Кнопка "Открыть результат" откроет: {open_result}\n'
            "После сохранения автоматически откроется: {post_save}\n"
            "Признаки в JSON: {features_mode}\n"
            "Координаты: {coordinate_space}\n"
            "Цвет: {color_formats}\n"
            "AI-документы: {agent_documents}\n"
            "Python-среда: {python_environment}"
        ).format(
            files=file_lines or "-",
            open_result=str(preview.get("open_result_label") or "—"),
            post_save=str(preview.get("post_save_label") or "—"),
            features_mode=str(
                dict(preview.get("feature_output_profile") or {}).get("mode") or "full"
            ),
            coordinate_space=str(
                dict(preview.get("feature_output_profile") or {}).get(
                    "coordinate_space"
                )
                or "screenshot"
            ),
            color_formats=", ".join(
                dict(preview.get("feature_output_profile") or {}).get(
                    "include_color_formats"
                )
                or ["rgb", "hex", "hsv"]
            ),
            agent_documents=(
                self.tr("включены, профиль {detail}").format(
                    detail=str(
                        agent_preview.get("detail_level")
                        or "balanced"
                    )
                )
                if agent_preview.get("enabled")
                else self.tr("выключены")
            ),
            python_environment=(
                self.tr("внешняя среда ROS 2; экспорт не создаёт .venv и не устанавливает ROS")
                if environment_preview.get("external_ros") else
                self.tr(
                    "включена, менеджер {manager}, Python {python_version}, "
                    "отсутствующие компоненты: {missing_action}"
                ).format(
                    manager=str(
                        environment_preview.get("manager")
                        or "auto"
                    ),
                    python_version=str(
                        environment_preview.get("python_version")
                        or "3.12.10"
                    ),
                    missing_action=str(
                        environment_preview.get("missing_component_action")
                        or "ask"
                    ),
                )
                if environment_preview.get("enabled")
                else self.tr("выключена")
            ),
        )
        self.preview_label.setText(text)

    @staticmethod
    def tr(text: str) -> str:
        return QCoreApplication.translate("SaveSettingsDialog", text)
