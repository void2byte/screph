from __future__ import annotations

import json

import numpy as np
import pytest

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QToolButton

from screen_selector.selector.application.pixel_probe_clipboard import (
    PIXEL_PROBE_MIME,
    build_probe_mime_data,
)
from screen_selector.selector.application.pixel_sampler import PixelSampler
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.pixel_probe import PixelProbe
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM
from screen_selector.selector.domain.magnifier_zoom import (
    MAGNIFIER_STATIC_ZOOM_MAXIMUM,
    MagnifierZoomSettings,
)
from screen_selector.selector.ui.canvas.rendering.base_image_renderer import (resolve_interpolation)
from screen_selector.selector.ui.canvas.rendering.pixel_grid_renderer import (PixelGridLineStyle, PixelGridRenderer, PixelGridStyle)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.image_inspection.panel import (
    CopyableStableValueCell,
    ImageInspectionPanel,
)
from screen_selector.selector.ui.image_inspection.magnifier_view import (
    MagnifierView,
)
from screen_selector.selector.ui.image_inspection.status_widget import (
    PixelStatusWidget,
)
from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _source() -> CanvasImageSource:
    image = QImage(2, 2, QImage.Format.Format_RGBA8888)
    image.fill(QColor(0, 0, 0, 255))
    image.setPixelColor(0, 0, QColor(34, 120, 221, 200))
    image.setPixelColor(1, 0, QColor(255, 0, 0, 255))
    return CanvasImageSource.from_qimage(image, source_ref="frame.png")


def test_pixel_sampler_returns_exact_source_color_and_metadata():
    probe = PixelSampler().sample(_source(), QPointF(0.25, 0.75))

    assert probe.available is True
    assert probe.inside_image is True
    assert (probe.x, probe.y) == (0, 0)
    assert probe.rgba == (34, 120, 221, 200)
    assert probe.bgr == (221, 120, 34)
    assert probe.hex_color == "#2278DD"
    assert probe.source_ref == "frame.png"
    assert probe.coordinate_space == "screenshot_raw_px"


def test_pixel_sampler_does_not_clamp_out_of_bounds_position():
    probe = PixelSampler().sample(_source(), QPointF(-0.01, 0.0))

    assert probe.available is True
    assert probe.inside_image is False
    assert probe.rgba is None
    assert probe.x is None
    assert probe.y is None


def test_pixel_probe_clipboard_contains_text_tsv_and_json():
    probe = PixelSampler().sample(_source(), QPointF(0.0, 0.0))

    mime = build_probe_mime_data(probe)

    assert "x=0 y=0" in mime.text()
    assert "source=frame.png" in mime.text()
    assert bytes(mime.data("text/tab-separated-values")).startswith(
        b"x\ty\tr\tg\tb"
    )
    payload = json.loads(bytes(mime.data(PIXEL_PROBE_MIME)).decode("utf-8"))
    assert payload["schema"] == "screph.pixel_probe.v1"
    assert payload["rgba"] == [34, 120, 221, 200]
    assert payload["sampled_layer"] == "source"


def test_pixel_status_widget_shows_probe_and_resolved_view_state():
    _app()
    widget = PixelStatusWidget()
    probe = PixelSampler().sample(_source(), QPointF(0.0, 0.0))

    widget.set_probe(probe)
    widget.set_view_state(
        {"scale": 8.0, "interpolation": "nearest", "grid_enabled": True}
    )

    assert widget.coordinate_label.text() == "x 0  y 0"
    assert "RGB 34 120 221" in widget.color_label.text()
    assert widget.copy_button.isEnabled() is True
    assert widget.view_label.text() == "800% · ближайший · сетка"


def test_auto_interpolation_is_pixel_exact_at_and_above_100_percent():
    assert resolve_interpolation("auto", 0.5) == "smooth"
    assert resolve_interpolation("auto", 1.0) == "nearest"
    assert resolve_interpolation("auto", 64.0) == "nearest"


