"""
Вкладка настроек моделей YOLO

GUI для управления моделями YOLO.
Логика управления моделями вынесена в vision.yolo.

Документация: см. vision/cv_algorithms/YOLO_SEGMENTATION.md
"""

import os
import sys
import subprocess
import logging
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QComboBox,
    QCheckBox,
    QPushButton,
    QGroupBox,
    QFileDialog,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QProgressBar,
    QMessageBox,
    QScrollArea,
)
from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtGui import QColor

from gui.base_tab import BaseTab
from translation_manager import get_translation_manager
from settings_modules.settings_manager import SettingsManager

# Импортируем из централизованного модуля vision.yolo
from vision.yolo import (
    YOLO_MODELS_REGISTRY,
    YOLO_MODELS_DIR,
    YoloModelManager,
    ModelDownloadWorker,
)

# Настройка логирования
logger = logging.getLogger(__name__)


class YoloModelsTab(BaseTab):
    """Вкладка настроек моделей YOLO"""

    def __init__(self, parent=None):
        super().__init__(parent)

        # Менеджер моделей
        self._model_manager = YoloModelManager()
        self.settings_manager = SettingsManager.instance()

        # Инициализация UI
        self.setup_ui()

    def setup_ui(self):
        """Настройка интерфейса"""
        # Используем self.layout от BaseTab
        self.layout.setContentsMargins(0, 0, 0, 0)

        # Scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)

        # Группа основных настроек
        self.main_group = QGroupBox(self.tr("Основные настройки моделей YOLO"))
        main_layout = QVBoxLayout()

        # Настройка использования GPU
        gpu_layout = QHBoxLayout()
        self.gpu_label = QLabel(self.tr("Использовать GPU:"))
        self.gpu_checkbox = QCheckBox()
        self.gpu_checkbox.setChecked(
            self.settings_manager.get_setting(
                "yolo.use_gpu", False, expected_type=bool
            )
        )
        gpu_layout.addWidget(self.gpu_label)
        gpu_layout.addWidget(self.gpu_checkbox)

        # Настройка директории для моделей
        models_dir_layout = QHBoxLayout()
        self.models_dir_label = QLabel(self.tr("Директория для моделей:"))
        stored_models_dir = self.settings_manager.get_setting(
            "yolo.models_dir", YOLO_MODELS_DIR, expected_type=str
        )
        self.models_dir_edit = QLineEdit(str(stored_models_dir))
        if stored_models_dir:
            self._model_manager.models_dir = str(stored_models_dir)
        self.models_dir_button = QPushButton(self.tr("Обзор..."))
        models_dir_layout.addWidget(self.models_dir_label)
        models_dir_layout.addWidget(self.models_dir_edit)
        models_dir_layout.addWidget(self.models_dir_button)

        # Автоматическая загрузка моделей при запуске
        autoload_layout = QHBoxLayout()
        self.autoload_label = QLabel(self.tr("Автозагрузка моделей:"))
        self.autoload_checkbox = QCheckBox()
        self.autoload_checkbox.setChecked(
            self.settings_manager.get_setting(
                "yolo.autoload", False, expected_type=bool
            )
        )
        autoload_layout.addWidget(self.autoload_label)
        autoload_layout.addWidget(self.autoload_checkbox)

        # Добавляем виджеты в макет
        main_layout.addLayout(gpu_layout)
        main_layout.addLayout(models_dir_layout)
        main_layout.addLayout(autoload_layout)

        # Группа выбора активных моделей (какую использовать по умолчанию)
        active_models_group = QGroupBox(self.tr("Активные модели"))
        active_models_layout = QVBoxLayout()

        # Активная модель для сегментации (используется в CV Panel)
        seg_layout = QHBoxLayout()
        self.active_segment_label = QLabel(self.tr("Сегментация (CV Panel):"))
        self.active_segment_combo = QComboBox()
        self.active_segment_combo.setToolTip(
            self.tr("Модель для режима Seg-YOLO в CV Panel")
        )
        seg_layout.addWidget(self.active_segment_label)
        seg_layout.addWidget(self.active_segment_combo, 1)

        # Активная модель для детекции
        detect_layout = QHBoxLayout()
        self.active_detect_label = QLabel(self.tr("Детекция:"))
        self.active_detect_combo = QComboBox()
        self.active_detect_combo.setToolTip(self.tr("Модель для детекции объектов"))
        detect_layout.addWidget(self.active_detect_label)
        detect_layout.addWidget(self.active_detect_combo, 1)

        # Активная модель для позы
        pose_layout = QHBoxLayout()
        self.active_pose_label = QLabel(self.tr("Поза:"))
        self.active_pose_combo = QComboBox()
        self.active_pose_combo.setToolTip(self.tr("Модель для оценки позы"))
        pose_layout.addWidget(self.active_pose_label)
        pose_layout.addWidget(self.active_pose_combo, 1)

        active_models_layout.addLayout(seg_layout)
        active_models_layout.addLayout(detect_layout)
        active_models_layout.addLayout(pose_layout)
        active_models_group.setLayout(active_models_layout)

        main_layout.addWidget(active_models_group)

        # Устанавливаем макет для группы
        self.main_group.setLayout(main_layout)

        # Группа списка моделей
        self.models_group = QGroupBox(self.tr("Список моделей"))
        models_layout = QVBoxLayout()

        # Создаем таблицу для списка моделей (расширенная)
        self.models_table = QTableWidget()
        self.models_table.setColumnCount(6)
        self.models_table.setHorizontalHeaderLabels(
            [
                self.tr("Название"),
                self.tr("Тип"),
                self.tr("Размер"),
                self.tr("RAM"),
                self.tr("Скорость"),
                self.tr("Статус"),
            ]
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            4, QHeaderView.ResizeMode.ResizeToContents
        )
        self.models_table.horizontalHeader().setSectionResizeMode(
            5, QHeaderView.ResizeMode.ResizeToContents
        )
        self.models_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.models_table.setMouseTracking(True)
        self.models_table.cellEntered.connect(self._on_model_cell_entered)
        self.models_table.cellDoubleClicked.connect(self._on_model_double_clicked)
        self.models_table.setMinimumHeight(
            200
        )  # Добавляем минимальную высоту, чтобы в скролле было удобно

        # Прогресс бар загрузки
        self.download_progress = QProgressBar()
        self.download_progress.setVisible(False)
        self.download_progress.setTextVisible(True)
        self.download_progress.setFormat(self.tr("Загрузка: %p%"))

        # Панель фильтров и поиска
        filter_layout = QHBoxLayout()

        # Поиск
        self.search_label = QLabel(self.tr("Поиск:"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(self.tr("Введите имя модели..."))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._filter_models_table)

        # Фильтр по типу
        self.filter_label = QLabel(self.tr("Тип:"))
        self.filter_combo = QComboBox()
        self.filter_combo.addItems([self.tr("Все"), "detect", "segment", "pose"])
        self.filter_combo.currentTextChanged.connect(self._filter_models_table)

        # Сортировка
        self.sort_label = QLabel(self.tr("Сортировка:"))
        self.sort_combo = QComboBox()
        self.sort_combo.addItems(
            [
                self.tr("По имени"),
                self.tr("По размеру ↑"),
                self.tr("По размеру ↓"),
                self.tr("По RAM ↑"),
                self.tr("По RAM ↓"),
                self.tr("По скорости"),
            ]
        )
        self.sort_combo.currentTextChanged.connect(self._sort_models_table)

        filter_layout.addWidget(self.search_label)
        filter_layout.addWidget(self.search_edit, 1)
        filter_layout.addWidget(self.filter_label)
        filter_layout.addWidget(self.filter_combo)
        filter_layout.addWidget(self.sort_label)
        filter_layout.addWidget(self.sort_combo)

        models_layout.addLayout(filter_layout)

        # Кнопки управления моделями (первый ряд)
        buttons_layout = QHBoxLayout()
        self.download_model_button = QPushButton(self.tr("⬇ Загрузить"))
        self.download_model_button.setToolTip(
            self.tr("Загрузить выбранную модель YOLO с сервера Ultralytics")
        )
        self.delete_model_button = QPushButton(self.tr("🗑 Удалить с диска"))
        self.delete_model_button.setToolTip(self.tr("Удалить скачанную модель с диска"))
        self.refresh_status_button = QPushButton(self.tr("🔄 Обновить статус"))
        self.refresh_status_button.setToolTip(
            self.tr("Перепроверить наличие моделей на диске")
        )

        buttons_layout.addWidget(self.download_model_button)
        buttons_layout.addWidget(self.delete_model_button)
        buttons_layout.addWidget(self.refresh_status_button)

        # Кнопки управления моделями (второй ряд)
        buttons_layout2 = QHBoxLayout()
        self.import_model_button = QPushButton(self.tr("📁 Импорт своей модели"))
        self.import_model_button.setToolTip(self.tr("Добавить кастомную .pt модель"))
        self.show_path_button = QPushButton(self.tr("📂 Показать путь"))
        self.show_path_button.setToolTip(
            self.tr("Показать где сохранена выбранная модель")
        )
        self.add_model_button = QPushButton(self.tr("➕ Добавить в реестр"))
        self.remove_model_button = QPushButton(self.tr("➖ Убрать из реестра"))

        buttons_layout2.addWidget(self.import_model_button)
        buttons_layout2.addWidget(self.show_path_button)
        buttons_layout2.addWidget(self.add_model_button)
        buttons_layout2.addWidget(self.remove_model_button)

        # Добавляем виджеты в макет
        models_layout.addWidget(self.models_table)
        models_layout.addWidget(self.download_progress)
        models_layout.addLayout(buttons_layout)
        models_layout.addLayout(buttons_layout2)

        # Устанавливаем макет для группы
        self.models_group.setLayout(models_layout)

        # Добавляем группы в content layout
        content_layout.addWidget(self.main_group)
        content_layout.addWidget(self.models_group)

        # Добавляем растягивающийся виджет для заполнения пространства
        content_layout.addStretch(1)

        # Завершаем scroll area
        scroll.setWidget(content)
        self.layout.addWidget(scroll)

        # Заполняем таблицу моделей примерами
        self.populate_models_table()
        self._load_settings_from_manager()

        # Подключаем сигналы
        self.connect_signals()

        self.retranslate_ui()

    def connect_signals(self):
        """Подключение сигналов"""
        # Подключаем кнопку выбора директории для моделей
        self.models_dir_button.clicked.connect(self.on_models_dir_button_clicked)
        self.models_dir_edit.editingFinished.connect(self._on_models_dir_changed)
        self.gpu_checkbox.toggled.connect(self._sync_yolo_settings_to_manager)
        self.autoload_checkbox.toggled.connect(self._sync_yolo_settings_to_manager)
        self.active_segment_combo.currentIndexChanged.connect(
            self._sync_yolo_settings_to_manager
        )
        self.active_detect_combo.currentIndexChanged.connect(
            self._sync_yolo_settings_to_manager
        )
        self.active_pose_combo.currentIndexChanged.connect(
            self._sync_yolo_settings_to_manager
        )

        # Подключаем кнопки управления моделями
        self.add_model_button.clicked.connect(self.on_add_model_clicked)
        self.remove_model_button.clicked.connect(self.on_remove_model_clicked)
        self.download_model_button.clicked.connect(self.on_download_model_clicked)
        self.delete_model_button.clicked.connect(self.on_delete_model_clicked)
        self.refresh_status_button.clicked.connect(self.refresh_models_status)
        self.import_model_button.clicked.connect(self.on_import_model_clicked)
        self.show_path_button.clicked.connect(self.on_show_path_clicked)

    def on_models_dir_button_clicked(self):
        """Обработчик нажатия кнопки выбора директории для моделей"""
        directory = QFileDialog.getExistingDirectory(
            self, self.tr("Выберите директорию для моделей")
        )
        if directory:
            self.models_dir_edit.setText(directory)
            self._on_models_dir_changed()

    def _on_models_dir_changed(self):
        new_dir = self.models_dir_edit.text().strip()
        if not new_dir:
            return
        self._model_manager.models_dir = new_dir
        self.populate_models_table()
        self._sync_yolo_settings_to_manager()

    def _sync_yolo_settings_to_manager(self):
        if not self.settings_manager:
            return
        self.settings_manager.set_setting(
            "yolo.use_gpu", bool(self.gpu_checkbox.isChecked())
        )
        self.settings_manager.set_setting("yolo.models_dir", self.models_dir_edit.text())
        self.settings_manager.set_setting(
            "yolo.autoload", bool(self.autoload_checkbox.isChecked())
        )
        self.settings_manager.set_setting(
            "yolo.active_segment_model", self.active_segment_combo.currentData() or ""
        )
        self.settings_manager.set_setting(
            "yolo.active_detect_model", self.active_detect_combo.currentData() or ""
        )
        self.settings_manager.set_setting(
            "yolo.active_pose_model", self.active_pose_combo.currentData() or ""
        )

    def _load_settings_from_manager(self):
        if not self.settings_manager:
            return
        stored_use_gpu = self.settings_manager.get_setting(
            "yolo.use_gpu", None, expected_type=bool
        )
        if stored_use_gpu is not None:
            self.gpu_checkbox.setChecked(bool(stored_use_gpu))

        stored_models_dir = self.settings_manager.get_setting(
            "yolo.models_dir", "", expected_type=str
        )
        if stored_models_dir:
            self.models_dir_edit.setText(str(stored_models_dir))
            self._model_manager.models_dir = str(stored_models_dir)
            self.populate_models_table()

        stored_autoload = self.settings_manager.get_setting(
            "yolo.autoload", None, expected_type=bool
        )
        if stored_autoload is not None:
            self.autoload_checkbox.setChecked(bool(stored_autoload))

        self._update_active_model_combos()

        stored_segment = self.settings_manager.get_setting(
            "yolo.active_segment_model", "", expected_type=str
        )
        if stored_segment:
            idx = self.active_segment_combo.findData(stored_segment)
            if idx >= 0:
                self.active_segment_combo.setCurrentIndex(idx)

        stored_detect = self.settings_manager.get_setting(
            "yolo.active_detect_model", "", expected_type=str
        )
        if stored_detect:
            idx = self.active_detect_combo.findData(stored_detect)
            if idx >= 0:
                self.active_detect_combo.setCurrentIndex(idx)

        stored_pose = self.settings_manager.get_setting(
            "yolo.active_pose_model", "", expected_type=str
        )
        if stored_pose:
            idx = self.active_pose_combo.findData(stored_pose)
            if idx >= 0:
                self.active_pose_combo.setCurrentIndex(idx)

        self._sync_yolo_settings_to_manager()

    def on_add_model_clicked(self):
        """Обработчик нажатия кнопки добавления модели"""
        # Добавляем новую строку в таблицу
        row_count = self.models_table.rowCount()
        self.models_table.insertRow(row_count)

        # Заполняем строку значениями по умолчанию
        self.models_table.setItem(row_count, 0, QTableWidgetItem("yolov8n"))
        self.models_table.setItem(row_count, 1, QTableWidgetItem("8"))
        self.models_table.setItem(row_count, 2, QTableWidgetItem("detect"))

        # Создаем чекбокс для колонки "Загружена"
        checkbox = QCheckBox()
        self.models_table.setCellWidget(row_count, 3, checkbox)

    def on_remove_model_clicked(self):
        """Обработчик нажатия кнопки удаления модели"""
        # Получаем выбранные строки
        selected_rows = set()
        for item in self.models_table.selectedItems():
            selected_rows.add(item.row())

        # Удаляем строки в обратном порядке (чтобы индексы не сдвигались)
        for row in sorted(selected_rows, reverse=True):
            self.models_table.removeRow(row)

    def on_download_model_clicked(self):
        """Обработчик нажатия кнопки загрузки выбранной модели."""
        # Получаем выбранные строки
        selected_rows = set()
        for item in self.models_table.selectedItems():
            selected_rows.add(item.row())

        # Если ничего не выбрано, показываем сообщение
        if not selected_rows:
            QMessageBox.information(
                self,
                self.tr("Выберите модель"),
                self.tr("Выберите модель из списка для загрузки"),
            )
            return

        # Собираем список моделей для загрузки
        models_to_download = []
        self._download_row_mapping = {}  # Маппинг имени модели к row

        for row in sorted(selected_rows):
            model_name = self.models_table.item(row, 0).text()
            model_type = self.models_table.item(row, 1).text()
            models_to_download.append((model_name, model_type, row))
            self._download_row_mapping[model_name] = row

        # Показываем прогресс бар
        self.download_progress.setVisible(True)
        self.download_progress.setValue(0)
        self.download_progress.setFormat(self.tr("Подготовка к загрузке..."))
        self.download_model_button.setEnabled(False)
        self.delete_model_button.setEnabled(False)

        # Создаём воркер и поток
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR
        self._download_thread = QThread()
        self._download_worker = ModelDownloadWorker(models_to_download, models_dir)
        self._download_worker.moveToThread(self._download_thread)

        # Подключаем сигналы
        self._download_thread.started.connect(self._download_worker.run)
        self._download_worker.progress.connect(self._on_download_progress)
        self._download_worker.model_downloaded.connect(self._on_model_downloaded)
        self._download_worker.finished.connect(self._on_download_finished)
        self._download_worker.finished.connect(self._download_thread.quit)
        self._download_worker.finished.connect(self._download_worker.deleteLater)
        self._download_thread.finished.connect(self._download_thread.deleteLater)

        # Запускаем
        self._download_thread.start()

    def _on_download_progress(self, progress: int, message: str):
        """Обработчик прогресса загрузки."""
        self.download_progress.setValue(progress)
        self.download_progress.setFormat(message)

    def _on_model_downloaded(self, model_name: str, success: bool, error_msg: str):
        """Обработчик завершения загрузки модели."""
        row = self._download_row_mapping.get(model_name)
        if row is None:
            return

        status_item = self.models_table.item(row, 5)
        if status_item:
            if success:
                status_item.setText(self.tr("✅ Загружена"))
                status_item.setForeground(QColor("#4CAF50"))
            else:
                status_item.setText(self.tr("❌ Ошибка"))
                status_item.setForeground(QColor("#F44336"))

                # Показываем ошибку если это проблема с PyTorch weights_only
                if (
                    "weights_only" in error_msg.lower()
                    or "weightsunpickler" in error_msg.lower()
                ):
                    QMessageBox.warning(
                        self,
                        self.tr("Ошибка загрузки модели"),
                        self.tr(
                            f"Модель {model_name} не загружена из-за изменений в PyTorch 2.6.\n\n"
                            "Попробуйте обновить ultralytics:\n"
                            "pip install --upgrade ultralytics"
                        ),
                    )

    def _on_download_finished(self):
        """Обработчик завершения загрузки всех моделей."""
        self.download_progress.setValue(100)
        self.download_progress.setFormat(self.tr("Загрузка завершена!"))

        # Скрываем прогресс через 2 секунды
        QTimer.singleShot(2000, lambda: self.download_progress.setVisible(False))

        self.download_model_button.setEnabled(True)
        self.delete_model_button.setEnabled(True)

        # Обновляем комбобоксы активных моделей
        self._update_active_model_combos()

        # Показываем сообщение об успехе
        total = len(self._download_row_mapping)
        QMessageBox.information(
            self, self.tr("Загрузка завершена"), self.tr(f"Обработано моделей: {total}")
        )

    def get_model_path(self, model_type: str = "segment") -> str:
        """Получить путь к загруженной модели указанного типа.

        Args:
            model_type: Тип модели ('detect', 'segment', 'pose')

        Returns:
            str: Имя или путь к модели, или дефолтное значение
        """
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR

        for i in range(self.models_table.rowCount()):
            row_type = self.models_table.item(i, 1).text()  # Тип в колонке 1
            status_item = self.models_table.item(i, 5)  # Статус в колонке 5
            is_loaded = status_item and "✅" in status_item.text()

            if row_type == model_type and is_loaded:
                model_name = self.models_table.item(i, 0).text()
                # Формируем полное имя
                if model_type == "segment" and not model_name.endswith("-seg"):
                    return f"{model_name}-seg.pt"
                elif model_type == "pose" and not model_name.endswith("-pose"):
                    return f"{model_name}-pose.pt"
                else:
                    return f"{model_name}.pt"

        # Возвращаем модель по умолчанию
        if model_type == "segment":
            return "yolov8n-seg.pt"
        elif model_type == "pose":
            return "yolov8n-pose.pt"
        else:
            return "yolov8n.pt"

    def is_gpu_enabled(self) -> bool:
        """Проверить, включен ли GPU."""
        return self.gpu_checkbox.isChecked()

    def populate_models_table(self):
        """Заполнение таблицы моделей из реестра"""
        # Очищаем таблицу
        self.models_table.setRowCount(0)

        # Получаем директорию моделей для проверки существования
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR

        # Заполняем таблицу из реестра
        for i, (name, info) in enumerate(YOLO_MODELS_REGISTRY.items()):
            self.models_table.insertRow(i)

            # Название модели
            name_item = QTableWidgetItem(name)
            name_item.setToolTip(info.get("description", ""))
            self.models_table.setItem(i, 0, name_item)

            # Тип модели
            type_item = QTableWidgetItem(info["type"])
            type_colors = {"detect": "#4CAF50", "segment": "#2196F3", "pose": "#FF9800"}
            type_item.setForeground(QColor(type_colors.get(info["type"], "#666")))
            self.models_table.setItem(i, 1, type_item)

            # Размер на диске
            size_mb = info.get("size_mb", 0)
            if size_mb >= 100:
                size_text = f"{size_mb:.0f} MB"
            else:
                size_text = f"{size_mb:.1f} MB"
            size_item = QTableWidgetItem(size_text)
            size_item.setToolTip(
                self.tr("Параметров: {params}").format(params=info.get("params", "N/A"))
            )
            self.models_table.setItem(i, 2, size_item)

            # Требования к RAM
            ram_mb = info.get("ram_mb", 0)
            if ram_mb >= 1000:
                ram_text = f"{ram_mb/1000:.1f} GB"
            else:
                ram_text = f"{ram_mb} MB"
            ram_item = QTableWidgetItem(ram_text)
            ram_item.setToolTip(self.tr("Примерное потребление RAM при инференсе"))
            self.models_table.setItem(i, 3, ram_item)

            # Скорость
            speed_item = QTableWidgetItem(info.get("speed", ""))
            speed_item.setToolTip(f"mAP@0.5: {info.get('map50', 'N/A')}")
            self.models_table.setItem(i, 4, speed_item)

            # Статус (загружена/не загружена)
            is_loaded = self._check_model_exists(name, models_dir)
            status_item = QTableWidgetItem(
                self.tr("✅ Загружена") if is_loaded else self.tr("⬇ Не загружена")
            )
            status_item.setForeground(QColor("#4CAF50" if is_loaded else "#999"))
            self.models_table.setItem(i, 5, status_item)

        # Обновляем комбобоксы активных моделей
        self._update_active_model_combos()

    def _update_active_model_combos(self):
        """Обновить комбобоксы выбора активных моделей загруженными моделями."""
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR

        # Сохраняем текущий выбор
        current_segment = self.active_segment_combo.currentText()
        current_detect = self.active_detect_combo.currentText()
        current_pose = self.active_pose_combo.currentText()

        # Очищаем комбобоксы
        self.active_segment_combo.clear()
        self.active_detect_combo.clear()
        self.active_pose_combo.clear()

        # Собираем загруженные модели по типам
        segment_models = []
        detect_models = []
        pose_models = []

        for name, info in YOLO_MODELS_REGISTRY.items():
            if self._check_model_exists(name, models_dir):
                model_type = info.get("type", "")
                display_name = f"{name} ({info.get('size_mb', 0):.1f} MB)"
                if model_type == "segment":
                    segment_models.append((name, display_name))
                elif model_type == "detect":
                    detect_models.append((name, display_name))
                elif model_type == "pose":
                    pose_models.append((name, display_name))

        # Заполняем комбобоксы
        if segment_models:
            for name, display in segment_models:
                self.active_segment_combo.addItem(display, name)
        else:
            self.active_segment_combo.addItem(self.tr("Нет загруженных моделей"), "")

        if detect_models:
            for name, display in detect_models:
                self.active_detect_combo.addItem(display, name)
        else:
            self.active_detect_combo.addItem(self.tr("Нет загруженных моделей"), "")

        if pose_models:
            for name, display in pose_models:
                self.active_pose_combo.addItem(display, name)
        else:
            self.active_pose_combo.addItem(self.tr("Нет загруженных моделей"), "")

        # Восстанавливаем выбор если возможно
        if current_segment:
            idx = self.active_segment_combo.findText(current_segment)
            if idx >= 0:
                self.active_segment_combo.setCurrentIndex(idx)
        if current_detect:
            idx = self.active_detect_combo.findText(current_detect)
            if idx >= 0:
                self.active_detect_combo.setCurrentIndex(idx)
        if current_pose:
            idx = self.active_pose_combo.findText(current_pose)
            if idx >= 0:
                self.active_pose_combo.setCurrentIndex(idx)

    def get_active_segment_model(self) -> str:
        """Получить путь к активной модели сегментации для CV Panel.

        Returns:
            str: Имя файла модели (например 'yolov8n-seg.pt') или пустая строка
        """
        model_name = self.active_segment_combo.currentData()
        if not model_name:
            return "yolov8n-seg.pt"  # Дефолт

        # Формируем имя файла
        if not model_name.endswith(".pt"):
            if "-seg" not in model_name:
                model_name = f"{model_name}-seg"
            model_name = f"{model_name}.pt"

        return model_name

    def get_active_detect_model(self) -> str:
        """Получить путь к активной модели детекции."""
        model_name = self.active_detect_combo.currentData()
        if not model_name:
            return "yolov8n.pt"
        if not model_name.endswith(".pt"):
            model_name = f"{model_name}.pt"
        return model_name

    def get_active_pose_model(self) -> str:
        """Получить путь к активной модели позы."""
        model_name = self.active_pose_combo.currentData()
        if not model_name:
            return "yolov8n-pose.pt"
        if not model_name.endswith(".pt"):
            if "-pose" not in model_name:
                model_name = f"{model_name}-pose"
            model_name = f"{model_name}.pt"
        return model_name

    def _check_model_exists(self, model_name: str, models_dir: str) -> bool:
        """Проверить, существует ли модель на диске."""
        models_dir = models_dir or YOLO_MODELS_DIR
        filename = self._model_manager.get_model_filename(model_name)
        return os.path.exists(os.path.join(models_dir, filename))

    def _on_model_cell_entered(self, row: int, column: int):
        """Показать tooltip при наведении на ячейку."""
        if row < 0 or row >= self.models_table.rowCount():
            return

        name_item = self.models_table.item(row, 0)
        if name_item:
            model_name = name_item.text()
            info = YOLO_MODELS_REGISTRY.get(model_name, {})

            # Формируем подробный tooltip
            tooltip = f"<h3 style='color:#2196F3;margin:0;'>{model_name}</h3>"
            tooltip += (
                f"<p style='color:#888;margin:4px 0;'>{info.get('description', '')}</p>"
            )
            tooltip += "<hr style='border:1px solid #444;'>"

            # Основные характеристики в таблице
            tooltip += "<table style='margin:4px 0;'>"
            tooltip += (
                f"<tr><td><b>📦 Тип:</b></td><td>{info.get('type', 'N/A')}</td></tr>"
            )
            tooltip += f"<tr><td><b>💾 Размер:</b></td><td>{info.get('size_mb', 0)} MB</td></tr>"
            tooltip += (
                f"<tr><td><b>🧠 RAM:</b></td><td>~{info.get('ram_mb', 0)} MB</td></tr>"
            )
            tooltip += f"<tr><td><b>⚙️ Параметры:</b></td><td>{info.get('params', 'N/A')}</td></tr>"
            tooltip += f"<tr><td><b>🎯 mAP@0.5:</b></td><td>{info.get('map50', 'N/A')}%</td></tr>"
            tooltip += f"<tr><td><b>⚡ Скорость:</b></td><td>{info.get('speed', 'N/A')}</td></tr>"
            tooltip += "</table>"

            # Добавляем категорию если есть
            if info.get("category"):
                tooltip += f"<p style='color:#4CAF50;'><b>🏷️ Категория:</b> {info.get('category')}</p>"

            # Добавляем специальный тип если есть
            if info.get("special"):
                special = info.get("special")
                if special == "world":
                    tooltip += "<p style='color:#FF9800;'><b>🌍 YOLO World</b> — zero-shot детекция<br>"
                    tooltip += (
                        "<i>Детектирует любые объекты по текстовому описанию!</i></p>"
                    )

            # Краткая выдержка из detailed_info если есть
            if info.get("detailed_info"):
                detailed = info.get("detailed_info", "")
                # Берём первый абзац применения
                if "🎯 ПРИМЕНЕНИЕ:" in detailed:
                    start = detailed.find("🎯 ПРИМЕНЕНИЕ:")
                    end = detailed.find("\n\n", start)
                    if end > start:
                        applications = detailed[start:end].replace("\n", "<br>")
                        tooltip += f"<p style='font-size:smaller;color:#aaa;'>{applications}</p>"

            tooltip += "<p style='color:#666;font-size:smaller;'><i>Двойной клик для полной справки</i></p>"

            self.models_table.setToolTip(tooltip)

    def _on_model_double_clicked(self, row: int, column: int):
        """Показать полную справку о модели при двойном клике."""
        if row < 0 or row >= self.models_table.rowCount():
            return

        name_item = self.models_table.item(row, 0)
        if not name_item:
            return

        model_name = name_item.text()
        info = YOLO_MODELS_REGISTRY.get(model_name, {})

        # Создаём диалог с полной информацией
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QTextEdit, QDialogButtonBox
        from PySide6.QtCore import Qt

        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr(f"Справка: {model_name}"))
        dialog.setMinimumSize(600, 500)
        dialog.resize(700, 600)

        layout = QVBoxLayout(dialog)

        # Текстовое поле с информацией
        text_edit = QTextEdit()
        text_edit.setReadOnly(True)

        # Формируем HTML-контент
        html = f"""
        <style>
            body {{ font-family: 'Segoe UI', Arial, sans-serif; background: #1e1e1e; color: #e0e0e0; }}
            h1 {{ color: #2196F3; margin-bottom: 5px; }}
            h2 {{ color: #4CAF50; margin-top: 20px; margin-bottom: 10px; }}
            .badge {{ display: inline-block; padding: 3px 8px; border-radius: 4px; margin: 2px; }}
            .type {{ background: #3f51b5; color: white; }}
            .speed {{ background: #ff9800; color: black; }}
            .size {{ background: #9c27b0; color: white; }}
            table {{ border-collapse: collapse; width: 100%; margin: 10px 0; }}
            th, td {{ text-align: left; padding: 8px; border-bottom: 1px solid #444; }}
            th {{ background: #333; color: #2196F3; }}
            pre {{ background: #2d2d2d; padding: 15px; border-radius: 8px; white-space: pre-wrap; }}
        </style>
        
        <h1>📦 {model_name}</h1>
        <p><em>{info.get('description', '')}</em></p>
        
        <p>
            <span class="badge type">{info.get('type', 'detect').upper()}</span>
            <span class="badge speed">{info.get('speed', '')}</span>
            <span class="badge size">💾 {info.get('size_mb', 0)} MB</span>
        </p>
        
        <h2>📊 Характеристики</h2>
        <table>
            <tr><th>Параметр</th><th>Значение</th></tr>
            <tr><td>📦 Тип модели</td><td>{info.get('type', 'detect')}</td></tr>
            <tr><td>💾 Размер файла</td><td>{info.get('size_mb', 0)} MB</td></tr>
            <tr><td>🧠 Использование RAM</td><td>~{info.get('ram_mb', 0)} MB</td></tr>
            <tr><td>⚙️ Количество параметров</td><td>{info.get('params', 'N/A')}</td></tr>
            <tr><td>🎯 mAP@0.5 (точность)</td><td>{info.get('map50', 'N/A')}%</td></tr>
            <tr><td>⚡ Скорость</td><td>{info.get('speed', 'N/A')}</td></tr>
        </table>
        """

        # Добавляем категорию если есть
        if info.get("category"):
            html += f"<p><b>🏷️ Категория:</b> {info.get('category')}</p>"

        # Добавляем специальный тип
        if info.get("special") == "world":
            html += """
            <h2>🌍 YOLO World - Zero-Shot Detection</h2>
            <p>Эта модель поддерживает <b>zero-shot детекцию</b> — возможность 
            находить объекты по текстовому описанию без дополнительного обучения!</p>
            <p><b>Примеры использования:</b></p>
            <ul>
                <li>Поиск "кнопка", "текстовое поле", "иконка"</li>
                <li>Поиск "меню навигации", "строка поиска"</li>
                <li>Поиск любых UI элементов по описанию</li>
            </ul>
            """

        # Добавляем детальную информацию если есть
        if info.get("detailed_info"):
            detailed = info.get("detailed_info", "")
            # Конвертируем в HTML
            detailed_html = detailed.replace("\n\n", "</p><p>").replace("\n", "<br>")
            html += f"<h2>📖 Полное описание</h2><pre>{detailed}</pre>"

        html += """
        <h2>💡 Использование</h2>
        <p>Для использования модели:</p>
        <ol>
            <li>Выберите модель в таблице</li>
            <li>Нажмите <b>"⬇ Загрузить"</b> для скачивания</li>
            <li>Выберите модель как активную в соответствующем комбобоксе</li>
            <li>Используйте в CV Panel (режим Seg-YOLO или Det-YOLO)</li>
        </ol>
        """

        text_edit.setHtml(html)
        layout.addWidget(text_edit)

        # Кнопки
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        dialog.exec()

    def refresh_models_status(self):
        """Обновить статус загрузки моделей."""
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR

        for i in range(self.models_table.rowCount()):
            if self.models_table.isRowHidden(i):
                continue
            name_item = self.models_table.item(i, 0)
            if name_item:
                model_name = name_item.text()
                is_loaded = self._check_model_exists(model_name, models_dir)

                status_item = self.models_table.item(i, 5)
                if status_item:
                    status_item.setText(
                        self.tr("✅ Загружена")
                        if is_loaded
                        else self.tr("⬇ Не загружена")
                    )
                    status_item.setForeground(
                        QColor("#4CAF50" if is_loaded else "#999")
                    )

    def _filter_models_table(self, *args):
        """Фильтрация таблицы по поиску и типу."""
        search_text = self.search_edit.text().lower()
        filter_type = self.filter_combo.currentText()

        for i in range(self.models_table.rowCount()):
            name_item = self.models_table.item(i, 0)
            type_item = self.models_table.item(i, 1)

            if not name_item or not type_item:
                continue

            model_name = name_item.text().lower()
            model_type = type_item.text()

            # Проверяем поиск
            search_match = search_text in model_name if search_text else True

            # Проверяем фильтр типа
            if filter_type in ["Все", self.tr("Все")]:
                type_match = True
            else:
                type_match = model_type == filter_type

            # Показываем/скрываем строку
            self.models_table.setRowHidden(i, not (search_match and type_match))

    def _sort_models_table(self, sort_option: str):
        """Сортировка таблицы."""
        self.models_table.setSortingEnabled(True)

        if "имени" in sort_option.lower() or "name" in sort_option.lower():
            self.models_table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        elif "размеру ↑" in sort_option or "size ↑" in sort_option.lower():
            self.models_table.sortByColumn(2, Qt.SortOrder.AscendingOrder)
        elif "размеру ↓" in sort_option or "size ↓" in sort_option.lower():
            self.models_table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
        elif "RAM ↑" in sort_option:
            self.models_table.sortByColumn(3, Qt.SortOrder.AscendingOrder)
        elif "RAM ↓" in sort_option:
            self.models_table.sortByColumn(3, Qt.SortOrder.DescendingOrder)
        elif "скорости" in sort_option.lower() or "speed" in sort_option.lower():
            self.models_table.sortByColumn(4, Qt.SortOrder.AscendingOrder)

        self.models_table.setSortingEnabled(False)

    def on_delete_model_clicked(self):
        """Удалить скачанную модель с диска."""
        selected_rows = set()
        for item in self.models_table.selectedItems():
            selected_rows.add(item.row())

        if not selected_rows:
            QMessageBox.information(
                self,
                self.tr("Выберите модель"),
                self.tr("Выберите модель из списка для удаления"),
            )
            return

        # Подтверждение
        reply = QMessageBox.question(
            self,
            self.tr("Удалить модель?"),
            self.tr(
                f"Вы уверены, что хотите удалить {len(selected_rows)} модель(ей) с диска?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply != QMessageBox.StandardButton.Yes:
            return

        deleted_count = 0

        for row in selected_rows:
            name_item = self.models_table.item(row, 0)
            if not name_item:
                continue

            model_name = name_item.text()

            # Удаляем через менеджер
            if self._model_manager.delete_model(model_name):
                deleted_count += 1

        # Обновляем статус
        self.refresh_models_status()

        QMessageBox.information(
            self,
            self.tr("Удаление завершено"),
            self.tr(f"Удалено моделей: {deleted_count}"),
        )

    def on_import_model_clicked(self):
        """Импортировать кастомную модель."""
        from PySide6.QtWidgets import QMessageBox, QInputDialog
        import shutil

        # Выбираем файл
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите модель YOLO"),
            "",
            "PyTorch Models (*.pt);;All Files (*)",
        )

        if not file_path:
            return

        # Получаем имя модели
        default_name = os.path.splitext(os.path.basename(file_path))[0]
        model_name, ok = QInputDialog.getText(
            self,
            self.tr("Имя модели"),
            self.tr("Введите имя для модели:"),
            text=default_name,
        )

        if not ok or not model_name:
            return

        # Определяем тип модели
        model_types = ["detect", "segment", "pose"]
        model_type, ok = QInputDialog.getItem(
            self,
            self.tr("Тип модели"),
            self.tr("Выберите тип модели:"),
            model_types,
            1 if "-seg" in model_name else (2 if "-pose" in model_name else 0),
        )

        if not ok:
            return

        # Копируем модель в директорию
        models_dir = self.models_dir_edit.text() or YOLO_MODELS_DIR
        os.makedirs(models_dir, exist_ok=True)

        dest_path = os.path.join(models_dir, f"{model_name}.pt")

        try:
            shutil.copy2(file_path, dest_path)
            logger.info(f"Импортирована модель: {dest_path}")

            # Добавляем в реестр (временно, в рантайме)
            file_size = os.path.getsize(dest_path) / (1024 * 1024)  # MB
            YOLO_MODELS_REGISTRY[model_name] = {
                "type": model_type,
                "size_mb": round(file_size, 1),
                "ram_mb": int(file_size * 15),  # Примерная оценка
                "params": "Custom",
                "map50": "N/A",
                "speed": "Custom",
                "description": f"Импортированная модель из {os.path.basename(file_path)}",
            }

            # Обновляем таблицу
            self.populate_models_table()

            QMessageBox.information(
                self,
                self.tr("Импорт завершён"),
                self.tr(f"Модель '{model_name}' успешно импортирована в {dest_path}"),
            )

        except Exception as e:
            logger.error(f"Ошибка импорта: {e}")
            QMessageBox.critical(
                self,
                self.tr("Ошибка импорта"),
                self.tr(f"Не удалось импортировать модель: {e}"),
            )

    def on_show_path_clicked(self):
        """Показать путь к выбранной модели."""
        from PySide6.QtWidgets import QMessageBox
        import subprocess

        selected_rows = set()
        for item in self.models_table.selectedItems():
            selected_rows.add(item.row())

        if not selected_rows:
            QMessageBox.information(
                self, self.tr("Выберите модель"), self.tr("Выберите модель из списка")
            )
            return

        row = list(selected_rows)[0]
        name_item = self.models_table.item(row, 0)
        if not name_item:
            return

        model_name = name_item.text()
        model_path = self._get_model_full_path(model_name)

        if model_path:
            # Показываем путь и предлагаем открыть папку
            reply = QMessageBox.question(
                self,
                self.tr("Путь к модели"),
                self.tr(
                    f"Модель: {model_name}\n\nПуть: {model_path}\n\nОткрыть папку?"
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )

            if reply == QMessageBox.StandardButton.Yes:
                # Открываем папку в проводнике
                folder = os.path.dirname(model_path)
                if sys.platform == "win32":
                    subprocess.run(["explorer", "/select,", model_path])
                elif sys.platform == "darwin":
                    subprocess.run(["open", "-R", model_path])
                else:
                    subprocess.run(["xdg-open", folder])
        else:
            QMessageBox.information(
                self,
                self.tr("Модель не найдена"),
                self.tr(f"Модель '{model_name}' не загружена на диск"),
            )

    def _get_model_full_path(self, model_name: str) -> str:
        """Получить полный путь к модели на диске."""
        return self._model_manager.get_model_path(model_name) or ""

    def load_config(self, config_data):
        """Загрузка настроек из конфигурации.

        Args:
            config_data: Словарь с настройками
        """
        try:
            stored_use_gpu = self.settings_manager.get_setting(
                "yolo.use_gpu", None, expected_type=bool
            )
            if stored_use_gpu is not None:
                self.gpu_checkbox.setChecked(bool(stored_use_gpu))
            elif "YOLO" in config_data and "use_gpu" in config_data["YOLO"]:
                self.gpu_checkbox.setChecked(bool(config_data["YOLO"]["use_gpu"]))

            stored_models_dir = self.settings_manager.get_setting(
                "yolo.models_dir", YOLO_MODELS_DIR, expected_type=str
            )
            if stored_models_dir:
                self.models_dir_edit.setText(str(stored_models_dir))
                self._model_manager.models_dir = str(stored_models_dir)

            stored_autoload = self.settings_manager.get_setting(
                "yolo.autoload", None, expected_type=bool
            )
            if stored_autoload is not None:
                self.autoload_checkbox.setChecked(bool(stored_autoload))

            self.populate_models_table()

            stored_segment = self.settings_manager.get_setting(
                "yolo.active_segment_model", "", expected_type=str
            )
            if stored_segment:
                idx = self.active_segment_combo.findData(stored_segment)
                if idx >= 0:
                    self.active_segment_combo.setCurrentIndex(idx)

            stored_detect = self.settings_manager.get_setting(
                "yolo.active_detect_model", "", expected_type=str
            )
            if stored_detect:
                idx = self.active_detect_combo.findData(stored_detect)
                if idx >= 0:
                    self.active_detect_combo.setCurrentIndex(idx)

            stored_pose = self.settings_manager.get_setting(
                "yolo.active_pose_model", "", expected_type=str
            )
            if stored_pose:
                idx = self.active_pose_combo.findData(stored_pose)
                if idx >= 0:
                    self.active_pose_combo.setCurrentIndex(idx)

            self._sync_yolo_settings_to_manager()
            logger.debug("Настройки YOLO загружены из настроек")
        except Exception as e:
            logger.error(f"Ошибка при загрузке настроек YOLO: {str(e)}", exc_info=True)

    def get_config(self):
        """Получение текущих настроек.

        Returns:
            dict: Словарь с настройками
        """
        self._sync_yolo_settings_to_manager()
        # Возвращаем только настройки, без списка моделей
        # Модели управляются через реестр, а не через конфигурацию
        return {
            "YOLO": {
                "use_gpu": self.gpu_checkbox.isChecked(),
                "models_dir": self.models_dir_edit.text(),
                "autoload": self.autoload_checkbox.isChecked(),
                "active_segment_model": self.active_segment_combo.currentData() or "",
                "active_detect_model": self.active_detect_combo.currentData() or "",
                "active_pose_model": self.active_pose_combo.currentData() or "",
            }
        }

    def retranslate_ui(self):
        """Обновление переводов элементов интерфейса"""
        # Основные настройки
        self.main_group.setTitle(self.tr("Основные настройки моделей YOLO"))
        self.gpu_label.setText(self.tr("Использовать GPU:"))
        self.models_dir_label.setText(self.tr("Директория для моделей:"))
        self.models_dir_button.setText(self.tr("Обзор..."))
        self.autoload_label.setText(self.tr("Автозагрузка моделей:"))

        # Список моделей
        self.models_group.setTitle(self.tr("Список моделей"))
        self.models_table.setHorizontalHeaderLabels(
            [
                self.tr("Название"),
                self.tr("Тип"),
                self.tr("Размер"),
                self.tr("RAM"),
                self.tr("Скорость"),
                self.tr("Статус"),
            ]
        )
        self.add_model_button.setText(self.tr("Добавить модель"))
        self.remove_model_button.setText(self.tr("Удалить модель"))
        self.download_model_button.setText(self.tr("Загрузить выбранную"))

        
