from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QImage, QKeyEvent
from PySide6.QtWidgets import QApplication, QToolButton, QVBoxLayout, QWidget

from screen_selector.cv.pipeline.stage_gallery import (
    GRAPH_SOURCE,
    LINEAR_SOURCE,
    PipelineStageGalleryDialog,
    StageGalleryItem,
    StageGallerySnapshot,
    collect_stage_gallery_snapshot,
    show_stage_gallery,
)
from screen_selector.cv.pipeline.stage_gallery_launcher import (
    configure_stage_gallery_button,
)
from screen_selector.cv.pipeline.ui.step_previews import StepPreviewsPanel


def _image(color: str, *, width: int = 96, height: int = 64) -> QImage:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    return image


def _panel(trace, *, runtime: str = "linear_pipeline"):
    return SimpleNamespace(
        _pipeline_step_previews=list(trace),
        _pipeline_frame=SimpleNamespace(metrics={"runtime": runtime}),
        pipeline_editor=SimpleNamespace(
            get_spec=lambda: SimpleNamespace(cv_mode="general")
        ),
    )


def test_linear_gallery_collects_existing_step_trace_and_copies_images():
    source = _image("#335577")
    panel = _panel(
        [
            {
                "idx": 1,
                "id": "step-1",
                "type": "canny",
                "family": "image_to_mask",
                "io": "image -> mask",
                "ms": 12.5,
                "mask_cov": 0.25,
                "qimg": source,
            }
        ]
    )

    snapshot = collect_stage_gallery_snapshot(panel, expected_source=LINEAR_SOURCE)

    assert snapshot.source == LINEAR_SOURCE
    assert len(snapshot.items) == 1
    assert snapshot.items[0].stage_id == "step-1"
    assert snapshot.items[0].image is not source
    assert snapshot.items[0].image.size() == source.size()
    assert "12.5 ms" in snapshot.items[0].meta
    assert "25.0%" in snapshot.items[0].details


def test_gallery_uses_readable_operation_title_with_real_typed_pipeline_mode():
    from screen_selector.cv.pipeline.models import PipelineSpec

    panel = _panel([{"id": "contours", "type": "contours_detect", "title": "contours_detect"}])
    panel.pipeline_editor.get_spec = PipelineSpec
    snapshot = collect_stage_gallery_snapshot(panel, expected_source=LINEAR_SOURCE)
    assert snapshot.items[0].title == "Contours"


def test_graph_gallery_reads_preview_from_typed_output_payload():
    preview = _image("#663399", width=120, height=80)
    panel = _panel(
        [
            {
                "idx": 2,
                "id": "node-2",
                "title": "Threshold branch",
                "type": "adaptive_threshold",
                "trace_role": "method",
                "runtime_state": "executed",
                "debug": {"preview_projection": {"kind": "omitted_budget"}},
                "output_payloads": [
                    {
                        "port_key": "mask",
                        "kind": "mask",
                        "preview_qimg": preview,
                        "debug": {"preview_projection": {
                            "kind": "thumbnail", "source_size": [1200, 800],
                        }},
                    }
                ],
            }
        ],
        runtime="advanced_method_flow",
    )

    snapshot = collect_stage_gallery_snapshot(panel, expected_source=GRAPH_SOURCE)

    assert len(snapshot.items) == 1
    assert snapshot.items[0].title == "Threshold branch"
    assert snapshot.items[0].image is not None
    assert snapshot.items[0].image.size() == preview.size()
    assert snapshot.items[0].status == "executed"
    assert "Миниатюра" in snapshot.items[0].meta
    assert "1200" in snapshot.items[0].details
    assert "лимит памяти" not in snapshot.items[0].details


def test_gallery_rejects_trace_from_the_other_runtime_surface():
    panel = _panel([{"idx": 1, "type": "canny", "qimg": _image("red")}])

    snapshot = collect_stage_gallery_snapshot(panel, expected_source=GRAPH_SOURCE)

    assert snapshot.items == ()
    assert "Последний runtime" in snapshot.message


