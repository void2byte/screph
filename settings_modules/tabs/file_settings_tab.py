"""
Module with the file and formatting settings widget.
"""

from ui_common.compact_icons import set_compact_icon

import logging
import datetime
from pathlib import Path
from PySide6.QtCore import Qt, Signal, QSignalBlocker, QEvent, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QCheckBox,
    QGroupBox,
    QLineEdit,
    QRadioButton,
    QButtonGroup,
    QSlider,
    QSizePolicy,
    QFormLayout,
    QScrollArea,
    QPushButton,
    QFileDialog,
)

from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.information_popover import InformationButton
from settings_modules.tabs.file_settings_view_model import FileSettingsViewModel
from settings_modules.applicators.files import FileSettingsApplicator

logger = logging.getLogger(__name__)


class FileSettingsTab(QWidget):
    """File settings tab"""

    settings_changed = Signal(dict)

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self._initial_directory_failure = None
        self._init_ui()
        self._load_settings()

    def _init_ui(self):
        """Interface initialization"""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        main_layout.addWidget(scroll)

        content = QWidget()
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)

        layout = QVBoxLayout(content)

        self.manual_save_group = QGroupBox(self)
        manual_layout = QFormLayout(self.manual_save_group)
        manual_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.initial_save_dir_label = QLabel(self)
        self.initial_save_dir_help = InformationButton(self.manual_save_group)
        self.initial_save_dir_help.setObjectName("filesInitialSaveDirectoryHelp")
        initial_directory_heading = QHBoxLayout()
        initial_directory_heading.addWidget(self.initial_save_dir_label)
        initial_directory_heading.addWidget(self.initial_save_dir_help)
        initial_directory_heading.addStretch()
        self.initial_save_dir_edit = QLineEdit(self)
        self.initial_save_dir_edit.setObjectName("filesInitialSaveDirectory")
        self.initial_save_dir_label.setBuddy(self.initial_save_dir_edit)
        folder_buttons = QHBoxLayout()
        folder_buttons.addWidget(self.initial_save_dir_edit, 1)
        self.initial_save_dir_browse = QPushButton(self)
        self.initial_save_dir_browse.setObjectName("filesBrowseInitialSaveDirectory")
        self.initial_save_dir_clear = QPushButton(self)
        self.initial_save_dir_clear.setObjectName("filesClearInitialSaveDirectory")
        self.initial_save_dir_open = QPushButton(self)
        self.initial_save_dir_open.setObjectName("filesOpenInitialSaveDirectory")
        for button in (self.initial_save_dir_browse, self.initial_save_dir_clear, self.initial_save_dir_open):
            folder_buttons.addWidget(button)
        manual_layout.addRow(initial_directory_heading)
        manual_layout.addRow(folder_buttons)
        self.initial_save_dir_error = QLabel(self)
        self.initial_save_dir_error.setObjectName("filesInitialSaveDirectoryError")
        self.initial_save_dir_error.setWordWrap(True)
        self.initial_save_dir_error.setTextFormat(Qt.TextFormat.PlainText)
        manual_layout.addRow(self.initial_save_dir_error)
        layout.addWidget(self.manual_save_group)

        # File name settings group
        self.naming_group = QGroupBox(self.tr("Именование файлов"))
        naming_layout = QFormLayout()
        naming_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.naming_group.setLayout(naming_layout)

        # Adding a timestamp
        self.add_timestamp = QCheckBox(
            self.tr("Добавлять временную метку к имени файла")
        )
        naming_layout.addRow(self.add_timestamp)

        # Timestamp format
        self.timestamp_label = QLabel(self.tr("Формат временной метки:"))
        self.timestamp_format = QLineEdit()
        self.timestamp_preview = QLabel()
        self.timestamp_preview.setTextFormat(Qt.TextFormat.PlainText)
        naming_layout.addRow(self.timestamp_label, self.timestamp_format)

        # Timestamp preview
        self.preview_label = QLabel(self.tr("Пример:"))
        naming_layout.addRow(self.preview_label, self.timestamp_preview)

        # Creating subfolders by date
        self.create_subdirs = QCheckBox(self.tr("Создавать подпапки по дате"))
        naming_layout.addRow(self.create_subdirs)

        layout.addWidget(self.naming_group)

        # File format settings group
        self.format_group_widget = QGroupBox(self.tr("Формат изображения"))
        format_layout = QFormLayout()
        format_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.format_group_widget.setLayout(format_layout)

        # Format choice
        self.format_group = QButtonGroup(self)
        self.png_format = QRadioButton(self.tr("PNG (без потерь)"))
        self.jpg_format = QRadioButton(self.tr("JPEG (с сжатием)"))

        format_layout.addRow(self.png_format)
        format_layout.addRow(self.jpg_format)

        self.format_group.addButton(self.png_format)
        self.format_group.addButton(self.jpg_format)

        # JPEG settings
        self.jpeg_label = QLabel(self.tr("Качество JPEG:"))
        self.jpeg_quality = QSlider(Qt.Orientation.Horizontal)
        self.jpeg_quality.setRange(1, 100)
        self.jpeg_quality.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.jpeg_quality.setTickInterval(10)

        self.quality_label = QLabel("90%")
        self.jpeg_quality.valueChanged.connect(
            lambda v: self.quality_label.setText(f"{v}%")
        )
        jpeg_field = QWidget()
        _jpeg_layout = QHBoxLayout(jpeg_field)
        _jpeg_layout.setContentsMargins(0, 0, 0, 0)
        _jpeg_layout.setSpacing(8)
        _jpeg_layout.addWidget(self.jpeg_quality)
        _jpeg_layout.addWidget(self.quality_label)
        format_layout.addRow(self.jpeg_label, jpeg_field)

        layout.addWidget(self.format_group_widget)
        layout.addStretch()

        # Connecting signals
        self.add_timestamp.toggled.connect(self._on_settings_changed)
        self.timestamp_format.textChanged.connect(self._update_timestamp_preview)
        self.timestamp_format.textChanged.connect(self._on_settings_changed)
        self.create_subdirs.toggled.connect(self._on_settings_changed)
        self.png_format.toggled.connect(self._on_settings_changed)
        self.jpg_format.toggled.connect(self._on_settings_changed)
        self.jpeg_quality.valueChanged.connect(self._on_settings_changed)
        self.initial_save_dir_edit.editingFinished.connect(self._on_settings_changed)
        self.initial_save_dir_browse.clicked.connect(self._browse_initial_save_dir)
        self.initial_save_dir_clear.clicked.connect(self._clear_initial_save_dir)
        self.initial_save_dir_open.clicked.connect(self._open_initial_save_dir)

        self.retranslate_ui()
        self._apply_layout_standards()

    def _load_settings(self):
        """Loading settings"""
        view_model = FileSettingsViewModel.load(self.settings_manager)
        self._apply_view_model(view_model)

    def _apply_view_model(self, view_model: FileSettingsViewModel):
        """Apply typed settings values to widgets."""
        blockers = [QSignalBlocker(widget) for widget in (
            self.add_timestamp, self.timestamp_format, self.create_subdirs,
            self.png_format, self.jpg_format, self.jpeg_quality, self.initial_save_dir_edit,
        )]
        try:
            self.initial_save_dir_edit.setText(view_model.initial_save_dir)
            self.add_timestamp.setChecked(view_model.add_timestamp)
            self.timestamp_format.setText(view_model.timestamp_format)
            self._update_timestamp_preview()
            self.create_subdirs.setChecked(view_model.create_subdirs_by_date)
            self.jpg_format.setChecked(view_model.image_format == "jpg")
            self.png_format.setChecked(view_model.image_format != "jpg")
            self.jpeg_quality.setValue(view_model.jpg_quality)
            self.quality_label.setText(f"{view_model.jpg_quality}%")
            self.jpeg_quality.setEnabled(view_model.image_format == "jpg")
        finally:
            del blockers

    def _validate_initial_save_dir(self):
        path = self.initial_save_dir_edit.text().strip()
        valid = not path or Path(path).expanduser().is_absolute()
        if not valid:
            text = self.tr("Укажите абсолютный путь к папке или оставьте поле пустым.")
        elif self._initial_directory_failure is not None:
            reason, directory = self._initial_directory_failure
            template = self.tr("Папка недоступна или ещё не существует: {path}") if reason == "missing" else self.tr("Не удалось открыть папку: {path}")
            text = template.format(path=directory)
        else:
            text = ""
        self.initial_save_dir_error.setText(text)
        self.initial_save_dir_error.setVisible(bool(text))
        return valid

    def _browse_initial_save_dir(self):
        initial = self.initial_save_dir_edit.text().strip() or FileSettingsApplicator(self.settings_manager).initial_save_directory()
        directory = QFileDialog.getExistingDirectory(self, self.tr("Начальная папка ручного сохранения"), initial)
        if directory:
            self.initial_save_dir_edit.setText(directory)
            self._on_settings_changed()

    def _clear_initial_save_dir(self):
        self.initial_save_dir_edit.clear()
        self._on_settings_changed()

    def _open_initial_save_dir(self):
        if not self._validate_initial_save_dir():
            return False
        directory = self.initial_save_dir_edit.text().strip() or FileSettingsApplicator(self.settings_manager).initial_save_directory()
        try:
            exists = Path(directory).is_dir()
        except OSError:
            exists = False
        if not exists:
            self._initial_directory_failure = ("missing", directory)
            self._validate_initial_save_dir()
            return False
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(directory)):
            self._initial_directory_failure = ("open", directory)
            self._validate_initial_save_dir()
            return False
        self._initial_directory_failure = None
        self._validate_initial_save_dir()
        return True

    def _update_timestamp_preview(self):
        """Updating the timestamp preview"""
        try:
            timestamp = datetime.datetime.now().strftime(self.timestamp_format.text())
            self.timestamp_preview.setText(f"screenshot_{timestamp}.png")
            self.timestamp_preview.setStyleSheet("")
        except ValueError as e:
            self.timestamp_preview.setText(self.tr("Неверный формат!"))
            self.timestamp_preview.setStyleSheet("color: red;")

    def _on_settings_changed(self):
        """Handler for settings changes"""
        self._initial_directory_failure = None
        if not self._validate_initial_save_dir():
            return
        # Enabling/disabling the quality slider
        self.jpeg_quality.setEnabled(self.jpg_format.isChecked())
        self.settings_changed.emit(self._current_view_model().to_settings_dict())

    def retranslate_ui(self):
        """Updates the interface translations"""
        # Update the group texts
        self.naming_group.setTitle(self.tr("Именование файлов"))
        self.format_group_widget.setTitle(self.tr("Формат изображения"))
        self.manual_save_group.setTitle(self.tr("Ручное сохранение"))
        self.initial_save_dir_label.setText(self.tr("Начальная папка ручного сохранения:"))
        self.initial_save_dir_edit.setPlaceholderText(self.tr("Папка проектов по умолчанию"))
        self.initial_save_dir_edit.setAccessibleName(self.tr("Начальная папка ручного сохранения"))
        set_compact_icon(self.initial_save_dir_browse, self.tr("Выбрать папку сохранения проектов"), glyph='folder-open')
        self.initial_save_dir_clear.setText(self.tr("По умолчанию"))
        set_compact_icon(self.initial_save_dir_open, self.tr("Открыть папку"), glyph='folder-external')
        initial_directory_hint = self.tr("Применяется при следующем ручном выборе сохранения. Папка текущего проекта имеет приоритет. Пустое поле использует папку проектов по умолчанию; автосохранение и существующие файлы не перемещаются.")
        self.initial_save_dir_help.set_content(self.tr("Начальная папка ручного сохранения"), initial_directory_hint)
        self.initial_save_dir_edit.setAccessibleDescription(initial_directory_hint)
        self._validate_initial_save_dir()

        # Update the checkboxes
        self.add_timestamp.setText(self.tr("Добавлять временную метку к имени файла"))
        self.create_subdirs.setText(self.tr("Создавать подпапки по дате"))

        # Update the labels
        self.timestamp_label.setText(self.tr("Формат временной метки:"))
        self.preview_label.setText(self.tr("Пример:"))
        self.jpeg_label.setText(self.tr("Качество JPEG:"))
        self.add_timestamp.setToolTip(self.tr("Добавлять дату/время в имя файла"))
        self.timestamp_format.setToolTip(self.tr("Формат по правилам strftime"))
        self.create_subdirs.setToolTip(self.tr("Создавать подпапки по дате"))
        self.png_format.setToolTip(self.tr("Без потерь"))
        self.jpg_format.setToolTip(self.tr("Сжатие с потерями"))
        self.jpeg_quality.setToolTip(self.tr("Качество JPEG (%)"))

        # Update the radio buttons
        self.png_format.setText(self.tr("PNG (без потерь)"))
        self.jpg_format.setText(self.tr("JPEG (с сжатием)"))

        # Update the timestamp preview
        self._update_timestamp_preview()

    def _apply_layout_standards(self):
        if isinstance(self.layout(), QVBoxLayout):
            self.layout().setContentsMargins(12, 12, 12, 12)
            self.layout().setSpacing(8)
        for grp in (self.manual_save_group, self.naming_group, self.format_group_widget):
            lay = grp.layout()
            if lay:
                lay.setContentsMargins(8, 8, 8, 8)
                lay.setSpacing(8)
        self.timestamp_format.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.jpeg_quality.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.quality_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def get_settings(self) -> dict:
        """Getting the current tab settings"""
        if not self._validate_initial_save_dir():
            raise ValueError(self.initial_save_dir_error.text())
        return self._current_view_model().to_settings_dict()

    def _current_view_model(self) -> FileSettingsViewModel:
        return FileSettingsViewModel(
            initial_save_dir=self.initial_save_dir_edit.text().strip(),
            add_timestamp=self.add_timestamp.isChecked(),
            timestamp_format=self.timestamp_format.text(),
            create_subdirs_by_date=self.create_subdirs.isChecked(),
            image_format="jpg" if self.jpg_format.isChecked() else "png",
            jpg_quality=self.jpeg_quality.value(),
        )

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "manual_save_group"):
            self.retranslate_ui()
        super().changeEvent(event)
