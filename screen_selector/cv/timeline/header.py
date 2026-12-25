"""One content-sized strip for timeline transport, navigation and selection."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QWidget
from .frame_badge import FrameBadge
from .header_controls import ACCESSORY_PLACEMENT_PROPERTY, GROUP_INNER_SPACING, tool_button
from .interval_controls import TimelinePlaybackScopePicker
from .selection_toolbar import TimelineSelectionToolbar
from .status_bar import TimelineStatusBar
from .transport_bar import TransportBar
from .zoom_controls import ZoomControls
from .presentation_toolbar import TimelinePresentationToolbar


class TimelineHeader(TransportBar):
    """Groups of the strip in reading order.

    Moving through frames comes first (recording, transport, the frame it
    shows, playback choices), then working with frames (pointer tool,
    intervals), then what the strip shows (frame filter, markers, zoom, view).
    The flow wraps only between groups; feedback text stays last.
    """

    def __init__(self, parent=None, *, controls_variant="full"):
        super().__init__(parent, controls_variant=controls_variant)
        self.setObjectName("timelineHeader")

    def _mount_items(self):
        self.frame_badge = FrameBadge(self)
        self.playback_scope_picker = TimelinePlaybackScopePicker(self)
        self.scope_section = self.playback_menu.insertSection(self.loop_action, "")
        for action in self.playback_scope_picker.actions.values():
            self.playback_menu.insertAction(self.loop_action, action)
        self.playback_menu.insertSeparator(self.loop_action)
        self.playback_scope_picker.scope_changed.connect(
            lambda _mode: self._refresh_playback_button())
        self.presentation_toolbar = TimelinePresentationToolbar(self)
        self.zoom_controls = ZoomControls(self)
        self.selection_toolbar = TimelineSelectionToolbar(self)
        # Host actions that open their own window stay on the strip. Their box
        # is one flow item, so the buttons never wrap apart; hidden while empty.
        self._accessory_buttons = []
        self._accessory_box = QWidget(self)
        self._accessory_box.setObjectName("timelineAccessoryBox")
        self._accessory_layout = QHBoxLayout(self._accessory_box)
        self._accessory_layout.setContentsMargins(0, 0, 0, 0)
        self._accessory_layout.setSpacing(GROUP_INNER_SPACING)
        self._accessory_box.hide()
        self.status_bar = TimelineStatusBar(self)
        for widget in (
            self._record_group, self._navigation_group, self.frame_badge, self._options_group,
            self.presentation_toolbar.take_tools_group(), self.selection_toolbar,
            self.presentation_toolbar, self.zoom_controls,
            self.presentation_toolbar.take_view_group(), self._accessory_box,
            self.status_bar,
        ):
            self._layout.addWidget(widget)

    def _playback_scope_summary(self):
        picker = getattr(self, "playback_scope_picker", None)
        if picker is None or not picker.group.isVisible():
            return "", False
        return picker.summary(), picker.mode != "whole"

    def retranslate_ui(self):
        super().retranslate_ui()
        self.scope_section.setText(self.tr("Что воспроизводить"))

    def set_accessory_actions(self, actions):
        """Present host-owned actions without transferring their ownership.

        An action marked for the menu joins the view menu; every other action
        gets an icon button. Buttons are reused across calls; surplus buttons
        are hidden.
        """
        actions = [action for action in actions or () if action is not None]
        in_menu = [action for action in actions
                   if action.property(ACCESSORY_PLACEMENT_PROPERTY) == "menu"]
        on_strip = [action for action in actions if action not in in_menu]
        self.presentation_toolbar.set_host_menu_actions(in_menu)
        while len(self._accessory_buttons) < len(on_strip):
            button = tool_button(self._accessory_box, "timelineAccessoryButton")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            self._accessory_layout.addWidget(button)
            self._accessory_buttons.append(button)
        for index, button in enumerate(self._accessory_buttons):
            action = on_strip[index] if index < len(on_strip) else None
            if action is not None:
                button.setDefaultAction(action)
                button.setAccessibleName(action.text())
            button.setVisible(action is not None)
        self._accessory_box.setVisible(bool(on_strip))

    def set_compact_mode(self, enabled=True):
        super().set_compact_mode(enabled)
        for widget in (self.frame_badge, self.zoom_controls,
                       self.selection_toolbar, self.presentation_toolbar, self.status_bar):
            widget.set_compact_mode(enabled)
