"""Preferences and tools project onto the single timeline state owned by the host."""
from bisect import bisect_left, bisect_right
from copy import deepcopy
from weakref import ref

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit

from ui_common.keyboard_keys import command_key
from .settings import PRESENTATION_FIELDS, TimelineSettingsError, update_timeline_settings


class TimelinePresentationController(QObject):
    def __init__(self, host, settings):
        super().__init__(host)
        self._host_ref = ref(host)
        self.settings = settings
        self._catalog = ()
        self._applied_mode = None
        self._applying = False
        self._closed = False
        self._dialog = None
        self._marker_key = None
        self._markers = ()
        self._track_pan_origin = None
        toolbar = host.header_bar.presentation_toolbar
        toolbar.presentation_mode_requested.connect(lambda mode: self._ui_change(self.set_presentation_mode, mode))
        toolbar.interaction_tool_requested.connect(lambda tool: self._ui_change(self.set_interaction_tool, tool))
        toolbar.previous_marker_requested.connect(lambda: self.jump_marker(-1))
        toolbar.next_marker_requested.connect(lambda: self.jump_marker(1))
        toolbar.tracks_requested.connect(self.show_track_preferences)
        toolbar.live_hover_preview_toggled.connect(
            lambda enabled: self._ui_change(self.set_live_hover_preview, enabled))
        toolbar.hover_popup_preview_toggled.connect(
            lambda enabled: self._ui_change(self.set_hover_popup_preview, enabled))
        toolbar.thumbnail_markup_toggled.connect(
            lambda enabled: self._ui_change(self.set_thumbnail_markup, enabled))
        host.track_layer.selected_track_changed.connect(self.refresh)
        host.track_layer.track_header_width_changed.connect(host.timeline_canvas.set_track_header_width)
        host.track_layer.viewport_pan_requested.connect(self._pan_tracks)
        for surface in (host.timeline_canvas, host.track_layer):
            surface.installEventFilter(self)

    def apply_settings(self, settings):
        """Call after assigning this controller to the host, and on owner reload."""
        self.settings = settings
        host = self._host_ref()
        if self._closed or host is None or self._applying:
            return
        self._applying = True
        try:
            if self._applied_mode != settings.presentation_mode:
                self._applied_mode = settings.presentation_mode
                host.set_compact_mode(settings.presentation_mode != "expanded")
                host.set_hover_expansion_enabled(settings.presentation_mode == "on_hover")
                if settings.presentation_mode != "on_hover":
                    host.set_hover_expanded(settings.presentation_mode == "expanded")
            host.timeline_canvas.set_interaction_tool(settings.interaction_tool)
            host.track_layer.set_interaction_tool(settings.interaction_tool)
            host.set_live_hover_preview(settings.live_hover_preview)
            host.set_hover_popup_preview(settings.hover_popup_preview)
            host.set_thumbnail_markup_enabled(settings.thumbnail_markup)
        finally:
            self._applying = False
        self.refresh()

    def project_tracks(self, slices):
        """Called on unfiltered tab-owned slices, before the host caches them."""
        slices = tuple(slices)
        self._catalog = tuple(track.descriptor for track in slices)
        order = {track_id: index for index, track_id in enumerate(self.settings.track_order)}
        original_order = {track.descriptor.track_id: index for index, track in enumerate(slices)}
        hidden = set(self.settings.hidden_tracks)
        return sorted(
            (track for track in slices if track.descriptor.track_id not in hidden),
            key=lambda track: order.get(track.descriptor.track_id, len(order) + original_order[track.descriptor.track_id]),
        )

    def track_descriptors(self):
        return self._catalog

    def _commit(self, transform):
        saved = update_timeline_settings(transform)
        for key in PRESENTATION_FIELDS:
            setattr(self.settings, key, deepcopy(getattr(saved, key)))
        self._marker_key = None
        self.apply_settings(self.settings)
        host = self._host_ref()
        host._invalidate_track_slice_cache("presentation_preferences")
        host._refresh_ui()

    def set_presentation_mode(self, mode):
        self._commit(lambda current: {**current, "presentation_mode": mode})

    def set_interaction_tool(self, tool):
        host = self._host_ref()
        if (host.timeline_canvas.interaction_mode != host.timeline_canvas.INTERACTION_IDLE
                or host.track_layer.pointer_interaction_active):
            self.refresh()
            return
        self._commit(lambda current: {**current, "interaction_tool": tool})

    def set_live_hover_preview(self, enabled):
        self._commit(lambda current: {**current, "live_hover_preview": enabled})

    def set_hover_popup_preview(self, enabled):
        self._commit(lambda current: {**current, "hover_popup_preview": enabled})

    def set_thumbnail_markup(self, enabled):
        self._commit(lambda current: {**current, "thumbnail_markup": enabled})

    def set_track_layout(self, order, hidden):
        self._commit(lambda current: {**current, "track_order": list(order),
                                    "hidden_tracks": list(hidden), "active_track_profile": ""})

    def save_track_profile(self, name, order, hidden):
        name = name.strip()
        def transform(current):
            profiles = deepcopy(current["track_profiles"])
            profiles[name] = {"order": list(order), "hidden": list(hidden)}
            return {**current, "track_profiles": profiles, "active_track_profile": name,
                    "track_order": list(order), "hidden_tracks": list(hidden)}
        self._commit(transform)

    def apply_track_profile(self, name):
        def transform(current):
            profile = current["track_profiles"].get(name)
            if profile is None:
                raise TimelineSettingsError("timeline.settings.track_profile_missing")
            return {**current, "track_order": profile["order"], "hidden_tracks": profile["hidden"],
                    "active_track_profile": name}
        self._commit(transform)

    def delete_track_profile(self, name):
        def transform(current):
            profiles = deepcopy(current["track_profiles"])
            profiles.pop(name, None)
            return {**current, "track_profiles": profiles,
                    "active_track_profile": "" if current["active_track_profile"] == name else current["active_track_profile"]}
        self._commit(transform)

    def _marker_frames(self):
        host = self._host_ref()
        track_id = host.track_layer.selected_track_id
        projection = host.frame_projection
        key = (track_id, host.track_layer.track_display_generation, projection.generation)
        if key != self._marker_key:
            self._marker_key = key
            count = host._state.frame_count
            frames = host.timeline_marker_frames(track_id) if track_id else ()
            self._markers = tuple(sorted({int(frame) for frame in frames
                                          if 0 <= int(frame) < count and projection.contains(int(frame))}))
        return self._markers

    def refresh(self, *_args):
        host = self._host_ref()
        if self._closed or self._applying or host is None or host._cleanup_started:
            return
        frames = self._marker_frames()
        state = host._state
        available = state.can_scrub and state.frame_count > 0 and host._recording_state not in {"starting", "recording"}
        title = next((descriptor.title for descriptor in self._catalog
                      if descriptor.track_id == host.track_layer.selected_track_id), "")
        host.header_bar.presentation_toolbar.sync(
            self.settings.presentation_mode, self.settings.interaction_tool,
            available and bisect_left(frames, state.current_frame) > 0,
            available and bisect_right(frames, state.current_frame) < len(frames), title,
            live_hover_preview=self.settings.live_hover_preview,
            hover_popup_preview=self.settings.hover_popup_preview,
            thumbnail_markup=self.settings.thumbnail_markup,
            thumbnail_markup_available=host.has_thumbnail_markup_source(),
        )
        host.timeline_canvas.set_track_header_width(host.track_layer.track_header_width())

    def jump_marker(self, direction):
        host = self._host_ref()
        frames = self._marker_frames()
        current = host._state.current_frame
        index = bisect_right(frames, current) if direction > 0 else bisect_left(frames, current) - 1
        if 0 <= index < len(frames):
            host._on_canvas_go_to_frame_requested(frames[index])
        self.refresh()

    def eventFilter(self, watched, event):
        if getattr(self, "_closed", True):
            return False
        host = self._host_ref()
        if host is None:
            return False
        if watched is host.track_layer and event.type() == QEvent.Type.MouseButtonPress:
            self._track_pan_origin = host.track_layer.visible_frame_range()
        if event.type() != QEvent.Type.KeyPress:
            return False
        focus = QApplication.focusWidget()
        if (QApplication.activeModalWidget() is not None or isinstance(focus,
                (QLineEdit, QAbstractSpinBox, QTextEdit, QPlainTextEdit, QComboBox))):
            return False
        key = command_key(event)
        if event.modifiers() == Qt.KeyboardModifier.NoModifier and key in {Qt.Key.Key_V, Qt.Key.Key_H}:
            self._ui_change(self.set_interaction_tool, "selection" if key == Qt.Key.Key_V else "navigation")
        elif key == Qt.Key.Key_M and event.modifiers() in {
                Qt.KeyboardModifier.ShiftModifier,
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier}:
            self.jump_marker(-1 if event.modifiers() & Qt.KeyboardModifier.ControlModifier else 1)
        else:
            return False
        event.accept()
        return True

    def _pan_tracks(self, delta):
        host = self._host_ref()
        projection = host.frame_projection
        if self._track_pan_origin is None or not projection.display_count:
            return
        start, end = self._track_pan_origin
        start, end = projection.position_of_frame(start), projection.position_of_frame(end)
        span = end - start
        new_start = max(0, min(start + delta, projection.display_count - span - 1))
        host.timeline_canvas.set_visible_range(projection.frame_at_position(new_start),
                                              projection.frame_at_position(new_start + span))

    def _ui_change(self, method, *args):
        try:
            method(*args)
        except TimelineSettingsError:
            host = self._host_ref()
            host.warning_emitted.emit(self.tr("Не удалось сохранить настройки таймлайна. Проверьте доступ к настройкам."))
            self.refresh()

    def show_track_preferences(self):
        from .track_preferences import TimelineTrackPreferences
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        dialog = TimelineTrackPreferences(self, self._host_ref())
        self._dialog = dialog
        dialog.finished.connect(self._dialog_finished)
        dialog.open()

    def _dialog_finished(self, _result):
        dialog, self._dialog = self._dialog, None
        if dialog is not None:
            dialog.deleteLater()

    def cleanup(self):
        self._closed = True
        host = self._host_ref()
        for surface in (host.timeline_canvas, host.track_layer):
            surface.removeEventFilter(self)
        if self._dialog is not None:
            self._dialog.close()
