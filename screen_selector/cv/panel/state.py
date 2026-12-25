"""
Restoring the state of CVPanel elements from the application settings.
"""

import logging

from PySide6.QtWidgets import QAbstractButton

from screen_selector.cv.panel.settings_access import cv_panel_settings_for_panel
from screen_selector.cv.pipeline.settings_access import load_pipeline_setting_for_panel

logger = logging.getLogger(__name__)


def restore_ui_state(panel):
    # External dependency: panel.mw.settings_manager (if available) is the source of saved settings.
    # This module restores only the "light" UI state (checkboxes/spinboxes/comboboxes),
    # but does not restore CV results (last_mask/contours/...) and does not rerun algorithms.
    try:
        # Set a flag so that state is not reset in update_visible_groups_for_mode
        panel._restoring_ui_state = True

        panel_state = cv_panel_settings_for_panel(panel)
        apply_full = panel_state.apply_to_full_image
        if hasattr(panel, "apply_to_full_image_chk"):
            # blockSignals: so that on_apply_to_full_image_toggled() is not run during restoration.
            panel.apply_to_full_image_chk.blockSignals(True)
            panel.apply_to_full_image_chk.setChecked(bool(apply_full))
            panel.apply_to_full_image_chk.blockSignals(False)
        try:
            from vision.auto_tune.config import get_config

            settings_manager = getattr(
                getattr(panel, "mw", None),
                "settings_manager",
                None,
            )
            delegate = bool(
                get_config(settings_manager).llm.delegate_algorithm_selection
            )
            panel.delegate_algo_chk.blockSignals(True)
            panel.delegate_algo_chk.setChecked(delegate)
            panel.delegate_algo_chk.blockSignals(False)
            # External dependency: _on_delegate_algo_toggled updates the auto-tune UI/behavior.
            panel._on_delegate_algo_toggled(delegate)
        except Exception as exc:
            logger.debug("CVPanel state: failed to restore delegate auto-tune flag: %s", exc)
        auto_apply_future = panel_state.auto_apply_future_selection
        if hasattr(panel, "auto_compute_cost_chk"):
            panel.auto_compute_cost_chk.blockSignals(True)
            panel.auto_compute_cost_chk.setChecked(panel_state.auto_compute_cost)
            panel.auto_compute_cost_chk.blockSignals(False)
        if hasattr(panel, "auto_apply_future_chk"):
            panel.auto_apply_future_chk.blockSignals(True)
            panel.auto_apply_future_chk.setChecked(bool(auto_apply_future))
            panel.auto_apply_future_chk.blockSignals(False)
        if hasattr(panel, "auto_recalculate_result_chk"):
            panel.auto_recalculate_result_chk.blockSignals(True)
            panel.auto_recalculate_result_chk.setChecked(
                bool(getattr(panel_state, "auto_recalculate_result", True))
            )
            panel.auto_recalculate_result_chk.blockSignals(False)
        seg_geom = panel_state.segment_geometry
        if seg_geom and hasattr(panel, "segment_geometry_box"):
            idx = panel.segment_geometry_box.findData(seg_geom)
            if idx < 0:
                idx = panel.segment_geometry_box.findText(str(seg_geom))
            if idx >= 0:
                panel.segment_geometry_box.setCurrentIndex(int(idx))
        save_mode = panel_state.save_segments_mode
        if save_mode and hasattr(panel, "save_segments_mode_box"):
            idx = panel.save_segments_mode_box.findData(save_mode)
            if idx < 0:
                idx = panel.save_segments_mode_box.findText(str(save_mode))
            if idx >= 0:
                panel.save_segments_mode_box.setCurrentIndex(int(idx))
        # Restore per_segment_color_chk
        per_segment_color = panel_state.per_segment_color
        if hasattr(panel, "per_segment_color_chk"):
            panel.per_segment_color_chk.blockSignals(True)
            panel.per_segment_color_chk.setChecked(bool(per_segment_color))
            panel.per_segment_color_chk.blockSignals(False)
        # control_values: saved values for a set of controls (see cv_panel.params.save_control_values).
        if panel_state.control_values:
            control_values = panel_state.control_values
            for name, value in control_values.items():
                w = getattr(panel, name, None)
                if w is None:
                    continue
                try:
                    was_blocked = False
                    if hasattr(w, "blockSignals"):
                        was_blocked = bool(w.blockSignals(True))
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
                finally:
                    if hasattr(w, "blockSignals"):
                        try:
                            w.blockSignals(was_blocked)
                        except Exception:
                            pass

        try:
            if hasattr(panel, "pipeline_editor") and panel.pipeline_editor:
                # External dependency: pipeline_editor is a separate processing graph editor.
                from ..pipeline.models import deserialize_pipeline_spec
                from ..pipeline.persistence import PIPELINE_SETTINGS_KEY

                raw = load_pipeline_setting_for_panel(
                    panel,
                    key=PIPELINE_SETTINGS_KEY,
                    default=None,
                    context="CVPanel.restore_ui_state",
                )
                if raw is not None:
                    pipeline_spec = deserialize_pipeline_spec(raw)
                    hydrator = getattr(
                        panel.pipeline_editor,
                        "hydrate_spec",
                        None,
                    )
                    if callable(hydrator):
                        hydrator(
                            pipeline_spec,
                            silent=True,
                            mutation_origin="persistence",
                            mutation_operation="restore_panel_pipeline_state",
                        )
                    else:
                        panel.pipeline_editor.set_spec(
                            pipeline_spec,
                            silent=True,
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