def test_canvas_view_state_reports_zoom_grid_and_auto_interpolation():
    _app()
    view = CanvasWidgetView()
    image = QImage(4, 4, QImage.Format.Format_RGBA8888)
    image.fill(QColor(20, 30, 40))
    view.set_base_pixmap(QPixmap.fromImage(image))

    view.set_scale_factor(8.0)
    view.set_pixel_grid_enabled(True)

    assert view.view_state() == {
        "scale": 8.0,
        "interpolation_policy": "auto",
        "interpolation": "nearest",
        "grid_enabled": True,
        "grid_visible": False,
        "grid_values_enabled": True,
        "display_transform_active": False,
    }


def test_two_tone_pixel_grid_starts_at_twelve_screen_pixels():
    source = QImage(2, 2, QImage.Format.Format_RGBA8888)
    source.fill(QColor(20, 30, 40))
    renderer = PixelGridRenderer()

    below_threshold = QImage(24, 24, QImage.Format.Format_RGBA8888)
    below_threshold.fill(Qt.GlobalColor.white)
    painter = QPainter(below_threshold)
    painter.scale(11.0, 11.0)
    renderer.draw(
        painter,
        image=source,
        scale=11.0,
        dirty_widget_rect=QRect(0, 0, 24, 24),
        show_values=False,
    )
    painter.end()
    assert below_threshold.pixelColor(11, 5) == QColor(Qt.GlobalColor.white)

    at_threshold = QImage(24, 24, QImage.Format.Format_RGBA8888)
    at_threshold.fill(Qt.GlobalColor.white)
    source = QImage(2, 2, QImage.Format.Format_RGBA8888)
    source.fill(QColor(20, 30, 40))
    painter = QPainter(at_threshold)
    painter.scale(12.0, 12.0)
    renderer.draw(
        painter,
        image=source,
        scale=12.0,
        dirty_widget_rect=QRect(0, 0, 24, 24),
        show_values=False,
    )
    painter.end()

    light_line_colors = {
        at_threshold.pixelColor(12, y).rgb() for y in range(24)
    }
    assert light_line_colors != {QColor(Qt.GlobalColor.white).rgb()}
    assert QColor(Qt.GlobalColor.white).rgb() in light_line_colors
    assert at_threshold.pixelColor(5, 5) == QColor(Qt.GlobalColor.white)

    black_background = QImage(24, 24, QImage.Format.Format_RGBA8888)
    black_background.fill(Qt.GlobalColor.black)
    painter = QPainter(black_background)
    painter.scale(12.0, 12.0)
    renderer.draw(
        painter,
        image=source,
        scale=12.0,
        dirty_widget_rect=QRect(0, 0, 24, 24),
        show_values=False,
    )
    painter.end()

    dark_line_colors = {
        black_background.pixelColor(12, y).rgb() for y in range(24)
    }
    assert dark_line_colors != {QColor(Qt.GlobalColor.black).rgb()}
    assert QColor(Qt.GlobalColor.black).rgb() in dark_line_colors
    assert black_background.pixelColor(5, 5) == QColor(Qt.GlobalColor.black)


def test_pixel_grid_reports_visible_only_at_automatic_threshold():
    _app()
    view = CanvasWidgetView()

    assert view.view_state()["grid_enabled"] is True
    assert view.view_state()["grid_visible"] is False

    view.set_scale_factor(12.0)

    assert view.view_state()["grid_visible"] is True


def test_pixel_grid_thresholds_use_hysteresis():
    renderer = PixelGridRenderer()

    assert renderer.grid_visible_for_scale(11.0) is False
    assert renderer.grid_visible_for_scale(12.0) is True
    assert renderer.grid_visible_for_scale(10.0) is True
    assert renderer.grid_visible_for_scale(9.99) is False
    assert renderer.values_visible_for_scale(29.0) is False
    assert renderer.values_visible_for_scale(30.0) is True
    assert renderer.values_visible_for_scale(26.0) is True
    assert renderer.values_visible_for_scale(25.99) is False


