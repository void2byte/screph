#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Simplified test for checking the fixed settings functionality.
Checks:
1. Synchronization of settings between the settings window and the file
2. Settings reset after reopening the window
3. Correct handling of compression_enabled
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
from screen_selector.capture.modes.simple.simple_capture_processor import (
    CaptureSettings,
)


class SimpleSettingsTest(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(self.tr("Упрощенный тест настроек"))
        self.setGeometry(100, 100, 800, 600)

        # Create the UI
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QVBoxLayout(central_widget)

        # Title
        title = QLabel(self.tr("Тест исправленной функциональности настроек"))
        layout.addWidget(title)

        # Test buttons
        self.test_file_sync_btn = QPushButton(self.tr("1. Тест синхронизации с файлом"))
        self.test_file_sync_btn.clicked.connect(self.test_file_sync)
        layout.addWidget(self.test_file_sync_btn)

        self.test_compression_btn = QPushButton(
            self.tr("2. Тест поля compression_enabled")
        )
        self.test_compression_btn.clicked.connect(self.test_compression_field)
        layout.addWidget(self.test_compression_btn)

        self.test_persistence_btn = QPushButton(self.tr("3. Тест сохранения настроек"))
        self.test_persistence_btn.clicked.connect(self.test_settings_persistence)
        layout.addWidget(self.test_persistence_btn)

        self.test_all_btn = QPushButton(self.tr("Запустить все тесты"))
        self.test_all_btn.clicked.connect(self.run_all_tests)
        layout.addWidget(self.test_all_btn)

        # Output area
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output)

    def log(self, message):
        """Adds a message to the log."""
        self.output.append(f"[{self.get_timestamp()}] {message}")

    def get_timestamp(self):
        """Returns the current time."""
        from datetime import datetime

        return datetime.now().strftime("%H:%M:%S")

    def test_file_sync(self):
        """Tests synchronization of settings with the file."""
        self.log("=== ТЕСТ 1: Синхронизация с файлом ===")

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

            # Save the settings to a file
            settings_file.parent.mkdir(parents=True, exist_ok=True)
            with open(settings_file, "w", encoding="utf-8") as f:
                json.dump(test_settings, f, indent=2, ensure_ascii=False)
            self.log("Тестовые настройки записаны в файл")

            # Create the settings window and check loading
            settings_window = AdvancedSettingsWindow()
            loaded_settings = settings_window.get_current_settings("image_series")

            self.log(f"Загруженные настройки из окна:")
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
                self.log("✅ ТЕСТ 1 ПРОЙДЕН: Настройки загружаются из файла корректно")
            else:
                self.log("❌ ТЕСТ 1 НЕ ПРОЙДЕН: Настройки загружаются некорректно")

            settings_window.close()

        except Exception as e:
            self.log(f"❌ ОШИБКА в тесте 1: {e}")

    def test_compression_field(self):
        """Tests that the compression_enabled field is present in CaptureSettings."""
        self.log("\n=== ТЕСТ 2: Поле compression_enabled ===")

        try:
            # Create a CaptureSettings object
            capture_settings = CaptureSettings()

            # Check that the compression_enabled field is present
            if hasattr(capture_settings, "compression_enabled"):
                self.log(
                    f"✅ Поле compression_enabled найдено: {capture_settings.compression_enabled}"
                )

                # Check that changing is possible
                capture_settings.compression_enabled = False
                self.log(
                    f"✅ Поле можно изменить: {capture_settings.compression_enabled}"
                )

                capture_settings.compression_enabled = True
                self.log(
                    f"✅ Поле работает корректно: {capture_settings.compression_enabled}"
                )

                self.log(
                    "✅ ТЕСТ 2 ПРОЙДЕН: Поле compression_enabled работает корректно"
                )
            else:
                self.log(
                    "❌ ТЕСТ 2 НЕ ПРОЙДЕН: Поле compression_enabled отсутствует в CaptureSettings"
                )

        except Exception as e:
            self.log(f"❌ ОШИБКА в тесте 2: {e}")

    def test_settings_persistence(self):
        """Tests preservation of settings between sessions."""
        self.log("\n=== ТЕСТ 3: Сохранение настроек ===")

        try:
            # Create the first settings window
            window1 = AdvancedSettingsWindow()

            # Change the settings
            modified_settings = ImageSeriesSettings(
                monitor=0,
                compression_enabled=False,
                format="jpeg",
                quality=95,
                grayscale=True,
                channel="Красный (R)",
            )

            window1.current_settings["image_series"] = modified_settings
            window1._save_settings()

            self.log("Настройки изменены и сохранены в первом окне")
            self.log(f"  Монитор: {modified_settings.monitor}")
            self.log(f"  Формат: {modified_settings.format}")
            self.log(f"  Сжатие: {modified_settings.compression_enabled}")
            self.log(f"  Оттенки серого: {modified_settings.grayscale}")
            self.log(f"  Канал: {modified_settings.channel}")

            # Close the first window
            window1.close()
            del window1

            # Create the second settings window
            window2 = AdvancedSettingsWindow()
            loaded_settings = window2.get_current_settings("image_series")

            self.log("\nНастройки загружены во втором окне:")
            self.log(f"  Монитор: {loaded_settings.monitor}")
            self.log(f"  Формат: {loaded_settings.format}")
            self.log(f"  Сжатие: {loaded_settings.compression_enabled}")
            self.log(f"  Оттенки серого: {loaded_settings.grayscale}")
            self.log(f"  Канал: {loaded_settings.channel}")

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
                self.log("❌ ТЕСТ 3 НЕ ПРОЙДЕН: Настройки не сохраняются")

            window2.close()

        except Exception as e:
            self.log(f"❌ ОШИБКА в тесте 3: {e}")

    def run_all_tests(self):
        """Runs all tests in sequence."""
        self.output.clear()
        self.log("Запуск всех тестов...")

        self.test_file_sync()
        QTimer.singleShot(1000, self.test_compression_field)
        QTimer.singleShot(2000, self.test_settings_persistence)
        QTimer.singleShot(3000, lambda: self.log("\n=== ВСЕ ТЕСТЫ ЗАВЕРШЕНЫ ==="))


def main():
    app = QApplication(sys.argv)

    test_window = SimpleSettingsTest()
    test_window.show()

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()

