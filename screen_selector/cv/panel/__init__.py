"""CV panel package.

The package initializer stays deliberately Qt-free so domain contracts such as
``panel.roles`` can be imported by workers and serializers.  Legacy function
exports are resolved lazily for existing callers.
"""

from __future__ import annotations

from importlib import import_module


_LEGACY_EXPORTS = {
    "restore_ui_state": ("state", "restore_ui_state"),
    "init_full_image_processor": ("overlay", "init_full_image_processor"),
    "update_overlay_for_roi": ("overlay", "update_overlay_for_roi"),
    "clear_full_image_data": ("overlay", "clear_full_image_data"),
    "format_metrics_label": ("overlay", "format_metrics_label"),
    "clear_overlay": ("overlay", "clear_overlay"),
    "toggle_overlay": ("overlay", "toggle_overlay"),
    "update_overlay_if_any": ("overlay", "update_overlay_if_any"),
    "pick_overlay_color": ("overlay", "pick_overlay_color"),
    "edit_segment_colors": ("overlay", "edit_segment_colors"),
    "add_elements": ("elements", "add_elements"),
    "save_segments_to_results": ("actions", "save_segments_to_results"),
    "activate_pipette": ("segmentation", "activate_pipette"),
    "on_preview_click": ("segmentation", "on_preview_click"),
    "set_hover_segment": ("segmentation", "set_hover_segment"),
    "apply_preset": ("presets", "apply_preset"),
    "install_shortcuts": ("shortcuts", "install_shortcuts"),
    "update_visible_groups_for_mode": ("mode", "update_visible_groups_for_mode"),
    "reset_params": ("mode", "reset_params"),
    "on_mode_changed": ("mode", "on_mode_changed"),
    "save_last_mode": ("mode", "save_last_mode"),
    "restore_last_mode": ("mode", "restore_last_mode"),
    "retranslate_panel": ("translation", "retranslate_panel"),
    "mark_params_dirty": ("params", "mark_params_dirty"),
    "has_dirty_params": ("params", "has_dirty_params"),
    "apply_or_save_if_dirty": ("params", "apply_or_save_if_dirty"),
    "save_control_values": ("params", "save_control_values"),
    "init_algo_mode_tooltips": ("tooltips", "init_algo_mode_tooltips"),
    "update_algo_mode_tooltip": ("tooltips", "update_algo_mode_tooltip"),
    "event_filter": ("tooltips", "event_filter"),
    "on_algo_mode_view_entered": ("tooltips", "on_algo_mode_view_entered"),
    "init_segment_mode_tooltips": ("tooltips", "init_segment_mode_tooltips"),
    "update_save_mode_tooltip": ("tooltips", "update_save_mode_tooltip"),
    "on_save_mode_view_entered": ("tooltips", "on_save_mode_view_entered"),
    "on_segment_geometry_changed": ("tooltips", "on_segment_geometry_changed"),
}


def __getattr__(name: str):
    module_attr = _LEGACY_EXPORTS.get(name)
    if module_attr is None:
        raise AttributeError(name)
    module_name, attribute = module_attr
    value = getattr(import_module(f"{__name__}.{module_name}"), attribute)
    globals()[name] = value
    return value


__all__ = tuple(_LEGACY_EXPORTS)