def test_pixel_grid_dash_lengths_mark_five_and_ten_pixel_blocks():
    renderer = PixelGridRenderer()

    assert renderer.style.minor.width_device_px == 0.25
    assert renderer.style.mid.width_device_px == 0.5
    assert renderer.style.major.width_device_px == 0.75
    dark_color = renderer.style.minor.dark_color.name(
        QColor.NameFormat.HexArgb
    )
    light_color = renderer.style.minor.light_color.name(
        QColor.NameFormat.HexArgb
    )
    assert dark_color == "#b8000000"
    assert light_color == "#d1ffffff"
    assert renderer._dash_length_for_grid_line(1) == 0.25
    assert renderer._dash_length_for_grid_line(4) == 0.25
    assert renderer._dash_length_for_grid_line(5) == 1.25
    assert renderer._dash_length_for_grid_line(9) == 0.25
    assert renderer._dash_length_for_grid_line(10) == 5.75
    assert renderer._dash_length_for_grid_line(15) == 1.25
    assert renderer._dash_length_for_grid_line(20) == 5.75

    assert renderer._dash_length_for_grid_line(1, cell_span=32.0) == 0.5
    assert renderer._dash_length_for_grid_line(5, cell_span=32.0) == 2.5
    assert renderer._dash_length_for_grid_line(10, cell_span=32.0) == 11.5


def test_pixel_grid_renderer_accepts_custom_dash_styles():
    style = PixelGridStyle(
        minor=PixelGridLineStyle(dash_length_block_fraction=0.5),
        mid=PixelGridLineStyle(dash_length_block_fraction=0.25),
        major=PixelGridLineStyle(dash_length_block_fraction=0.1),
    )
    renderer = PixelGridRenderer(style=style)

    assert renderer._dash_length_for_grid_line(1, cell_span=10.0) == 5.0
    assert renderer._dash_length_for_grid_line(5, cell_span=10.0) == 12.5
    assert renderer._dash_length_for_grid_line(10, cell_span=10.0) == 10.0


def test_opencv_style_pixel_cells_draw_three_channel_value_sections():
    source = QImage(1, 1, QImage.Format.Format_RGBA8888)
    source.fill(QColor(123, 45, 67))
    target = QImage(30, 30, QImage.Format.Format_RGBA8888)
    target.fill(Qt.GlobalColor.black)
    painter = QPainter(target)
    painter.scale(30.0, 30.0)

    PixelGridRenderer().draw(
        painter,
        image=source,
        scale=30.0,
        dirty_widget_rect=QRect(0, 0, 30, 30),
        show_values=True,
    )
    painter.end()

    colors = {
        target.pixelColor(x, y).rgb()
        for y in range(target.height())
        for x in range(target.width())
    }
    assert QColor(Qt.GlobalColor.red).rgb() in colors
    assert QColor(Qt.GlobalColor.green).rgb() in colors
    assert QColor(Qt.GlobalColor.blue).rgb() in colors


def test_cv_overlay_preserves_bgr_to_rgba_color_order():
    _app()
    view = CanvasWidgetView()
    mask = np.ones((1, 1), dtype=np.uint8)

    view.set_cv_overlay(1, 1, QRectF(0, 0, 1, 1), mask, [], (0, 0, 255))

    color = view.cv_overlay_image.pixelColor(0, 0)
    assert (color.red(), color.green(), color.blue()) == (255, 0, 0)


def test_image_inspection_panel_uses_new_embedded_magnifier_modes():
    _app()
    panel = ImageInspectionPanel()
    assert panel.is_magnifier_enabled() is False

    panel.set_magnifier_visible(True)
    panel.magnifier_view.set_mode("values")

    assert panel.is_magnifier_enabled() is True
    assert panel.magnifier_view._mode.key == "values"


