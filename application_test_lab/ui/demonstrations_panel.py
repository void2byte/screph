"""Presentation controls for the curated Test Lab demonstrations."""

from __future__ import annotations

import sys

from PySide6.QtCore import QCoreApplication, QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..demonstrations import APPLIED_COURSE_IDS, DEMONSTRATIONS, demo_plan
from ..demonstration_preferences import DemonstrationPreferences
from ui_common.non_blocking_dialogs import show_non_blocking_dialog
from .demo_recordings import DemoRecordingsWidget
from .demo_script_editor import DemoScriptEditor


class DemonstrationsPanel(QWidget):
    """Choose a narrated journey and create its ordinary :class:`RunPlan`."""

    plan_requested = Signal(object)

    def __init__(self, parent=None, *, script_store=None, settings_manager=None):
        super().__init__(parent)
        self.setObjectName("applicationTestLabDemonstrationsPanel")
        self._model_limits_provider = None
        self._runtime_dialog = None
        self._project_dialog = None
        self._export_state = ("", "", "")
        self._presentation_overridden = False
        self._applying_presentation_defaults = False
        self._definitions = {item.scenario_id: item for item in DEMONSTRATIONS}
        self._script_store = script_store
        self.preferences = DemonstrationPreferences(settings_manager)
        self._build_ui()
        self.retranslate_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.pages = QTabWidget(self)
        self.pages.setObjectName("applicationTestLabDemonstrationsPages")
        outer.addWidget(self.pages)
        self.editor = DemoScriptEditor(self, store=self._script_store)
        self.editor.scenario_selected.connect(self._select_editor_scenario)
        self.editor.editor_run_requested.connect(lambda scenario_id: self._request_plan((scenario_id,), editor_mode=True))
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("applicationTestLabDemonstrationsScroll")
        self.scroll.setWidgetResizable(True)
        self.pages.addTab(self.scroll, "")
        self.pages.addTab(self.editor, "")
        content = QWidget(self.scroll)
        content.setObjectName("applicationTestLabDemonstrationsContent")
        content.setMinimumWidth(480)
        self.scroll.setWidget(content)
        layout = QVBoxLayout(content)

        self.intro = QLabel(content)
        self.intro.setObjectName("applicationTestLabDemonstrationsIntro")
        self.intro.setWordWrap(True)
        layout.addWidget(self.intro)

        self.list = QListWidget(content)
        self.list.setObjectName("applicationTestLabDemonstrationsList")
        self.list.setMinimumHeight(190)
        for definition in DEMONSTRATIONS:
            item = QListWidgetItem(self.list)
            item.setData(Qt.ItemDataRole.UserRole, definition.scenario_id)
        self.list.currentItemChanged.connect(self._show_current)
        layout.addWidget(self.list)

        self.title = QLabel(content)
        self.title.setObjectName("applicationTestLabDemonstrationTitle")
        self.title.setWordWrap(True)
        self.description = QLabel(content)
        self.description.setObjectName("applicationTestLabDemonstrationDescription")
        self.description.setWordWrap(True)
        layout.addWidget(self.title)
        layout.addWidget(self.description)

        self.external_notice = QLabel(content)
        self.external_notice.setObjectName("applicationTestLabDemonstrationsExternalNotice")
        self.external_notice.setWordWrap(True)
        layout.addWidget(self.external_notice)
        self.settings_group = QGroupBox(content)
        form = QFormLayout(self.settings_group)
        self.character_enabled = QCheckBox(self.settings_group)
        self.character_enabled.setObjectName("applicationTestLabDemoCharacterEnabled")
        self.character_enabled.setChecked(self.preferences.character_enabled())
        self.character_enabled.toggled.connect(self._character_changed)
        form.addRow(self.character_enabled)
        self.jokes_enabled = QCheckBox(self.settings_group)
        self.jokes_enabled.setObjectName("applicationTestLabDemoJokesEnabled")
        self.jokes_enabled.setChecked(self.preferences.jokes_enabled())
        self.jokes_enabled.toggled.connect(self._jokes_changed)
        form.addRow(self.jokes_enabled)
        self.show_hints = QCheckBox(self.settings_group)
        self.show_hints.setObjectName("applicationTestLabDemoShowHints")
        self.show_hints.setChecked(False)
        self.narration_enabled = QCheckBox(self.settings_group)
        self.narration_enabled.setObjectName("applicationTestLabDemoNarrationEnabled")
        self.narration_enabled.setChecked(True)
        self.narration_enabled.toggled.connect(self._update_intro_seconds_enabled)
        self.show_hints.toggled.connect(self._update_intro_seconds_enabled)
        self.narration_enabled.toggled.connect(self._presentation_changed)
        self.show_hints.toggled.connect(self._presentation_changed)
        self.speed_percent = QSpinBox(self.settings_group)
        self.speed_percent.setObjectName("applicationTestLabDemoSpeedPercent")
        self.speed_percent.setRange(25, 200)
        self.speed_percent.setValue(100)
        self.action_pause_percent = QSpinBox(self.settings_group)
        self.action_pause_percent.setObjectName("applicationTestLabDemoActionPausePercent")
        self.action_pause_percent.setRange(50, 200)
        self.action_pause_percent.setValue(100)
        self.intro_seconds = QSpinBox(self.settings_group)
        self.intro_seconds.setObjectName("applicationTestLabDemoIntroSeconds")
        self.intro_seconds.setRange(3, 30)
        self.intro_seconds.setValue(7)
        self.intro_seconds.setEnabled(False)
        self.video_fps = QComboBox(self.settings_group)
        self.video_fps.setObjectName("applicationTestLabDemoVideoFps")
        for value in ("12", "24", "30"):
            self.video_fps.addItem(value, value)
        self.video_fps.setCurrentIndex(self.video_fps.findData("24"))
        self.reduced_motion = QCheckBox(self.settings_group)
        self.reduced_motion.setObjectName("applicationTestLabDemoReducedMotion")
        self.debug_capture_actions = QCheckBox(self.settings_group)
        self.debug_capture_actions.setObjectName("applicationTestLabDemoDebugCaptureActions")
        form.addRow(self.show_hints)
        form.addRow(self.narration_enabled)
        form.addRow(QLabel(self.settings_group), self.speed_percent)
        form.addRow(QLabel(self.settings_group), self.action_pause_percent)
        form.addRow(QLabel(self.settings_group), self.intro_seconds)
        form.addRow(QLabel(self.settings_group), self.video_fps)
        form.addRow(self.reduced_motion)
        form.addRow(self.debug_capture_actions)
        layout.addWidget(self.settings_group)

        self.voice_disclosure = QLabel(content)
        self.voice_disclosure.setObjectName("applicationTestLabDemoVoiceDisclosure")
        self.voice_disclosure.setWordWrap(True)
        self.narration_enabled.toggled.connect(self.voice_disclosure.setVisible)
        layout.addWidget(self.voice_disclosure)

        self.recordings = DemoRecordingsWidget(content)
        self.record_video = self.recordings.record_video
        self.export_status = self.recordings.status
        layout.addWidget(self.recordings)

        self.runtime_group = QGroupBox(content)
        runtime_layout = QHBoxLayout(self.runtime_group)
        from ..runtime_commands import packaged
        self.runtime_path = QLineEdit('' if packaged() else sys.executable, self.runtime_group)
        self.runtime_path.setObjectName("applicationTestLabDemoRuntimePath")
        self.runtime_path.setClearButtonEnabled(True)
        self.runtime_browse = QPushButton(self.runtime_group)
        self.runtime_browse.setObjectName("applicationTestLabDemoRuntimeBrowse")
        self.runtime_browse.clicked.connect(self._browse_runtime)
        runtime_layout.addWidget(self.runtime_path, 1)
        runtime_layout.addWidget(self.runtime_browse)
        layout.addWidget(self.runtime_group)

        self.project_group = QGroupBox(content)
        project_layout = QVBoxLayout(self.project_group)
        self.project_note = QLabel(self.project_group)
        self.project_note.setWordWrap(True)
        project_layout.addWidget(self.project_note)
        project_row = QHBoxLayout()
        self.project_path = QLineEdit(self.project_group)
        self.project_path.setObjectName("applicationTestLabDemoSavedProjectPath")
        self.project_path.setClearButtonEnabled(True)
        self.project_browse = QPushButton(self.project_group)
        self.project_browse.setObjectName("applicationTestLabDemoSavedProjectBrowse")
        self.project_browse.clicked.connect(self._browse_project)
        project_row.addWidget(self.project_path, 1)
        project_row.addWidget(self.project_browse)
        project_layout.addLayout(project_row)
        layout.addWidget(self.project_group)

        buttons = QHBoxLayout()
        self.run_selected = QPushButton(content)
        self.run_selected.setObjectName("applicationTestLabRunSelectedDemonstration")
        self.run_selected.clicked.connect(self._request_selected)
        self.run_all = QPushButton(content)
        self.run_all.setObjectName("applicationTestLabRunAllDemonstrations")
        self.run_all.clicked.connect(self._request_all)
        buttons.addWidget(self.run_selected)
        buttons.addWidget(self.run_all)
        self.run_applied = QPushButton(content)
        self.run_applied.setObjectName("applicationTestLabRunAppliedCourse")
        self.run_applied.clicked.connect(lambda: self._request_plan(APPLIED_COURSE_IDS))
        buttons.addWidget(self.run_applied)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.editor_run_selected = QPushButton(content)
        self.editor_run_selected.setObjectName("applicationTestLabRunDemoEditor")
        self.editor_run_selected.clicked.connect(lambda: self._request_plan((self.current_id(),), editor_mode=True))
        layout.addWidget(self.editor_run_selected)
        layout.addStretch()
        self.list.setCurrentRow(0)

    def _browse_runtime(self) -> None:
        if self._runtime_dialog is not None:
            self._runtime_dialog.raise_()
            return
        dialog = QFileDialog(self)
        dialog.setWindowTitle(self.tr("Выберите существующий Python"))
        dialog.setNameFilter(self.tr("Python (*.exe);;Все файлы (*)"))
        dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
        dialog.selectFile(self.runtime_path.text() or sys.executable)
        dialog.fileSelected.connect(self.runtime_path.setText)
        dialog.finished.connect(lambda: setattr(self, "_runtime_dialog", None))
        self._runtime_dialog = dialog
        show_non_blocking_dialog(dialog)

    def _show_current(self, item: QListWidgetItem | None, _previous=None) -> None:
        definition = self._definitions.get(self.current_id())
        if definition is None:
            self.title.clear()
            self.description.clear()
            return
        self.editor.set_scenario(definition.scenario_id)
        self.title.setText(QCoreApplication.translate("ApplicationTestLabCatalog", definition.title))
        self.description.setText(QCoreApplication.translate("ApplicationTestLabCatalog", definition.description))
        if not self._presentation_overridden:
            self._applying_presentation_defaults = True
            try:
                self.show_hints.setChecked(definition.show_hints)
                self.narration_enabled.setChecked(definition.narration_enabled)
            finally:
                self._applying_presentation_defaults = False
            self.voice_disclosure.setVisible(self.narration_enabled.isChecked())
            self._update_intro_seconds_enabled()

    def _browse_project(self) -> None:
        if self._project_dialog is not None:
            self._project_dialog.raise_()
            return
        dialog = QFileDialog(self)
        dialog.setWindowTitle(self.tr("Выберите сохранённый пример Canvas"))
        dialog.setNameFilter(self.tr("Индекс сохранённого примера (manifest.json)"))
        dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
        dialog.fileSelected.connect(self.project_path.setText)
        dialog.finished.connect(lambda: setattr(self, "_project_dialog", None))
        self._project_dialog = dialog
        show_non_blocking_dialog(dialog)

    def current_id(self) -> str:
        item = self.list.currentItem()
        return str(item.data(Qt.ItemDataRole.UserRole) or "") if item is not None else ""

    def _select_editor_scenario(self, scenario_id: str) -> None:
        for row in range(self.list.count()):
            if self.list.item(row).data(Qt.ItemDataRole.UserRole) == scenario_id:
                self.list.setCurrentRow(row)
                return

    def _presentation_changed(self, _checked):
        if not self._applying_presentation_defaults:
            self._presentation_overridden = True

    def _options(self) -> dict:
        options = {
            "character_enabled": self.character_enabled.isChecked(),
            "jokes_enabled": self.jokes_enabled.isChecked(),
            "speed_percent": self.speed_percent.value(),
            "action_pause_percent": self.action_pause_percent.value(),
            "intro_seconds": self.intro_seconds.value(),
            "video_fps": self.video_fps.currentData(),
            "reduced_motion": self.reduced_motion.isChecked(),
            "record_video": self.record_video.isChecked(),
            "debug_capture_actions": self.debug_capture_actions.isChecked(),
        }
        if self._presentation_overridden:
            options.update(show_hints=self.show_hints.isChecked(),
                           narration_enabled=self.narration_enabled.isChecked())
        return options

    def _character_changed(self, enabled):
        if not self.preferences.set_character_enabled(enabled):
            self._refresh_character_preference()

    def _jokes_changed(self, enabled):
        if not self.preferences.set_jokes_enabled(enabled):
            self._refresh_character_preference()

    def _refresh_character_preference(self):
        with QSignalBlocker(self.character_enabled):
            self.character_enabled.setChecked(self.preferences.character_enabled())
        with QSignalBlocker(self.jokes_enabled):
            self.jokes_enabled.setChecked(self.preferences.jokes_enabled())

    def showEvent(self, event):
        super().showEvent(event)
        if self.settings_group.isEnabled():
            self._refresh_character_preference()

    def _request_selected(self) -> None:
        scenario_id = self.current_id()
        if scenario_id:
            self._request_plan((scenario_id,))

    def _request_all(self) -> None:
        self._request_plan(tuple(self._definitions))

    def _request_plan(self, ids, *, editor_mode=False) -> None:
        try:
            documents = {scenario_id: self.editor.document_for(scenario_id) for scenario_id in ids}
            plan = demo_plan(
                ids, {**self._options(), "editor_mode": editor_mode}, model_limits=self._model_limits(),
                script_runtime_path=self.runtime_path.text().strip(),
                saved_project_path=self.project_path.text().strip(),
                script_documents=documents,
            )
        except Exception as exc:
            self.editor.show_error(exc)
            self.pages.setCurrentWidget(self.editor)
            return
        self.plan_requested.emit(plan)

    def set_model_limits_provider(self, provider) -> None:
        self._model_limits_provider = provider

    def _model_limits(self):
        return self._model_limits_provider() if self._model_limits_provider is not None else None

    def set_running(self, running: bool) -> None:
        self.editor.set_running(running)
        for widget in (self.list, self.settings_group, self.recordings, self.runtime_group, self.project_group, self.run_selected, self.run_all, self.run_applied, self.editor_run_selected):
            widget.setEnabled(not running)

    def set_export_status(self, status: str, path: str = "", detail: str = "") -> None:
        self._export_state = (status, path, detail)
        self.recordings.set_export_status(status, path, detail)

    def set_recording_root(self, path) -> None:
        self.recordings.set_recording_root(path)

    def _update_intro_seconds_enabled(self, _checked=False):
        self.intro_seconds.setEnabled(self.show_hints.isChecked() and not self.narration_enabled.isChecked())

    def retranslate_ui(self) -> None:
        self.pages.setTabText(0, self.tr("Показ и запись"))
        self.pages.setTabText(1, self.tr("Редактор сценария"))
        self.intro.setText(self.tr("Выберите готовую демонстрацию. Она запускается тем же последовательным планом Test Lab и сохраняется в отчёте для повторного запуска."))
        self.external_notice.setText(self.tr("Отдельные внешние демонстрации используют настроенную модель и квоту аккаунта. Проверьте лимиты моделей перед запуском."))
        self.recordings.retranslate_ui()
        self.settings_group.setTitle(self.tr("Показ"))
        self.speed_percent.setSuffix(self.tr(" %"))
        self.action_pause_percent.setSuffix(self.tr(" %"))
        self.intro_seconds.setSuffix(self.tr(" с"))
        form = self.settings_group.layout()
        self.show_hints.setText(self.tr("Показывать подсказки"))
        self.character_enabled.setText(self.tr("Персонаж Скреп"))
        self.character_enabled.setToolTip(self.tr("Скреп сопровождает действия и озвучку во всех демонстрациях. Настройка применяется к следующему запуску."))
        self.jokes_enabled.setText(self.tr("Шутки в озвучке"))
        self.jokes_enabled.setToolTip(self.tr("Учебные реплики с короткими шутками и комментарии при ожидании. Работает с персонажем и без него; применяется к следующему запуску."))
        self.narration_enabled.setText(self.tr("Озвучивать подсказки"))
        self.voice_disclosure.setText(self.tr("Озвучка демонстраций создана ИИ, а не записана человеком."))
        form.labelForField(self.speed_percent).setText(self.tr("Скорость"))
        form.labelForField(self.action_pause_percent).setText(self.tr("Паузы у действий"))
        self.action_pause_percent.setToolTip(self.tr("Меняет задержку перед нажатием, удержание и время для восприятия результата. Скорость движения и ожидание завершения операций не меняются."))
        form.labelForField(self.intro_seconds).setText(self.tr("Вступление без озвучки"))
        self.narration_enabled.setToolTip(self.tr("Действия показаны во время речи. Следующая реплика ждёт окончания предыдущей."))
        form.labelForField(self.video_fps).setText(self.tr("Кадров в секунду"))
        self.reduced_motion.setText(self.tr("Уменьшить движение"))
        self.debug_capture_actions.setText(self.tr("Отладка: снимки после действий"))
        self.debug_capture_actions.setToolTip(self.tr("Сохранять окно демонстрации после каждого действия вместе с текстом сцены и временем. Весь рабочий стол не снимается."))
        self.runtime_group.setTitle(self.tr("Python для демонстрации Code Workspace"))
        self.runtime_browse.setText(self.tr("Обзор…"))
        self.runtime_browse.setAccessibleName(self.runtime_browse.text())
        self.project_group.setTitle(self.tr("Сохранённый проект для Screph Code"))
        self.project_note.setText(self.tr("По умолчанию используется последний проект демонстрации Canvas в этой лаборатории, а при его отсутствии — сохранённый пример из поставки. Каждый запуск работает со своей копией."))
        self.project_path.setPlaceholderText(self.tr("Последний проект Canvas или сохранённый пример"))
        self.project_path.setAccessibleName(self.project_group.title())
        self.project_browse.setText(self.tr("Обзор…"))
        self.project_browse.setAccessibleName(self.tr("Выбрать сохранённый пример Canvas"))
        self.run_selected.setText(self.tr("Запустить выбранную"))
        self.editor_run_selected.setText(self.tr("Редакторский запуск · запись движений и зума"))
        self.editor_run_selected.setAccessibleName(self.editor_run_selected.text())
        self.editor_run_selected.setToolTip(self.tr("Пробел приостанавливает показ. Клик по указателю включает запись вашего курсора. Перемещения Скрепа, Ctrl + колесо и контекстные действия сохраняются в сценарии."))
        self.run_applied.setText(self.tr("Запустить прикладной курс"))
        self.run_all.setText(self.tr("Запустить все по очереди"))
        for index in range(self.list.count()):
            item = self.list.item(index)
            definition = self._definitions[str(item.data(Qt.ItemDataRole.UserRole))]
            item.setText(QCoreApplication.translate("ApplicationTestLabCatalog", definition.title))
        self._show_current(self.list.currentItem())

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