def test_gallery_hover_is_delayed_and_does_not_select_editor_stage(qt_application):
    first = StageGalleryItem(
        index=1,
        stage_id="one",
        stage_type="first",
        title="First",
        image=_image("red"),
        meta="first meta",
        details="first details",
        status="executed",
    )
    second = StageGalleryItem(
        index=2,
        stage_id="two",
        stage_type="second",
        title="Second",
        image=_image("blue"),
        meta="second meta",
        details="second details",
        status="executed",
    )
    snapshot = StageGallerySnapshot(
        source=LINEAR_SOURCE,
        items=(first, second),
        message="2 stages",
    )
    source_parent = QWidget()
    source_layout = QVBoxLayout(source_parent)
    editor = QWidget(source_parent)
    editor_layout = QVBoxLayout(editor)
    first_card = QWidget(editor)
    second_card = QWidget(editor)
    editor_layout.addWidget(first_card)
    editor_layout.addWidget(second_card)
    editor._step_cards = {"one": first_card, "two": second_card}
    editor.pipeline_previews_pane = QWidget(editor)
    editor.pipeline_previews_pane.show()
    preview_visibility: list[bool] = []
    editor.set_inline_stage_preview_visibility = preview_visibility.append
    selection_calls: list[str] = []
    editor._select_step_id = selection_calls.append
    source_layout.addWidget(editor)

    dialog = PipelineStageGalleryDialog()
    try:
        assert dialog.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint
        dialog.set_context(
            panel=SimpleNamespace(),
            source=LINEAR_SOURCE,
            provider=lambda: snapshot,
            editor_widget=editor,
        )
        dialog.refresh()
        dialog._bind_hover_targets()

        assert not hasattr(dialog, "gallery_scroll")
        assert dialog._hover_targets[first_card] == 0
        assert dialog._hover_targets[second_card] == 1
        dialog.eventFilter(second_card, QEvent(QEvent.Type.Enter))
        assert dialog._hover_open_timer.interval() == 650
        assert dialog._hover_open_timer.isActive()
        assert not dialog._hover_popup.isVisible()
        assert selection_calls == []

        dialog._show_pending_hover()
        assert dialog._hover_popup.title_label.text() == "2. Second"
        assert "second details" in dialog._hover_popup.details_label.text()
        assert selection_calls == []
    finally:
        dialog.close()


def test_gallery_temporarily_hosts_editor_and_hides_duplicate_preview_column(qt_application):
    source_parent = QWidget()
    source_layout = QVBoxLayout(source_parent)
    editor = QWidget(source_parent)
    preview_visibility: list[bool] = []
    editor.set_inline_stage_preview_visibility = preview_visibility.append
    editor.pipeline_previews_pane = QWidget(editor)
    editor.pipeline_previews_pane.show()
    inspectors_action = QAction("Инспекторы", editor)
    inspectors_action.setCheckable(True)
    editor.panel_toggle_actions = lambda: (inspectors_action,)
    panel_header_visibility: list[bool] = []
    editor.set_panel_header_visible = panel_header_visibility.append
    source_layout.addWidget(editor)
    dialog = PipelineStageGalleryDialog()
    try:
        dialog.set_context(
            panel=SimpleNamespace(),
            source=LINEAR_SOURCE,
            provider=lambda: StageGallerySnapshot(source=LINEAR_SOURCE, items=()),
            editor_widget=editor,
        )

        assert editor.parentWidget() is dialog.editor_pane
        assert dialog.editor_layout.indexOf(editor) >= 0
        assert source_layout.indexOf(editor) == -1
        assert preview_visibility == [True]
        assert editor.pipeline_previews_pane.isHidden()
        assert [button.text() for button in dialog._panel_toggle_buttons] == [
            "Инспекторы"
        ]
        assert panel_header_visibility == [False]
    finally:
        dialog.close()

    assert editor.parentWidget() is source_parent
    assert source_layout.indexOf(editor) == 0
    assert preview_visibility == [True, False]
    assert not editor.pipeline_previews_pane.isHidden()
    assert panel_header_visibility == [False, True]
    assert dialog._panel_toggle_buttons == []