def test_magnifier_zoom_tracks_canvas_view_state(qtbot):
    canvas = CanvasWidgetView()
    panel = ImageInspectionPanel()
    qtbot.addWidget(canvas)
    qtbot.addWidget(panel)
    canvas.view_state_changed.connect(panel.set_view_state)

    assert panel.magnifier_view.effective_zoom_factor() == 4.0

    canvas.set_scale_factor(1.25)
    assert panel.magnifier_view.effective_zoom_factor() == 5.0

    canvas.set_scale_factor(16.0)
    assert panel.magnifier_view.effective_zoom_factor() == 64.0

    canvas.set_scale_factor(CANVAS_ZOOM.maximum)
    assert panel.magnifier_view.effective_zoom_factor() == 4 * CANVAS_ZOOM.maximum

    panel.magnifier_view.set_zoom_settings(
        MagnifierZoomSettings(
            relative_zoom=2.0,
            static_zoom_enabled=False,
            static_zoom_factor=6.5,
        )
    )
    canvas.set_scale_factor(1.0)
    assert panel.magnifier_view.effective_zoom_factor() == 2.0
    canvas.set_scale_factor(2.0)
    assert panel.magnifier_view.effective_zoom_factor() == 4.0

    panel.magnifier_view.set_zoom_settings(
        MagnifierZoomSettings(
            relative_zoom=2.0,
            static_zoom_enabled=True,
            static_zoom_factor=6.5,
        )
    )
    canvas.set_scale_factor(8.0)
    assert panel.magnifier_view.effective_zoom_factor() == 6.5


@pytest.mark.parametrize("mode,relative", [("context", 2), ("detail", 4), ("values", 20)])
@pytest.mark.parametrize("canvas_scale", [0.5, 1.0, 5.16, 16.0, CANVAS_ZOOM.maximum])
def test_magnifier_preserves_relative_zoom_at_every_canvas_scale(
    mode, relative, canvas_scale, qtbot,
):
    view = MagnifierView()
    qtbot.addWidget(view)
    view.set_mode(mode)
    view.set_canvas_scale(canvas_scale)

    assert view.effective_zoom_factor() == pytest.approx(canvas_scale * relative)
    assert MAGNIFIER_STATIC_ZOOM_MAXIMUM == CANVAS_ZOOM.maximum


@pytest.mark.parametrize(
    "values",
    [
        {"relative_zoom": float("nan")},
        {"relative_zoom": 0.5},
        {"static_zoom_enabled": 1},
        {"static_zoom_factor": 65.0},
    ],
)
def test_magnifier_zoom_settings_reject_invalid_values(values):
    with pytest.raises(ValueError):
        MagnifierZoomSettings(**values)


def test_image_inspection_compact_actions_use_icons_and_tooltips():
    _app()
    panel = ImageInspectionPanel()

    for button in (
        panel.grid_button,
        panel.navigator_button,
    ):
        assert button.text() == ""
        assert button.icon().isNull() is False
        assert button.toolTip()
        assert button.accessibleName()

    status = PixelStatusWidget()
    assert status.copy_button.text() == ""
    assert status.copy_button.icon().isNull() is False
    assert status.copy_button.toolTip()


def test_canvas_zoom_policy_owns_steps_limits_and_invalid_input():
    assert CANVAS_ZOOM.step(1.0, 1) == 1.2
    assert CANVAS_ZOOM.step(1.0, -1) == pytest.approx(1.0 / 1.2)
    assert CANVAS_ZOOM.step(1.0, 0) == 1.0
    assert CANVAS_ZOOM.clamp(100.0) == 64.0
    assert CANVAS_ZOOM.clamp(0.001) == 0.05
    assert CANVAS_ZOOM.fit_scale(
        content_width=400,
        content_height=200,
        viewport_width=200,
        viewport_height=200,
    ) == 0.5

    with pytest.raises(ValueError):
        CANVAS_ZOOM.clamp(float("nan"))
    with pytest.raises(ValueError):
        CANVAS_ZOOM.clamp(0.0)
    with pytest.raises(ValueError):
        CANVAS_ZOOM.fit_scale(
            content_width=400,
            content_height=200,
            viewport_width=0,
            viewport_height=200,
        )


@pytest.mark.parametrize("scale", [None, 0.0, -1.0, float("inf")])
def test_canvas_view_rejects_invalid_zoom_without_reset_fallback(scale):
    view = CanvasWidgetView()

    with pytest.raises(ValueError):
        view.set_scale_factor(scale)

    assert view.scale_factor == CANVAS_ZOOM.default


