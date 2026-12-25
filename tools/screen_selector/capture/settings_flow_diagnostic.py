#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Diagnostics of the settings flow from the window to the capture processor."""

import sys
import json
from pathlib import Path

from utils.app_paths import get_runtime_file
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QObject, Signal

# Add the path to the modules
project_root = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(project_root))


class SettingsFlowDiagnostic(QObject):
    """Diagnostics of the settings flow."""

    def __init__(self):
        super().__init__()
        self.log_messages = []

    def log(self, message: str):
        """Logs a message."""
        print(f"[DIAGNOSTICS] {message}")
        self.log_messages.append(message)

    def check_settings_file(self):
        """Checks the settings file."""
        self.log("\n=== ПРОВЕРКА ФАЙЛА НАСТРОЕК ===")

        config_path = get_runtime_file("screen_selector", "capture", "advanced_settings.json")
        self.log(f"Путь к файлу настроек: {config_path}")

        if config_path.exists():
            self.log("✅ Файл настроек существует")
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    config = json.load(f)

                self.log(f"📄 Содержимое файла настроек:")
                self.log(json.dumps(config, indent=2, ensure_ascii=False))

                # Check the image_series settings
                image_series = config.get("image_series", {})
                if image_series:
                    self.log("\n📋 Настройки image_series:")
                    for key, value in image_series.items():
                        self.log(f"   {key}: {value}")

                    # Check the key fields
                    if "compression_enabled" in image_series:
                        self.log(
                            f"✅ compression_enabled найдено: {image_series['compression_enabled']}"
                        )
                    else:
                        self.log("❌ compression_enabled НЕ найдено")

                    if "quality" in image_series:
                        self.log(f"✅ quality найдено: {image_series['quality']}")
                    else:
                        self.log("❌ quality НЕ найдено")

                    if "format" in image_series:
                        self.log(f"✅ format найдено: {image_series['format']}")
                    else:
                        self.log("❌ format НЕ найдено")
                else:
                    self.log("❌ Секция image_series НЕ найдена")

            except Exception as e:
                self.log(f"❌ Ошибка при чтении файла настроек: {e}")
        else:
            self.log("❌ Файл настроек НЕ существует")

    def test_settings_window_loading(self):
        """Tests loading settings in the window."""
        self.log("\n=== ТЕСТ ЗАГРУЗКИ НАСТРОЕК В ОКНЕ ===")

        try:
            from screen_selector.capture.settings.settings_window import (
                AdvancedSettingsWindow,
            )

            # Create the settings window
            settings_window = AdvancedSettingsWindow()
            self.log("✅ Окно настроек создано")

            # Check the loaded settings
            current_settings = settings_window.current_settings
            self.log(f"📋 Текущие настройки в окне:")
            self.log(
                json.dumps(current_settings, indent=2, ensure_ascii=False, default=str)
            )

            # Check the image_series settings
            image_series_settings = settings_window.get_current_settings("image_series")
            if image_series_settings:
                self.log(f"\n📋 Объект ImageSeriesSettings:")
                self.log(f"   Тип: {type(image_series_settings)}")
                if hasattr(image_series_settings, "__dict__"):
                    for key, value in image_series_settings.__dict__.items():
                        self.log(f"   {key}: {value}")
                else:
                    self.log(f"   Значение: {image_series_settings}")
            else:
                self.log("❌ ImageSeriesSettings НЕ найдены")

        except Exception as e:
            self.log(f"❌ Ошибка при тестировании окна настроек: {e}")
            import traceback

            self.log(traceback.format_exc())

    def test_recording_controller_settings(self):
        """Tests creating settings in RecordingController."""
        self.log("\n=== ТЕСТ НАСТРОЕК В RECORDING CONTROLLER ===")

        try:
            from screen_selector.capture.application.recording_controller import (
                RecordingController,
            )
            from screen_selector.capture.domain.frame_manager import (
                FrameManager,
            )
            from screen_selector.capture.domain.statistics_manager import (
                StatisticsManager,
            )
            from screen_selector.capture.domain.capture_settings import (
                CaptureSettings,
            )

            # Create the dependencies
            frame_manager = FrameManager()
            stats_manager = StatisticsManager()
            capture_settings = CaptureSettings()

            # Create the recording controller
            recording_controller = RecordingController(
                frame_manager, stats_manager, capture_settings
            )
            self.log("✅ RecordingController создан")

            # Test creating settings for SimpleCaptureProcessor
            simple_settings = recording_controller._create_simple_capture_settings()
            self.log(f"\n📋 Настройки для SimpleCaptureProcessor:")
            self.log(f"   Тип: {type(simple_settings)}")
            if hasattr(simple_settings, "__dict__"):
                for key, value in simple_settings.__dict__.items():
                    self.log(f"   {key}: {value}")

            # Check the key fields
            if hasattr(simple_settings, "compression_enabled"):
                self.log(
                    f"✅ compression_enabled: {simple_settings.compression_enabled}"
                )
            else:
                self.log("❌ compression_enabled НЕ найдено")

            if hasattr(simple_settings, "quality"):
                self.log(f"✅ quality: {simple_settings.quality}")
            else:
                self.log("❌ quality НЕ найдено")

            if hasattr(simple_settings, "format"):
                self.log(f"✅ format: {simple_settings.format}")
            else:
                self.log("❌ format НЕ найдено")

        except Exception as e:
            self.log(f"❌ Ошибка при тестировании RecordingController: {e}")
            import traceback

            self.log(traceback.format_exc())

    def test_simple_capture_processor(self):
        """Tests SimpleCaptureProcessor with settings."""
        self.log("\n=== ТЕСТ SIMPLE CAPTURE PROCESSOR ===")

        try:
            from screen_selector.capture.modes.simple.simple_capture_processor import (
                SimpleCaptureProcessor,
                CaptureSettings,
            )

            # Create the settings
            settings = CaptureSettings()
            self.log(f"\n📋 Настройки по умолчанию для SimpleCaptureProcessor:")
            for key, value in settings.__dict__.items():
                self.log(f"   {key}: {value}")

            # Create the processor
            processor = SimpleCaptureProcessor(settings)
            self.log("✅ SimpleCaptureProcessor создан")

            # Check the processor settings
            self.log(f"\n📋 Настройки в процессоре:")
            for key, value in processor.settings.__dict__.items():
                self.log(f"   {key}: {value}")

        except Exception as e:
            self.log(f"❌ Ошибка при тестировании SimpleCaptureProcessor: {e}")
            import traceback

            self.log(traceback.format_exc())

    def test_settings_signal_flow(self):
        """Tests the settings signal flow."""
        self.log("\n=== ТЕСТ ПОТОКА СИГНАЛОВ НАСТРОЕК ===")

        try:
            from screen_selector.capture.settings.settings_window import (
                AdvancedSettingsWindow,
            )

            # Create the settings window
            settings_window = AdvancedSettingsWindow()

            # Connect the signal handlers
            def on_settings_applied(settings):
                self.log(f"🔄 Сигнал settings_applied получен:")
                self.log(
                    json.dumps(settings, indent=2, ensure_ascii=False, default=str)
                )

            def on_settings_saved(settings):
                self.log(f"💾 Сигнал settings_saved получен:")
                self.log(
                    json.dumps(settings, indent=2, ensure_ascii=False, default=str)
                )

            settings_window.settings_applied.connect(on_settings_applied)
            settings_window.settings_saved.connect(on_settings_saved)

            self.log("✅ Обработчики сигналов подключены")

            # Simulate applying the settings
            self.log("\n🔄 Симулируем применение настроек...")
            settings_window._apply_settings()

            # Simulate saving the settings
            self.log("\n💾 Симулируем сохранение настроек...")
            settings_window._save_settings()

        except Exception as e:
            self.log(f"❌ Ошибка при тестировании потока сигналов: {e}")
            import traceback

            self.log(traceback.format_exc())

    def run_full_diagnostic(self):
        """Runs the full diagnostics."""
        self.log("🔍 НАЧАЛО ДИАГНОСТИКИ ПОТОКА НАСТРОЕК")
        self.log("=" * 50)

        self.check_settings_file()
        self.test_settings_window_loading()
        self.test_recording_controller_settings()
        self.test_simple_capture_processor()
        self.test_settings_signal_flow()

        self.log("\n" + "=" * 50)
        self.log("🏁 ДИАГНОСТИКА ЗАВЕРШЕНА")

        # Save the log to a file
        log_file = Path(__file__).parent / "settings_diagnostic_log.txt"
        with open(log_file, "w", encoding="utf-8") as f:
            f.write("\n".join(self.log_messages))
        self.log(f"📄 Лог сохранен в: {log_file}")


def main():
    """Main function."""
    try:
        from gui.theme import configure_platform_darkmode

        configure_platform_darkmode()
    except Exception:
        pass
    app = QApplication(sys.argv)

    diagnostic = SettingsFlowDiagnostic()
    diagnostic.run_full_diagnostic()

    app.quit()


if __name__ == "__main__":
    main()

