from __future__ import annotations

import numpy as np

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter
from PySide6.QtGui import QUndoStack
from PySide6.QtWidgets import QApplication, QScrollArea

from screen_selector.selector.application.display_transform_processor import (
    DisplayTransformProcessor,
)
from screen_selector.selector.application.canvas.workspace.layer_controller import (CanvasLayerController)
from screen_selector.selector.application.line_profile_export import (
    profile_csv,
    profile_tsv,
    write_profile_csv,
)
from screen_selector.selector.application.line_profile_sampler import (
    LineProfileSampler,
)
from screen_selector.selector.application.navigator_controller import (
    NavigatorController,
)
from screen_selector.selector.domain.canvas_diagnostics import CanvasIssue, CanvasOperationResult
from screen_selector.selector.domain.canvas_layers import (
    default_canvas_layer_stack,
)
from screen_selector.selector.application.measurement_commands import (
    AddMeasurementCommand,
    DeleteMeasurementCommand,
)
from screen_selector.selector.application.measurement_store import (
    MeasurementStore,
)
from screen_selector.selector.domain.display_transform import (
    DisplayTransform,
    RAW_DISPLAY_TRANSFORM,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.measurement import LineMeasurement
from screen_selector.selector.domain.pixel_probe import PixelProbe
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.image_inspection.analysis_widget import (
    ImageAnalysisWidget,
)
from screen_selector.selector.ui.image_inspection.fullscreen_hud import (
    FullscreenInspectionHud,
)
from screen_selector.selector.ui.image_inspection.layers_widget import (
    CanvasLayersWidget,
)
from screen_selector.selector.ui.image_inspection.navigator_overlay import (
    CanvasNavigatorOverlay,
)
from tests.canvas_analysis_stand import AnalysisCanvas


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _source() -> CanvasImageSource:
    image = QImage(3, 1, QImage.Format.Format_RGBA8888)
    image.setPixelColor(0, 0, QColor(10, 20, 30, 255))
    image.setPixelColor(1, 0, QColor(60, 70, 80, 200))
    image.setPixelColor(2, 0, QColor(110, 120, 130, 150))
    return CanvasImageSource.from_qimage(image, source_ref="source.png")


def test_display_transform_is_explicit_and_validated():
    assert DisplayTransform().active is False
    assert DisplayTransform(channel="gray").active is True
    assert DisplayTransform(low=10, high=200).active is True

    try:
        DisplayTransform(channel="unknown").normalized()
    except ValueError as exc:
        assert "Unsupported display channel" in str(exc)
    else:
        raise AssertionError("Invalid display channel was accepted.")


def test_display_levels_do_not_mutate_source_image():
    source = _source()
    transformed = DisplayTransformProcessor().apply(
        source,
        DisplayTransform(low=10, high=110),
    )

    assert transformed.pixelColor(0, 0).getRgb() == (0, 26, 51, 255)
    assert transformed.pixelColor(2, 0).getRgb() == (255, 255, 255, 150)
    assert source.image.pixelColor(0, 0).getRgb() == (10, 20, 30, 255)


def test_grayscale_display_uses_supplied_lookup_table():
    source = _source()
    lookup = tuple((255 - value, 0, value, 255) for value in range(256))
    transformed = DisplayTransformProcessor().apply(
        source,
        DisplayTransform(channel="gray", lookup_table=lookup),
    )

    source_rgb = np.array([10, 20, 30], dtype=np.float32)
    luminance = int(round(float(source_rgb @ np.array([0.299, 0.587, 0.114]))))
    assert transformed.pixelColor(0, 0).getRgb() == (
        255 - luminance,
        0,
        luminance,
        255,
    )


def test_line_profile_samples_raw_source_and_clamps_endpoints():
    profile = LineProfileSampler().sample(
        _source(),
        QPointF(-4.0, 0.0),
        QPointF(9.0, 0.0),
    )

    assert profile.sample_count == 3
    assert profile.x == (0, 1, 2)
    assert profile.red == (10, 60, 110)
    assert profile.green == (20, 70, 120)
    assert profile.blue == (30, 80, 130)
    assert profile.source_ref == "source.png"


def test_line_profile_exports_tsv_and_csv(tmp_path):
    profile = LineProfileSampler().sample(
        _source(),
        QPointF(0.0, 0.0),
        QPointF(2.0, 0.0),
    )
    target = tmp_path / "profile.csv"

    write_profile_csv(profile, target)

    assert profile_tsv(profile).startswith(
        "distance_px\tx\ty\tred\tgreen\tblue\tluminance\t"
        "sampled_layer\tsource_ref\n"
    )
    assert profile_csv(profile).startswith(
        "distance_px,x,y,red,green,blue,luminance,"
        "sampled_layer,source_ref\n"
    )
    assert target.read_text(encoding="utf-8") == profile_csv(profile)


def test_canvas_keeps_raw_image_separate_from_display_image(qtbot):
    canvas = AnalysisCanvas(qtbot, _source())
    view = canvas.primary
    canvas.analysis.apply_display_transform(DisplayTransform(channel="gray"))

    assert view.base_image.pixelColor(0, 0).getRgb() == (10, 20, 30, 255)
    assert view.display_pixmap.toImage().pixelColor(0, 0).red() != 10
    assert view.view_state()["display_transform_active"] is True


def test_canvas_pixel_grid_samples_the_visible_processed_image(qtbot):
    canvas = AnalysisCanvas(qtbot, _source())
    view = canvas.primary
    canvas.analysis.apply_display_transform(DisplayTransform(channel="gray"))

    sampled = view.visible_display_image()
    assert sampled is view.display_image
    assert sampled.pixelColor(0, 0).getRgb() == (18, 18, 18, 255)
    assert view.base_image.pixelColor(0, 0).getRgb() == (10, 20, 30, 255)

    assert canvas.presentations.assign("primary", "source").ok
    assert view.visible_display_image() is view.base_image


def test_analysis_controller_profiles_source_not_display_image(qtbot):
    canvas = AnalysisCanvas(qtbot, _source())
    view, controller = canvas.primary, canvas.analysis
    controller.apply_display_transform(DisplayTransform(channel="gray"))

    controller.handle_profile_line_started(QPointF(0.0, 0.0))
    controller.handle_profile_line_finished(QPointF(2.0, 0.0))

    assert controller.profile is not None
    assert controller.profile.red == (10, 60, 110)
    assert view.display_transform_active is True


def test_analysis_controller_surfaces_typed_presentation_rejection(qtbot, monkeypatch):
    canvas = AnalysisCanvas(qtbot, _source())
    controller = canvas.analysis
    issue = CanvasIssue(
        code="canvas_workspace_assignment_rejected",
        message="Finish the current canvas gesture first.",
        context={"pane_id": "primary"},
    )
    monkeypatch.setattr(
        canvas.presentations,
        "set_display_transform_for_pane",
        lambda *_args: CanvasOperationResult.failure(issue),
    )
    errors = []
    controller.error_occurred.connect(errors.append)

    controller.apply_display_transform(DisplayTransform(channel="gray"))

    assert errors == ["Finish the current canvas gesture first."]
    assert controller.display_state == RAW_DISPLAY_TRANSFORM


def test_analysis_widget_exposes_channels_and_profile_state():
    _app()
    widget = ImageAnalysisWidget()
    widget.set_source(_source())
    profile = LineProfileSampler().sample(
        _source(),
        QPointF(0.0, 0.0),
        QPointF(2.0, 0.0),
    )

    widget.set_profile(profile)

    assert widget.histogram_widget.channel_combo.count() == 5
    assert widget.profile_widget.copy_button.isEnabled() is True
    assert "3" in widget.profile_widget.status_label.text()
    assert "Исходное изображение" in widget.profile_widget.status_label.text()


def test_hidden_analysis_restores_latest_data_without_emitting_an_edit(qtbot):
    widget = ImageAnalysisWidget()
    qtbot.addWidget(widget)
    histogram = widget.histogram_widget
    plot = widget.profile_widget
    changes = []
    widget.display_transform_changed.connect(changes.append)
    widget.set_source(_source())
    histogram.reset_transform()
    assert changes == [RAW_DISPLAY_TRANSFORM]
    changes.clear()
    widget.set_source(None)
    widget.set_source(_source())
    histogram.set_transform(DisplayTransform(channel="red", low=10, high=215))
    profile = LineProfileSampler().sample(_source(), QPointF(0, 0), QPointF(2, 0))
    widget.set_profile(profile)
    widget.retranslate_ui()
    assert histogram.histogram is None and plot.plot is None
    assert plot.copy_button.isEnabled()

    widget.show()
    qtbot.waitExposed(widget)
    assert histogram.channel_combo.currentData() == "red"
    assert histogram.histogram.item.getLevels() == (10, 215)
    assert histogram.image_item.image is not None
    assert tuple(plot.red_curve.getData()[1]) == tuple(profile.red)
    charts = histogram.histogram, plot.plot
    widget.hide()
    widget.set_profile(None)
    widget.set_source(None)
    widget.show()
    assert charts == (histogram.histogram, plot.plot)
    assert histogram.image_item.image is None
    assert not plot.copy_button.isEnabled()
    assert changes == []


def test_analysis_widget_remains_resizable_and_splitter_driven():
    app = _app()
    widget = ImageAnalysisWidget()
    try:
        widget.resize(640, 360)
        widget.show()
        app.processEvents()

        assert widget.width() == 640
        assert widget.splitter.count() == 2
        assert widget.splitter.childrenCollapsible() is False
        assert widget.splitter.widget(0) is widget.histogram_widget
        assert widget.splitter.widget(1) is widget.profile_widget
        assert all(size > 0 for size in widget.splitter.sizes())

        widget.resize(640, 180)
        app.processEvents()
        assert widget.tone_profile_scroll.verticalScrollBar().maximum() > 0
        assert (
            widget.histogram_widget.height()
            >= widget.histogram_widget.MINIMUM_WORKING_HEIGHT
        )
        assert (
            widget.profile_widget.height()
            >= widget.profile_widget.MINIMUM_WORKING_HEIGHT
        )

        widget.splitter.setSizes((480, 160))
        wide_histogram = widget.histogram_widget.width()
        widget.splitter.setSizes((160, 480))
        narrow_histogram = widget.histogram_widget.width()
        assert wide_histogram > narrow_histogram

        widget.show_compare_evidence()
        app.processEvents()
        compare = widget.compare_evidence_widget
        assert compare.content_scroll.verticalScrollBar().maximum() > 0
        assert compare.tabs.height() >= 230
        assert compare.flicker_button.geometry().right() < compare.width()
    finally:
        widget.close()
        widget.deleteLater()
        app.processEvents()


def test_histogram_lut_refresh_does_not_implicitly_enable_grayscale():
    _app()
    widget = ImageAnalysisWidget()
    widget.set_source(_source())
    emitted = []
    widget.display_transform_changed.connect(emitted.append)

    widget.histogram_widget._handle_lookup_changed()

    assert widget.histogram_widget.channel_combo.currentData() == "rgb"
    assert emitted == []


def test_analysis_compact_actions_use_icons_and_keep_descriptions():
    _app()
    widget = ImageAnalysisWidget()
    buttons = (
        widget.histogram_widget.reset_button,
        widget.profile_widget.profile_button,
        widget.profile_widget.delete_button,
        widget.profile_widget.undo_button,
        widget.profile_widget.redo_button,
        widget.profile_widget.copy_button,
        widget.profile_widget.export_button,
        widget.compare_evidence_widget.fit_button,
        widget.compare_evidence_widget.refresh_button,
        widget.compare_evidence_widget.flicker_button,
    )

    assert all(button.text() == "" for button in buttons)
    assert all(not button.icon().isNull() for button in buttons)
    assert all(button.toolTip() for button in buttons)


def test_analysis_retranslate_updates_tabs_and_delegates_to_compare(
    qtbot,
    monkeypatch,
):
    widget = ImageAnalysisWidget()
    qtbot.addWidget(widget)
    widget.tabs.setCurrentWidget(widget.compare_evidence_widget)
    compare_calls = []
    monkeypatch.setattr(widget, "tr", lambda text: f"translated:{text}")
    monkeypatch.setattr(
        widget.compare_evidence_widget,
        "retranslate_ui",
        lambda: compare_calls.append("compare"),
    )

    widget.retranslate_ui()

    assert widget.tabs.tabText(widget.tabs.indexOf(widget.tone_profile_page)) == (
        "translated:Гистограмма и профиль"
    )
    assert widget.tabs.tabText(
        widget.tabs.indexOf(widget.compare_evidence_widget)
    ) == "translated:Сравнение и сведения"
    assert widget.tabs.currentWidget() is widget.compare_evidence_widget
    assert compare_calls == ["compare"]


def test_layer_order_and_lock_actions_use_stateful_icons():
    _app()
    widget = CanvasLayersWidget()
    layer_id = "annotations"
    lock = widget._locks[layer_id]

    assert lock.text() == ""
    assert lock.icon().isNull() is False
    assert widget._up_buttons[layer_id].text() == ""
    assert widget._up_buttons[layer_id].icon().isNull() is False
    assert widget._down_buttons[layer_id].text() == ""
    assert widget._down_buttons[layer_id].icon().isNull() is False
    unlocked_tooltip = lock.toolTip()

    lock.setChecked(True)

    assert lock.toolTip() != unlocked_tooltip
    assert lock.accessibleName() == lock.toolTip()


def test_navigator_projects_viewport_and_recenters_scrollbars():
    app = _app()
    image = QImage(400, 200, QImage.Format.Format_RGBA8888)
    image.fill(QColor(20, 30, 40))
    source = CanvasImageSource.from_qimage(image)
    view = CanvasWidgetView()
    view.set_image_source(source)
    scroll = QScrollArea()
    scroll.resize(220, 120)
    scroll.setWidget(view)
    scroll.setWidgetResizable(False)
    scroll.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    scroll.show()
    app.processEvents()
    overlay = CanvasNavigatorOverlay(scroll.viewport())
    controller = NavigatorController(
        canvas_view=view,
        scroll_area=scroll,
        overlay=overlay,
    )

    controller.set_source(source)
    state = controller.update_state()

    assert state.image_size == (400, 200)
    assert state.has_overflow is True
    assert overlay.isVisible() is True
    controller.recenter(QPointF(300.0, 100.0))
    assert scroll.horizontalScrollBar().value() > 0
    controller.set_enabled(False)
    assert overlay.isHidden() is True
    scroll.close()
    scroll.deleteLater()
    app.processEvents()


def test_navigator_size_is_adjustable_bounded_and_keeps_top_right_anchor():
    app = _app()
    image = QImage(800, 600, QImage.Format.Format_RGBA8888)
    image.fill(QColor(20, 30, 40))
    source = CanvasImageSource.from_qimage(image)
    view = CanvasWidgetView()
    view.set_image_source(source)
    scroll = QScrollArea()
    scroll.resize(640, 420)
    scroll.setWidget(view)
    scroll.setWidgetResizable(False)
    scroll.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    scroll.show()
    app.processEvents()
    overlay = CanvasNavigatorOverlay(scroll.viewport())
    controller = NavigatorController(
        canvas_view=view,
        scroll_area=scroll,
        overlay=overlay,
    )
    controller.set_source(source)
    original_right = overlay.geometry().right()
    changes = []
    overlay.size_changed.connect(lambda width, height: changes.append((width, height)))

    actual = controller.set_navigator_size(300, 210)

    assert actual.width() == 300
    assert actual.height() == 210
    assert controller.navigator_size() == actual
    assert overlay.geometry().right() == original_right
    assert changes == [(300, 210)]

    grip_position = QPointF(5.0, overlay.height() - 5.0)
    grip_global = QPointF(overlay.mapToGlobal(grip_position.toPoint()))
    overlay.mousePressEvent(
        QMouseEvent(
            QEvent.Type.MouseButtonPress,
            grip_position,
            grip_global,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    overlay.mouseMoveEvent(
        QMouseEvent(
            QEvent.Type.MouseMove,
            grip_position + QPointF(-40.0, 30.0),
            grip_global + QPointF(-40.0, 30.0),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    overlay.mouseReleaseEvent(
        QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            grip_position,
            grip_global + QPointF(-40.0, 30.0),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    assert controller.navigator_size().width() == 340
    assert controller.navigator_size().height() == 240
    assert overlay.geometry().right() == original_right

    assert controller.set_navigator_size(10_000, 10_000).width() <= 480
    assert controller.set_navigator_size(1, 1).width() >= 120
    assert controller.navigator_size().height() >= 80
    scroll.close()
    scroll.deleteLater()
    app.processEvents()


def test_canvas_layer_controller_applies_validated_runtime_state():
    _app()
    view = CanvasWidgetView()
    controller = CanvasLayerController(canvas_view=view)

    controller.set_layer_state("cv", False, 0.35, True)

    state = view.canvas_layer_states["cv"]
    assert state.visible is False
    assert state.opacity == 0.35
    assert state.locked is True
    assert view.layer_locked("cv") is True
    try:
        controller.set_layer_state("missing", True, 1.0, False)
    except ValueError as exc:
        assert "Unknown selector canvas layer" in str(exc)
    else:
        raise AssertionError("Unknown canvas layer was accepted.")


def test_canvas_layer_stack_reorders_bottom_to_top_strictly():
    stack = default_canvas_layer_stack()
    order = ("base", "annotations", "features", "cv", "agent", "measurements")

    reordered = stack.reordered(order)

    assert reordered.layer_ids == order
    assert reordered.state("cv").layer_id == "cv"
    for invalid in (
        order[:-1],
        order[:-1] + ("cv",),
        order[:-1] + ("unknown",),
    ):
        try:
            stack.reordered(invalid)
        except (KeyError, ValueError):
            pass
        else:
            raise AssertionError(f"Invalid canvas layer stack was accepted: {invalid}")


def test_canvas_layer_controller_emits_reordered_stack():
    _app()
    view = CanvasWidgetView()
    controller = CanvasLayerController(canvas_view=view)
    captured = []
    controller.stack_changed.connect(captured.append)
    order = ("base", "annotations", "features", "cv", "agent", "measurements")

    controller.set_layer_order(order)

    assert controller.stack.layer_ids == order
    assert tuple(view.canvas_layer_states) == order
    assert captured[-1].layer_ids == order


def test_canvas_layer_controller_project_restore_resets_runtime_locks():
    _app()
    view = CanvasWidgetView()
    controller = CanvasLayerController(canvas_view=view)
    controller.set_layer_state("features", False, 0.4, True)
    payload = controller.project_state()

    assert "locked" not in payload["layers"][3]

    controller.set_layer_state("features", True, 1.0, False)
    controller.restore_project_state(payload)

    restored = controller.stack.state("features")
    assert restored.visible is False
    assert restored.opacity == 0.4
    assert restored.locked is False


def test_canvas_view_paints_content_layers_in_runtime_order():
    app = _app()
    view = CanvasWidgetView()
    view.resize(120, 80)
    order = ("base", "annotations", "features", "cv", "agent", "measurements")
    view.set_canvas_layer_stack(default_canvas_layer_stack().reordered(order))
    painted = []
    view._paint_pipeline.draw_layer = (
        lambda _view, _painter, layer_id, **_kwargs: painted.append(layer_id)
    )
    view._paint_pipeline.draw_view_aids = lambda *_args, **_kwargs: None
    target = QImage(120, 80, QImage.Format.Format_ARGB32_Premultiplied)
    target.fill(Qt.GlobalColor.transparent)
    painter = QPainter(target)

    view.render(painter, QPoint())
    painter.end()
    app.processEvents()

    assert painted == list(order)


def test_canvas_layers_widget_emits_locked_state():
    _app()
    widget = CanvasLayersWidget()
    captured = []
    widget.layer_state_changed.connect(
        lambda layer_id, visible, opacity, locked: captured.append(
            (layer_id, visible, opacity, locked)
        )
    )

    widget._locks["annotations"].setChecked(True)

    assert captured
    layer_id, visible, opacity, locked = captured[-1]
    assert layer_id == "annotations"
    assert visible is True
    assert opacity == 1.0
    assert locked is True


def test_canvas_layers_widget_emits_bottom_to_top_order_after_move():
    _app()
    widget = CanvasLayersWidget()
    captured = []
    widget.layer_order_changed.connect(captured.append)

    widget._move_layer("measurements", 1)

    assert captured[-1] == (
        "base",
        "cv",
        "annotations",
        "features",
        "measurements",
        "agent",
    )


def test_canvas_render_pipeline_draws_display_and_measurement_layers():
    _app()
    source = _source()
    view = CanvasWidgetView()
    view.set_image_source(source)
    view.set_scale_factor(10.0)
    view.resize(view.sizeHint())
    view.set_profile_line((QPointF(0.0, 0.0), QPointF(2.0, 0.0)))
    target = QImage(
        view.width(),
        view.height(),
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    target.fill(QColor(255, 255, 255))
    painter = QPainter(target)

    view.render(painter, QPoint())
    painter.end()

    assert target.isNull() is False


def test_measurement_commands_support_add_delete_undo_and_redo():
    _app()
    profile = LineProfileSampler().sample(
        _source(),
        QPointF(0.0, 0.0),
        QPointF(2.0, 0.0),
    )
    measurement = LineMeasurement("measurement-1", 1, profile)
    store = MeasurementStore()
    undo_stack = QUndoStack()

    undo_stack.push(AddMeasurementCommand(store, measurement))
    assert store.measurements == (measurement,)
    assert store.selected_id == "measurement-1"
    undo_stack.undo()
    assert store.measurements == ()
    undo_stack.redo()
    assert store.measurements == (measurement,)

    undo_stack.push(DeleteMeasurementCommand(store, "measurement-1"))
    assert store.measurements == ()
    undo_stack.undo()
    assert store.measurements == (measurement,)
    assert store.selected_id == "measurement-1"


def test_analysis_controller_creates_and_undoes_measurement_objects(qtbot):
    canvas = AnalysisCanvas(qtbot, _source())
    controller = canvas.analysis

    controller.handle_profile_line_started(QPointF(0.0, 0.0))
    controller.handle_profile_line_finished(QPointF(2.0, 0.0))

    assert len(controller.measurements) == 1
    measurement_id = controller.measurements[0].measurement_id
    assert controller.measurement_store.selected_id == measurement_id
    controller.undo_measurement_change()
    assert controller.measurements == ()
    controller.redo_measurement_change()
    assert len(controller.measurements) == 1
    controller.delete_selected_measurement()
    assert controller.measurements == ()
    controller.undo_measurement_change()
    assert len(controller.measurements) == 1


def test_measurement_selection_subject_round_trip(qtbot):
    canvas = AnalysisCanvas(qtbot, _source())
    controller = canvas.analysis
    controller.handle_profile_line_started(QPointF(0.0, 0.0))
    controller.handle_profile_line_finished(QPointF(2.0, 0.0))
    measurement_id = controller.measurements[0].measurement_id

    controller.handle_selection_subject_changed(SelectionSubject.none())
    assert controller.measurement_store.selected_id == ""
    controller.handle_selection_subject_changed(
        SelectionSubject.measurement(measurement_id)
    )

    assert controller.measurement_store.selected_id == measurement_id
    assert SelectionSubject.measurement(measurement_id).kind == (
        SelectionSubjectKind.MEASUREMENT
    )


def test_canvas_view_hit_tests_measurement_lines():
    _app()
    source = _source()
    view = CanvasWidgetView()
    view.set_image_source(source)
    profile = LineProfileSampler().sample(
        source,
        QPointF(0.0, 0.0),
        QPointF(2.0, 0.0),
    )
    measurement = LineMeasurement("measurement-1", 1, profile)
    view.set_measurements((measurement,), "")
    view.set_scale_factor(10.0)

    assert view.measurement_at_canvas_position(QPointF(1.0, 0.2)) == (
        "measurement-1"
    )
    assert view.measurement_at_canvas_position(QPointF(1.0, 5.0)) == ""


def test_fullscreen_hud_tracks_probe_and_view_state():
    app = _app()
    scroll = QScrollArea()
    scroll.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    scroll.show()
    app.processEvents()
    viewport = scroll.viewport()
    hud = FullscreenInspectionHud(viewport)
    probe = PixelProbe(
        available=True,
        inside_image=True,
        x=1,
        y=0,
        rgba=(60, 70, 80, 200),
    )

    hud.set_probe(probe)
    hud.set_view_state(
        {
            "scale": 2.0,
            "interpolation": "nearest",
            "grid_enabled": True,
            "display_transform_active": True,
        }
    )
    hud.set_fullscreen_active(True)

    assert "x 1" in hud.coordinate_label.text()
    assert "#3C4650" in hud.color_label.text()
    assert "200%" in hud.view_label.text()
    assert hud.isVisible() is True
    scroll.close()