def test_fit_uses_scroll_area_viewport_and_allows_canvas_to_shrink():
    app = _app()
    image = QImage(400, 200, QImage.Format.Format_RGBA8888)
    image.fill(QColor(1, 2, 3))
    view = CanvasWidgetView()
    view.set_base_pixmap(QPixmap.fromImage(image))
    scroll = QScrollArea()
    scroll.resize(220, 120)
    scroll.setWidget(view)
    scroll.setWidgetResizable(False)
    scroll.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    scroll.show()
    app.processEvents()

    scale = ZoomManager().fit_to_viewport(view, scroll)
    available = scroll.maximumViewportSize()
    expected = min(
        available.width() / 400.0,
        available.height() / 200.0,
    )

    assert scale == expected
    assert view.minimumWidth() == 1
    assert view.minimumHeight() == 1
    scroll.close()
    scroll.deleteLater()
    app.processEvents()


def test_anchored_zoom_accounts_for_centered_canvas_margin():
    app = _app()
    image = QImage(100, 100, QImage.Format.Format_RGBA8888)
    image.fill(QColor(1, 2, 3))
    view = CanvasWidgetView()
    view.set_base_pixmap(QPixmap.fromImage(image))
    scroll = QScrollArea()
    scroll.resize(300, 300)
    scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
    scroll.setWidget(view)
    scroll.setWidgetResizable(False)
    scroll.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    scroll.show()
    app.processEvents()

    viewport = scroll.viewport()
    old_margin = (viewport.width() - view.sizeHint().width()) / 2.0
    expected = round(-old_margin + 50.0 * (4.0 - 1.0))
    published_scroll_positions = []
    view.view_state_changed.connect(
        lambda _state: published_scroll_positions.append(
            (
                scroll.horizontalScrollBar().value(),
                scroll.verticalScrollBar().value(),
            )
        )
    )
    ZoomManager().apply_zoom_with_anchor(
        view,
        scroll,
        4.0,
        QPointF(50.0, 50.0),
    )

    assert abs(scroll.horizontalScrollBar().value() - expected) <= 1
    assert abs(scroll.verticalScrollBar().value() - expected) <= 1
    assert published_scroll_positions == [
        (
            scroll.horizontalScrollBar().value(),
            scroll.verticalScrollBar().value(),
        )
    ]
    scroll.close()
    scroll.deleteLater()
    app.processEvents()


def test_anchored_zoom_does_not_toggle_native_viewport_updates():
    app = _app()
    image = QImage(100, 100, QImage.Format.Format_RGBA8888)
    image.fill(QColor(1, 2, 3))
    view = CanvasWidgetView()
    view.set_base_pixmap(QPixmap.fromImage(image))
    scroll = QScrollArea()
    scroll.resize(300, 300)
    scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
    scroll.setWidget(view)
    scroll.setWidgetResizable(False)
    scroll.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    scroll.show()
    app.processEvents()

    updates_during_scale = []
    updates_during_scroll = []
    original_set_scale_factor = view.set_scale_factor

    scroll.horizontalScrollBar().valueChanged.connect(
        lambda _value: updates_during_scroll.append(
            scroll.viewport().updatesEnabled()
        )
    )
    scroll.verticalScrollBar().valueChanged.connect(
        lambda _value: updates_during_scroll.append(
            scroll.viewport().updatesEnabled()
        )
    )

    def track_viewport_updates(scale):
        updates_during_scale.append(scroll.viewport().updatesEnabled())
        original_set_scale_factor(scale)

    view.set_scale_factor = track_viewport_updates
    ZoomManager().apply_zoom_with_anchor(
        view,
        scroll,
        4.0,
        QPointF(50.0, 50.0),
    )

    assert updates_during_scale == [True]
    assert updates_during_scroll
    assert set(updates_during_scroll) == {True}
    assert scroll.viewport().updatesEnabled() is True
    scroll.close()
    scroll.deleteLater()
    app.processEvents()