def test_linear_gallery_launcher_does_not_parent_dialog_to_rehosted_editor(qt_application):
    source_parent = QWidget()
    source_layout = QVBoxLayout(source_parent)
    editor = QWidget(source_parent)
    editor.set_inline_stage_preview_visibility = lambda _visible: None
    editor._step_cards = {}
    source_layout.addWidget(editor)
    panel = SimpleNamespace(
        _pipeline_step_previews=[],
        _pipeline_frame=SimpleNamespace(metrics={"runtime": "linear_pipeline"}),
        pipeline_editor=SimpleNamespace(
            linear_editor=editor,
            get_spec=lambda: SimpleNamespace(cv_mode="general"),
        ),
    )

    dialog = show_stage_gallery(panel=panel, parent=editor, source=LINEAR_SOURCE)
    try:
        assert dialog.parentWidget() is None
        assert editor.parentWidget() is dialog.editor_pane
    finally:
        dialog.close()


def test_stage_gallery_launcher_icon_has_light_theme_contrast(qt_application):
    button = QToolButton()
    configure_stage_gallery_button(button, tooltip="Open gallery")
    image = button.icon().pixmap(button.iconSize()).toImage()
    visible_pixels = [
        image.pixelColor(x, y)
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha() > 128
    ]

    assert visible_pixels
    assert min(pixel.lightness() for pixel in visible_pixels) < 170


@pytest.mark.parametrize("geometry_format,data", [
    ("rect_xywh", (12, 15, 30, 20)),
    ("rotated_rect", ((50, 40), (25, 15), -35)),
    ("polygon", np.array([[[10, 10]], [[20, 30]], [[30, 10]]], np.int32)),
    ("points", np.array([[[25, 40]], [[60, 30]]], np.float32)),
    ("line_segments", np.array([[[10, 10, 80, 50]]], np.int32)),
    ("hough_lines", np.array([[[30., 0.]]], np.float32)),
    ("circles", np.array([[[50, 50, 10, 99]]], np.float32)),
    ("ellipses", [((50, 40), (30, 12), 65)]),
    ("keypoints", [{"pt": [50, 50], "size": 12, "angle": 40}]),
])
def test_expanded_inspector_uses_published_geometry_pixels_without_reexecution(
    qtbot, monkeypatch, geometry_format, data,
):
    from screen_selector.cv.programmable.contracts import OperationContract, OperationPort
    from screen_selector.cv.programmable.payloads import validate_outputs
    from screen_selector.cv.programmable.values import CVValuePayload
    from screen_selector.cv.utils.geometry_preview import build_geometry_preview
    from screen_selector.cv.methods.custom import PythonCodeCVMethod

    roi = np.full((100, 120, 3), 30, np.uint8)
    contract = OperationContract((OperationPort("image", "image"),), (OperationPort("elements", "elements"),))
    elements = validate_outputs(contract, {"elements": [{"geometry_format": geometry_format, "data": data}]}, {"image": roi})["elements"]
    rendered = build_geometry_preview(elements=elements, reference_image=roi)
    assert rendered is not None
    rendered = rendered.convertToFormat(QImage.Format.Format_ARGB32)
    rendered.setPixelColor(0, 0, QColor(0, 0, 0, 0))  # Retained nonrectangular ROI clipping.
    expected = QImage(rendered)
    monkeypatch.setattr(PythonCodeCVMethod, "run_node", lambda *args, **kwargs: pytest.fail("renderer executed code"))
    trace = [{
        "id": "geometry", "type": "python_code", "qimg": rendered,
        "output_payloads": [{"port_key": "found", "label": "Found geometry", "kind": "elements", "available": True,
                             "summary": f"elements {geometry_format}", "table": {"rows": elements}},
                            {"port_key": "statistics", "kind": "values", "available": True,
                             "summary": str(CVValuePayload(np.ones((3, 4), np.float32)).summary())}],
    }]
    snapshot = collect_stage_gallery_snapshot(_panel(trace), expected_source=LINEAR_SOURCE)
    rendered.fill(QColor("black"))
    dialog = PipelineStageGalleryDialog()
    qtbot.addWidget(dialog)
    dialog._hover_popup.show_item(snapshot.items[0], QRect(10, 10, 700, 650), QRect(20, 20, 100, 50))
    inspector = dialog._hover_popup.result_inspector
    assert isinstance(inspector, StepPreviewsPanel)
    assert inspector.material_box.currentData() == ("preview", "")
    assert inspector.image_view.image == expected
    assert inspector.image_view.image.pixelColor(0, 0).alpha() == 0
    assert inspector.stages[0].materials[0].table["rows"] == elements
    inspector.material_box.setCurrentIndex(inspector._find_data(inspector.material_box, ("output", "statistics")))
    assert inspector.image_view.image is None
    assert "ndarray" in inspector.details.toPlainText()
    assert "3, 4" in inspector.details.toPlainText()
    dialog.close()


