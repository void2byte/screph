"""
Parameter auto-tuning module.

Contains the UI and logic of CV auto-tune: VLM selection, partial heuristics,
prompt modes, progress dialogs and debug output.
"""

from .ui import (
    setup_auto_tune_toolbar,
    connect_settings_changed,
    refresh_panel_auto_tune_ui,
    start_auto_tune_async,
    on_auto_tune,
    on_delegate_algo_toggled,
    on_auto_tune_mode_changed,
    open_llm_settings,
    open_auto_tune_settings,
    sync_open_auto_tune_settings_views,
    update_auto_tune_button_label,
    update_llm_debug,
)
from .llm_dialog import LLMProgressDialog

__all__ = [
    "setup_auto_tune_toolbar",
    "connect_settings_changed",
    "refresh_panel_auto_tune_ui",
    "start_auto_tune_async",
    "on_auto_tune",
    "on_delegate_algo_toggled",
    "on_auto_tune_mode_changed",
    "open_llm_settings",
    "open_auto_tune_settings",
    "sync_open_auto_tune_settings_views",
    "update_auto_tune_button_label",
    "update_llm_debug",
    "LLMProgressDialog",
]
