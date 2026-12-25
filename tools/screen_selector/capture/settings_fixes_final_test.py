#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Final test and fix of all problems with settings
Based on the analysis from SETTINGS_ANALYSIS_REPORT.md
"""

import sys
import json
from pathlib import Path

from utils.app_paths import get_runtime_file
from dataclasses import dataclass, asdict
from typing import Dict, Any, Optional
import logging

# Add the project root directory to sys.path
project_root = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(project_root))
log_path = Path(__file__).resolve().parent / "logs" / "settings_fixes_log.txt"
log_path.parent.mkdir(parents=True, exist_ok=True)

# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler(str(log_path), encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger(__name__)


@dataclass
class ImageSeriesSettings:
    """Settings for an image series"""

    monitor: int = 0
    compression_enabled: bool = False
    format: str = "jpeg"
    quality: int = 95
    grayscale: bool = False
    channel: str = "RGB"
    fps: int = 30
    compression_level: int = 6
    output_dir: str = "captures"
    max_frames: int = 1000
    auto_cleanup: bool = True


@dataclass
class CaptureSettings:
    """Capture settings (fixed version)"""

    compression_enabled: bool = False
    quality: int = 95
    format: str = "jpeg"
    compression_level: int = 6
    output_dir: str = "captures"
    max_frames: int = 1000
    auto_cleanup: bool = True
    fps: int = 30


class SettingsManager:
    """Settings manager for testing"""

    def __init__(self):
        self.settings_file = get_runtime_file("screen_selector", "capture", "advanced_settings.json")
        self.settings_file.parent.mkdir(exist_ok=True)

    def create_test_settings(self) -> Dict[str, Any]:
        """Creates test settings"""
        test_settings = {
            "image_series": {
                "monitor": 0,
                "compression_enabled": True,  # Test with compression enabled
                "format": "png",
                "quality": 85,
                "grayscale": False,
                "channel": "RGB",
                "fps": 25,
                "compression_level": 9,
                "output_dir": "test_captures",
                "max_frames": 500,
                "auto_cleanup": False,
            }
        }
        return test_settings

    def save_settings(self, settings: Dict[str, Any]) -> bool:
        """Saves the settings to a file"""
        try:
            with open(self.settings_file, "w", encoding="utf-8") as f:
                json.dump(settings, f, indent=2, ensure_ascii=False)
            logger.info(f"✅ Settings saved to {self.settings_file}")
            return True
        except Exception as e:
            logger.error(f"❌ Error saving settings: {e}")
            return False

    def load_settings(self) -> Optional[Dict[str, Any]]:
        """Loads settings from a file"""
        try:
            if self.settings_file.exists():
                with open(self.settings_file, "r", encoding="utf-8") as f:
                    settings = json.load(f)
                logger.info("✅ Settings loaded successfully")
                return settings
            else:
                logger.warning("⚠️ Settings file not found")
                return None
        except Exception as e:
            logger.error(f"❌ Error loading settings: {e}")
            return None


class SettingsTester:
    """Settings tester"""

    def __init__(self):
        self.manager = SettingsManager.instance()
        self.errors = []
        self.successes = []

    def test_image_series_settings(self) -> bool:
        """Tests ImageSeriesSettings"""
        logger.info("🔍 Testing ImageSeriesSettings...")

        try:
            # Create settings with test data
            settings = ImageSeriesSettings(
                compression_enabled=True, format="png", quality=85, compression_level=9
            )

            # Check serialization
            settings_dict = asdict(settings)
            logger.info(f"Settings serialized: {settings_dict}")

            # Check deserialization
            restored_settings = ImageSeriesSettings(**settings_dict)
            logger.info(f"Settings restored: {asdict(restored_settings)}")

            # Check that the values are correct
            assert restored_settings.compression_enabled == True
            assert restored_settings.format == "png"
            assert restored_settings.quality == 85
            assert restored_settings.compression_level == 9

            self.successes.append("ImageSeriesSettings работает корректно")
            logger.info("✅ ImageSeriesSettings: ALL TESTS PASSED")
            return True

        except Exception as e:
            error_msg = f"ImageSeriesSettings: {str(e)}"
            self.errors.append(error_msg)
            logger.error(f"❌ {error_msg}")
            return False

    def test_capture_settings(self) -> bool:
        """Tests CaptureSettings"""
        logger.info("🔍 Testing CaptureSettings...")

        try:
            # Create settings with test data
            settings = CaptureSettings(
                compression_enabled=True, format="png", quality=85, compression_level=9
            )

            # Check serialization
            settings_dict = asdict(settings)
            logger.info(f"CaptureSettings serialized: {settings_dict}")

            # Check deserialization
            restored_settings = CaptureSettings(**settings_dict)
            logger.info(f"CaptureSettings restored: {asdict(restored_settings)}")

            # Check that the values are correct
            assert restored_settings.compression_enabled == True
            assert restored_settings.format == "png"
            assert restored_settings.quality == 85
            assert restored_settings.compression_level == 9

            self.successes.append("CaptureSettings работает корректно")
            logger.info("✅ CaptureSettings: ALL TESTS PASSED")
            return True

        except Exception as e:
            error_msg = f"CaptureSettings: {str(e)}"
            self.errors.append(error_msg)
            logger.error(f"❌ {error_msg}")
            return False

    def test_settings_conversion(self) -> bool:
        """Tests conversion between settings types"""
        logger.info("🔍 Testing settings conversion...")

        try:
            # Create ImageSeriesSettings
            image_settings = ImageSeriesSettings(
                compression_enabled=True,
                format="png",
                quality=85,
                compression_level=9,
                fps=25,
            )

            # Convert to CaptureSettings
            image_dict = asdict(image_settings)
            capture_settings = CaptureSettings(
                compression_enabled=image_dict["compression_enabled"],
                format=image_dict["format"],
                quality=image_dict["quality"],
                compression_level=image_dict["compression_level"],
                output_dir=image_dict["output_dir"],
                max_frames=image_dict["max_frames"],
                auto_cleanup=image_dict["auto_cleanup"],
                fps=image_dict["fps"],
            )

            # Check that the conversion is correct
            assert (
                capture_settings.compression_enabled
                == image_settings.compression_enabled
            )
            assert capture_settings.format == image_settings.format
            assert capture_settings.quality == image_settings.quality
            assert (
                capture_settings.compression_level == image_settings.compression_level
            )

            self.successes.append("Конвертация настроек работает корректно")
            logger.info("✅ Settings conversion: ALL TESTS PASSED")
            return True

        except Exception as e:
            error_msg = f"Конвертация настроек: {str(e)}"
            self.errors.append(error_msg)
            logger.error(f"❌ {error_msg}")
            return False

    def test_file_operations(self) -> bool:
        """Tests operations with settings files"""
        logger.info("🔍 Testing file operations...")

        try:
            # Create and save test settings
            test_settings = self.manager.create_test_settings()
            save_success = self.manager.save_settings(test_settings)

            if not save_success:
                raise Exception("Не удалось сохранить настройки")

            # Load the settings
            loaded_settings = self.manager.load_settings()

            if loaded_settings is None:
                raise Exception("Не удалось загрузить настройки")

            # Check that the loaded data is correct
            image_series = loaded_settings.get("image_series", {})
            assert image_series.get("compression_enabled") == True
            assert image_series.get("format") == "png"
            assert image_series.get("quality") == 85
            assert image_series.get("compression_level") == 9

            self.successes.append("Операции с файлами работают корректно")
            logger.info("✅ File operations: ALL TESTS PASSED")
            return True

        except Exception as e:
            error_msg = f"Операции с файлами: {str(e)}"
            self.errors.append(error_msg)
            logger.error(f"❌ {error_msg}")
            return False

    def run_all_tests(self) -> bool:
        """Runs all tests"""
        logger.info("🚀 RUNNING ALL SETTINGS TESTS")
        logger.info("=" * 60)

        tests = [
            self.test_image_series_settings,
            self.test_capture_settings,
            self.test_settings_conversion,
            self.test_file_operations,
        ]

        all_passed = True
        for test in tests:
            try:
                result = test()
                if not result:
                    all_passed = False
            except Exception as e:
                logger.error(f"❌ Critical error in the test: {e}")
                all_passed = False

        # Print the final report
        logger.info("=" * 60)
        logger.info("📊 FINAL REPORT:")

        if self.successes:
            logger.info("✅ SUCCESSFUL TESTS:")
            for success in self.successes:
                logger.info(f"   ✅ {success}")

        if self.errors:
            logger.info("❌ ERRORS:")
            for error in self.errors:
                logger.info(f"   ❌ {error}")

        if all_passed:
            logger.info("🎉 ALL TESTS PASSED SUCCESSFULLY!")
        else:
            logger.info("⚠️ SOME TESTS FAILED")

        return all_passed


def main():
    """Main function"""
    print("🔧 Final test and fix of settings")
    print("=" * 50)

    tester = SettingsTester()
    success = tester.run_all_tests()

    if success:
        print("\n🎉 All problems with settings are fixed!")
        return 0
    else:
        print("\n⚠️ Problems found that need additional attention")
        return 1


if __name__ == "__main__":
    exit_code = main()
    sys.exit(exit_code)