@pytest.mark.parametrize("source,runtime", [(LINEAR_SOURCE, "linear_pipeline"), (GRAPH_SOURCE, "advanced_method_flow")])
def test_expanded_mixed_ports_and_nonvisual_stage_remain_inspectable(qtbot, source, runtime):
    table = {"columns": ["answer"], "rows": [{"answer": 0}]}
    contour_preview = _image("cyan")
    trace = [{"id": "mixed", "type": "python_code", "qimg": _image("green"),
              "input_payloads": [{"port_key": "source", "kind": "image", "preview_qimg": _image("red")}],
              "output_payloads": [
                  {"port_key": "contour", "kind": "contours", "preview_qimg": contour_preview},
                  {"port_key": "segmentation", "kind": "mask", "preview_qimg": _image("blue")},
                  {"port_key": "records", "kind": "elements", "available": True, "summary": "ordinary records", "table": table},
                  {"port_key": "matches", "kind": "values", "available": True, "summary": "DMatch queryIdx/trainIdx/distance"},
              ]},
             {"id": "nonvisual", "type": "python_code", "status": "executed",
              "input_payloads": [{"port_key": "source", "kind": "image", "preview_qimg": _image("red")}],
              "output_payloads": [{"port_key": "values", "kind": "values", "available": True, "summary": "values null"}]}]
    snapshot = collect_stage_gallery_snapshot(_panel(trace, runtime=runtime), expected_source=source)
    table["rows"][0]["answer"] = 999
    contour_preview.fill(QColor("black"))
    dialog = PipelineStageGalleryDialog()
    qtbot.addWidget(dialog)
    editor = QWidget()
    qtbot.addWidget(editor)
    editor._step_cards = {stage.stage_id: QWidget(editor) for stage in snapshot.items}
    dialog.set_context(panel=SimpleNamespace(), source=source, provider=lambda: snapshot, editor_widget=editor)
    dialog.refresh()
    dialog._bind_hover_targets()
    try:
        assert dialog._item_index_by_stage_id("nonvisual") == 1
        assert snapshot.items[1].image is None
        dialog._pin_hover(0, QRect(20, 20, 100, 50))
        inspector = dialog._hover_popup.result_inspector
        for port, color in (("contour", "cyan"), ("segmentation", "blue")):
            inspector.material_box.setCurrentIndex(inspector._find_data(inspector.material_box, ("output", port)))
            assert inspector.image_view.image.pixelColor(0, 0) == QColor(color)
        inspector.material_box.setCurrentIndex(inspector._find_data(inspector.material_box, ("output", "records")))
        assert inspector.image_view.image is None
        assert '"answer": 0' in inspector.details.toPlainText()
        assert '999' not in inspector.details.toPlainText()
        assert not inspector.details.isHidden()
        dialog._pinned_hover_index = None
        dialog._schedule_hover_open(1, QRect(20, 20, 100, 50))
        assert dialog._hover_open_timer.isActive()
        dialog._show_pending_hover()
        assert inspector.selected_stage_id == "nonvisual"
        assert inspector.material_box.currentData() == ("output", "values")
        assert inspector.image_view.image is None
        assert "values null" in inspector.details.toPlainText()
        inspector.material_box.setCurrentIndex(inspector._find_data(inspector.material_box, ("input", "source")))
        assert inspector.image_view.image.pixelColor(0, 0) == QColor("red")
    finally:
        dialog.close()


