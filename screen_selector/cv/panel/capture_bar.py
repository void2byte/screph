"""Связка CV-панели с таймлайном и состоянием записи capture-виджета."""

from screen_selector.cv.timeline.integration import (
    TimelineHostContext,
    TimelineImplementationFactory,
)


def init_capture_bar(panel) -> None:
    capture_widget = getattr(panel.mw, "screen_capture_widget", None)
    if capture_widget is None:
        return

    panel._capture_widget = capture_widget
    panel._capture_model = capture_widget.controller.model
    _create_capture_bar(panel)

    capture_widget.recording_started.connect(
        lambda *_: set_capture_recording_state(panel, "recording")
    )
    capture_widget.recording_paused.connect(
        lambda *_: set_capture_recording_state(panel, "paused")
    )
    capture_widget.recording_resumed.connect(
        lambda *_: set_capture_recording_state(panel, "recording")
    )
    capture_widget.recording_stopped.connect(
        lambda *_: set_capture_recording_state(panel, "stopped")
    )

    update_capture_bar_from_model(panel)


def _build_timeline_context(panel) -> TimelineHostContext:
    return TimelineHostContext(
        host_id="cv-panel-capture-bar",
        source_type=get_capture_source_type(panel),
        parent_widget=panel,
        playback_backend=getattr(panel._capture_widget.controller, "playback_controller", None),
        frame_source=panel._capture_model,
        settings_provider=None,
    )


def _create_capture_bar(panel) -> None:
    panel._capture_bar_adapter = TimelineImplementationFactory().create_capture_timeline(
        panel,
        _build_timeline_context(panel),
    )
    panel.capture_bar = panel._capture_bar_adapter.widget()
    panel._capture_bar_adapter.bind()
    _mount_capture_bar(panel)
    _apply_timeline_runtime_feedback(panel)
    _connect_optional_signal(
        panel.capture_bar,
        "record_clicked",
        panel._capture_widget.start_recording,
    )
    _connect_optional_signal(
        panel.capture_bar,
        "pause_clicked",
        panel._capture_widget.pause_recording,
    )
    _connect_optional_signal(
        panel.capture_bar,
        "stop_clicked",
        panel._capture_widget.stop_recording,
    )


def _mount_capture_bar(panel) -> None:
    host_layout = getattr(panel, "capture_bar_host_layout", None)
    host_widget = getattr(panel, "capture_bar_host", None)
    if host_layout is None or host_widget is None:
        return
    while host_layout.count():
        item = host_layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
    if panel.capture_bar is not None:
        host_layout.addWidget(panel.capture_bar)
        host_widget.setVisible(True)
    else:
        host_widget.setVisible(False)


def refresh_capture_bar(panel) -> None:
    if getattr(panel, "_capture_widget", None) is None:
        init_capture_bar(panel)
        return
    previous_adapter = getattr(panel, "_capture_bar_adapter", None)
    previous_bar = getattr(panel, "capture_bar", None)
    if previous_adapter is not None:
        previous_adapter.cleanup()
    elif previous_bar is not None:
        previous_bar.setParent(None)
    panel._capture_bar_adapter = None
    panel.capture_bar = None
    _create_capture_bar(panel)
    update_capture_bar_from_model(panel)
    _apply_timeline_runtime_feedback(panel)


def _connect_optional_signal(widget, signal_name: str, handler) -> None:
    signal = getattr(widget, signal_name, None)
    if signal is not None and hasattr(signal, "connect"):
        signal.connect(handler)


def _apply_timeline_runtime_feedback(panel) -> None:
    report = getattr(getattr(panel, "_capture_bar_adapter", None), "validation_report", None)
    host_widget = getattr(panel, "capture_bar_host", None)
    message = ""
    if report is not None and not bool(getattr(report, "is_valid", True)):
        message = str(getattr(report, "summary", "") or "").strip()
    for widget in (host_widget, getattr(panel, "capture_bar", None)):
        if widget is not None:
            widget.setToolTip(message)


def get_capture_source_type(panel) -> str:
    if not panel._capture_model:
        return "screen"
    source_settings = getattr(panel._capture_model, "source_settings", None)
    if source_settings is not None:
        source_type = getattr(source_settings, "source_type", None)
        if source_type:
            return str(source_type)
    capture_settings = getattr(panel._capture_model, "capture_settings", None)
    source_settings = getattr(capture_settings, "source_settings", None)
    if source_settings is not None:
        source_type = getattr(source_settings, "source_type", None)
        if source_type:
            return str(source_type)
    return "screen"


def set_capture_recording_state(panel, state: str) -> None:
    if not panel.capture_bar:
        return
    setter = getattr(panel.capture_bar, "set_recording_state", None)
    if callable(setter):
        setter(state)


def update_capture_bar_from_model(panel) -> None:
    if not panel._capture_model or not panel.capture_bar:
        return
    if panel._capture_bar_adapter is not None:
        panel._capture_bar_adapter.sync_from_backend()
        return
    frame_count = panel._capture_model.get_frame_count()
    current_frame = get_capture_current_frame_index(panel)
    updater = getattr(panel.capture_bar, "update_timeline", None)
    if callable(updater):
        updater(current_frame, frame_count)


def get_capture_current_frame_index(panel) -> int:
    if not panel._capture_model:
        return 0
    if panel._capture_model.frame_manager.has_external_source():
        return 0
    return panel._capture_model.get_current_frame_number()


def on_capture_frame_count_changed(panel, frame_count: int) -> None:
    del frame_count
    if not panel.capture_bar:
        return
    if panel._capture_bar_adapter is not None:
        panel._capture_bar_adapter.sync_from_backend()
        return
    current_frame = get_capture_current_frame_index(panel)
    updater = getattr(panel.capture_bar, "update_timeline", None)
    if callable(updater):
        updater(current_frame, panel._capture_model.get_frame_count())


def on_capture_current_frame_changed(panel, frame_index: int) -> None:
    if not panel.capture_bar:
        return
    if panel._capture_bar_adapter is not None:
        panel._capture_bar_adapter.sync_from_backend()
        return
    updater = getattr(panel.capture_bar, "update_timeline_position", None)
    if callable(updater):
        updater(frame_index)
