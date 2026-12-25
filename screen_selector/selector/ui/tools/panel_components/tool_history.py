"""Exact tool activation and local preferences owned by ToolsPanel."""

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.creation_tools import creation_spec_for_mode
from screen_selector.selector.application.tool_preferences import ToolPreset
from screen_selector.selector.ui.relation_type_presenter import relation_type_label
from screen_selector.selector.domain.models import EdgeType


def current_preset(panel):
    mode = panel._current_mode_name
    if not mode or panel.mode_descriptor(mode) is None:
        return None
    return ToolPreset(
        mode, panel.relation_type().value if mode in {"relation", "universal"} else ""
    )


def preset_available(panel, preset):
    descriptor = panel.mode_descriptor(preset.mode)
    return descriptor is not None and panel._descriptor_allowed_by_app_mode(descriptor)


def activate_preset(panel, preset):
    """Use a canonical mode, never the relative QAction for an element shape."""
    if not preset_available(panel, preset):
        panel._report_feature_mode_blocked(
            panel.mode_descriptor(preset.mode), "tool_preset"
        )
        return False
    if panel.tool_activation_guard is not None and not panel.tool_activation_guard():
        panel._sync_creation_controls()
        return False
    previous = current_preset(panel)
    # Any explicit choice may leave Universal through the canonical mode signal.
    if preset.relation_type and preset.relation_type != panel.relation_type().value:
        panel.set_relation_type(preset.relation_type)
        panel.relation_type_changed.emit(preset.relation_type)
    if previous is None or previous.mode != preset.mode or previous == preset:
        panel.set_mode(preset.mode)
    if current_preset(panel) != preset:
        return False
    if previous == preset:
        # A document-owned tool may overlay the same Canvas mode. Re-selecting
        # its canonical action still deactivates that tool via mode_changed,
        # but is neither a new MRU entry nor another frequency sample.
        return True
    panel._previous_tool_preset = previous
    panel.tool_preferences.record_activation(preset)
    spec = creation_spec_for_mode(preset.mode)
    if spec is not None:
        panel.tool_preferences.last_shapes[spec.intent.value] = spec.shape
    panel._save_tool_preferences()
    panel.mode_display_changed.emit(panel._current_mode_name)
    return True


def previous_preset(panel):
    previous = panel._previous_tool_preset
    return (
        previous if previous is not None and preset_available(panel, previous) else None
    )


def preset_label(panel, preset, *, compact=False):
    spec = creation_spec_for_mode(preset.mode)
    if spec is not None:
        shapes = {
            "rect": QCoreApplication.translate("ToolsPanel", "Прямоугольник"),
            "ellipse": QCoreApplication.translate("ToolsPanel", "Эллипс"),
            "polygon": QCoreApplication.translate("ToolsPanel", "Полигон"),
            "path": QCoreApplication.translate("ToolsPanel", "Лассо"),
            "magnetic_path": QCoreApplication.translate(
                "ToolsPanel", "Магнитное лассо"
            ),
            "point": QCoreApplication.translate("ToolsPanel", "Точка"),
        }
        return QCoreApplication.translate("ToolsPanel", "{intent} → {shape}").format(
            intent=(
                panel.creation_intent_short_text(spec.intent)
                if compact
                else panel.creation_intent_text(spec.intent)
            ),
            shape=shapes[spec.shape],
        )
    label = panel.mode_text(preset.mode)
    if preset.relation_type:
        return QCoreApplication.translate("ToolsPanel", "{tool} → {relation}").format(
            tool=label, relation=relation_type_label(EdgeType(preset.relation_type))
        )
    return label
