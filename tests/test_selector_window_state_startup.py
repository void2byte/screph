import base64
import json

from PySide6.QtCore import Qt

from settings_core.issues import get_settings_issue_reporter
from screen_selector.selector.ui.shell import window_state


class _DummyWindow:
    def __init__(self):
        self._state = Qt.WindowState.WindowNoState
        self.set_window_state_calls = []
        self.show_maximized_calls = 0
        self.restore_geometry_calls = 0
        self.restore_state_calls = 0
        self._width = 1200
        self._height = 800
        self.visible = True
        self.resize_docks_calls = []

    def windowState(self):
        return self._state

    def setWindowState(self, state):
        self._state = state
        self.set_window_state_calls.append(state)

    def showMaximized(self):
        self.show_maximized_calls += 1

    def restoreGeometry(self, _geometry):
        self.restore_geometry_calls += 1

    def setCorner(self, _corner, _area):
        pass

    def restoreState(self, _state):
        self.restore_state_calls += 1

    def width(self):
        return self._width

    def height(self):
        return self._height

    def isVisible(self):
        return self.visible

    def resizeDocks(self, docks, sizes, orientation):
        self.resize_docks_calls.append((docks, sizes, orientation))


def _selector_state_path(tmp_path):
    return tmp_path / "local_state" / "selector_layout.json"


def _write_selector_state(tmp_path, payload):
    target = _selector_state_path(tmp_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload), encoding="utf-8")
    return target


def _load_selector_state(tmp_path):
    return json.loads(_selector_state_path(tmp_path).read_text(encoding="utf-8"))


def test_load_window_state_marks_window_maximized_without_showing(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        window_state.QTimer,
        "singleShot",
        lambda *_args, **_kwargs: None,
    )

    window = _DummyWindow()

    window_state.load_window_state(window)

    assert window.show_maximized_calls == 0
    assert window.set_window_state_calls
    assert (
        window.set_window_state_calls[-1] & Qt.WindowState.WindowMaximized
        == Qt.WindowState.WindowMaximized
    )


def test_load_window_state_corrupt_local_state_reports_and_resets(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        window_state.QTimer,
        "singleShot",
        lambda *_args, **_kwargs: None,
    )
    reporter = get_settings_issue_reporter()
    reporter.clear()

    target = _selector_state_path(tmp_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{ broken json", encoding="utf-8")

    window = _DummyWindow()

    try:
        window_state.load_window_state(window)

        assert window.show_maximized_calls == 0
        assert window.set_window_state_calls
        assert any(
            issue.key == "selector.local_state.load" for issue in reporter.issues()
        )
        assert _load_selector_state(tmp_path) == {}
    finally:
        reporter.clear()


def test_load_window_state_skips_stale_saved_layout(monkeypatch, tmp_path):
    captured = []
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        window_state,
        "report_settings_default_fallback",
        lambda **kwargs: captured.append(kwargs),
    )
    monkeypatch.setattr(
        window_state.QTimer,
        "singleShot",
        lambda *_args, **_kwargs: None,
    )

    _write_selector_state(
        tmp_path,
        {
            "local_state": {
                "selector": {
                    "layout": {
                        "state": base64.b64encode(b"legacy-state").decode("ascii"),
                        "tools_width": 640,
                        "info_width": 520,
                        "capture_height": 500,
                        "version": window_state._LAYOUT_VERSION - 1,
                    }
                }
            }
        },
    )

    window = _DummyWindow()

    window_state.load_window_state(window)

    payload = _load_selector_state(tmp_path)
    layout = payload["local_state"]["selector"]["layout"]
    assert window.restore_state_calls == 0
    assert "state" not in layout
    assert "tools_width" not in layout
    assert "info_width" not in layout
    assert "capture_height" not in layout
    assert layout["version"] == window_state._LAYOUT_VERSION
    assert captured
    assert captured[0]["key"] == "selector.layout.state_version_mismatch"


def test_load_window_state_reports_and_clears_invalid_saved_sizes(
    monkeypatch,
    tmp_path,
):
    captured = []
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        window_state,
        "report_settings_default_fallback",
        lambda **kwargs: captured.append(kwargs),
    )
    monkeypatch.setattr(
        window_state.QTimer,
        "singleShot",
        lambda _delay, callback: callback(),
    )

    _write_selector_state(
        tmp_path,
        {
            "local_state": {
                "selector": {
                    "layout": {
                        "version": window_state._LAYOUT_VERSION,
                        "state": base64.b64encode(b"valid-state").decode("ascii"),
                        "tools_width": 20,
                        "info_width": 900,
                        "capture_height": 9999,
                    }
                }
            }
        },
    )

    window = _DummyWindow()

    window_state.load_window_state(window)

    payload = _load_selector_state(tmp_path)
    layout = payload["local_state"]["selector"]["layout"]
    assert "tools_width" not in layout
    assert "info_width" not in layout
    assert "capture_height" not in layout
    assert layout["version"] == window_state._LAYOUT_VERSION
    assert any(
        item["key"] == "selector.layout.saved_sizes_reset" for item in captured
    )


