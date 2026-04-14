"""
Константы и стили для настроек Vosk.
"""

# Размеры полей и кнопок
BUTTON_MIN_WIDTH = 130
BUTTON_HEIGHT = 32
COMBO_MIN_WIDTH = 200
LINEEDIT_MIN_WIDTH = 300
FORM_LABEL_WIDTH = 160

# Стили
STYLES = {
    "button": f"""
        QPushButton {{
            min-width: {BUTTON_MIN_WIDTH}px;
            min-height: {BUTTON_HEIGHT}px;
            padding: 4px 12px;
        }}
    """,
    "button_small": """
        QPushButton {
            min-width: 80px;
            min-height: 28px;
            padding: 2px 8px;
        }
    """,
    "combo": f"""
        QComboBox {{
            min-width: {COMBO_MIN_WIDTH}px;
            min-height: 28px;
        }}
    """,
    "lineedit": f"""
        QLineEdit {{
            min-width: {LINEEDIT_MIN_WIDTH}px;
            min-height: 28px;
        }}
    """,
    "group_box": """
        QGroupBox {
            font-weight: bold;
            margin-top: 8px;
            padding-top: 16px;
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 5px;
        }
    """,
    "ram_label": """
        QLabel {
            font-size: 11px;
        }
    """,
    "status_ok": "color: #388E3C; font-weight: bold;",
    "status_warning": "color: #F57C00; font-weight: bold;",
    "status_error": "color: #D32F2F; font-weight: bold;",
    "status_info": "color: #666;",
}

# Цвета RAM индикатора
RAM_COLORS = {
    "low": "#388E3C",  # < 2GB - зелёный
    "medium": "#F57C00",  # 2-4GB - оранжевый
    "high": "#D32F2F",  # > 4GB - красный
    "none": "#666",  # модели не загружены
}

RAM_THRESHOLDS = {
    "medium": 2000,  # MB
    "high": 4000,  # MB
}
