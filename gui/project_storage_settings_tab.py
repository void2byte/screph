"""Settings page "Project storage": disk usage of projects, retention rules, the private trash.

The owner is the standalone ``screph_storage`` library; this page only shows and edits its state.
Scans and passes run on a worker (``QtJobController``): reading every JSON that may cite a project file
takes minutes the first time, seconds afterwards (cached). Values are saved to the library's machine
settings file, which automation scripts and other headless callers read as well.
"""

from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import time

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import screph_storage
from screph_storage import engine, trash
from screph_storage.policy import StoragePolicy, StorageSettings, load_settings, save_settings
from gui.base_tab import BaseTab
from runtime.qt_jobs import JobResult, JobStatus, QtJobController
from ui_common.information_popover import InformationButton
from ui_common.scroll_area import install_scroll_area_content_guard
from utils.app_paths import get_runtime_data_dir

# (policy field, label, minimum, maximum, decimals or None for integers, unit)
_POLICY_FIELDS = (
    ("fresh_hours", QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "Не трогать кадры моложе"),
     1, 720, 0, QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "ч")),
    ("full_days", QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "Хранить все кадры прогона"),
     1, 365, 0, QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "дн.")),
    ("tail_frames", QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "Затем оставлять последних кадров"),
     0, 1000, None, ""),
    ("tail_days", QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "Хранить последние кадры"),
     1, 3650, 0, QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "дн.")),
    ("scratch_days", QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "Изображения рабочих папок"),
     1, 3650, 0, QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "дн.")),
    ("runs_budget_gb", QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "Предел кадров всех прогонов"),
     0, 10_000, 1, QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "ГБ")),
    ("trash_days", QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "Удалять из корзины через"),
     1, 365, 0, QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "дн.")),
    ("trash_min_days", QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "При нехватке места — не раньше"),
     0, 365, 2, QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "дн.")),
    ("min_free_gb", QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "Нехватка места: свободно меньше"),
     0, 10_000, 1, QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "ГБ")),
    ("jpeg_quality", QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "Качество JPEG для старых кадров"),
     50, 100, None, ""),
    ("interval_hours", QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "Автоочистка не чаще раза в"),
     0.25, 720, 2, QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "ч")),
)
_SIZE_UNITS = (
    (QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "ГБ"), 2**30),
    (QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "МБ"), 2**20),
    (QT_TRANSLATE_NOOP("ProjectStorageSettingsTab", "КБ"), 2**10),
)


def _size(value: int | None) -> str:
    if value is None:
        return "—"
    for unit, scale in _SIZE_UNITS:
        if value >= scale:
            return f"{value / scale:.1f} {QCoreApplication.translate('ProjectStorageSettingsTab', unit)}"
    byte_unit = QCoreApplication.translate("ProjectStorageSettingsTab", "Б")
    return f"{value} {byte_unit}"


def project_folders(settings: StorageSettings) -> list[Path]:
    """Projects of the machine's projects folder, of this Screph's data folder and added ones, each once."""
    found: dict[str, Path] = {}
    roots = [screph_storage.projects_dir(), get_runtime_data_dir() / "projects"]
    for root in roots:
        for folder in screph_storage.discover_projects(root):
            if folder.name != "autosave":
                found.setdefault(os.path.normcase(str(folder)), folder)
    for value in settings.projects:
        found.setdefault(os.path.normcase(str(Path(value).absolute())), Path(value))
    return sorted(found.values(), key=lambda folder: (screph_storage.load_declaration_safe(folder) is None,
                                                       folder.name.casefold()))


