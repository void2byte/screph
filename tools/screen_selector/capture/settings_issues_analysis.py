#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Analysis of problems with compression settings and settings reset."""

import sys
import json
from pathlib import Path

from utils.app_paths import get_runtime_file

project_root = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(project_root))

from screen_selector.capture.settings.fast_capture_settings import (
    ImageSeriesSettings,
)
from screen_selector.capture.modes.simple.simple_capture_processor import (
    CaptureSettings,
)


def analyze_compression_settings():
    """Analyzes compression settings."""
    print("=== Analysis of compression settings ===")

    # Create default settings
    default_image_settings = ImageSeriesSettings()
    print(f"\nDefault ImageSeriesSettings settings:")
    for key, value in default_image_settings.__dict__.items():
        print(f"  - {key}: {value}")

    # Create CaptureSettings settings
    default_capture_settings = CaptureSettings()
    print(f"\nDefault CaptureSettings settings:")
    for key, value in default_capture_settings.__dict__.items():
        print(f"  - {key}: {value}")

    # Check that the fields match
    print("\n=== Analysis of field correspondence ===")
    image_fields = set(default_image_settings.__dict__.keys())
    capture_fields = set(default_capture_settings.__dict__.keys())

    common_fields = image_fields.intersection(capture_fields)
    image_only = image_fields - capture_fields
    capture_only = capture_fields - image_fields

    print(f"Common fields: {common_fields}")
    print(f"Only in ImageSeriesSettings: {image_only}")
    print(f"Only in CaptureSettings: {capture_only}")

    # Check for problems with passing the compression settings
    print("\n=== Problems with passing compression settings ===")
    if "compression_enabled" in image_only:
        print("❌ PROBLEM: compression_enabled exists only in ImageSeriesSettings")
        print("   This field is not passed into CaptureSettings for SimpleCaptureProcessor")

    if (
        "compression_level" in capture_fields
        and "compression_enabled" not in capture_fields
    ):
        print(
            "❌ PROBLEM: compression_level is in CaptureSettings, but compression_enabled is missing"
        )
        print("   SimpleCaptureProcessor does not know whether compression is enabled")

    # Analyze how the settings should be passed
    print("\n=== Recommendations for fixing ===")
    if "compression_enabled" in image_only:
        print("✅ SOLUTION: Add the compression_enabled field to CaptureSettings")
        print(
            "   Or use the logic: if compression_level > 0, compression is enabled"
        )


def analyze_settings_files():
    """Analyzes settings files."""
    print("\n=== Analysis of settings files ===")

    settings_file = get_runtime_file("screen_selector", "capture", "advanced_settings.json")
    print(f"Path to the settings file: {settings_file}")

    if settings_file.exists():
        print("✅ Settings file exists")
        try:
            with open(settings_file, "r", encoding="utf-8") as f:
                settings_data = json.load(f)
            print(f"Settings file contents:")
            print(json.dumps(settings_data, indent=2, ensure_ascii=False))

            # Check the structure of the settings
            if "image_series" in settings_data:
                image_settings = settings_data["image_series"]
                print(f"\nImage series settings:")
                for key, value in image_settings.items():
                    print(f"  - {key}: {value}")

                # Check the compression settings
                if "compression_enabled" in image_settings:
                    print(
                        f"\n✅ compression_enabled found: {image_settings['compression_enabled']}"
                    )
                else:
                    print(
                        f"\n❌ compression_enabled is missing from the saved settings"
                    )

                if "compression_level" in image_settings:
                    print(
                        f"✅ compression_level found: {image_settings['compression_level']}"
                    )
                else:
                    print(f"❌ compression_level is missing from the saved settings")
            else:
                print("❌ Section 'image_series' is missing from the settings")

        except Exception as e:
            print(f"❌ Error reading the settings file: {e}")
    else:
        print("❌ Settings file does not exist")
        print("   This may be the reason for the settings reset")


def test_settings_serialization():
    """Tests settings serialization."""
    print("\n=== Settings serialization test ===")

    # Create settings with compression enabled
    image_settings = ImageSeriesSettings(
        compression_enabled=True, compression_level=5, format="PNG", quality=80
    )

    print(f"Source settings:")
    for key, value in image_settings.__dict__.items():
        print(f"  - {key}: {value}")

    # Test serialization
    try:
        # Convert to a dictionary (as is done in settings_window.py)
        settings_dict = {"image_series": image_settings.__dict__}

        # Serialize to JSON
        json_str = json.dumps(settings_dict, indent=2, ensure_ascii=False)
        print(f"\nSerialized settings:")
        print(json_str)

        # Deserialize back
        loaded_dict = json.loads(json_str)
        loaded_image_settings = ImageSeriesSettings(**loaded_dict["image_series"])

        print(f"\nRestored settings:")
        for key, value in loaded_image_settings.__dict__.items():
            print(f"  - {key}: {value}")

        # Check that all fields were preserved
        original_fields = set(image_settings.__dict__.keys())
        loaded_fields = set(loaded_image_settings.__dict__.keys())

        if original_fields == loaded_fields:
            print("\n✅ All fields saved and restored successfully")
        else:
            missing_fields = original_fields - loaded_fields
            extra_fields = loaded_fields - original_fields
            print(f"\n❌ Serialization problems:")
            if missing_fields:
                print(f"   Lost fields: {missing_fields}")
            if extra_fields:
                print(f"   Extra fields: {extra_fields}")

    except Exception as e:
        print(f"❌ Error during serialization: {e}")


def main():
    """Main analysis function."""
    print("🔍 Analysis of problems with compression settings and settings reset")
    print("=" * 60)

    try:
        analyze_compression_settings()
        analyze_settings_files()
        test_settings_serialization()

        print("\n" + "=" * 60)
        print("✅ Analysis completed")

    except Exception as e:
        print(f"❌ Critical error: {e}")
        import traceback

        traceback.print_exc()


if __name__ == "__main__":
    main()

