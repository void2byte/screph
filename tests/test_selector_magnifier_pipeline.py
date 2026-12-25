"""Tests for the canvas→probe→magnifier data pipeline.

The magnifier should:
1. Receive a CanvasImageSource from canvas_controller.source_image_changed.
2. Receive a PixelProbe each time the mouse moves over the canvas (inspection_pointer_signal).
3. Follow the cursor position only while hovering over the canvas widget,
   NOT globally across the entire screen.
4. Show pixel data (not "No image") once both source and probe are set.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.selector.application.image_inspection_controller import (
    ImageInspectionController,
)
from screen_selector.selector.application.magnifier_overlay_provider import (
    CanvasMagnifierOverlayProvider,
    MagnifierOverlaySnapshot,
)
from screen_selector.selector.application.pixel_sampler import PixelSampler
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.pixel_probe import PixelProbe
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from screen_selector.selector.ui.image_inspection.magnifier_host import MagnifierHost
from screen_selector.selector.ui.image_inspection.magnifier_view import MagnifierView
from screen_selector.selector.ui.image_inspection.panel import ImageInspectionPanel
from screen_selector.selector.ui.shell.main_window_setup import (
    _restore_magnifier_visibility_from_settings,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


_PANEL_OWNER: QWidget | None = None


def _panel() -> ImageInspectionPanel:
    """Keep panel ownership stable across tests under PySide 6.6/offscreen."""
    global _PANEL_OWNER
    _app()
    if _PANEL_OWNER is None:
        _PANEL_OWNER = QWidget()
    return ImageInspectionPanel(parent=_PANEL_OWNER)


def _make_source(w: int = 4, h: int = 4) -> CanvasImageSource:
    """2-colour test image: pixel (0,0)=red, rest=blue."""
    image = QImage(w, h, QImage.Format.Format_RGBA8888)
    image.fill(QColor(0, 0, 255, 255))
    image.setPixelColor(0, 0, QColor(255, 0, 0, 255))
    return CanvasImageSource.from_qimage(image, source_ref="test.png")


def _fake_mouse_move_event(x: float = 1.0, y: float = 1.0) -> MagicMock:
    """Return a mock QMouseEvent with .position() returning QPointF(x, y)."""
    ev = MagicMock(spec=QMouseEvent)
    ev.position.return_value = QPointF(x, y)
    return ev


def _canvas_view(scale: float = 1.0) -> CanvasWidgetView:
    """Use the real Qt lifetime and viewport notifications for inspection."""
    _app()
    view = CanvasWidgetView()
    view.set_scale_factor(scale)
    return view


def _fake_canvas_controller(source: CanvasImageSource) -> MagicMock:
    ctrl = MagicMock()
    ctrl.image_source = source
    return ctrl


# ---------------------------------------------------------------------------
# 1. PixelSampler reads correct pixel
# ---------------------------------------------------------------------------

def test_sampler_reads_correct_pixel_at_origin():
    source = _make_source()
    probe = PixelSampler().sample(source, QPointF(0.0, 0.0))

    assert probe.available is True
    assert probe.inside_image is True
    assert probe.rgba == (255, 0, 0, 255)
    assert probe.source_ref == "test.png"


def test_sampler_reads_non_origin_pixel():
    source = _make_source()
    # pixel (1,0) is blue
    probe = PixelSampler().sample(source, QPointF(1.0, 0.0))

    assert probe.rgba == (0, 0, 255, 255)


def test_sampler_returns_outside_probe_for_negative_position():
    source = _make_source()
    probe = PixelSampler().sample(source, QPointF(-1.0, 0.0))

    assert probe.inside_image is False
    assert probe.rgba is None


# ---------------------------------------------------------------------------
# 2. ImageInspectionController: canvas mouse-move → probe_changed signal
# ---------------------------------------------------------------------------

def test_inspection_controller_emits_probe_on_canvas_move():
    source = _make_source()
    canvas_view = _canvas_view()
    canvas_ctrl = _fake_canvas_controller(source)

    _app()
    controller = ImageInspectionController(
        canvas_view=canvas_view,
        canvas_controller=canvas_ctrl,
    )

    live_received: list[PixelProbe] = []
    stable_received: list[PixelProbe] = []
    controller.live_probe_changed.connect(live_received.append)
    controller.probe_changed.connect(stable_received.append)

    # Simulate mouse move over canvas at pixel (0, 0)
    ev = _fake_mouse_move_event(0.0, 0.0)
    controller.handle_canvas_mouse_move(ev)

    assert len(live_received) == 1
    assert live_received[0].inside_image is True
    assert live_received[0].rgba == (255, 0, 0, 255)
    assert stable_received == []
    assert controller._stable_hover_timer.interval() == 500

    controller._publish_pending_stable_probe()

    assert len(stable_received) == 1
    assert stable_received[0].inside_image is True
    assert stable_received[0].rgba == (255, 0, 0, 255)


def test_inspection_controller_emits_outside_probe_on_canvas_leave():
    source = _make_source()
    canvas_view = _canvas_view()
    canvas_ctrl = _fake_canvas_controller(source)

    _app()
    controller = ImageInspectionController(
        canvas_view=canvas_view,
        canvas_controller=canvas_ctrl,
    )

    # Seed with an inside-image probe
    ev = _fake_mouse_move_event(0.0, 0.0)
    controller.handle_canvas_mouse_move(ev)

    received: list[PixelProbe] = []
    controller.live_probe_changed.connect(received.append)
    controller.handle_canvas_leave()

    assert len(received) == 1
    assert received[0].inside_image is False


def test_inspection_controller_keeps_stable_probe_on_canvas_leave():
    source = _make_source()
    canvas_view = _canvas_view()
    canvas_ctrl = _fake_canvas_controller(source)

    _app()
    controller = ImageInspectionController(
        canvas_view=canvas_view,
        canvas_controller=canvas_ctrl,
    )

    controller.handle_canvas_mouse_move(_fake_mouse_move_event(0.0, 0.0))
    controller._publish_pending_stable_probe()
    stable = controller.current_probe
    assert stable.inside_image is True

    received: list[PixelProbe] = []
    controller.probe_changed.connect(received.append)
    controller.handle_canvas_leave()

    assert received == []
    assert controller.current_probe is stable
    assert controller.live_probe.inside_image is False


def test_inspection_controller_returns_error_probe_when_no_source():
    canvas_view = _canvas_view()
    canvas_ctrl = MagicMock()
    canvas_ctrl.image_source = None  # no image loaded

    _app()
    controller = ImageInspectionController(
        canvas_view=canvas_view,
        canvas_controller=canvas_ctrl,
    )

    ev = _fake_mouse_move_event(0.0, 0.0)
    controller.handle_canvas_mouse_move(ev)

    # The probe must not raise; last probe should indicate no source
    probe = controller.current_probe
    assert probe.available is False or probe.inside_image is False or probe.error_code


# ---------------------------------------------------------------------------
# 3. panel.set_source → magnifier_view receives the source
# ---------------------------------------------------------------------------

def test_panel_set_source_propagates_to_magnifier_view():
    _app()
    panel = _panel()
    source = _make_source()

    panel.set_source(source)

    assert panel.magnifier_view._source is source
    panel.cleanup()
    panel.close()
    panel.deleteLater()


def test_toggle_magnifier_persists_enabled_setting():
    """The left-panel magnifier button must survive selector restarts."""
    _app()
    source = _make_source()

    class _Settings:
        def __init__(self):
            self.calls = []

        def set_setting(self, key, value):
            self.calls.append((key, value))
            return True

    class _Host:
        def __init__(self):
            self.activation_count = 0

        def activate_follow_cursor(self):
            self.activation_count += 1

    class _Panel:
        def __init__(self):
            self.magnifier_host = _Host()
            self.source = None
            self.visible = None

        def set_source(self, value):
            self.source = value

        def set_magnifier_visible(self, value):
            self.visible = bool(value)

    canvas_ctrl = SimpleNamespace(image_source=source)
    panel = _Panel()
    main_window = SimpleNamespace(
        canvas_controller=canvas_ctrl,
        image_inspection_panel=panel,
    )
    settings_manager = _Settings()

    from screen_selector.selector.ui.shell.ui_manager import UIManager

    ui_manager = UIManager.__new__(UIManager)
    ui_manager.main_window_ref = main_window
    ui_manager.settings_manager = settings_manager

    ui_manager.toggle_magnifier(True)

    assert settings_manager.calls == [("magnifier.enabled", True)]
    assert panel.source is source
    assert panel.visible is True
    assert panel.magnifier_host.activation_count == 1


def test_restore_magnifier_visibility_does_not_rewrite_setting():
    """Startup restore must not overwrite magnifier.enabled while restoring."""
    from unittest.mock import MagicMock

    main_window = MagicMock()
    main_window.settings_manager.get_setting.return_value = True
    main_window.canvas_controller.image_source = _make_source()

    _restore_magnifier_visibility_from_settings(main_window)

    main_window.ui_manager.toggle_magnifier.assert_called_with(
        True,
        persist=False,
    )
    main_window.settings_manager.set_setting.assert_not_called()


def test_restore_magnifier_visibility_waits_for_source_image():
    from unittest.mock import MagicMock

    main_window = MagicMock()
    main_window.settings_manager.get_setting.return_value = True
    main_window.canvas_controller.image_source = None

    _restore_magnifier_visibility_from_settings(main_window)

    main_window.ui_manager.toggle_magnifier.assert_not_called()


def test_panel_set_source_none_clears_magnifier_view():
    _app()
    panel = _panel()
    panel.set_source(_make_source())

    panel.set_source(None)

    assert panel.magnifier_view._source is None


def test_magnifier_view_source_survives_detach_roundtrip():
    """Source set before detach must still be available in floating window."""
    _app()
    panel = _panel()
    source = _make_source()
    panel.set_source(source)

    # Simulate toggle_magnifier: set_magnifier_visible then activate_follow_cursor
    panel.set_magnifier_visible(True)
    panel.magnifier_host.activate_follow_cursor()

    # View is now inside floating window, but _source must be intact
    assert panel.magnifier_view._source is source


def test_detached_magnifier_survives_a_final_canvas_leave_after_cleanup():
    from PySide6.QtCore import QCoreApplication, QEvent

    _app()
    panel = _panel()
    panel.magnifier_host.set_detached(True)
    window = panel.magnifier_host._floating_window
    panel.cleanup()
    QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
    panel.set_live_probe(PixelProbe())
    assert panel.magnifier_view.parentWidget() is panel.magnifier_container
    assert not panel.magnifier_view.isVisible()


def test_detached_magnifier_can_be_disabled_and_reenabled():
    _app()
    panel = _panel()
    panel.set_source(_make_source())
    panel.set_magnifier_visible(True)
    panel.magnifier_host.activate_follow_cursor()

    panel.set_magnifier_visible(False)
    panel.set_live_probe(
        PixelProbe(available=True, inside_image=True, x=0, y=0)
    )

    assert panel.is_magnifier_enabled() is False
    assert panel.magnifier_host._floating_window.isVisible() is False

    panel.set_magnifier_visible(True)

    assert panel.is_magnifier_enabled() is True
    assert panel.magnifier_host._floating_window.isVisible() is True
    panel.cleanup()


def test_toggle_magnifier_injects_current_source_from_canvas_controller():
    """Regression: source_image_changed may fire before panel exists (autosave load).
    toggle_magnifier must push the current image_source explicitly on activation."""
    import sys
    from unittest.mock import MagicMock

    _app()
    source = _make_source()

    # Simulate a canvas_controller that already has an image_source loaded
    canvas_ctrl = MagicMock()
    canvas_ctrl.image_source = source

    # Simulate main_window with canvas_controller and image_inspection_panel
    main_window = MagicMock()
    main_window.canvas_controller = canvas_ctrl

    panel = _panel()
    # Panel has NOT received set_source yet (simulates pre-connection load)
    assert panel.magnifier_view._source is None

    main_window.image_inspection_panel = panel

    from screen_selector.selector.ui.shell.ui_manager import UIManager
    ui_manager = UIManager.__new__(UIManager)
    ui_manager.main_window_ref = main_window

    # Patch the internal call chain so toggle_magnifier can run without full wiring
    with patch.dict(
        sys.modules,
        {
            "screen_selector.selector.integrations.voice.voice_annotation_adapter": MagicMock()
        },
    ), patch.object(panel, "set_magnifier_visible"), patch.object(
        panel.magnifier_host,
        "activate_follow_cursor",
    ):
        ui_manager.toggle_magnifier(True)

    # After toggle, the source must have been pushed to the panel/view
    assert panel.magnifier_view._source is source
    panel.cleanup()
    panel.close()
    panel.deleteLater()
# ---------------------------------------------------------------------------
# 4. panel.set_probe → magnifier_view shows pixel data, not "No image"
# ---------------------------------------------------------------------------

def test_panel_set_probe_with_source_enables_pixel_display():
    _app()
    panel = _panel()
    source = _make_source()
    panel.set_source(source)

    probe = PixelProbe(
        available=True,
        inside_image=True,
        rgba=(255, 0, 0, 255),
        x=0,
        y=0,
        source_ref="test.png",
    )
    panel.set_probe(probe)

    # magnifier_view should have both source and probe set
    assert panel.magnifier_view._source is source
    assert panel.magnifier_view._probe is probe


def test_panel_live_probe_does_not_clear_stable_pixel_column():
    _app()
    panel = _panel()
    panel.set_source(_make_source())
    stable_probe = PixelProbe(
        available=True,
        inside_image=True,
        rgba=(255, 0, 0, 255),
        x=0,
        y=0,
        source_ref="test.png",
    )
    outside_probe = PixelProbe(available=True, inside_image=False)

    panel.set_probe(stable_probe)
    panel.set_live_probe(outside_probe)

    assert panel.coordinate_value.text() == "x —  y —"
    assert panel.stable_coordinate_value.text() == "x 0  y 0"
    assert panel.stable_rgb_value.text().startswith("255, 0, 0")
    assert panel.magnifier_view._probe is outside_probe


def test_magnifier_view_paintEvent_requires_source_for_pixel_output():
    """MagnifierView._source=None → paintEvent draws 'No image' text path."""
    _app()
    view = MagnifierView()

    # No source: _source is None
    assert view._source is None

    # Assign source and probe → paintEvent should take the pixel render branch
    source = _make_source()
    view.set_source(source)
    probe = PixelProbe(available=True, inside_image=True, rgba=(255, 0, 0, 255), x=0, y=0)
    view.set_probe(probe)

    assert view._source is not None
    assert view._probe.inside_image is True


def test_detached_magnifier_renders_source_pixel_at_center():
    _app()
    panel = _panel()
    panel.set_source(_make_source())
    panel.set_probe(
        PixelProbe(
            available=True,
            inside_image=True,
            rgba=(255, 0, 0, 255),
            x=0,
            y=0,
            source_ref="test.png",
        )
    )
    panel.set_magnifier_visible(True)
    panel.magnifier_host.set_detached(True)
    panel.magnifier_view.resize(252, 252)
    rendered = QImage(252, 252, QImage.Format.Format_ARGB32)
    rendered.fill(QColor(0, 0, 0, 0))

    panel.magnifier_view.render(rendered, QPoint())

    center = rendered.pixelColor(126, 126)
    assert center.red() > 200
    assert center.green() < 40
    assert center.blue() < 40
    panel.cleanup()


def test_magnifier_sampling_fills_viewport_at_reduced_zoom():
    _app()
    view = MagnifierView()
    view.resize(301, 253)
    view.set_canvas_scale(0.5)
    view.set_grid_enabled(False)
    view.set_crosshair_enabled(False)
    view.set_frames_enabled(False)
    view.set_source(_make_source(256, 256))
    view.set_probe(PixelProbe(available=True, inside_image=True, x=128, y=128))
    rendered = QImage(301, 253, QImage.Format.Format_ARGB32)
    rendered.fill(QColor(255, 255, 255))

    view.render(rendered, QPoint())

    expected = QColor(0, 0, 255, 255)
    assert rendered.pixelColor(0, 0) == expected
    assert rendered.pixelColor(300, 0) == expected
    assert rendered.pixelColor(0, 252) == expected
    assert rendered.pixelColor(300, 252) == expected


def test_magnifier_extends_image_edges_instead_of_drawing_empty_space():
    _app()
    view = MagnifierView()
    view.resize(301, 253)
    view.set_canvas_scale(0.5)
    view.set_grid_enabled(False)
    view.set_crosshair_enabled(False)
    view.set_frames_enabled(False)
    view.set_source(_make_source(1, 1))
    view.set_probe(PixelProbe(available=True, inside_image=True, x=0, y=0))
    rendered = QImage(301, 253, QImage.Format.Format_ARGB32)
    rendered.fill(QColor(255, 255, 255))

    view.render(rendered, QPoint())

    expected = QColor(255, 0, 0, 255)
    for point in ((0, 0), (300, 0), (0, 252), (300, 252)):
        assert rendered.pixelColor(*point) == expected


def test_magnifier_draws_frames_before_pixel_values():
    _app()
    view = MagnifierView()
    view.resize(252, 252)
    view.set_mode("values")
    view.set_source(_make_source(16, 16))
    view.set_probe(
        PixelProbe(available=True, inside_image=True, x=4, y=4)
    )
    view.set_overlay_provider(
        lambda: MagnifierOverlaySnapshot(
            existing_frames=(QRectF(3, 3, 4, 4),),
            draft_frames=(QRectF(4, 4, 2, 2),),
        )
    )
    calls = []
    original_frames = view._draw_annotation_frames
    original_value = view._draw_cell_value

    def record_frames(*args, **kwargs):
        calls.append("frames")
        return original_frames(*args, **kwargs)

    def record_value(*args, **kwargs):
        calls.append("value")
        return original_value(*args, **kwargs)

    view._draw_annotation_frames = record_frames
    view._draw_cell_value = record_value
    rendered = QImage(252, 252, QImage.Format.Format_ARGB32)
    rendered.fill(QColor(0, 0, 0, 0))

    view.render(rendered, QPoint())

    assert calls[0] == "frames"
    assert "value" in calls[1:]


def test_magnifier_frames_toggle_skips_overlay_provider():
    _app()
    view = MagnifierView()
    view.resize(252, 252)
    view.set_source(_make_source(16, 16))
    view.set_probe(PixelProbe(available=True, inside_image=True, x=4, y=4))
    calls = []
    view.set_overlay_provider(lambda: calls.append(True) or MagnifierOverlaySnapshot())
    view.set_frames_enabled(False)
    rendered = QImage(252, 252, QImage.Format.Format_ARGB32)

    view.render(rendered, QPoint())

    assert calls == []


def test_magnifier_overlay_provider_collects_visible_and_draft_frames():
    element = SimpleNamespace(x1=1, y1=2, x2=11, y2=12)
    feature = SimpleNamespace(
        geometry=SimpleNamespace(bbox={"x": 20, "y": 21, "w": 8, "h": 9})
    )
    view = SimpleNamespace(
        elements_to_draw={"element": element},
        features_to_draw={"feature": feature},
        region_draft_overlay={
            "type": "polygon",
            "points": [(40, 41), (44, 41)],
            "preview": (44, 46),
        },
    )

    snapshot = CanvasMagnifierOverlayProvider(
        canvas_view=view,
    ).snapshot()

    assert snapshot.existing_frames == (
        QRectF(1, 2, 10, 10),
        QRectF(20, 21, 8, 9),
    )
    assert snapshot.draft_frames == (QRectF(40, 41, 4, 5),)


# ---------------------------------------------------------------------------
# 5. Full pipeline: ImageInspectionController → panel → magnifier_view
# ---------------------------------------------------------------------------

def test_full_pipeline_canvas_move_updates_magnifier_probe():
    """Simulate the complete signal chain from canvas mouseMoveEvent to magnifier_view."""
    _app()
    source = _make_source()
    canvas_view = _canvas_view()
    canvas_ctrl = _fake_canvas_controller(source)

    controller = ImageInspectionController(
        canvas_view=canvas_view,
        canvas_controller=canvas_ctrl,
    )
    panel = _panel()
    panel.set_source(source)

    # Wire up as main_window_setup does
    controller.live_probe_changed.connect(panel.set_live_probe)
    controller.probe_changed.connect(panel.set_probe)

    # Simulate mouse move at pixel (0,0) → red pixel
    ev = _fake_mouse_move_event(0.0, 0.0)
    controller.handle_canvas_mouse_move(ev)

    assert panel.magnifier_view._probe.rgba == (255, 0, 0, 255)
    assert panel.coordinate_value.text() == "0,0"
    assert panel.stable_coordinate_value.text() == "x —  y —"
    assert panel.magnifier_view._source is source


def test_full_pipeline_canvas_leave_clears_inside_image_flag():
    _app()
    source = _make_source()
    canvas_view = _canvas_view()
    canvas_ctrl = _fake_canvas_controller(source)

    controller = ImageInspectionController(
        canvas_view=canvas_view,
        canvas_controller=canvas_ctrl,
    )
    panel = _panel()
    panel.set_source(source)
    controller.live_probe_changed.connect(panel.set_live_probe)
    controller.probe_changed.connect(panel.set_probe)

    # Move then leave
    controller.handle_canvas_mouse_move(_fake_mouse_move_event(0.0, 0.0))
    controller._publish_pending_stable_probe()
    controller.handle_canvas_leave()

    assert panel.magnifier_view._probe.inside_image is False
    assert panel.coordinate_value.text() == "x —  y —"
    assert panel.stable_coordinate_value.text() == "x 0  y 0"


# ---------------------------------------------------------------------------
# 6. Cursor follow behaviour: position updates only from probe (canvas only)
# ---------------------------------------------------------------------------

def test_magnifier_position_updates_when_probe_arrives():
    """set_probe() must call magnifier_host.update_position when follow_cursor is on."""
    _app()
    panel = _panel()
    source = _make_source()
    panel.set_source(source)
    panel.set_magnifier_visible(True)
    panel.magnifier_host.set_detached(True)
    panel.magnifier_host.set_follow_cursor(True)

    fw = panel.magnifier_host._floating_window
    assert fw is not None

    probe = PixelProbe(available=True, inside_image=True, rgba=(255, 0, 0, 255), x=0, y=0)

    with patch.object(
        panel.magnifier_host, "update_position", wraps=panel.magnifier_host.update_position
    ) as mock_update:
        panel.set_probe(probe)
        mock_update.assert_called_once()


def test_magnifier_position_does_not_update_when_follow_cursor_off():
    """update_position must NOT be called when follow_cursor is False."""
    _app()
    panel = _panel()
    panel.set_source(_make_source())
    panel.set_magnifier_visible(True)
    panel.magnifier_host.set_detached(True)
    panel.magnifier_host.set_follow_cursor(False)  # follow is OFF

    probe = PixelProbe(available=True, inside_image=True, rgba=(0, 0, 255, 255), x=1, y=0)

    with patch.object(
        panel.magnifier_host, "update_position"
    ) as mock_update:
        panel.set_probe(probe)
        mock_update.assert_not_called()


def test_magnifier_floats_only_when_probe_is_inside_image():
    """Floating window must show when probe.inside_image is True, and hide when False."""
    _app()
    panel = _panel()
    panel.set_source(_make_source())
    panel.set_magnifier_visible(True)
    panel.magnifier_host.set_detached(True)
    panel.magnifier_host.set_follow_cursor(True)

    # Move inside image
    probe_inside = PixelProbe(available=True, inside_image=True, rgba=(255, 0, 0, 255), x=0, y=0)
    panel.set_probe(probe_inside)
    assert panel.magnifier_host._floating_window.isVisible() is True

    # Move outside image
    probe_outside = PixelProbe(available=True, inside_image=False)
    panel.set_probe(probe_outside)
    assert panel.magnifier_host._floating_window.isVisible() is False


# ---------------------------------------------------------------------------
# 7. source_image_changed signal name contract (regression guard)
# ---------------------------------------------------------------------------

def test_canvas_controller_has_source_image_changed_signal():
    """Regression: signal must be 'source_image_changed', not 'image_source_changed'."""
    from screen_selector.selector.ui.canvas.controller import (CanvasController)
    assert hasattr(CanvasController, "source_image_changed"), (
        "CanvasController must expose 'source_image_changed' signal. "
        "Check for accidental rename to 'image_source_changed'."
    )


def test_main_window_setup_connects_correct_signal_name():
    """Regression: main_window_setup.py must reference 'source_image_changed'."""
    import os
    path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "screen_selector",
        "selector",
        "ui",
        "shell",
        "main_window_setup.py",
    )
    with open(path, "r", encoding="utf-8") as f:
        source = f.read()
    assert "image_source_changed" not in source, (
        "main_window_setup.py still contains the typo 'image_source_changed'. "
        "It should use 'source_image_changed'."
    )
    assert "source_image_changed" in source


def test_main_window_setup_refreshes_info_panel_on_edge_changes():
    """Regression: hierarchy edge changes must rebuild the info-panel tree and graph."""
    import os
    path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "screen_selector",
        "selector",
        "ui",
        "shell",
        "main_window_setup.py",
    )
    with open(path, "r", encoding="utf-8") as f:
        source = f.read()

    assert "edges_changed_signal" in source
    assert (
        "main_window.canvas_controller.edges_changed_signal.connect(\n"
        "            main_window.info_panel_controller.refresh_element_tree\n"
        "        )"
    ) in source
