"""Р“СЂР°С„РёС‡РµСЃРєРёР№ РёРЅС‚РµСЂС„РµР№СЃ РґР»СЏ СЂР°СЃРїРѕР·РЅР°РІР°РЅРёСЏ СЂРµС‡Рё СЃ РёСЃРїРѕР»СЊР·РѕРІР°РЅРёРµРј РЇРЅРґРµРєСЃ SpeechKit."""

import os
import sys
import logging
from typing import Dict, Any, List, Optional, Tuple, Union

from PySide6.QtWidgets import QApplication

# Р”РѕР±Р°РІР»СЏРµРј РєРѕСЂРЅРµРІСѓСЋ РґРёСЂРµРєС‚РѕСЂРёСЋ РїСЂРѕРµРєС‚Р° РІ sys.path, РµСЃР»Рё РѕРЅР° РµС‰Рµ РЅРµ РґРѕР±Р°РІР»РµРЅР°
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(os.path.dirname(os.path.dirname(current_dir)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

# РќР°СЃС‚СЂРѕР№РєР° Р»РѕРіРёСЂРѕРІР°РЅРёСЏ
logger = logging.getLogger(__name__)


# Р—Р°РїСѓСЃРє РїСЂРёР»РѕР¶РµРЅРёСЏ
def main():
    """РћСЃРЅРѕРІРЅР°СЏ С„СѓРЅРєС†РёСЏ РґР»СЏ Р·Р°РїСѓСЃРєР° РїСЂРёР»РѕР¶РµРЅРёСЏ."""
    # РќР°СЃС‚СЂРѕР№РєР° Р»РѕРіРёСЂРѕРІР°РЅРёСЏ С‡РµСЂРµР· РіР»РѕР±Р°Р»СЊРЅСѓСЋ РєРѕРЅС„РёРіСѓСЂР°С†РёСЋ
    if not logging.getLogger().hasHandlers():
        try:
            from logging_config import ensure_logging_configured

            ensure_logging_configured(log_level=logging.INFO)
            logger.info("Использована глобальная конфигурация логирования")
        except ImportError:
            logging.basicConfig(level=logging.INFO)
            logger.warning(
                "Глобальная конфигурация логирования недоступна, используется базовая настройка"
            )

    # РџСЂРѕРІРµСЂСЏРµРј, СЃСѓС‰РµСЃС‚РІСѓРµС‚ Р»Рё СѓР¶Рµ СЌРєР·РµРјРїР»СЏСЂ QApplication
    app = QApplication.instance()
    standalone_mode = app is None

    # РЎРѕР·РґР°РµРј РїСЂРёР»РѕР¶РµРЅРёРµ Qt, С‚РѕР»СЊРєРѕ РµСЃР»Рё РµРіРѕ РµС‰Рµ РЅРµС‚
    if app is None:
        try:
            from gui.theme import configure_platform_darkmode

            configure_platform_darkmode()
        except Exception:
            pass
        app = QApplication(sys.argv)
    try:
        from gui.theme import apply_global_theme

        apply_global_theme(app)
    except Exception:
        pass

    from voice_control.ui.main_window import SpeechRecognitionWindow

    # РЎРѕР·РґР°РµРј Рё РїРѕРєР°Р·С‹РІР°РµРј РѕРєРЅРѕ
    window = SpeechRecognitionWindow()
    window.show()

    # Р—Р°РїСѓСЃРєР°РµРј С†РёРєР» РѕР±СЂР°Р±РѕС‚РєРё СЃРѕР±С‹С‚РёР№ С‚РѕР»СЊРєРѕ РµСЃР»Рё РјС‹ РІ standalone СЂРµР¶РёРјРµ
    if standalone_mode:
        sys.exit(app.exec())
    else:
        # Р•СЃР»Рё Р·Р°РїСѓС‰РµРЅС‹ РёР· РґСЂСѓРіРѕРіРѕ РїСЂРёР»РѕР¶РµРЅРёСЏ, РїСЂРѕСЃС‚Рѕ РІРѕР·РІСЂР°С‰Р°РµРј РѕРєРЅРѕ
        return window


def run_speech_recognition_app(settings_manager=None):
    """Р¤СѓРЅРєС†РёСЏ РґР»СЏ Р·Р°РїСѓСЃРєР° РїСЂРёР»РѕР¶РµРЅРёСЏ СЂР°СЃРїРѕР·РЅР°РІР°РЅРёСЏ СЂРµС‡Рё РёР· РґСЂСѓРіРёС… РјРѕРґСѓР»РµР№."""
    app = QApplication.instance()
    if not app:
        try:
            from gui.theme import configure_platform_darkmode

            configure_platform_darkmode()
        except Exception:
            pass
        app = QApplication(sys.argv)
    try:
        from gui.theme import apply_global_theme

        apply_global_theme(app)
    except Exception:
        pass
    from voice_control.ui.main_window import SpeechRecognitionWindow

    window = SpeechRecognitionWindow(settings_manager=settings_manager)
    window.show()
    return window


if __name__ == "__main__":
    main()
