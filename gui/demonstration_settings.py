"""Shared demonstration selection for General Settings and Documentation."""
from ui_common.compact_icons import set_compact_icon

from PySide6.QtCore import QCoreApplication, QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QGroupBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout,
)

from application_test_lab.demonstrations import APPLIED_COURSE_IDS, DEMONSTRATIONS
from application_test_lab.distribution import missing_demo_assets
from application_test_lab.demonstration_preferences import DemonstrationPreferences


class DemonstrationSettingsGroup(QGroupBox):
    run_requested = Signal(object)
    stop_requested = Signal()

    def __init__(self, parent=None, *, object_name_prefix="generalSettings", settings_manager=None):
        super().__init__(parent)
        self.setObjectName(f'{object_name_prefix}Demonstrations')
        self._busy = False
        self._message = ''
        self._available = False
        self.preferences = DemonstrationPreferences(settings_manager)
        layout = QVBoxLayout(self)
        self.character_enabled = QCheckBox(self)
        self.character_enabled.setObjectName(f'{object_name_prefix}DemoCharacterEnabled')
        self.character_enabled.setChecked(self.preferences.character_enabled())
        self.character_enabled.toggled.connect(self._character_changed)
        layout.addWidget(self.character_enabled)
        self.jokes_enabled = QCheckBox(self)
        self.jokes_enabled.setObjectName(f'{object_name_prefix}DemoJokesEnabled')
        self.jokes_enabled.setChecked(self.preferences.jokes_enabled())
        self.jokes_enabled.toggled.connect(self._jokes_changed)
        layout.addWidget(self.jokes_enabled)
        self.all_demos = QCheckBox(self)
        self.all_demos.setObjectName(f'{object_name_prefix}AllDemonstrations')
        layout.addWidget(self.all_demos)
        self.applied_course = QPushButton(self)
        self.applied_course.setObjectName(f'{object_name_prefix}AppliedCourse')
        self.applied_course.clicked.connect(self._select_applied_course)
        # A command button, not a section bar: keep it at its own width.
        layout.addWidget(self.applied_course, 0, Qt.AlignmentFlag.AlignLeft)
        self.demo_list = QListWidget(self)
        self.demo_list.setObjectName(f'{object_name_prefix}DemonstrationList')
        for index, demo in enumerate(DEMONSTRATIONS):
            item = QListWidgetItem('', self.demo_list)
            item.setData(Qt.ItemDataRole.UserRole, demo.scenario_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if index == 0 else Qt.CheckState.Unchecked)
        self.demo_list.setCurrentRow(0)
        layout.addWidget(self.demo_list)
        self.description = QLabel(self)
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        row = QHBoxLayout()
        self.run_button = QPushButton(self)
        self.run_button.setObjectName(f'{object_name_prefix}RunDemonstrations')
        self.stop_button = QPushButton(self)
        self.stop_button.setObjectName(f'{object_name_prefix}StopDemonstrations')
        row.addWidget(self.run_button)
        row.addWidget(self.stop_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.run_button.clicked.connect(self._run)
        self.stop_button.clicked.connect(self.stop_requested)
        self.all_demos.toggled.connect(self._sync_controls)
        self.demo_list.itemChanged.connect(self._sync_controls)
        self.demo_list.currentRowChanged.connect(self._description)
        self.retranslate_ui()
        self.refresh()

    def selected_ids(self):
        selected = tuple(d.scenario_id for i, d in enumerate(DEMONSTRATIONS)
                         if self.all_demos.isChecked()
                         or self.demo_list.item(i).checkState() == Qt.CheckState.Checked)
        return APPLIED_COURSE_IDS if set(selected) == set(APPLIED_COURSE_IDS) else selected

    def _select_applied_course(self):
        self.all_demos.setChecked(False)
        for index, demo in enumerate(DEMONSTRATIONS):
            self.demo_list.item(index).setCheckState(
                Qt.CheckState.Checked if demo.scenario_id in APPLIED_COURSE_IDS else Qt.CheckState.Unchecked)
        self.demo_list.setCurrentRow(next(index for index, demo in enumerate(DEMONSTRATIONS)
                                         if demo.scenario_id == APPLIED_COURSE_IDS[0]))
        self._sync_controls()

    def _description(self):
        index = self.demo_list.currentRow()
        if index >= 0:
            self.description.setText(QCoreApplication.translate(
                'ApplicationTestLabCatalog', DEMONSTRATIONS[index].description))

    def set_playback_state(self, busy, message):
        self._busy, self._message = bool(busy), str(message)
        self._sync_controls()

    def refresh(self):
        self._available = not missing_demo_assets()
        if not self._busy:
            with QSignalBlocker(self.character_enabled):
                self.character_enabled.setChecked(self.preferences.character_enabled())
            with QSignalBlocker(self.jokes_enabled):
                self.jokes_enabled.setChecked(self.preferences.jokes_enabled())
        self._sync_controls()

    def _character_changed(self, enabled):
        if not self.preferences.set_character_enabled(enabled):
            self.refresh()

    def _jokes_changed(self, enabled):
        if not self.preferences.set_jokes_enabled(enabled):
            self.refresh()

    def _sync_controls(self, *_):
        self.run_button.setEnabled(self._available and not self._busy and bool(self.selected_ids()))
        self.stop_button.setVisible(self._busy)
        self.all_demos.setEnabled(not self._busy)
        self.character_enabled.setEnabled(not self._busy)
        self.jokes_enabled.setEnabled(not self._busy)
        self.applied_course.setEnabled(not self._busy)
        self.demo_list.setEnabled(not self._busy and not self.all_demos.isChecked())
        self.status.setText(self._message if self._message else (
            self.tr('Выбранные демонстрации воспроизводятся по порядку: от основ к специальным возможностям.')
            if self._available else self.tr('Учебные демонстрации не установлены или их файлы неполны. Выберите компонент «Учебные демонстрации» в установщике Screph.')))

    def _run(self):
        self.refresh()
        if self.run_button.isEnabled():
            self.run_requested.emit(self.selected_ids())

    def retranslate_ui(self):
        self.setTitle(self.tr('Учебные демонстрации'))
        self.character_enabled.setText(self.tr('Персонаж Скреп'))
        self.character_enabled.setToolTip(self.tr('Скреп сопровождает действия и озвучку во всех демонстрациях. Настройка применяется к следующему запуску.'))
        self.jokes_enabled.setText(self.tr('Шутки в озвучке'))
        self.jokes_enabled.setToolTip(self.tr('Учебные реплики с короткими шутками и комментарии при ожидании. Работает с персонажем и без него; применяется к следующему запуску.'))
        self.all_demos.setText(self.tr('Все демонстрации'))
        self.applied_course.setText(self.tr('Выбрать прикладной курс'))
        self.demo_list.setAccessibleName(self.tr('Выберите демонстрации'))
        for index, demo in enumerate(DEMONSTRATIONS):
            self.demo_list.item(index).setText(QCoreApplication.translate('ApplicationTestLabCatalog', demo.title))
        self.demo_list.setMinimumHeight(self.demo_list.sizeHintForRow(0) * 5 + self.demo_list.frameWidth() * 2)
        self.run_button.setText(self.tr('Запустить демонстрации'))
        set_compact_icon(self.stop_button, self.tr('Остановить демонстрации'), glyph="stop")
        self._description()
        self._sync_controls()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, 'status'):
            self.retranslate_ui()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
