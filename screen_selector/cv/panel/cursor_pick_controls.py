"""Инициализация элементов cursor-pick в CV-панели."""

import logging


logger = logging.getLogger(__name__)


def initialize_cursor_pick_controls(panel) -> None:
    try:
        from screen_selector.cv.cursor_pick import (
            pipeline as cursor_pick_pipeline,
        )
        from screen_selector.cv.cursor_pick.methods import (
            get_method_items,
        )
        from settings_modules.settings_manager import SettingsManager

        for label, key in get_method_items():
            panel.cursor_pick_method_box.addItem(panel.tr(label), key)

        sm = getattr(panel.mw, "settings_manager", None) or SettingsManager.instance()
        enabled = (
            sm.get_setting("cv.cursor_pick.enabled", False, expected_type=bool)
            if sm
            else False
        )
        trigger_key = (
            sm.get_setting("cv.cursor_pick.trigger_on_key", True, expected_type=bool)
            if sm
            else True
        )
        trigger_hover = (
            sm.get_setting("cv.cursor_pick.trigger_on_hover", True, expected_type=bool)
            if sm
            else True
        )
        delay_ms = (
            sm.get_setting("cv.cursor_pick.hover_delay_ms", 700, expected_type=int)
            if sm
            else 700
        )
        key_text = sm.get_setting("cv.cursor_pick.trigger_key", "Alt") if sm else "Alt"
        auto_method = (
            sm.get_setting("cv.cursor_pick.auto_method", True, expected_type=bool)
            if sm
            else True
        )
        method = sm.get_setting("cv.cursor_pick.method", "Edges") if sm else "Edges"

        panel.cursor_pick_enabled_chk.setChecked(bool(enabled))
        panel.cursor_pick_trigger_key_chk.setChecked(bool(trigger_key))
        panel.cursor_pick_trigger_hover_chk.setChecked(bool(trigger_hover))
        panel.cursor_pick_delay_spin.setRange(100, 5000)
        panel.cursor_pick_delay_spin.setSingleStep(50)
        panel.cursor_pick_delay_spin.setValue(int(delay_ms))
        panel.cursor_pick_key_edit.setText(str(key_text))
        panel.cursor_pick_auto_chk.setChecked(bool(auto_method))
        idx = panel.cursor_pick_method_box.findData(method)
        if idx >= 0:
            panel.cursor_pick_method_box.setCurrentIndex(idx)

        def _save_cursor_pick_settings() -> None:
            current = panel.cursor_pick_method_box.currentData()
            if sm:
                sm.set_setting(
                    "cv.cursor_pick.enabled",
                    bool(panel.cursor_pick_enabled_chk.isChecked()),
                )
                sm.set_setting(
                    "cv.cursor_pick.trigger_on_key",
                    bool(panel.cursor_pick_trigger_key_chk.isChecked()),
                )
                sm.set_setting(
                    "cv.cursor_pick.trigger_on_hover",
                    bool(panel.cursor_pick_trigger_hover_chk.isChecked()),
                )
                sm.set_setting(
                    "cv.cursor_pick.hover_delay_ms",
                    int(panel.cursor_pick_delay_spin.value()),
                )
                sm.set_setting(
                    "cv.cursor_pick.trigger_key",
                    str(panel.cursor_pick_key_edit.text()).strip() or "Alt",
                )
                sm.set_setting(
                    "cv.cursor_pick.auto_method",
                    bool(panel.cursor_pick_auto_chk.isChecked()),
                )
                sm.set_setting("cv.cursor_pick.method", str(current))

        panel.cursor_pick_enabled_chk.toggled.connect(_save_cursor_pick_settings)
        panel.cursor_pick_trigger_key_chk.toggled.connect(_save_cursor_pick_settings)
        panel.cursor_pick_trigger_hover_chk.toggled.connect(_save_cursor_pick_settings)
        panel.cursor_pick_delay_spin.valueChanged.connect(_save_cursor_pick_settings)
        panel.cursor_pick_key_edit.editingFinished.connect(_save_cursor_pick_settings)
        panel.cursor_pick_auto_chk.toggled.connect(_save_cursor_pick_settings)
        panel.cursor_pick_method_box.currentIndexChanged.connect(
            _save_cursor_pick_settings
        )

        cursor_pick_pipeline.init(panel)
    except Exception as exc:
        logger.debug("CVPanel cursor-pick: failed to initialize controls: %s", exc)
