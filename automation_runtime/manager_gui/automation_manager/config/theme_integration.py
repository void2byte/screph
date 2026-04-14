"""
Интеграция темы из основного проекта.

Если gui.theme доступен — использует его.
Иначе — применяет встроенную тёмную тему.
"""

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QPalette, QColor


def apply_theme(app: QApplication) -> str:
    """
    Применяет тему к приложению.
    
    Возвращает:
        "main" если использована тема из основного проекта
        "builtin" если использована встроенная тема
    """
    try:
        # Пытаемся импортировать тему из основного проекта
        from gui.theme import apply_global_theme, install_titlebar_auto_apply
        apply_global_theme(app)
        try:
            install_titlebar_auto_apply(app)
        except Exception:
            pass
        return "main"
    except ImportError:
        # Основной проект недоступен — используем встроенную тему
        _apply_builtin_dark_theme(app)
        return "builtin"


def get_theme_mode() -> str:
    """
    Возвращает текущий режим темы из настроек.
    
    Возвращает:
        "dark", "light" или "system"
    """
    try:
        from settings_modules.settings_manager import SettingsManager
        sm = SettingsManager.instance()
        val = sm.get_setting("ui.theme", "system")
        text = str(val).strip().lower()
        mapping = {
            "system": "system",
            "light": "light",
            "dark": "dark",
            "системная": "system",
            "светлая": "light",
            "темная": "dark",
        }
        return mapping.get(text, "system")
    except ImportError:
        return "dark"  # Fallback


def _apply_builtin_dark_theme(app: QApplication):
    """Применяет встроенную тёмную тему."""
    app.setStyle("Fusion")
    
    p = QPalette()
    p.setColor(QPalette.Window, QColor(53, 53, 53))
    p.setColor(QPalette.WindowText, QColor(255, 255, 255))
    p.setColor(QPalette.Base, QColor(35, 35, 35))
    p.setColor(QPalette.AlternateBase, QColor(53, 53, 53))
    p.setColor(QPalette.ToolTipBase, QColor(255, 255, 255))
    p.setColor(QPalette.ToolTipText, QColor(255, 255, 255))
    p.setColor(QPalette.Text, QColor(255, 255, 255))
    try:
        p.setColor(QPalette.PlaceholderText, QColor(180, 180, 180))
    except Exception:
        pass
    p.setColor(QPalette.Button, QColor(53, 53, 53))
    p.setColor(QPalette.ButtonText, QColor(255, 255, 255))
    p.setColor(QPalette.BrightText, QColor(255, 0, 0))
    p.setColor(QPalette.Link, QColor(42, 130, 218))
    p.setColor(QPalette.Highlight, QColor(42, 130, 218))
    p.setColor(QPalette.HighlightedText, QColor(0, 0, 0))
    p.setColor(QPalette.Dark, QColor(35, 35, 35))
    p.setColor(QPalette.Shadow, QColor(20, 20, 20))
    p.setColor(QPalette.Disabled, QPalette.WindowText, QColor(127, 127, 127))
    p.setColor(QPalette.Disabled, QPalette.Text, QColor(127, 127, 127))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(127, 127, 127))
    p.setColor(QPalette.Disabled, QPalette.Highlight, QColor(80, 80, 80))
    p.setColor(QPalette.Disabled, QPalette.HighlightedText, QColor(127, 127, 127))
    
    app.setPalette(p)
    
    # Стили
    stylesheet = (
        "QSpinBox, QDoubleSpinBox { max-width: 120px; }\n"
        "QComboBox { min-width: 0px; }\n"
        "QMenuBar { background-color: #353535; color: #ffffff; }\n"
        "QMenuBar::item:selected { background-color: #2a82da; }\n"
        "QMenu { background-color: #353535; color: #ffffff; border: 1px solid #666; }\n"
        "QMenu::item:selected { background-color: #2a82da; }\n"
        "QToolTip { background-color: #2b2b2b; color: #ffffff; border: 1px solid #666666; }\n"
        "QGroupBox { color: #cccccc; font-weight: bold; border: 1px solid #3c3c3c; "
        "border-radius: 6px; margin-top: 12px; padding-top: 10px; }\n"
        "QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }\n"
        "QPushButton { background-color: #0e639c; color: white; border: none; "
        "padding: 8px 16px; border-radius: 4px; font-weight: bold; }\n"
        "QPushButton:hover { background-color: #1177bb; }\n"
        "QPushButton:pressed { background-color: #0d5689; }\n"
        "QPushButton:disabled { background-color: #3c3c3c; color: #808080; }\n"
        "QLabel { color: #cccccc; }\n"
        "QDoubleSpinBox, QLineEdit, QSpinBox { background-color: #3c3c3c; color: #cccccc; "
        "border: 1px solid #555; border-radius: 3px; padding: 4px; }\n"
        "QProgressBar { background-color: #3c3c3c; border: none; border-radius: 4px; "
        "text-align: center; color: white; }\n"
        "QProgressBar::chunk { background-color: #0e639c; border-radius: 4px; }\n"
        "QListWidget { background-color: #2d2d2d; border: 1px solid #3c3c3c; }\n"
        "QComboBox { background-color: #3c3c3c; color: #cccccc; border: 1px solid #555; "
        "border-radius: 3px; padding: 4px; }\n"
    )
    app.setStyleSheet(stylesheet)
