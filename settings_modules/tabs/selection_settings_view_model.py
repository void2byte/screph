"""Typed view-model for the selector selection settings tab."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from screen_selector.settings_schema import SELECTOR_USER_DEFAULTS
from screen_selector.microphone_prewarm import normalize_microphone_prewarm_mode
from settings_core.stores import get_nested


def _default(key: str) -> Any:
    return get_nested(SELECTOR_USER_DEFAULTS, key)


@dataclass(frozen=True)
class SelectionSettingsViewModel:
    cursor_hints_enabled: bool = _default(
        "selector.canvas.cursor_hints_enabled"
    )
    voice_annotation_autostart_enabled: bool = _default(
        "selection.voice_annotation_autostart_enabled"
    )
    voice_microphone_prewarm_mode: str = _default(
        "selection.voice_microphone_prewarm_mode"
    )
    min_width: int = _default("selection.min_width")
    min_height: int = _default("selection.min_height")
    link_min_sizes: bool = _default("selection.link_min_sizes")
    darkening_factor: float = _default("selection.darkening_factor")
    fixed_thickness: bool = _default("selection.style.fixed_thickness")
    reveal_on_hover: bool = _default("selection.style.reveal_on_hover")
    default_width: float = _default("selection.style.default_width")
    selected_width: float = _default("selection.style.selected_width")
    highlight_width: float = _default("selection.style.highlight_width")
    edge_width: float = _default("selection.style.edge_width")
    dash_len_ratio: float = _default("selection.style.dash_len_ratio")
    dash_gap_ratio: float = _default("selection.style.dash_gap_ratio")
    default_color: str = _default("selection.style.default_color")
    selected_color: str = _default("selection.style.selected_color")
    highlight_color: str = _default("selection.style.highlight_color")
    edge_color: str = _default("selection.style.edge_color")
    vertex_handle_size: int = _default("selection.geometry.vertex_handle_size")
    path_hit_width: float = _default("selection.geometry.path_hit_width")
    close_snap_radius: float = _default("selection.geometry.close_snap_radius")
    cursor_guides_enabled: bool = _default(
        "selection.geometry.cursor_guides_enabled"
    )
    cursor_guides_cursor_mode: str = _default(
        "selection.geometry.cursor_guides_cursor_mode"
    )
    cursor_guides_horizontal: bool = _default(
        "selection.geometry.cursor_guides_horizontal"
    )
    cursor_guides_vertical: bool = _default(
        "selection.geometry.cursor_guides_vertical"
    )
    cursor_guides_color: str = _default(
        "selection.geometry.cursor_guides_color"
    )
    cursor_guides_width: float = _default(
        "selection.geometry.cursor_guides_width"
    )
    cursor_guides_opacity_percent: int = _default(
        "selection.geometry.cursor_guides_opacity_percent"
    )
    cursor_guides_dashed: bool = _default(
        "selection.geometry.cursor_guides_dashed"
    )
    auto_pan_enabled: bool = _default("selection.geometry.auto_pan_enabled")
    auto_pan_speed_percent: int = _default(
        "selection.geometry.auto_pan_speed_percent"
    )

    @classmethod
    def load(cls, settings_manager) -> "SelectionSettingsViewModel":
        return cls(
            cursor_hints_enabled=settings_manager.get_setting(
                "selector.canvas.cursor_hints_enabled",
                _default("selector.canvas.cursor_hints_enabled"),
                expected_type=bool,
            ),
            voice_annotation_autostart_enabled=settings_manager.get_setting(
                "selection.voice_annotation_autostart_enabled",
                _default("selection.voice_annotation_autostart_enabled"),
                expected_type=bool,
            ),
            min_width=settings_manager.get_setting(
                "selection.min_width",
                _default("selection.min_width"),
                expected_type=int,
            ),
            min_height=settings_manager.get_setting(
                "selection.min_height",
                _default("selection.min_height"),
                expected_type=int,
            ),
            link_min_sizes=settings_manager.get_setting(
                "selection.link_min_sizes",
                _default("selection.link_min_sizes"),
                expected_type=bool,
            ),
            darkening_factor=settings_manager.get_setting(
                "selection.darkening_factor",
                _default("selection.darkening_factor"),
                expected_type=float,
            ),
            fixed_thickness=settings_manager.get_setting(
                "selection.style.fixed_thickness",
                _default("selection.style.fixed_thickness"),
                expected_type=bool,
            ),
            reveal_on_hover=settings_manager.get_setting(
                "selection.style.reveal_on_hover",
                _default("selection.style.reveal_on_hover"),
                expected_type=bool,
            ),
            default_width=settings_manager.get_setting(
                "selection.style.default_width",
                _default("selection.style.default_width"),
                expected_type=float,
            ),
            selected_width=settings_manager.get_setting(
                "selection.style.selected_width",
                _default("selection.style.selected_width"),
                expected_type=float,
            ),
            highlight_width=settings_manager.get_setting(
                "selection.style.highlight_width",
                _default("selection.style.highlight_width"),
                expected_type=float,
            ),
            edge_width=settings_manager.get_setting(
                "selection.style.edge_width",
                _default("selection.style.edge_width"),
                expected_type=float,
            ),
            dash_len_ratio=settings_manager.get_setting(
                "selection.style.dash_len_ratio",
                _default("selection.style.dash_len_ratio"),
                expected_type=float,
            ),
            dash_gap_ratio=settings_manager.get_setting(
                "selection.style.dash_gap_ratio",
                _default("selection.style.dash_gap_ratio"),
                expected_type=float,
            ),
            default_color=settings_manager.get_setting(
                "selection.style.default_color",
                _default("selection.style.default_color"),
                expected_type=str,
            ),
            selected_color=settings_manager.get_setting(
                "selection.style.selected_color",
                _default("selection.style.selected_color"),
                expected_type=str,
            ),
            highlight_color=settings_manager.get_setting(
                "selection.style.highlight_color",
                _default("selection.style.highlight_color"),
                expected_type=str,
            ),
            edge_color=settings_manager.get_setting(
                "selection.style.edge_color",
                _default("selection.style.edge_color"),
                expected_type=str,
            ),
            vertex_handle_size=settings_manager.get_setting(
                "selection.geometry.vertex_handle_size",
                _default("selection.geometry.vertex_handle_size"),
                expected_type=int,
            ),
            path_hit_width=settings_manager.get_setting(
                "selection.geometry.path_hit_width",
                _default("selection.geometry.path_hit_width"),
                expected_type=float,
            ),
            close_snap_radius=settings_manager.get_setting(
                "selection.geometry.close_snap_radius",
                _default("selection.geometry.close_snap_radius"),
                expected_type=float,
            ),
            cursor_guides_enabled=settings_manager.get_setting(
                "selection.geometry.cursor_guides_enabled",
                _default("selection.geometry.cursor_guides_enabled"),
                expected_type=bool,
            ),
            cursor_guides_cursor_mode=settings_manager.get_setting(
                "selection.geometry.cursor_guides_cursor_mode",
                _default("selection.geometry.cursor_guides_cursor_mode"),
                expected_type=str,
            ),
            cursor_guides_horizontal=settings_manager.get_setting(
                "selection.geometry.cursor_guides_horizontal",
                _default("selection.geometry.cursor_guides_horizontal"),
                expected_type=bool,
            ),
            cursor_guides_vertical=settings_manager.get_setting(
                "selection.geometry.cursor_guides_vertical",
                _default("selection.geometry.cursor_guides_vertical"),
                expected_type=bool,
            ),
            cursor_guides_color=settings_manager.get_setting(
                "selection.geometry.cursor_guides_color",
                _default("selection.geometry.cursor_guides_color"),
                expected_type=str,
            ),
            cursor_guides_width=settings_manager.get_setting(
                "selection.geometry.cursor_guides_width",
                _default("selection.geometry.cursor_guides_width"),
                expected_type=float,
            ),
            cursor_guides_opacity_percent=settings_manager.get_setting(
                "selection.geometry.cursor_guides_opacity_percent",
                _default("selection.geometry.cursor_guides_opacity_percent"),
                expected_type=int,
            ),
            cursor_guides_dashed=settings_manager.get_setting(
                "selection.geometry.cursor_guides_dashed",
                _default("selection.geometry.cursor_guides_dashed"),
                expected_type=bool,
            ),
            voice_microphone_prewarm_mode=normalize_microphone_prewarm_mode(
                settings_manager.get_setting(
                    "selection.voice_microphone_prewarm_mode",
                    _default("selection.voice_microphone_prewarm_mode"),
                    expected_type=str,
                )
            ),
            auto_pan_enabled=settings_manager.get_setting(
                "selection.geometry.auto_pan_enabled",
                _default("selection.geometry.auto_pan_enabled"),
                expected_type=bool,
            ),
            auto_pan_speed_percent=settings_manager.get_setting(
                "selection.geometry.auto_pan_speed_percent",
                _default("selection.geometry.auto_pan_speed_percent"),
                expected_type=int,
            ),
        )

    def to_settings_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "selector": {
                "canvas": {
                    "cursor_hints_enabled": self.cursor_hints_enabled,
                },
            },
            "selection": {
                "voice_annotation_autostart_enabled": (
                    self.voice_annotation_autostart_enabled
                ),
                "voice_microphone_prewarm_mode": (
                    normalize_microphone_prewarm_mode(
                        self.voice_microphone_prewarm_mode
                    )
                ),
                "min_width": self.min_width,
                "min_height": self.min_height,
                "link_min_sizes": self.link_min_sizes,
                "darkening_factor": self.darkening_factor,
                "style": {
                    "fixed_thickness": self.fixed_thickness,
                    "reveal_on_hover": self.reveal_on_hover,
                    "default_width": self.default_width,
                    "selected_width": self.selected_width,
                    "highlight_width": self.highlight_width,
                    "edge_width": self.edge_width,
                    "dash_len_ratio": self.dash_len_ratio,
                    "dash_gap_ratio": self.dash_gap_ratio,
                    "default_color": self.default_color,
                    "selected_color": self.selected_color,
                    "highlight_color": self.highlight_color,
                    "edge_color": self.edge_color,
                },
                "geometry": {
                    "vertex_handle_size": self.vertex_handle_size,
                    "path_hit_width": self.path_hit_width,
                    "close_snap_radius": self.close_snap_radius,
                    "cursor_guides_enabled": self.cursor_guides_enabled,
                    "cursor_guides_cursor_mode": (
                        self.cursor_guides_cursor_mode
                    ),
                    "cursor_guides_horizontal": self.cursor_guides_horizontal,
                    "cursor_guides_vertical": self.cursor_guides_vertical,
                    "cursor_guides_color": self.cursor_guides_color,
                    "cursor_guides_width": self.cursor_guides_width,
                    "cursor_guides_opacity_percent": (
                        self.cursor_guides_opacity_percent
                    ),
                    "cursor_guides_dashed": self.cursor_guides_dashed,
                    "auto_pan_enabled": self.auto_pan_enabled,
                    "auto_pan_speed_percent": self.auto_pan_speed_percent,
                },
            }
        }
