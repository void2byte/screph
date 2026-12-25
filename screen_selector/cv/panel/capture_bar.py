"""Borrow the Capture-owned timeline for Processing projections."""

from __future__ import annotations


def init_capture_bar(panel) -> None:
    capture_widget = getattr(panel.mw, "screen_capture_widget", None)
    if capture_widget is None:
        return

    panel._capture_widget = capture_widget
    panel._capture_model = capture_widget.controller.model
    host_changed = getattr(capture_widget, "timeline_presentation_host_changed", None)
    if host_changed is not None:
        callback = lambda host: _bind_capture_bar(panel, host)
        host_changed.connect(callback)
        panel._capture_bar_host_connection = (host_changed, callback)
    ports = getattr(panel, "context_ports", None)
    close_callbacks = getattr(ports, "close_callbacks", None)
    if isinstance(close_callbacks, list):
        close_callbacks.append(lambda: cleanup_capture_bar(panel))
    refresh_capture_bar(panel)


def _bind_capture_bar(panel, host) -> None:
    previous = getattr(panel, "capture_bar", None)
    if previous is host:
        return

    workspace = getattr(panel, "video_cv_workspace", None)
    if workspace is not None:
        workspace.bind_timeline_host(None)
    if previous is not None and getattr(previous, "timeline_metrics_source", None) is panel:
        release_metrics = getattr(previous, "set_timeline_metrics_source", None)
        if callable(release_metrics):
            release_metrics(None)

    panel.capture_bar = host
    trials = getattr(panel, "frame_trials", None)
    if trials is not None:
        trials.bind_host(host)
    if host is not None:
        bind_metrics = getattr(host, "set_timeline_metrics_source", None)
        if callable(bind_metrics):
            bind_metrics(panel)
    if workspace is not None:
        workspace.bind_timeline_host(host)


def refresh_capture_bar(panel) -> None:
    """Resolve the current Capture host after its implementation changes."""

    capture_widget = getattr(panel, "_capture_widget", None)
    getter = getattr(capture_widget, "get_timeline_presentation_host", None)
    _bind_capture_bar(panel, getter() if callable(getter) else None)


def cleanup_capture_bar(panel) -> None:
    connection = getattr(panel, "_capture_bar_host_connection", None)
    panel._capture_bar_host_connection = None
    if connection is not None:
        signal, callback = connection
        try:
            signal.disconnect(callback)
        except (RuntimeError, TypeError):
            pass
    _bind_capture_bar(panel, None)
