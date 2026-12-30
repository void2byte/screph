"""Tools of the small Canvases: one hidden tool panel for all of them, it serves the one in use.

The visible panel of the window belongs to the main Canvas and never changes with a small one.
"""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QObject

from screen_selector.local_state_service import SelectorLocalStateService
from screen_selector.selector.ui.authoring.frames.tool_controls import CanvasToolOptionsAdapter
from screen_selector.selector.ui.tools.panel import ToolsPanel


class EmbeddedTools(QObject):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.canvas = None
        self.panel = panel = ToolsPanel(
            window, translation_manager=window.translation_manager, settings_manager=window.settings_manager,
            local_state_service=SelectorLocalStateService(),
            tool_activation_guard=lambda: self.canvas is not None and self.canvas.can_switch_tool())
        panel.setObjectName("embeddedCanvasTools")
        panel.hide()
        panel.tool_preferences = window.tools_panel.tool_preferences  # pins and recent tools are of the person
        panel.canvas_palette_settings_adapter = window.tools_panel.canvas_palette_settings_adapter
        panel.click_create_applier = lambda enabled: self.canvas.set_click_create(enabled)
        panel.mode_changed.connect(self._choose)
        panel.magnetic_lasso_options_changed.connect(lambda *options: self.canvas.set_magnetic_lasso_options(*options))
        panel.relation_type_changed.connect(lambda kind: self.canvas.set_relation_type(kind))
        panel.creation_spec_changed.connect(lambda spec: self.canvas.set_universal_creation_spec(spec))

    def serve(self, canvas) -> ToolsPanel:
        if canvas is not self.canvas:
            self.release(self.canvas)
            self.canvas = canvas
            self.panel.canvas_tools_adapter = CanvasToolOptionsAdapter(
                SimpleNamespace(canvas_controller=canvas, tools_panel=self.panel))
            canvas.set_universal_creation_spec(self.panel.current_creation_spec())
            canvas.set_magnetic_lasso_options(*self.panel.magnetic_lasso_options())
            canvas.set_relation_type(self.panel.relation_type())
            canvas.mode_changed.connect(self.panel.set_current_mode_display)
            self.panel.set_current_mode_display(canvas.mode.name.lower())
        return self.panel

    def release(self, canvas) -> None:
        if canvas is not None and canvas is self.canvas:
            canvas.mode_changed.disconnect(self.panel.set_current_mode_display)
            self.canvas = self.panel.canvas_tools_adapter = None

    def _choose(self, mode: str) -> None:
        if self.canvas is not None:
            self.canvas.set_mode(mode)


__all__ = ["EmbeddedTools"]