def test_linear_icon_click_registers_window_and_restores_unchanged_editor(qtbot, monkeypatch):
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec
    from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor

    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    monkeypatch.setattr(PipelineEditor, "_schedule_pipeline_save", lambda self: None)
    panel = QWidget()
    qtbot.addWidget(panel)
    panel._pipeline_frame = SimpleNamespace(metrics={"runtime": "linear_pipeline"})
    panel._pipeline_step_previews = [{"id": "authored", "type": "canny", "qimg": _image("blue")}]
    owned = []
    panel.register_owned_dialog = owned.append
    layout = QVBoxLayout(panel)
    editor = PipelineEditor(panel)
    layout.addWidget(editor)
    panel.pipeline_editor = SimpleNamespace(linear_editor=editor, get_spec=editor.get_spec)
    editor.hydrate_spec(PipelineSpec(steps=[StepSpec(id="authored", type="canny", params={"threshold1": 73})]))
    editor._select_step_id("authored")
    before = serialize_pipeline_spec(editor.get_spec())
    panel.show()
    assert not editor.stage_gallery_btn.icon().isNull()
    assert editor.stage_gallery_btn.text() == ""
    qtbot.mouseClick(editor.stage_gallery_btn, Qt.MouseButton.LeftButton)
    dialog = panel._pipeline_stage_gallery_window
    qtbot.addWidget(dialog)
    try:
        assert owned == [dialog]
        assert dialog.objectName() == "CVExpandedWorkflowWindow"
        assert dialog._attached_editor is editor
        assert editor.parentWidget() is dialog.editor_pane
        assert layout.indexOf(editor) == -1
        assert serialize_pipeline_spec(editor.get_spec()) == before
        qtbot.mouseClick(dialog.close_button, Qt.MouseButton.LeftButton)
        assert editor.parentWidget() is panel
        assert layout.indexOf(editor) == 0
        assert editor._selected_step_id == "authored"
        assert serialize_pipeline_spec(editor.get_spec()) == before
        qtbot.mouseClick(editor.stage_gallery_btn, Qt.MouseButton.LeftButton)
        assert panel._pipeline_stage_gallery_window is dialog
        assert owned == [dialog]
    finally:
        dialog.close()


class _SidebarGalleryOwner(QWidget):
    result_ready = Signal(object)


