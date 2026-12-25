"""Selector canvas-style namespace applicator."""

from __future__ import annotations

from typing import TypedDict

from screen_selector.settings_schema import SELECTOR_USER_DEFAULTS

from screen_selector.selector.ui.styling.selection_style_settings import (
    SelectionStyleSettings,
)

from .settings_access import load_applicator_setting

class SelectionSettingsPayload(TypedDict):
    min_width: int
    min_height: int
    darkening_factor: float


class UISettingsPayload(TypedDict):
    highlight_color: str
    selection_border_width: int


class ElementSelectorSettingsPayload(TypedDict):
    selection: SelectionSettingsPayload
    ui: UISettingsPayload


class SelectorSettingsApplicator:
    def __init__(self, settings_manager):
        self.settings_manager = settings_manager

    def _get(self, key: str, default, expected_type=None):
        return load_applicator_setting(
            self.settings_manager,
            key,
            default,
            expected_type=expected_type,
            context="SelectorSettingsApplicator",
        )

    def selection_payload(self) -> SelectionSettingsPayload:
        return {
            "min_width": self._get("selection.min_width", 10, int),
            "min_height": self._get(
                "selection.min_height",
                10,
                int,
            ),
            "darkening_factor": self._get(
                "selection.darkening_factor",
                0.5,
                float,
            ),
        }

    def selection_style(self) -> SelectionStyleSettings:
        return SelectionStyleSettings(
            reveal_on_hover=self._get(
                "selection.style.reveal_on_hover",
                SELECTOR_USER_DEFAULTS["selection"]["style"]["reveal_on_hover"],
                bool,
            ),
            fixed_thickness=bool(
                self._get(
                    "selection.style.fixed_thickness",
                    True,
                    bool,
                )
            ),
            default_width=float(
                self._get(
                    "selection.style.default_width",
                    1.0,
                    float,
                )
            ),
            selected_width=float(
                self._get(
                    "selection.style.selected_width",
                    2.0,
                    float,
                )
            ),
            highlight_width=float(
                self._get(
                    "selection.style.highlight_width",
                    2.0,
                    float,
                )
            ),
            edge_width=float(
                self._get(
                    "selection.style.edge_width",
                    1.5,
                    float,
                )
            ),
            dash_len_ratio=float(
                self._get(
                    "selection.style.dash_len_ratio",
                    3.0,
                    float,
                )
            ),
            dash_gap_ratio=float(
                self._get(
                    "selection.style.dash_gap_ratio",
                    2.0,
                    float,
                )
            ),
            default_color=str(
                self._get(
                    "selection.style.default_color",
                    "#000000",
                    str,
                )
            ),
            selected_color=str(
                self._get(
                    "selection.style.selected_color",
                    "#FF0000",
                    str,
                )
            ),
            highlight_color=str(
                self._get(
                    "selection.style.highlight_color",
                    "#00FF00",
                    str,
                )
            ),
            edge_color=str(
                self._get(
                    "selection.style.edge_color",
                    "#FFD700",
                    str,
                )
            ),
        )

    def ui_payload(self) -> UISettingsPayload:
        return {
            "highlight_color": self._get(
                "ui.highlight_color",
                "#FF0000",
                str,
            ),
            "selection_border_width": self._get(
                "ui.selection_border_width",
                2,
                int,
            ),
        }

    def element_selector_payload(self) -> ElementSelectorSettingsPayload:
        return {
            "selection": self.selection_payload(),
            "ui": self.ui_payload(),
        }

    def apply_canvas_style(self, element_selector) -> None:
        """Apply persisted style to all presentations owned by a Selector window."""
        views = [getattr(element_selector, "canvas_view", None)]
        workspace = getattr(element_selector, "canvas_workspace", None)
        if workspace is not None:
            views.extend(pane.canvas_view for pane in workspace.panes())
        views = {id(view): view for view in views if view is not None}
        if views:
            style = self.selection_style()
            for view in views.values():
                view.set_selection_style(style)

    def apply_canvas_style_to_open_windows(self) -> None:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            for window in app.topLevelWidgets():
                self.apply_canvas_style(window)