def test_magnifier_view_grid_and_crosshair_toggles():
    _app()
    panel = ImageInspectionPanel()
    panel.set_magnifier_visible(True)

    # By default, grid and crosshair are enabled
    assert panel.magnifier_view._grid_enabled is True
    assert panel.magnifier_view._crosshair_enabled is True

    # Disable grid directly
    panel.magnifier_view.set_grid_enabled(False)
    assert panel.magnifier_view._grid_enabled is False

    # Disable crosshair directly
    panel.magnifier_view.set_crosshair_enabled(False)
    assert panel.magnifier_view._crosshair_enabled is False


def test_magnifier_live_and_stable_pixel_columns():
    _app()
    panel = ImageInspectionPanel()

    probe1 = PixelProbe(inside_image=True, rgba=(10, 20, 30, 255), x=5, y=5)
    probe2 = PixelProbe(
        inside_image=True,
        rgba=(100, 110, 120, 255),
        x=15,
        y=15,
    )

    panel.set_live_probe(probe1)
    assert panel.coordinate_value.text() == "5,5"
    assert panel.rgb_value.text() == "#0A141E"
    assert panel.source_value.isHidden() is True
    assert panel.stable_coordinate_value.text() == "x —  y —"
    assert panel.magnifier_view._probe == probe1

    panel.set_probe(probe1)
    assert panel.stable_coordinate_value.text() == "x 5  y 5"
    assert panel.stable_rgb_value.text().startswith("10, 20, 30")
    assert panel.magnifier_view._probe == probe1

    panel.set_live_probe(probe2)
    assert panel.coordinate_value.text() == "15,15"
    assert panel.stable_coordinate_value.text() == "x 5  y 5"
    assert panel.magnifier_view._probe == probe2

    panel.set_probe(probe2)
    assert panel.stable_coordinate_value.text() == "x 15  y 15"
    assert panel.magnifier_view._probe == probe2


def test_pixel_info_block_scrolls_and_stable_copy_button_stays_right():
    _app()
    panel = ImageInspectionPanel()
    long_source = "C:/very/long/path/that/does/not/fit/in/the/pixel/panel/source_frame.png"
    probe = PixelProbe(
        available=True,
        inside_image=True,
        rgba=(10, 20, 30, 255),
        hsv_degrees=(210, 67, 12),
        x=5,
        y=6,
        source_ref=long_source,
    )

    panel.set_probe(probe)
    source_cell = panel._stable_value_cells[-1]
    source_cell.resize(120, source_cell.minimumHeight())
    source_cell.refresh_content_width()
    source_cell._position_copy_button()
    panel.pixel_info_scroll.resize(180, panel.pixel_info_scroll.height())
    panel._refresh_pixel_info_scroll()

    assert panel.source_value.isHidden() is True
    assert panel.stable_source_value.text() == long_source
    assert panel.pixel_info_scroll.horizontalScrollBar().maximum() > 0
    assert not panel._stable_copy_buttons["source"].isHidden()
    header_cell = panel._stable_value_cells[0]
    header_button_rect = panel._stable_copy_buttons["all"].geometry()
    assert header_cell._visible_cell_rect().contains(header_button_rect)

    button_rect = panel._stable_copy_buttons["source"].geometry()
    visible_rect = source_cell._visible_cell_rect()

    assert visible_rect.contains(button_rect)
    if visible_rect.width() >= (
        button_rect.width() + CopyableStableValueCell.COPY_BUTTON_RIGHT_MARGIN
    ):
        assert (
            button_rect.right()
            == visible_rect.right() - CopyableStableValueCell.COPY_BUTTON_RIGHT_MARGIN
        )

    panel.pixel_info_scroll.horizontalScrollBar().setValue(
        min(50, panel.pixel_info_scroll.horizontalScrollBar().maximum())
    )
    source_cell._position_copy_button()
    header_cell._position_copy_button()
    header_button_rect = panel._stable_copy_buttons["all"].geometry()
    assert header_cell._visible_cell_rect().contains(header_button_rect)

    button_rect = panel._stable_copy_buttons["source"].geometry()
    visible_rect = source_cell._visible_cell_rect()

    assert not panel._stable_copy_buttons["source"].isHidden()
    assert visible_rect.contains(button_rect)
    if visible_rect.width() >= (
        button_rect.width() + CopyableStableValueCell.COPY_BUTTON_RIGHT_MARGIN
    ):
        assert (
            button_rect.right()
            == visible_rect.right() - CopyableStableValueCell.COPY_BUTTON_RIGHT_MARGIN
        )


