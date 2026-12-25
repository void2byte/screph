#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Final analysis of problems with settings.
This script analyzes the problems without using PyQt5.
"""

import sys
import json
from pathlib import Path

from utils.app_paths import get_runtime_file

project_root = Path(__file__).resolve().parents[3]
capture_root = project_root / 'screen_selector' / 'window_capturer'
sys.path.insert(0, str(project_root))


def analyze_settings_file():
    """Analyzes the settings file."""
    print("🔍 SETTINGS FILE ANALYSIS")
    print("=" * 40)

    settings_file = get_runtime_file("screen_selector", "capture", "advanced_settings.json")

    if settings_file.exists():
        try:
            with open(settings_file, "r", encoding="utf-8") as f:
                settings = json.load(f)

            print(f"✅ Settings file found: {settings_file}")
            print(
                f"📋 Contents: {json.dumps(settings, indent=2, ensure_ascii=False)}"
            )

            # Check the structure
            if "image_series" in settings:
                image_series = settings["image_series"]
                print("\n📋 image_series settings:")
                for key, value in image_series.items():
                    print(f"   {key}: {value} ({type(value).__name__})")

                # Check the key fields
                required_fields = ["compression_enabled", "quality", "format"]
                missing_fields = []
                for field in required_fields:
                    if field not in image_series:
                        missing_fields.append(field)

                if missing_fields:
                    print(f"❌ Missing fields: {missing_fields}")
                else:
                    print("✅ All key fields are present")
            else:
                print("❌ Section 'image_series' not found")

        except Exception as e:
            print(f"❌ Error reading the file: {e}")
    else:
        print(f"❌ Settings file not found: {settings_file}")


def analyze_dataclass_structure():
    """Analyzes the structure of the settings dataclass."""
    print("\n🔍 DATACLASS STRUCTURE ANALYSIS")
    print("=" * 40)

    try:
        # Import without PyQt5
        sys.path.insert(0, str(capture_root / "advanced_settings"))

        # Create a mock for PyQt5
        import types

        mock_pyqt5 = types.ModuleType("PyQt5")
        mock_widgets = types.ModuleType("PyQt5.QtWidgets")
        mock_core = types.ModuleType("PyQt5.QtCore")

        # Add the base classes
        class MockQWidget:
            def __init__(self, *args, **kwargs):
                pass

        class MockQObject:
            def __init__(self, *args, **kwargs):
                pass

        class MockpyqtSignal:
            def __init__(self, *args, **kwargs):
                pass

            def connect(self, *args, **kwargs):
                pass

            def emit(self, *args, **kwargs):
                pass

        mock_widgets.QWidget = MockQWidget
        mock_widgets.QVBoxLayout = MockQWidget
        mock_widgets.QHBoxLayout = MockQWidget
        mock_widgets.QLabel = MockQWidget
        mock_widgets.QComboBox = MockQWidget
        mock_widgets.QCheckBox = MockQWidget
        mock_widgets.QSpinBox = MockQWidget
        mock_widgets.QSlider = MockQWidget

        mock_core.QObject = MockQObject
        mock_core.pyqtSignal = MockpyqtSignal
        mock_core.Qt = types.ModuleType("Qt")
        mock_core.Qt.Horizontal = 1

        mock_pyqt5.QtWidgets = mock_widgets
        mock_pyqt5.QtCore = mock_core

        sys.modules["PyQt5"] = mock_pyqt5
        sys.modules["PyQt5.QtWidgets"] = mock_widgets
        sys.modules["PyQt5.QtCore"] = mock_core

        # Now import the settings
        from fast_capture_settings import ImageSeriesSettings

        # Create an object with default settings
        default_settings = ImageSeriesSettings()

        print("✅ ImageSeriesSettings imported successfully")
        print(f"📋 Default settings:")
        print(f"   monitor: {default_settings.monitor}")
        print(f"   compression_enabled: {default_settings.compression_enabled}")
        print(f"   format: {default_settings.format}")
        print(f"   quality: {default_settings.quality}")
        print(f"   grayscale: {default_settings.grayscale}")
        print(f"   channel: {default_settings.channel}")

        # Test creation from a dictionary
        test_dict = {
            "monitor": 1,
            "compression_enabled": True,
            "format": "png",
            "quality": 85,
            "grayscale": False,
            "channel": "Зеленый (G)",
        }

        test_settings = ImageSeriesSettings(**test_dict)
        print(f"\n✅ Creation from a dictionary works")
        print(f"📋 Test settings:")
        print(f"   monitor: {test_settings.monitor}")
        print(f"   compression_enabled: {test_settings.compression_enabled}")
        print(f"   format: {test_settings.format}")
        print(f"   quality: {test_settings.quality}")
        print(f"   grayscale: {test_settings.grayscale}")
        print(f"   channel: {test_settings.channel}")

        # Test serialization
        settings_dict = test_settings.__dict__
        print(f"\n✅ Serialization to a dictionary works")
        print(f"📋 Dictionary: {settings_dict}")

        return True

    except Exception as e:
        print(f"❌ Error analyzing the dataclass: {e}")
        import traceback

        traceback.print_exc()
        return False


def analyze_capture_settings():
    """Analyzes the capture settings."""
    print("\n🔍 CAPTURE SETTINGS ANALYSIS")
    print("=" * 40)

    try:
        # Import CaptureSettings
        sys.path.insert(0, str(capture_root / "simple_capture"))
        from simple_capture_processor import CaptureSettings

        # Create default settings
        default_settings = CaptureSettings()

        print("✅ CaptureSettings imported successfully")
        print(f"📋 Default settings:")
        print(f"   fps: {default_settings.fps}")
        print(f"   quality: {default_settings.quality}")
        print(f"   format: {default_settings.format}")
        print(f"   compression_enabled: {default_settings.compression_enabled}")
        print(f"   output_dir: {default_settings.output_dir}")
        print(f"   max_frames: {default_settings.max_frames}")
        print(f"   auto_cleanup: {default_settings.auto_cleanup}")
        print(f"   compression_level: {default_settings.compression_level}")

        # Test changing the settings
        test_settings = CaptureSettings(
            fps=15, quality=90, format="jpeg", compression_enabled=True
        )

        print(f"\n✅ Creation with parameters works")
        print(f"📋 Test settings:")
        print(f"   fps: {test_settings.fps}")
        print(f"   quality: {test_settings.quality}")
        print(f"   format: {test_settings.format}")
        print(f"   compression_enabled: {test_settings.compression_enabled}")

        return True

    except Exception as e:
        print(f"❌ Error analyzing CaptureSettings: {e}")
        import traceback

        traceback.print_exc()
        return False


def analyze_settings_loading_logic():
    """Analyzes the settings loading logic."""
    print("\n🔍 SETTINGS LOADING LOGIC ANALYSIS")
    print("=" * 40)

    try:
        # Simulate the logic from recording_controller
        settings_file = get_runtime_file("screen_selector", "capture", "advanced_settings.json")

        if settings_file.exists():
            with open(settings_file, "r", encoding="utf-8") as f:
                config = json.load(f)

            print(f"✅ Settings file loaded")

            # Simulate creating CaptureSettings
            from simple_capture_processor import CaptureSettings

            settings = CaptureSettings()

            # Apply settings from the file
            image_series = config.get("image_series", {})
            if image_series:
                print(f"📋 Found image_series settings: {image_series}")

                # Apply each field
                original_values = {}
                updated_values = {}

                fields_to_update = [
                    ("fps", "fps"),
                    ("quality", "quality"),
                    ("format", "format"),
                    ("compression_enabled", "compression_enabled"),
                    ("compression_level", "compression_level"),
                ]

                for field_name, config_key in fields_to_update:
                    if hasattr(settings, field_name):
                        original_values[field_name] = getattr(settings, field_name)

                        if config_key in image_series:
                            new_value = image_series[config_key]
                            setattr(settings, field_name, new_value)
                            updated_values[field_name] = new_value
                            print(
                                f"   ✅ {field_name}: {original_values[field_name]} -> {new_value}"
                            )
                        else:
                            updated_values[field_name] = original_values[field_name]
                            print(
                                f"   ⚠️ {field_name}: {original_values[field_name]} (not changed)"
                            )
                    else:
                        print(f"   ❌ Field {field_name} not found in CaptureSettings")

                print(f"\n📋 Resulting settings:")
                print(f"   fps: {settings.fps}")
                print(f"   quality: {settings.quality}")
                print(f"   format: {settings.format}")
                print(f"   compression_enabled: {settings.compression_enabled}")
                print(f"   compression_level: {settings.compression_level}")

                return True
            else:
                print("❌ Section image_series not found in the configuration")
                return False
        else:
            print(f"❌ Settings file not found: {settings_file}")
            return False

    except Exception as e:
        print(f"❌ Error analyzing the loading logic: {e}")
        import traceback

        traceback.print_exc()
        return False


def create_test_settings_file():
    """Creates a test settings file."""
    print("\n🔧 CREATING A TEST SETTINGS FILE")
    print("=" * 40)

    try:
        settings_file = get_runtime_file("screen_selector", "capture", "advanced_settings.json")
        settings_file.parent.mkdir(parents=True, exist_ok=True)

        test_settings = {
            "image_series": {
                "monitor": 0,
                "compression_enabled": True,
                "format": "png",
                "quality": 90,
                "grayscale": False,
                "channel": "Красный (R)",
                "fps": 20,
                "compression_level": 6,
            }
        }

        with open(settings_file, "w", encoding="utf-8") as f:
            json.dump(test_settings, f, indent=2, ensure_ascii=False)

        print(f"✅ Test settings file created: {settings_file}")
        print(
            f"📋 Contents: {json.dumps(test_settings, indent=2, ensure_ascii=False)}"
        )

        return True

    except Exception as e:
        print(f"❌ Error creating the test file: {e}")
        return False


def main():
    """Main analysis function."""
    print("🚀 FINAL ANALYSIS OF PROBLEMS WITH SETTINGS")
    print("=" * 60)

    # Create a test settings file
    create_test_settings_file()

    # Analyze the settings file
    analyze_settings_file()

    # Analyze the dataclass structure
    dataclass_ok = analyze_dataclass_structure()

    # Analyze the capture settings
    capture_ok = analyze_capture_settings()

    # Analyze the loading logic
    loading_ok = analyze_settings_loading_logic()

    print("\n" + "=" * 60)
    print("📊 ANALYSIS RESULTS:")

    if dataclass_ok:
        print("✅ ImageSeriesSettings works correctly")
    else:
        print("❌ Problems with ImageSeriesSettings")

    if capture_ok:
        print("✅ CaptureSettings works correctly")
    else:
        print("❌ Problems with CaptureSettings")

    if loading_ok:
        print("✅ Settings loading logic works correctly")
    else:
        print("❌ Problems with the settings loading logic")

    if dataclass_ok and capture_ok and loading_ok:
        print("\n🎉 ALL COMPONENTS WORK CORRECTLY!")
        print("\n🔍 POSSIBLE CAUSES OF PROBLEMS:")
        print("1. Settings are not applied when changed in the UI")
        print("2. The settings_applied/settings_saved signals are not connected")
        print("3. The update_simple_processor_settings method is not called")
        print("4. Settings are reset when the window is closed")
    else:
        print("\n❌ PROBLEMS FOUND IN COMPONENTS")


if __name__ == "__main__":
    main()