def test_cap_combined_side_dock_widths_preserves_center_space():
    window = _DummyWindow()
    tools_width, info_width = window_state._cap_combined_side_dock_widths(
        window,
        700,
        650,
    )

    assert tools_width >= window_state._MIN_DOCK_WIDTH
    assert info_width >= window_state._MIN_DOCK_WIDTH
    assert (
        tools_width + info_width
        <= window.width() - window_state._minimum_center_width(window)
    )


def test_missing_capture_height_resolves_to_visible_working_height():
    window = _DummyWindow()

    resolution = window_state._resolve_dock_sizes(
        window,
        window_state.SelectorWindowLayoutState(
            version=window_state._LAYOUT_VERSION,
        ),
    )

    assert resolution.capture_height == 240
    assert resolution.capture_height >= window_state._MIN_CAPTURE_HEIGHT
    assert (
        resolution.capture_height
        <= window.height() - window_state._minimum_center_height(window)
    )


def test_finalize_window_state_after_show_defers_layout_until_visible(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    scheduled = []
    monkeypatch.setattr(
        window_state.QTimer,
        "singleShot",
        lambda delay, owner, callback: scheduled.append((delay, owner, callback)),
    )

    window = _DummyWindow()
    service = object()
    layout_state = window_state.SelectorWindowLayoutState(
        tools_width=280,
        info_width=300,
        capture_height=None,
        version=window_state._LAYOUT_VERSION,
    )
    window._pending_window_layout_restore = (service, layout_state, True)

    window_state.finalize_window_state_after_show(window)

    assert [(delay, owner) for delay, owner, _callback in scheduled] == [(0, window), (100, window)]
    assert not hasattr(window, "_pending_window_layout_restore")

    window.visible = False
    for _, _, callback in scheduled:
        callback()
    assert window.resize_docks_calls == []


def test_false_qt_restore_results_trigger_fallback_and_clear_layout(
    monkeypatch,
    tmp_path,
):
    captured = []
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        window_state,
        "report_settings_default_fallback",
        lambda **kwargs: captured.append(kwargs),
    )
    monkeypatch.setattr(
        window_state.QTimer,
        "singleShot",
        lambda *_args, **_kwargs: None,
    )
    _write_selector_state(
        tmp_path,
        {
            "local_state": {
                "selector": {
                    "layout": {
                        "version": window_state._LAYOUT_VERSION,
                        "geometry": base64.b64encode(b"bad-geometry").decode("ascii"),
                        "state": base64.b64encode(b"bad-state").decode("ascii"),
                    }
                }
            }
        },
    )

    class _RejectingWindow(_DummyWindow):
        def restoreGeometry(self, _geometry):
            self.restore_geometry_calls += 1
            return False

        def restoreState(self, _state):
            self.restore_state_calls += 1
            return False

    window = _RejectingWindow()

    window_state.load_window_state(window)

    assert window.restore_geometry_calls == 1
    assert window.restore_state_calls == 1
    assert window.set_window_state_calls
    assert {
        item["key"] for item in captured
    } >= {
        "selector.layout.geometry_restore_failed",
        "selector.layout.state_restore_failed",
    }
    layout = _load_selector_state(tmp_path)["local_state"]["selector"]["layout"]
    assert "state" not in layout


def test_capture_dock_yields_to_canvas_in_short_window_and_keeps_preference(qtbot):
    from PySide6.QtWidgets import QDockWidget, QMainWindow, QWidget

    window = QMainWindow()
    qtbot.addWidget(window)
    window.setCentralWidget(QWidget(window))
    dock = QDockWidget("capture", window)
    dock.setObjectName("capture_dock")
    dock.setWidget(QWidget(dock))
    dock.setMinimumHeight(window_state._MIN_CAPTURE_HEIGHT)
    window.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    window.capture_dock = dock
    window.resize(1000, 1000)
    window.show()
    qtbot.waitExposed(window)

    share = window_state._capture_dock_share(window)
    share.set_preferred(400)
    qtbot.waitUntil(lambda: abs(dock.height() - 400) <= 2)

    window.resize(1000, 520)
    shared = lambda: window.centralWidget().height() + dock.height()  # noqa: E731
    qtbot.waitUntil(lambda: dock.height() <= shared() // 2 + 2)
    assert dock.height() < 400
    assert share.preferred_height() == 400

    window.resize(1000, 1000)
    qtbot.waitUntil(lambda: abs(dock.height() - 400) <= 2)
    assert share.preferred_height() == 400