def test_stable_pixel_copy_button_appears_when_twenty_pixels_are_visible():
    _app()
    copy_button = QToolButton()
    copy_button.setFixedSize(
        CopyableStableValueCell.COPY_BUTTON_SIZE,
        CopyableStableValueCell.COPY_BUTTON_SIZE,
    )
    cell = CopyableStableValueCell(
        value_widget=QLabel("captured value"),
        copy_button=copy_button,
    )
    cell.resize(100, 28)
    cell._visible_cell_rect = lambda: QRect(
        0,
        0,
        CopyableStableValueCell.MIN_VISIBLE_WIDTH_FOR_COPY_BUTTON,
        28,
    )

    cell._position_copy_button()

    visible_rect = cell._visible_cell_rect()
    button_rect = copy_button.geometry()
    assert visible_rect.width() == CopyableStableValueCell.MIN_VISIBLE_WIDTH_FOR_COPY_BUTTON
    assert not copy_button.isHidden()
    assert visible_rect.contains(button_rect)

    cell._visible_cell_rect = lambda: QRect(0, 0, 80, 28)
    cell._position_copy_button()

    visible_rect = cell._visible_cell_rect()
    button_rect = copy_button.geometry()
    assert (
        button_rect.right()
        == visible_rect.right() - CopyableStableValueCell.COPY_BUTTON_RIGHT_MARGIN
    )
    assert visible_rect.contains(button_rect)


def test_stable_pixel_copy_buttons_copy_individual_and_all_values():
    app = _app()
    panel = ImageInspectionPanel()
    probe = PixelProbe(
        available=True,
        inside_image=True,
        rgba=(10, 20, 30, 255),
        hsv_degrees=(210, 67, 12),
        x=5,
        y=6,
        source_ref="frame.png",
    )

    panel.set_probe(probe)

    panel._stable_copy_buttons["coord"].click()
    assert app.clipboard().text() == "x 5  y 6"

    panel._stable_copy_buttons["all"].click()
    copied = app.clipboard().text()
    assert "Координаты: x 5  y 6" in copied
    assert "RGB / HEX: 10, 20, 30, A 255" in copied
    assert "Источник: frame.png" in copied


def test_magnifier_detached_and_follow_cursor():
    _app()
    panel = ImageInspectionPanel()
    panel.set_magnifier_visible(True)

    assert panel.magnifier_host.is_detached is False
    assert panel.magnifier_container.isHidden() is False

    # Detach magnifier
    panel.magnifier_host.set_detached(True)
    assert panel.magnifier_host.is_detached is True
    assert panel.magnifier_host._floating_window is not None

    # Enable follow cursor
    panel.magnifier_host.set_follow_cursor(True)
    assert panel.magnifier_host.is_follow_cursor is True

    # Check bounds calculation
    panel.magnifier_host.update_position(QPoint(100, 100))
    fw = panel.magnifier_host._floating_window
    assert fw.x() == 120  # 100 + 20 dx
    assert fw.y() == 120  # 100 + 20 dy

    # Attach magnifier back
    panel.magnifier_host.set_detached(False)
    assert panel.magnifier_host.is_detached is False
    assert panel.magnifier_container.isHidden() is False
    assert panel.magnifier_host._floating_window is None

    # Explicitly clean up panel floating window
    panel.cleanup()


def test_detached_magnifier_is_owned_tool_not_global_topmost(qtbot):
    panel = ImageInspectionPanel()
    qtbot.addWidget(panel)
    panel.show()

    panel.set_magnifier_visible(True)
    panel.magnifier_host.set_detached(True)

    floating = panel.magnifier_host._floating_window
    assert floating is not None
    assert floating.parentWidget() is panel.window()
    assert floating.windowFlags() & Qt.WindowType.Tool
    assert not floating.windowFlags() & Qt.WindowType.WindowStaysOnTopHint

    panel.cleanup()
