from PySide6.QtCore import QObject, QEvent, Qt, Signal
from PySide6.QtWidgets import QWidget

from screen_selector.cv.results import (
    export_mask_png,
    export_mask_svg,
    export_overlay_png,
    export_svg,
    save_mask_to_results,
    save_panel_results,
)
from screen_selector.cv.presets import load_presets as presets_load
from screen_selector.cv import segmentation as cv_segmentation
from screen_selector.cv.segmentation import click_handler_facade as seg_click_facade
from screen_selector.cv.panel import actions as cvp_actions
from screen_selector.cv.panel import elements as cvp_elements
from screen_selector.cv.panel import mode as cvp_mode
from screen_selector.cv.panel import overlay as cvp_overlay
from screen_selector.cv.panel import params as cvp_params
from screen_selector.cv.panel import presets as cvp_presets
from screen_selector.cv.panel import segmentation as cvp_segmentation
from screen_selector.cv.panel import tooltips as cvp_tooltips
from screen_selector.cv.panel import translation as cvp_translation
from screen_selector.cv.panel import widget_setup as cvp_widget_setup
from screen_selector.cv.history import redo, save_to_history, undo


class CVPanel(QWidget):
    result_ready = Signal(object)

    def __init__(self, main_window):
        super().__init__(main_window)
        cvp_widget_setup.initialize_panel(self, main_window)

    def _connect_action_signals(self):
        self.apply_btn.clicked.connect(self.apply)
        self.save_btn.clicked.connect(self.save)
        self.save_to_results_btn.clicked.connect(self.save_mask_to_results)
        self.save_segments_btn.clicked.connect(self.save_segments_to_results)
        self.edit_segment_colors_btn.clicked.connect(self.edit_segment_colors)
        self.add_btn.clicked.connect(self.add_elements)
        self.reset_btn.clicked.connect(self.reset_params)
        self.export_svg_btn.clicked.connect(self.export_svg)
        self.export_png_btn.clicked.connect(self.export_png)
        self.export_mask_svg_btn.clicked.connect(self.export_mask_svg)
        self.export_mask_png_btn.clicked.connect(self.export_mask_png)
        self.clear_overlay_btn.clicked.connect(self.clear_overlay)
        self.apply_to_full_image_chk.toggled.connect(
            lambda checked: cv_segmentation.on_apply_to_full_image_toggled(
                self, checked
            )
        )

        def _save_per_segment_color(checked: bool):
            try:
                sm = getattr(self.mw, "settings_manager", None)
                if sm:
                    sm.set_setting("cv_panel.per_segment_color", bool(checked))
            except Exception:
                pass

        self.per_segment_color_chk.toggled.connect(_save_per_segment_color)

    def _connect_overlay_signals(self):
        def _update_and_save():
            self._update_overlay_if_any()
            cvp_params.save_control_values(self)

        self.alpha_slider.valueChanged.connect(_update_and_save)
        self.color_r.valueChanged.connect(_update_and_save)
        self.color_g.valueChanged.connect(_update_and_save)
        self.color_b.valueChanged.connect(_update_and_save)
        self.stroke_width.valueChanged.connect(_update_and_save)

        def _toggle_and_save(checked: bool):
            self.toggle_overlay(checked)
            cvp_params.save_control_values(self)

        self.show_overlay_chk.toggled.connect(_toggle_and_save)
        self.fill_overlay_chk.toggled.connect(_update_and_save)

        def _pick_and_save():
            self.pick_overlay_color()
            cvp_params.save_control_values(self)

        self.pick_color_btn.clicked.connect(_pick_and_save)
        self.pipette_btn.clicked.connect(self.activate_pipette)

    def _mark_params_dirty(self, *args):
        cvp_params.mark_params_dirty(self, *args)

    def edit_segment_colors(self):
        cvp_overlay.edit_segment_colors(self)

    def _accept_hover_segment(self):
        from screen_selector.cv.panel.constants import get_current_algo_mode_key

        mode_key = get_current_algo_mode_key(self)
        if mode_key != "Seg-YOLO":
            return
        if not self.apply_to_full_image_chk.isChecked():
            return
        idx = self._hover_suggested_idx
        if idx is None:
            return
        try:
            self._segment_extractor.extract_and_update_panel(int(idx))
        except Exception:
            pass

    def _on_mode_changed(self, *args):
        cvp_mode.on_mode_changed(self, *args)

    def _on_delegate_algo_toggled(self, checked: bool):
        from screen_selector.cv.auto_tune import on_delegate_algo_toggled

        on_delegate_algo_toggled(self, checked)

    def _update_auto_tune_button_label(self):
        from screen_selector.cv.auto_tune import update_auto_tune_button_label

        update_auto_tune_button_label(self)

    def _on_auto_tune(self):
        from screen_selector.cv.auto_tune import start_auto_tune_async

        start_auto_tune_async(self, show_dialog=True)

    def _start_auto_tune_async(self, selection_guard_id=None):
        from screen_selector.cv.auto_tune import start_auto_tune_async

        start_auto_tune_async(self, selection_guard_id=selection_guard_id)

    def update_llm_debug(
        self,
        request_info: str = None,
        response_info: str = None,
        append: bool = False,
        image_preview=None,
        context_image_preview=None,
    ):
        from screen_selector.cv.auto_tune import update_llm_debug

        update_llm_debug(
            self,
            request_info,
            response_info,
            append,
            image_preview,
            context_image_preview,
        )

    def apply(self, force_save: bool = True, show_warning_dialogs: bool | None = None):
        from screen_selector.cv.panel.apply_handler import execute_apply

        execute_apply(
            self,
            force_save=force_save,
            show_warning_dialogs=show_warning_dialogs,
        )
        if force_save and self.last_mask is not None:
            save_to_history(self)

    def undo_apply(self):
        undo(self)

    def redo_apply(self):
        redo(self)

    def _extract_roi_from_full_mask(self, roi_rect):
        return self._full_image_processor.extract_roi_from_full_mask(roi_rect)

    def _create_preview_from_mask(self, roi_img, mask):
        return self._full_image_processor.create_preview_from_mask(roi_img, mask)

    def _update_overlay_for_roi(self):
        cvp_overlay.update_overlay_for_roi(self)

    def _clear_full_image_data(self):
        cvp_overlay.clear_full_image_data(self)

    def _format_metrics_label(self, mode: str) -> str:
        return cvp_overlay.format_metrics_label(self, mode)

    def clear_overlay(self):
        cvp_overlay.clear_overlay(self)

    def toggle_overlay(self, checked: bool):
        cvp_overlay.toggle_overlay(self, checked)

    def activate_pipette(self):
        cvp_segmentation.activate_pipette(self)

    def _on_preview_click(self, event):
        cvp_segmentation.on_preview_click(self, event)

    def _load_presets(self):
        presets_load(self)

    def export_svg(self):
        export_svg(self)

    def export_mask_svg(self):
        export_mask_svg(self)

    def export_mask_png(self):
        export_mask_png(self)

    def _update_overlay_if_any(self):
        cvp_overlay.update_overlay_if_any(self)

    def pick_overlay_color(self):
        cvp_overlay.pick_overlay_color(self)

    def reset_params(self):
        cvp_mode.reset_params(self)

    def apply_preset(self, name: str):
        cvp_presets.apply_preset(self, name)

    def retranslate_ui(self):
        cvp_translation.retranslate_panel(self)

    def save(self):
        return save_panel_results(self)

    def save_mask_to_results(self):
        return save_mask_to_results(self, overwrite=False)

    def has_dirty_params(self) -> bool:
        return cvp_params.has_dirty_params(self)

    def apply_or_save_if_dirty(self, parent):
        cvp_params.apply_or_save_if_dirty(self, parent)

    def save_segments_to_results(self):
        return cvp_actions.save_segments_to_results(self)

    def add_elements(self):
        cvp_elements.add_elements(self)

    def export_png(self):
        export_overlay_png(self)

    def _enable_segment_click_mode(self):
        cv_segmentation.enable_segment_click_mode(self)

    def _disable_segment_click_mode(self):
        cv_segmentation.disable_segment_click_mode(self)

    def is_segment_click_mode(self) -> bool:
        return cv_segmentation.is_segment_click_mode_active(self)

    def handle_canvas_click(
        self, pos_x: int, pos_y: int, ctrl_pressed: bool = False
    ) -> bool:
        try:
            from screen_selector.cv.cursor_pick import (
                pipeline as cursor_pick_pipeline,
            )

            if cursor_pick_pipeline.handle_click(
                self, pos_x, pos_y, ctrl_pressed=ctrl_pressed
            ):
                return True
        except Exception:
            pass
        return seg_click_facade.handle_canvas_click(
            self, pos_x, pos_y, ctrl_pressed=ctrl_pressed
        )

    def handle_canvas_hover(self, pos_x: int, pos_y: int) -> bool:
        cursor_triggered = False
        try:
            from screen_selector.cv.cursor_pick import (
                pipeline as cursor_pick_pipeline,
            )

            cursor_triggered = bool(
                cursor_pick_pipeline.handle_hover(self, pos_x, pos_y)
            )
        except Exception:
            pass
        return seg_click_facade.handle_canvas_hover(self, pos_x, pos_y) or cursor_triggered

    def eventFilter(self, obj, event):
        if not isinstance(obj, QObject) or not isinstance(event, QEvent):
            return False
        try:
            from screen_selector.cv.cursor_pick import (
                pipeline as cursor_pick_pipeline,
            )

            if cursor_pick_pipeline.handle_key_event(self, event):
                return True
        except Exception:
            pass
        return cvp_tooltips.event_filter(self, obj, event)

    def set_hover_segment(self, idx):
        cvp_segmentation.set_hover_segment(self, idx)