class ProjectStorageSettingsTab(BaseTab):
    settings_changed = Signal()

    def __init__(self, settings_manager=None, parent=None) -> None:
        super().__init__(parent, settings_manager=settings_manager)
        self._settings = StorageSettings()
        self._projects: list[dict] = []
        self._job = QtJobController(self)
        self._job.finished.connect(self._on_job_finished)
        self._setup_ui()
        self.load_config({})

    # ── layout ─────────────────────────────────────────────────────────
    def _setup_ui(self) -> None:
        outer = self.layout
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        content = QWidget(scroll)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        heading = QHBoxLayout()
        self.title_label = QLabel(content)
        self.title_label.setObjectName("projectStorageTitle")
        self.info_button = InformationButton(content)
        self.info_button.setObjectName("projectStorageInfo")
        heading.addWidget(self.title_label)
        heading.addWidget(self.info_button)
        heading.addStretch(1)
        layout.addLayout(heading)

        self.projects_group = QGroupBox(content)
        projects_layout = QVBoxLayout(self.projects_group)
        self.projects_table = QTableWidget(0, 6, self.projects_group)
        self.projects_table.setObjectName("projectStorageProjects")
        self.projects_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.projects_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.projects_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.projects_table.verticalHeader().setVisible(False)
        self.projects_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.projects_table.itemSelectionChanged.connect(self._on_project_selected)
        self.projects_table.itemChanged.connect(self._on_project_item_changed)
        projects_layout.addWidget(self.projects_table)
        buttons = QHBoxLayout()
        self.refresh_button = QPushButton(self.projects_group)
        self.refresh_button.setObjectName("projectStorageRefresh")
        self.refresh_button.clicked.connect(lambda: self.refresh_usage())
        self.add_project_button = QPushButton(self.projects_group)
        self.add_project_button.setObjectName("projectStorageAddProject")
        self.add_project_button.clicked.connect(self._add_project)
        self.preview_button = QPushButton(self.projects_group)
        self.preview_button.setObjectName("projectStoragePreview")
        self.preview_button.clicked.connect(self._preview_selected)
        self.clean_button = QPushButton(self.projects_group)
        self.clean_button.setObjectName("projectStorageCleanNow")
        self.clean_button.clicked.connect(self._clean_selected)
        self.open_button = QPushButton(self.projects_group)
        self.open_button.setObjectName("projectStorageOpenFolder")
        self.open_button.clicked.connect(self._open_selected)
        for button in (self.refresh_button, self.add_project_button, self.preview_button, self.clean_button,
                       self.open_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        projects_layout.addLayout(buttons)
        self.plan_label = QLabel(self.projects_group)
        self.plan_label.setWordWrap(True)
        self.plan_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        projects_layout.addWidget(self.plan_label)
        layout.addWidget(self.projects_group)

        self.trash_group = QGroupBox(content)
        trash_layout = QVBoxLayout(self.trash_group)
        self.trash_table = QTableWidget(0, 4, self.trash_group)
        self.trash_table.setObjectName("projectStorageTrash")
        self.trash_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.trash_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.trash_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.trash_table.verticalHeader().setVisible(False)
        self.trash_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        trash_layout.addWidget(self.trash_table)
        trash_buttons = QHBoxLayout()
        self.restore_button = QPushButton(self.trash_group)
        self.restore_button.setObjectName("projectStorageRestore")
        self.restore_button.clicked.connect(self._restore_selected)
        self.purge_button = QPushButton(self.trash_group)
        self.purge_button.setObjectName("projectStoragePurge")
        self.purge_button.clicked.connect(self._purge_selected)
        trash_buttons.addWidget(self.restore_button)
        trash_buttons.addWidget(self.purge_button)
        trash_buttons.addStretch(1)
        trash_layout.addLayout(trash_buttons)
        layout.addWidget(self.trash_group)

        self.rules_group = QGroupBox(content)
        rules = QFormLayout(self.rules_group)
        self.auto_checkbox = QCheckBox(self.rules_group)
        self.auto_checkbox.setObjectName("projectStorageAuto")
        rules.addRow(self.auto_checkbox)
        self._policy_inputs: dict[str, QSpinBox | QDoubleSpinBox] = {}
        self._policy_labels: dict[str, QLabel] = {}
        for name, _label, low, high, decimals, _unit in _POLICY_FIELDS:
            if decimals is None:
                field = QSpinBox(self.rules_group)
            else:
                field = QDoubleSpinBox(self.rules_group)
                field.setDecimals(decimals)
            field.setRange(low, high)
            field.setObjectName(f"projectStoragePolicy_{name}")
            label = QLabel(self.rules_group)
            label.setBuddy(field)
            rules.addRow(label, field)
            self._policy_inputs[name] = field
            self._policy_labels[name] = label
        self.data_dirs_label = QLabel(self.rules_group)
        self.data_dirs_label.setWordWrap(True)
        rules.addRow(self.data_dirs_label)
        self.data_dirs_list = QListWidget(self.rules_group)
        self.data_dirs_list.setObjectName("projectStorageDataDirs")
        self.data_dirs_list.setMaximumHeight(90)
        rules.addRow(self.data_dirs_list)
        data_buttons = QHBoxLayout()
        self.add_data_dir_button = QPushButton(self.rules_group)
        self.add_data_dir_button.clicked.connect(self._add_data_dir)
        self.remove_data_dir_button = QPushButton(self.rules_group)
        self.remove_data_dir_button.clicked.connect(self._remove_data_dir)
        data_buttons.addWidget(self.add_data_dir_button)
        data_buttons.addWidget(self.remove_data_dir_button)
        data_buttons.addStretch(1)
        rules.addRow(data_buttons)
        self.save_button = QPushButton(self.rules_group)
        self.save_button.setObjectName("projectStorageSave")
        self.save_button.clicked.connect(self._save_clicked)
        rules.addRow(self.save_button)
        layout.addWidget(self.rules_group)

        self.status_label = QLabel(content)
        self.status_label.setObjectName("projectStorageStatus")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        layout.addStretch(1)
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        outer.addWidget(scroll)
        self.retranslate_ui()
        self._sync_buttons()

    def retranslate_ui(self) -> None:
        if not hasattr(self, "title_label"):
            return
        self.title_label.setText(self.tr("Хранилище проектов"))
        self.info_button.set_content(
            self.tr("Как работает хранилище проектов"),
            self.tr(
                "Screph очищает только проекты с файлом screph-storage.json: в нём проект сам "
                "перечисляет папки прогонов и рабочие папки. Остальные проекты показаны только "
                "с размером.\n\n"
                "Ничего не удаляется сразу: файл переносится в корзину проекта (не в корзину "
                "Windows) и удаляется оттуда через заданное число дней. Старые кадры прогонов "
                "пережимаются в JPEG; исходный PNG тоже лежит в корзине.\n\n"
                "Кадры, на которые ссылается любой проект или таймлайн Screph, шаблон, документ "
                "или письмо агентов, не удаляются и не пережимаются. Если какой-то файл ссылок "
                "не читается, очистка ничего не трогает."
            ),
        )
        self.projects_group.setTitle(self.tr("Проекты"))
        self.projects_table.setHorizontalHeaderLabels([
            self.tr("Проект"), self.tr("Очистка"), self.tr("Размер"), self.tr("Изображения"),
            self.tr("Корзина"), self.tr("Последняя очистка"),
        ])
        self.refresh_button.setText(self.tr("Обновить"))
        self.add_project_button.setText(self.tr("Добавить проект…"))
        self.preview_button.setText(self.tr("Предпросмотр"))
        self.clean_button.setText(self.tr("Очистить сейчас"))
        self.open_button.setText(self.tr("Открыть папку"))
        self.trash_group.setTitle(self.tr("Корзина выбранного проекта"))
        self.trash_table.setHorizontalHeaderLabels([
            self.tr("Партия"), self.tr("Возраст"), self.tr("Файлов"), self.tr("Размер"),
        ])
        self.restore_button.setText(self.tr("Восстановить"))
        self.purge_button.setText(self.tr("Удалить навсегда"))
        self.rules_group.setTitle(self.tr("Правила"))
        self.auto_checkbox.setText(self.tr("Очищать автоматически (Screph, запуск сценариев автоматизации)"))
        for name, label, *_rest, unit in _POLICY_FIELDS:
            self._policy_labels[name].setText(self.tr(label) + ":")
            self._policy_inputs[name].setSuffix(f" {self.tr(unit)}" if unit else "")
        self.data_dirs_label.setText(self.tr(
            "Папки данных Screph, проекты и таймлайны которых защищают файлы. Папка данных этой "
            "копии Screph добавляется сама."))
        self.add_data_dir_button.setText(self.tr("Добавить папку данных…"))
        self.remove_data_dir_button.setText(self.tr("Убрать"))
        self.save_button.setText(self.tr("Сохранить правила"))

    # ── settings ───────────────────────────────────────────────────────
    def load_config(self, _config: dict) -> None:
        try:
            settings = load_settings()
        except (OSError, ValueError) as error:
            self.status_label.setText(self.tr("Файл настроек хранилища не прочитан: {}").format(error))
            settings = StorageSettings()
        own = get_runtime_data_dir()
        if own.is_dir() and settings.with_data_dir(own) is not settings:
            try:
                settings = save_settings(settings.with_data_dir(own))
            except OSError as error:
                self.status_label.setText(self.tr("Папка данных Screph не добавлена: {}").format(error))
        self._apply_settings(settings)
        self.refresh_usage()

    def get_config(self) -> dict:
        settings = replace(self._settings, policy=self._policy_from_inputs(),
                           auto_cleanup=self.auto_checkbox.isChecked(),
                           data_dirs=tuple(self.data_dirs_list.item(index).text()
                                           for index in range(self.data_dirs_list.count())))
        self._settings = save_settings(settings)
        self.settings_changed.emit()
        return self._settings.to_dict()

    def _apply_settings(self, settings: StorageSettings) -> None:
        self._settings = settings
        self.auto_checkbox.setChecked(settings.auto_cleanup)
        for name, field in self._policy_inputs.items():
            field.setValue(getattr(settings.policy, name))
        self.data_dirs_list.clear()
        self.data_dirs_list.addItems(list(settings.data_dirs))

    def _policy_from_inputs(self) -> StoragePolicy:
        values = {name: (field.value() if isinstance(field, QSpinBox) else float(field.value()))
                  for name, field in self._policy_inputs.items()}
        return StoragePolicy.from_mapping(values)

    def _save_clicked(self) -> None:
        try:
            self.get_config()
        except (OSError, ValueError) as error:
            self.status_label.setText(self.tr("Правила не сохранены: {}").format(error))
            return
        self.status_label.setText(self.tr("Правила сохранены. Их используют Screph и сценарии автоматизации."))

    def _add_data_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self.tr("Папка данных Screph (ScrephData)"))
        if folder and not self.data_dirs_list.findItems(folder, Qt.MatchFlag.MatchExactly):
            self.data_dirs_list.addItem(folder)

    def _remove_data_dir(self) -> None:
        for item in self.data_dirs_list.selectedItems():
            self.data_dirs_list.takeItem(self.data_dirs_list.row(item))

    def _add_project(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self.tr("Папка проекта"))
        if not folder:
            return
        self._settings = save_settings(self._settings.with_extra_project(folder))
        self.refresh_usage()

    # ── projects ───────────────────────────────────────────────────────
    def refresh_usage(self, outcome: str = "") -> None:
        """``outcome``: what the finished operation did; it stays on the page beside the new sizes."""
        if self._job.is_running:
            return
        self._outcome = outcome
        settings = self._settings
        self._start("project_storage.usage", self.tr("Считаем размеры проектов…"),
                    lambda _request, _token: [_project_row(folder, settings) for folder in project_folders(settings)])

    def _selected_project(self) -> dict | None:
        rows = self.projects_table.selectionModel().selectedRows() if self.projects_table.selectionModel() else []
        return self._projects[rows[0].row()] if rows and rows[0].row() < len(self._projects) else None

    def _on_project_selected(self) -> None:
        self._show_trash(self._selected_project())
        self.plan_label.setText("")
        self._sync_buttons()

    def _on_project_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 1 or item.row() >= len(self._projects):
            return
        row = self._projects[item.row()]
        if not row["declared"]:
            return
        enabled = item.checkState() == Qt.CheckState.Checked
        if enabled != row["enabled"]:
            self._settings = save_settings(self._settings.with_project(row["path"], enabled))
            row["enabled"] = enabled
            self._sync_buttons()

    def _preview_selected(self) -> None:
        row = self._selected_project()
        if row is None or not row["declared"]:
            return
        policy, dirs = self._settings.policy, self._settings.reference_data_dirs()
        project = screph_storage.load_declaration(row["path"])
        self._start("project_storage.preview", self.tr("Проверяем ссылки и составляем план… "
                                                       "Первый раз это занимает несколько минут."),
                    lambda _request, _token: engine.preview(project, policy, data_dirs=dirs).summary())

    def _clean_selected(self) -> None:
        row = self._selected_project()
        if row is None or not row["declared"] or not row["enabled"]:
            return
        if not _confirm(
                self, self.tr("Очистить проект"),
                self.tr("Перенести старые изображения проекта «{}» в его корзину и пережать старые кадры "
                        "прогонов? Восстановить их можно в течение {} дн.").format(
                    row["name"], int(self._settings.policy.trash_days))):
            return
        policy, dirs = self._settings.policy, self._settings.reference_data_dirs()
        project = screph_storage.load_declaration(row["path"])
        self._start("project_storage.prune", self.tr("Очищаем проект…"),
                    lambda _request, _token: engine.prune(project, policy, data_dirs=dirs))

    def _open_selected(self) -> None:
        row = self._selected_project()
        if row is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(row["path"])))

    # ── trash ──────────────────────────────────────────────────────────
    def _show_trash(self, row: dict | None) -> None:
        batches = row["trash"] if row else []
        self.trash_table.setRowCount(len(batches))
        for index, batch in enumerate(batches):
            values = (batch["batch"], self.tr("{} дн.").format(round(batch["age_days"], 1)), str(batch["files"]),
                      _size(batch["bytes"]))
            for column, value in enumerate(values):
                self.trash_table.setItem(index, column, QTableWidgetItem(value))

    def _selected_batch(self) -> str | None:
        rows = self.trash_table.selectionModel().selectedRows() if self.trash_table.selectionModel() else []
        item = self.trash_table.item(rows[0].row(), 0) if rows else None
        return item.text() if item else None

    def _restore_selected(self) -> None:
        row, batch = self._selected_project(), self._selected_batch()
        if row is None or batch is None:
            return
        project = screph_storage.load_declaration(row["path"])
        self._start("project_storage.restore", self.tr("Восстанавливаем файлы…"),
                    lambda _request, _token: trash.restore(project, batch=batch))

    def _purge_selected(self) -> None:
        row, batch = self._selected_project(), self._selected_batch()
        if row is None or batch is None:
            return
        if not _confirm(
                self, self.tr("Удалить навсегда"),
                self.tr("Удалить партию {} из корзины проекта «{}» без возможности восстановления?").format(
                    batch, row["name"])):
            return
        project, policy = screph_storage.load_declaration(row["path"]), self._settings.policy
        self._start("project_storage.purge", self.tr("Удаляем партию корзины…"),
                    lambda _request, _token: trash.purge(project, policy, only=batch))

    # ── jobs ───────────────────────────────────────────────────────────
    def _start(self, job_id: str, message: str, work) -> None:
        if self._job.is_running:
            return
        self.status_label.setText(message)
        self._job.start(job_id, work)
        self._sync_buttons()

    def _on_job_finished(self, result: JobResult) -> None:
        job_id = result.request.operation if result.request is not None else ""
        self._sync_buttons()
        if result.status is not JobStatus.SUCCEEDED:
            message = result.error.message if result.error is not None else str(result.status.value)
            self.status_label.setText(self.tr("Операция не выполнена: {}").format(message))
            return
        value = result.value
        if job_id == "project_storage.usage":
            self._show_projects(value)
            free = next((row["free"] for row in value if row["free"] is not None), None)
            free_text = self.tr("Свободно на диске: {}").format(_size(free))
            self.status_label.setText(f"{self._outcome}\n{free_text}" if self._outcome else free_text)
        elif job_id == "project_storage.preview":
            self.plan_label.setText(self._describe_plan(value))
            self.status_label.setText(self.tr("План готов. Ничего не изменено."))
        elif job_id == "project_storage.prune":
            self.refresh_usage(self._describe_receipt(value))
        elif job_id == "project_storage.restore":
            self.refresh_usage(self.tr("Восстановлено файлов: {} · уже на месте: {} · нет в корзине: {}").format(
                value["restored"], value["conflicts"], value["missing"]))
        elif job_id == "project_storage.purge":
            kept = [self.tr("Партия осталась в корзине: {}").format(f"{issue['path']}: {issue['error']}")
                    for issue in value["issues"]]
            self.refresh_usage(kept[0] if kept else
                               self.tr("Удалено навсегда: {}").format(_size(value["purged_bytes"])))

    def _show_projects(self, rows: list[dict]) -> None:
        selected = self._selected_project()
        self._projects = rows
        self.projects_table.blockSignals(True)
        self.projects_table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            name = QTableWidgetItem(row["name"])
            name.setToolTip(str(row["path"]))
            self.projects_table.setItem(index, 0, name)
            switch = QTableWidgetItem(self.tr("включена") if row["declared"] else self.tr("только учёт"))
            if row["declared"]:
                switch.setFlags(switch.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                switch.setCheckState(Qt.CheckState.Checked if row["enabled"] else Qt.CheckState.Unchecked)
            self.projects_table.setItem(index, 1, switch)
            last = row["last"]
            values = (_size(row["bytes"]), _size(row["image_bytes"]), _size(row["trash_bytes"]),
                      self.tr("{} · {}").format(last.get("finished_at", "")[:16].replace("T", " "),
                                                last.get("status", "")) if last else "—")
            for column, value in enumerate(values, start=2):
                self.projects_table.setItem(index, column, QTableWidgetItem(value))
        self.projects_table.blockSignals(False)
        if selected is not None:
            for index, row in enumerate(rows):
                if row["path"] == selected["path"]:
                    self.projects_table.selectRow(index)
        self._show_trash(self._selected_project())
        self._sync_buttons()

    def _describe_plan(self, summary: dict) -> str:
        if not summary["complete"]:
            return self.tr("Не прочитано файлов ссылок: {}. Пока они недоступны, очистка ничего не тронет.").format(
                summary["unreadable_sources"])
        moves = sum(row["files"] for key, row in summary["actions"].items() if ":trash:" in key)
        moved = sum(row["bytes"] for key, row in summary["actions"].items() if ":trash:" in key)
        compress = sum(row["files"] for key, row in summary["actions"].items() if ":compress:" in key)
        return self.tr(
            "В корзину: {} файлов ({}) · пережать в JPEG: {} · защищено ссылками и отметками: {} ({}) · "
            "проверено файлов ссылок: {}").format(moves, _size(moved), compress, summary["protected_files"],
                                                  _size(summary["protected_bytes"]), summary["reference_sources"])

    def _describe_receipt(self, receipt: dict) -> str:
        if receipt.get("status") == "busy":
            return self.tr("Проект уже очищается другим процессом.")
        if receipt.get("status") == "skipped_incomplete_references":
            return self.tr("Очистка пропущена: не все файлы ссылок прочитаны.")
        return self.tr("В корзину: {} файлов ({}) · пережато: {} · освобождено из корзины: {}").format(
            receipt["trashed_files"], _size(receipt["trashed_bytes"]), receipt["compressed_files"],
            _size(receipt["trash_purge"]["purged_bytes"]))

    def _sync_buttons(self) -> None:
        busy = self._job.is_running
        row = self._selected_project()
        declared = bool(row and row["declared"])
        for button in (self.refresh_button, self.add_project_button, self.save_button):
            button.setEnabled(not busy)
        self.preview_button.setEnabled(not busy and declared)
        self.clean_button.setEnabled(not busy and declared and bool(row and row["enabled"]))
        self.open_button.setEnabled(row is not None)
        has_batch = self.trash_table.rowCount() > 0
        self.restore_button.setEnabled(not busy and declared and has_batch)
        self.purge_button.setEnabled(not busy and declared and has_batch)

    def cleanup(self) -> None:
        if self._job.is_running:
            self._job.cancel("Project storage page closed")


def _confirm(parent, title: str, text: str) -> bool:
    answer = QMessageBox.question(parent, title, text, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                  QMessageBox.StandardButton.No)
    return answer == QMessageBox.StandardButton.Yes


def _project_row(folder: Path, settings: StorageSettings) -> dict:
    project = screph_storage.load_declaration_safe(folder)
    usage = engine.usage(folder)
    trash_rows = trash.describe(project) if project is not None else []
    return dict(path=folder, name=folder.name, declared=project is not None,
                enabled=settings.project_enabled(folder), bytes=usage["bytes"], image_bytes=usage["image_bytes"],
                free=usage["disk_free_bytes"], trash=trash_rows,
                trash_bytes=sum(row["bytes"] for row in trash_rows),
                last=engine.last_receipt(project) if project is not None else None, at=time.time())


__all__ = ["ProjectStorageSettingsTab", "project_folders"]
