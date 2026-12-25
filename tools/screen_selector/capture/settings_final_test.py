#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Final test for checking the fixed settings functionality.
Checks:
1. Synchronization of settings between the settings window and the recording controller
2. Correct passing of compression_enabled into CaptureSettings
3. Settings reset after reopening the window
"""

import sys
import json
from pathlib import Path

from utils.app_paths import get_runtime_file

project_root = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(project_root))

try:
    from PySide6.QtWidgets import (
        QApplication,
        QMainWindow,
        QVBoxLayout,
        QWidget,
        QPushButton,
        QTextEdit,
        QLabel,
    )
    from PySide6.QtCore import QTimer, Signal
except ImportError:
    print("PySide6 not found, using PyQt5")
    from PyQt5.QtWidgets import (
        QApplication,
        QMainWindow,
        QVBoxLayout,
        QWidget,
        QPushButton,
        QTextEdit,
        QLabel,
    )
    from PyQt5.QtCore import QTimer, pyqtSignal as Signal

from screen_selector.capture.settings.settings_window import (
    AdvancedSettingsWindow,
)
from screen_selector.capture.settings.fast_capture_settings import (
    ImageSeriesSettings,
)
from screen_selector.capture.application.recording_controller import (
    RecordingController,
)
from screen_selector.capture.domain.capture_settings import (
    CaptureSettings,
)
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.statistics_manager import (
    StatisticsManager,
)


class FinalSettingsTest(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(self.tr("Финальный тест настроек"))
        self.setGeometry(100, 100, 800, 600)

        # Create the UI
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QVBoxLayout(central_widget)

        # Title
        title = QLabel(self.tr("Тест исправленной функциональности настроек"))
        layout.addWidget(title)

        # Test buttons
        self.test_sync_btn = QPushButton(self.tr("1. Тест синхронизации настроек"))
        self.test_sync_btn.clicked.connect(self.test_settings_sync)
        layout.addWidget(self.test_sync_btn)

        self.test_compression_btn = QPushButton(
            self.tr("2. Тест передачи compression_enabled")
        )
        self.test_compression_btn.clicked.connect(self.test_compression_settings)
        layout.addWidget(self.test_compression_btn)

        self.test_reset_btn = QPushButton(self.tr("3. Тест сброса настроек"))
        self.test_reset_btn.clicked.connect(self.test_settings_reset)
        layout.addWidget(self.test_reset_btn)

        self.test_all_btn = QPushButton(self.tr("Запустить все тесты"))
        self.test_all_btn.clicked.connect(self.run_all_tests)
        layout.addWidget(self.test_all_btn)

        # Output area
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output)

        # Initialization
        self.settings_window = None
        self.recording_controller = None

    def log(self, message):
        """Adds a message to the log."""
        self.output.append(f"[{self.get_timestamp()}] {message}")

    def get_timestamp(self):
        """Returns the current time."""
        from datetime import datetime

        return datetime.now().strftime("%H:%M:%S")

    def test_settings_sync(self):
        """Tests synchronization of settings between components."""
        self.log("=== ТЕСТ 1: Синхронизация настроек ===")

        try:
            # Check the path to the settings file
            settings_file = get_runtime_file("screen_selector", "capture", "advanced_settings.json")
            self.log(f"Файл настроек: {settings_file}")

            # Create test settings
            test_settings = {
                "image_series": {
                    "monitor": 0,
                    "compression_enabled": True,
                    "format": "png",
                    "quality": 85,
                    "grayscale": False,
                    "channel": "Нет",
                }
            }

            # Save the settings
            settings_file.parent.mkdir(parents=True, exist_ok=True)
            with open(settings_file, "w", encoding="utf-8") as f:
                json.dump(test_settings, f, indent=2, ensure_ascii=False)
            self.log("Тестовые настройки сохранены")

            # Create the settings window and check loading
            self.settings_window = AdvancedSettingsWindow()
            loaded_settings = self.settings_window.current_settings

            self.log(f"Загруженные настройки:")
            self.log(f"  Монитор: {loaded_settings.monitor}")
            self.log(f"  Качество: {loaded_settings.quality}")
            self.log(f"  Формат: {loaded_settings.format}")
            self.log(f"  Сжатие включено: {loaded_settings.compression_enabled}")
            self.log(f"  Оттенки серого: {loaded_settings.grayscale}")
            self.log(f"  Канал: {loaded_settings.channel}")

            # Check the match
            success = (
                loaded_settings.monitor == test_settings["image_series"]["monitor"]
                and loaded_settings.quality == test_settings["image_series"]["quality"]
                and loaded_settings.format == test_settings["image_series"]["format"]
                and loaded_settings.compression_enabled
                == test_settings["image_series"]["compression_enabled"]
                and loaded_settings.grayscale
                == test_settings["image_series"]["grayscale"]
                and loaded_settings.channel == test_settings["image_series"]["channel"]
            )

            if success:
                self.log("✅ ТЕСТ 1 ПРОЙДЕН: Настройки загружаются корректно")
            else:
                self.log("❌ ТЕСТ 1 НЕ ПРОЙДЕН: Настройки загружаются некорректно")

        except Exception as e:
            self.log(f"❌ ОШИБКА в тесте 1: {e}")

    def test_compression_settings(self):
        """Tests passing compression_enabled into CaptureSettings."""
        self.log("\n=== ТЕСТ 2: Передача compression_enabled ===")

        try:
            frame_manager = FrameManager()
            stats_manager = StatisticsManager()
            capture_settings = CaptureSettings()
            self.recording_controller = RecordingController(
                frame_manager, stats_manager, capture_settings
            )

            # Create test settings with compression enabled
            settings_file = get_runtime_file("screen_selector", "capture", "advanced_settings.json")
            test_settings = {
                "image_series": {
                    "monitor": 0,
                    "compression_enabled": True,
                    "format": "png",
                    "quality": 90,
                    "grayscale": False,
                    "channel": "Нет",
                }
            }

            with open(settings_file, "w", encoding="utf-8") as f:
                json.dump(test_settings, f, indent=2, ensure_ascii=False)

            # Update the settings in the controller
            self.recording_controller.update_simple_processor_settings()

            # Get the processor settings
            if (
                hasattr(self.recording_controller, "simple_processor")
                and self.recording_controller.simple_processor
            ):
                processor_settings = self.recording_controller.simple_processor.settings

                self.log(f"Настройки процессора:")
                self.log(
                    f"  Формат: {getattr(processor_settings, 'format', 'НЕ НАЙДЕНО')}"
                )
                self.log(
                    f"  Качество: {getattr(processor_settings, 'quality', 'НЕ НАЙДЕНО')}"
                )
                self.log(
                    f"  Сжатие включено: {getattr(processor_settings, 'compression_enabled', 'НЕ НАЙДЕНО')}"
                )

                # Check that compression_enabled is present
                if hasattr(processor_settings, "compression_enabled"):
                    if (
                        processor_settings.compression_enabled
                        == test_settings["image_series"]["compression_enabled"]
                    ):
                        self.log(
                            "✅ ТЕСТ 2 ПРОЙДЕН: compression_enabled передается корректно"
                        )
                    else:
                        self.log(
                            f"❌ ТЕСТ 2 НЕ ПРОЙДЕН: compression_enabled = {processor_settings.compression_enabled}, ожидалось {test_settings['image_series']['compression_enabled']}"
                        )
                else:
                    self.log(
                        "❌ ТЕСТ 2 НЕ ПРОЙДЕН: поле compression_enabled отсутствует в CaptureSettings"
                    )
            else:
                self.log("❌ ТЕСТ 2 НЕ ПРОЙДЕН: процессор не создан")

        except Exception as e:
            self.log(f"❌ ОШИБКА в тесте 2: {e}")

    def test_settings_reset(self):
        """Tests the settings reset after reopening the window."""
        self.log("\n=== ТЕСТ 3: Сброс настроек ===")

        try:
            # Create the first settings window with changed settings
            window1 = AdvancedSettingsWindow()
            original_settings = window1.current_settings

            # Change the settings
            modified_settings = ImageSeriesSettings(
                monitor=0,
                compression_enabled=False,
                format="jpeg",
                quality=95,
                grayscale=True,
                channel="Красный (R)",
            )

            window1.current_settings = modified_settings
            window1._save_settings()

            self.log("Настройки изменены и сохранены в первом окне")
            self.log(f"  Монитор: {modified_settings.monitor}")
            self.log(f"  Формат: {modified_settings.format}")
            self.log(f"  Сжатие: {modified_settings.compression_enabled}")
            self.log(f"  Оттенки серого: {modified_settings.grayscale}")

            # Close the first window
            window1.close()
            del window1

            # Create the second settings window
            window2 = AdvancedSettingsWindow()
            loaded_settings = window2.current_settings

            self.log("\nНастройки загружены во втором окне:")
            self.log(f"  Монитор: {loaded_settings.monitor}")
            self.log(f"  Формат: {loaded_settings.format}")
            self.log(f"  Сжатие: {loaded_settings.compression_enabled}")
            self.log(f"  Оттенки серого: {loaded_settings.grayscale}")

            # Check that the settings were preserved
            settings_match = (
                loaded_settings.monitor == modified_settings.monitor
                and loaded_settings.format == modified_settings.format
                and loaded_settings.compression_enabled
                == modified_settings.compression_enabled
                and loaded_settings.grayscale == modified_settings.grayscale
                and loaded_settings.channel == modified_settings.channel
            )

            if settings_match:
                self.log("✅ ТЕСТ 3 ПРОЙДЕН: Настройки сохраняются между сессиями")
            else:
                self.log("❌ ТЕСТ 3 НЕ ПРОЙДЕН: Настройки сбрасываются")

            window2.close()

        except Exception as e:
            self.log(f"❌ ОШИБКА в тесте 3: {e}")

    def run_all_tests(self):
        """Runs all tests in sequence."""
        self.output.clear()
        self.log("Запуск всех тестов...")

        self.test_settings_sync()
        QTimer.singleShot(1000, self.test_compression_settings)
        QTimer.singleShot(2000, self.test_settings_reset)
        QTimer.singleShot(3000, lambda: self.log("\n=== ВСЕ ТЕСТЫ ЗАВЕРШЕНЫ ==="))


def main():
    app = QApplication(sys.argv)

    test_window = FinalSettingsTest()
    test_window.show()

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()

