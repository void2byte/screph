from PySide6.QtCore import QSettings, Qt, QTimer

_ORG = "Screph"
_APP = "SimplifiedSelector"

_KEY_GEOMETRY = "MainWindow/geometry"
_KEY_STATE = "MainWindow/state"

_KEY_TOOLS_WIDTH = "tools_dock/width"
_KEY_INFO_WIDTH = "info_dock/width"
_KEY_CAPTURE_HEIGHT = "capture_dock/height"


def _to_int(value):
    if value is None:
        return None
    try:
        return int(value)
    except Exception:
        try:
            return int(str(value))
        except Exception:
            return None


def _read_int(settings, key):
    return _to_int(settings.value(key))


def _safe_main_window_width(mw):
    try:
        return int(mw.width())
    except Exception:
        return 0


def _normalize_dock_width(mw, width):
    if width is None:
        return None
    if width < 80:
        return None
    w = _safe_main_window_width(mw)
    if w <= 0:
        return width
    if width > max(200, int(w * 0.9)):
        return None
    return width


def _default_tools_width(mw):
    try:
        return int(mw.tools_panel.sizeHint().width())
    except Exception:
        return 200


def _default_info_width(mw):
    try:
        return int(mw.info_panel_widget.sizeHint().width())
    except Exception:
        return 320


def _mark_window_maximized(mw):
    try:
        current_state = mw.windowState()
    except Exception:
        current_state = Qt.WindowState.WindowNoState
    try:
        mw.setWindowState(current_state | Qt.WindowState.WindowMaximized)
    except Exception:
        pass


def _apply_dock_sizes(mw, settings):
    tools_dock = getattr(mw, "tools_dock", None)
    info_dock = getattr(mw, "info_dock", None)
    capture_dock = getattr(mw, "capture_dock", None)

    tools_width = _normalize_dock_width(
        mw, _read_int(settings, _KEY_TOOLS_WIDTH)
    ) or _default_tools_width(mw)
    info_width = _normalize_dock_width(
        mw, _read_int(settings, _KEY_INFO_WIDTH)
    ) or _default_info_width(mw)
    capture_height = _read_int(settings, _KEY_CAPTURE_HEIGHT)

    try:
        if tools_dock is not None and hasattr(mw, "resizeDocks"):
            mw.resizeDocks([tools_dock], [int(tools_width)], Qt.Orientation.Horizontal)
        if info_dock is not None and hasattr(mw, "resizeDocks"):
            mw.resizeDocks([info_dock], [int(info_width)], Qt.Orientation.Horizontal)
    except Exception:
        pass

    if capture_height is not None and capture_height > 0 and capture_dock is not None:
        try:
            if hasattr(mw, "resizeDocks"):
                mw.resizeDocks(
                    [capture_dock], [int(capture_height)], Qt.Orientation.Vertical
                )
            else:
                capture_dock.resize(capture_dock.width(), int(capture_height))
        except Exception:
            pass


def load_window_state(mw):
    try:
        settings = QSettings(_ORG, _APP)

        geometry = settings.value(_KEY_GEOMETRY)
        if geometry is not None:
            try:
                mw.restoreGeometry(geometry)
            except Exception:
                pass
        else:
            _mark_window_maximized(mw)

        state = settings.value(_KEY_STATE)
        if state is not None:
            try:
                mw.restoreState(state)
            except Exception:
                pass

        try:
            QTimer.singleShot(0, lambda: _apply_dock_sizes(mw, settings))
            QTimer.singleShot(50, lambda: _apply_dock_sizes(mw, settings))
        except Exception:
            _apply_dock_sizes(mw, settings)
    except Exception:
        _mark_window_maximized(mw)


def save_window_state(mw):
    try:
        settings = QSettings(_ORG, _APP)
        try:
            settings.setValue(_KEY_GEOMETRY, mw.saveGeometry())
            settings.setValue(_KEY_STATE, mw.saveState())
        except Exception:
            pass

        try:
            tools_dock = getattr(mw, "tools_dock", None)
            info_dock = getattr(mw, "info_dock", None)
            capture_dock = getattr(mw, "capture_dock", None)

            if tools_dock is not None:
                try:
                    tools_width = int(getattr(mw, "tools_panel").width())
                except Exception:
                    tools_width = int(tools_dock.width())
                settings.setValue(_KEY_TOOLS_WIDTH, tools_width)
            if info_dock is not None:
                try:
                    info_width = int(getattr(mw, "info_panel_widget").width())
                except Exception:
                    info_width = int(info_dock.width())
                settings.setValue(_KEY_INFO_WIDTH, info_width)
            if capture_dock is not None:
                settings.setValue(_KEY_CAPTURE_HEIGHT, int(capture_dock.height()))
        except Exception:
            pass

        try:
            settings.sync()
        except Exception:
            pass
    except Exception:
        pass
