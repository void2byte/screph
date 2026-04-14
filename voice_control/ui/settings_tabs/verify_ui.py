import sys
import os
import logging

# Add project root to path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "../../..")))

from PySide6.QtWidgets import QApplication
from voice_control.ui.settings_tabs.yandex_settings_tab import YandexSettingsTab
from voice_control.ui.settings_tabs.google_settings_tab import GoogleSettingsTab
from voice_control.ui.settings_tabs.vosk_settings_tab import VoskSettingsTab

logging.basicConfig(level=logging.DEBUG)


def test_ui():
    print("Initializing QApplication...")
    app = QApplication(sys.argv)
    app.setStyleSheet(
        "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
        "QComboBox { min-width: 0px; qproperty-sizeAdjustPolicy: AdjustToContents; qproperty-minimumContentsLength: 0; }"
    )

    print("Initializing YandexSettingsTab...")
    try:
        window = YandexSettingsTab()
        window.show()
        print("YandexSettingsTab initialized successfully.")

        # Check if groups are present
        if hasattr(window, "auth_group"):
            print("  Auth group present.")
        else:
            print("  ERROR: Auth group missing.")

        if hasattr(window, "general_group"):
            print("  General group present.")
        else:
            print("  ERROR: General group missing.")

        if hasattr(window, "streaming_group"):
            print("  Streaming group present.")
        else:
            print("  ERROR: Streaming group missing.")

        # Check tooltips (sample)
        if (
            window.yandex_api_key_edit.echoMode()
            == window.yandex_api_key_edit.EchoMode.Password
        ):
            print("  API Key echo mode is Password.")
        else:
            print("  ERROR: API Key echo mode is NOT Password.")

        print("Initializing GoogleSettingsTab...")
        google = GoogleSettingsTab()
        google.show()
        print("GoogleSettingsTab initialized successfully.")
        if hasattr(google, "google_settings_group"):
            print("  Google group present.")
        else:
            print("  ERROR: Google group missing.")
        if hasattr(google, "google_api_key_edit"):
            print("  Google API key field present.")
        else:
            print("  ERROR: Google API key field missing.")

        print("Initializing VoskSettingsTab...")
        vosk = VoskSettingsTab()
        vosk.show()
        print("VoskSettingsTab initialized successfully.")
        if hasattr(vosk, "vosk_settings_group"):
            print("  Vosk group present.")
        else:
            print("  ERROR: Vosk group missing.")
        if hasattr(vosk, "vosk_model_selection_combo"):
            print("  Vosk model selection present.")
        else:
            print("  ERROR: Vosk model selection missing.")

    except Exception as e:
        print(f"ERROR initializing YandexSettingsTab: {e}")
        import traceback

        traceback.print_exc()
        sys.exit(1)

    print("Test finished successfully.")
    # We don't run app.exec() to avoid blocking, just testing init
    sys.exit(0)


if __name__ == "__main__":
    test_ui()