@pytest.mark.parametrize("source", [LINEAR_SOURCE, GRAPH_SOURCE])
def test_expanded_sidebar_keeps_real_editor_wide_controls_reachable_and_popup_inside(qtbot, monkeypatch, source):
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec
    from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor
    from screen_selector.cv.pipeline.method_graph_ui.host_widget import AdvancedCVMethodFlowHost
    from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    monkeypatch.setattr(PipelineEditor, "_schedule_pipeline_save", lambda self: None)
    owner = _SidebarGalleryOwner()
    qtbot.addWidget(owner)
    owner._pipeline_frame = None
    owner._pipeline_step_previews = []
    original_layout = QVBoxLayout(owner)
    if source == LINEAR_SOURCE:
        editor = PipelineEditor(owner)
        editor.hydrate_spec(PipelineSpec(steps=[StepSpec(id="layout-stage", type="canny")]))
        before = serialize_pipeline_spec(editor.get_spec())
        stage_id = "layout-stage"
    else:
        editor = AdvancedCVMethodFlowHost(owner)
        before = serialize_graph_spec(editor.get_graph_spec())
        stage_id = editor.get_graph_spec().nodes[0].id
    original_layout.addWidget(editor)
    dialog = PipelineStageGalleryDialog()
    qtbot.addWidget(dialog)
    trace = [{"id": stage_id, "type": "canny", "qimg": _image("blue"),
              "family": "image_to_mask", "runtime_state": "executed"}]
    snapshot = collect_stage_gallery_snapshot(_panel(trace, runtime="advanced_method_flow" if source == GRAPH_SOURCE else "linear_pipeline"), expected_source=source)
    dialog.set_context(panel=owner, source=source, provider=lambda: snapshot, editor_widget=editor)
    dialog.refresh()
    dialog.show()
    try:
        dialog.resize(1100, 760)
        QApplication.processEvents()
        sidebar = dialog.sidebar
        controls = [*dialog._panel_toggle_buttons, dialog.refresh_button, dialog.close_button]
        assert sidebar.objectName() == "CVExpandedWorkflowSidebar"
        assert sidebar.width() < dialog.width() / 3
        assert dialog.editor_pane.width() > sidebar.width() * 2
        assert dialog.source_label.wordWrap() and dialog.status_label.wordWrap() and dialog.hint_label.wordWrap()
        assert dialog.editor_pane.geometry().top() == sidebar.geometry().top()
        assert dialog.editor_pane.geometry().left() > sidebar.geometry().right()
        for control in controls:
            bounds = QRect(control.mapTo(sidebar, QPoint()), control.size())
            assert sidebar.rect().contains(bounds)
            assert control.height() <= control.sizeHint().height() + 2
            assert control.width() >= control.minimumSizeHint().width()
            assert control.focusPolicy() != Qt.FocusPolicy.NoFocus
            assert control.accessibleName()
        dialog.refresh_button.setFocus()
        qtbot.keyClick(dialog.refresh_button, Qt.Key.Key_Tab)
        assert dialog.close_button.hasFocus()
        if dialog._panel_toggle_buttons:
            first = dialog._panel_toggle_buttons[0]
            action = first.defaultAction()
            checked = action.isChecked()
            qtbot.mouseClick(first, Qt.MouseButton.LeftButton)
            assert action.isChecked() != checked
            qtbot.mouseClick(first, Qt.MouseButton.LeftButton)

        origin = QRect(dialog.editor_pane.mapTo(dialog, QPoint(40, 40)), editor.size())
        dialog._pin_hover(0, origin)
        qtbot.waitUntil(lambda: dialog._hover_popup.geometry() == dialog._hover_popup._geometry_animation.endValue())
        assert dialog._hover_popup.isVisible()
        assert not dialog._hover_popup.geometry().intersects(sidebar.geometry())
        assert dialog.editor_pane.geometry().contains(dialog._hover_popup.geometry())
        assert dialog._hover_popup.image_view.image is not None
        dialog.resize(980, 680)

        def popup_repositioned():
            popup_bounds = dialog._hover_popup.geometry()
            assert popup_bounds == dialog._hover_popup._geometry_animation.endValue()
            assert dialog.editor_pane.geometry().contains(popup_bounds)

        qtbot.waitUntil(popup_repositioned)
        assert not dialog._hover_popup.geometry().intersects(sidebar.geometry())
        assert dialog.editor_pane.geometry().contains(dialog._hover_popup.geometry())
        assert not dialog.close_button.geometry().isEmpty()
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        assert dialog._pinned_hover_index is None
        assert dialog._hover_popup.isHidden()
        # Match the live Windows UI font and exercise a longer translated title
        # alongside the real source-mismatch status and existing hover help.
        dialog.setFont(QFont("Segoe UI", 10))
        dialog.source_label.setText("Шаги графа обработки изображения" if source == GRAPH_SOURCE
                                    else "Шаги последовательной цепочки обработки")
        other_runtime = "linear_pipeline" if source == GRAPH_SOURCE else "advanced_method_flow"
        mismatch = collect_stage_gallery_snapshot(_panel(trace, runtime=other_runtime), expected_source=source)
        dialog.status_label.setText(mismatch.message)
        dialog._sync_sidebar_width()
        QApplication.processEvents()
        for label in (dialog.source_label, dialog.status_label, dialog.hint_label):
            assert label.hasHeightForWidth()
            assert label.sizePolicy().hasHeightForWidth()
            required_height = label.heightForWidth(label.width())
            assert required_height > label.fontMetrics().height()
            assert label.height() >= required_height, (label.text(), label.size(), required_height)
            assert sidebar.rect().contains(QRect(label.mapTo(sidebar, QPoint()), label.size()))
        qtbot.mouseClick(dialog.close_button, Qt.MouseButton.LeftButton)
        assert editor.parentWidget() is owner
        assert original_layout.indexOf(editor) == 0
        after = serialize_pipeline_spec(editor.get_spec()) if source == LINEAR_SOURCE else serialize_graph_spec(editor.get_graph_spec())
        assert after == before
    finally:
        dialog.close()
