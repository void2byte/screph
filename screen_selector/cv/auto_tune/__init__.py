"""
Модуль автонастройки параметров.

Содержит UI и логику автоподбора параметров с LLM.
"""

from .ui import (
    setup_llm_button,
    connect_settings_changed,
    refresh_panel_auto_tune_ui,
    start_auto_tune_async,
    on_auto_tune,
    on_delegate_algo_toggled,
    open_llm_settings,
    open_auto_tune_settings,
    update_auto_tune_button_label,
    update_llm_debug,
)
from .llm_dialog import LLMProgressDialog

__all__ = [
    "setup_llm_button",
    "connect_settings_changed",
    "refresh_panel_auto_tune_ui",
    "start_auto_tune_async",
    "on_auto_tune",
    "on_delegate_algo_toggled",
    "open_llm_settings",
    "open_auto_tune_settings",
    "update_auto_tune_button_label",
    "update_llm_debug",
    "LLMProgressDialog",
]
