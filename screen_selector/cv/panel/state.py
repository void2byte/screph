"""
Восстановление состояния элементов CVPanel из настроек приложения.
"""

import logging

from PySide6.QtWidgets import QAbstractButton


logger = logging.getLogger(__name__)


def restore_ui_state(panel):
    # Внешняя зависимость: panel.mw.settings_manager (если доступен) — источник сохранённых настроек.
    # Этот модуль восстанавливает только "лёгкое" UI-состояние (чекбоксы/спинбоксы/комбобоксы),
    # но не восстанавливает результаты CV (last_mask/contours/...) и не перезапускает алгоритмы.
    try:
        # Устанавливаем флаг чтобы не сбрасывать состояние при update_visible_groups_for_mode
        panel._restoring_ui_state = True

        sm = getattr(panel.mw, "settings_manager", None)
        if not sm:
            return
        # live_preview_states: отдельное состояние чекбокса live preview на каждый режим.
        live_states = sm.get_setting("cv_panel.live_preview_states", None)
        if isinstance(live_states, dict):
            panel._live_preview_states = live_states
        apply_full = sm.get_setting(
            "cv_panel.apply_to_full_image", None, expected_type=bool
        )
        if apply_full is not None:
            # blockSignals: чтобы не запускать on_apply_to_full_image_toggled() в момент восстановления.
            panel.apply_to_full_image_chk.blockSignals(True)
            panel.apply_to_full_image_chk.setChecked(bool(apply_full))
            panel.apply_to_full_image_chk.blockSignals(False)
        try:
            from vision.auto_tune.config import get_config

            delegate = bool(get_config().llm.delegate_algorithm_selection)
            panel.delegate_algo_chk.blockSignals(True)
            panel.delegate_algo_chk.setChecked(delegate)
            panel.delegate_algo_chk.blockSignals(False)
            # Внешняя зависимость: _on_delegate_algo_toggled обновляет UI/поведение автоподбора.
            panel._on_delegate_algo_toggled(delegate)
        except Exception as exc:
            logger.debug("CVPanel state: failed to restore delegate auto-tune flag: %s", exc)
        auto_apply_future = sm.get_setting(
            "cv_panel.auto_apply_future_selection", True, expected_type=bool
        )
        if hasattr(panel, "auto_apply_future_chk"):
            panel.auto_apply_future_chk.blockSignals(True)
            panel.auto_apply_future_chk.setChecked(bool(auto_apply_future))
            panel.auto_apply_future_chk.blockSignals(False)
        seg_geom = sm.get_setting("cv_panel.segment_geometry", None)
        if seg_geom and hasattr(panel, "segment_geometry_box"):
            idx = panel.segment_geometry_box.findData(seg_geom)
            if idx < 0:
                idx = panel.segment_geometry_box.findText(str(seg_geom))
            if idx >= 0:
                panel.segment_geometry_box.setCurrentIndex(int(idx))
        save_mode = sm.get_setting("cv_panel.save_segments_mode", None)
        if save_mode and hasattr(panel, "save_segments_mode_box"):
            idx = panel.save_segments_mode_box.findData(save_mode)
            if idx < 0:
                idx = panel.save_segments_mode_box.findText(str(save_mode))
            if idx >= 0:
                panel.save_segments_mode_box.setCurrentIndex(int(idx))
        # Восстановление per_segment_color_chk
        per_segment_color = sm.get_setting(
            "cv_panel.per_segment_color", None, expected_type=bool
        )
        if per_segment_color is not None and hasattr(panel, "per_segment_color_chk"):
            panel.per_segment_color_chk.blockSignals(True)
            panel.per_segment_color_chk.setChecked(bool(per_segment_color))
            panel.per_segment_color_chk.blockSignals(False)
        # control_values: сохранённые значения для набора контролов (см. cv_panel.params.save_control_values).
        control_values = sm.get_setting("cv_panel.control_values", None)
        if isinstance(control_values, dict):
            for name, value in control_values.items():
                w = getattr(panel, name, None)
                if w is None:
                    continue
                try:
                    if hasattr(w, "setValue"):
                        w.setValue(value)
                    elif isinstance(w, QAbstractButton):
                        w.setChecked(bool(value))
                    elif hasattr(w, "findData") and hasattr(w, "setCurrentIndex"):
                        idx = w.findData(value)
                        if idx < 0:
                            idx = w.findText(str(value))
                        if idx >= 0:
                            w.setCurrentIndex(idx)
                except Exception as exc:
                    logger.debug("CVPanel state: failed to restore control '%s' value=%r: %s", name, value, exc)
                    continue

        try:
            if hasattr(panel, "pipeline_editor") and panel.pipeline_editor:
                # Внешняя зависимость: pipeline_editor — отдельный редактор графа обработки.
                from ..pipeline.models import deserialize_pipeline_spec
                from ..pipeline.persistence import PIPELINE_SETTINGS_KEY

                raw = sm.get_setting(PIPELINE_SETTINGS_KEY, None)
                if raw is not None:
                    panel.pipeline_editor.set_spec(
                        deserialize_pipeline_spec(raw), silent=True
                    )
                    restore_method_flow = getattr(
                        panel.pipeline_editor,
                        "restore_persisted_state",
                        None,
                    )
                    if callable(restore_method_flow):
                        restore_method_flow()
        except Exception as exc:
            logger.debug("CVPanel state: failed to restore persisted pipeline state: %s", exc)
    except Exception as exc:
        logger.exception("CVPanel state: unexpected failure during restore_ui_state: %s", exc)
    finally:
        panel._restoring_ui_state = False
