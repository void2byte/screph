from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsItem,
    QGraphicsView,
    QStyleOptionGraphicsItem,
    QWidget,
)

from screen_selector.cv.pipeline.method_graph_ui.comment_frames import (
    add_comment_frame,
    get_comment_frames,
    update_comment_frame,
)
from screen_selector.cv.pipeline.method_graph_ui.comment_frame_item import _CommentFrameItem
from screen_selector.cv.pipeline.method_graph_ui.edge_items import _DragEdgeItem, _EdgeItem
from screen_selector.cv.pipeline.method_graph_ui.method_graph_view import (
    CVMethodGraphViewWidget,
)
from screen_selector.cv.pipeline.method_graph_ui.host_widget import (
    AdvancedCVMethodFlowHost,
)
from screen_selector.cv.pipeline.method_graph_ui.navigation_view import (
    GraphMiniMapView,
    GraphNavigationView,
)
from screen_selector.cv.pipeline.method_graph_ui.node_item import _NodeItem
from screen_selector.cv.pipeline.method_graph_ui.node_presentation import _node_subtitle_text
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphNodeRole,
    GraphPortSpec,
    GraphSpec,
    new_graph_edge,
    new_graph_node,
    set_graph_node_layout_size,
)
from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import (
    AdvancedMethodNodeSettingsDialog,
    normalize_param_value,
)
from screen_selector.cv.pipeline.method_graph_ui.host_widget_parts import connection_tools
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.shared.widgets.scrub_spinbox import (
    calculate_scrubbed_numeric_value,
    scrub_scale_for_param,
)
from screen_selector.cv.pipeline.registry import (
    ParamDef,
    get_step_definitions_from_registry,
)
from screen_selector.cv.pipeline.method_graph_ui.text_formatting import plain_tooltip_html
from tests.cv_fixtures.method_graph_ui_workloads import (
    METHOD_GRAPH_UI_WORKLOADS as _METHOD_GRAPH_UI_WORKLOADS,
    build_method_graph_ui_workload as _build_method_graph_ui_workload,
)


_APP = QApplication.instance() or QApplication([])


class _BrokenEvent:
    def globalPos(self):
        raise RuntimeError("bad global")

    def position(self):
        raise RuntimeError("bad position")

    def pos(self):
        raise RuntimeError("bad pos")


def test_method_graph_uses_extracted_navigation_and_minimap_views():
    widget = CVMethodGraphViewWidget()
    try:
        assert isinstance(widget.view, GraphNavigationView)
        assert isinstance(widget.minimap, GraphMiniMapView)
        assert widget.view.scene() is widget.scene
        assert widget.minimap.scene() is widget.scene
        assert widget.minimap._main_view is widget.view
        assert widget.minimap_toggle_button.icon().isNull() is False
        assert widget.minimap_toggle_button.isChecked() is True
        assert (
            widget.view.dragMode()
            == QGraphicsView.DragMode.RubberBandDrag
        )
        assert widget.minimap.isInteractive() is False
        widget.minimap_toggle_button.click()
        assert widget.minimap.isHidden()
        assert widget.get_module_settings()["show_minimap"] is False
        widget.minimap_toggle_button.click()
        assert not widget.minimap.isHidden()
        assert widget.get_module_settings()["show_minimap"] is True
    finally:
        widget.close()


def test_navigation_extraction_reduces_method_graph_view_hotspot():
    source = Path(
        "screen_selector/cv/pipeline/method_graph_ui/method_graph_view.py"
    ).read_text(encoding="utf-8")

    assert "class _GraphView" not in source
    assert "class _MiniMapView" not in source
    assert len(source.splitlines()) < 3_000


def test_comment_frame_item_extraction_preserves_geometry_and_leaf_boundary():
    graph = GraphSpec()
    frame_id = add_comment_frame(graph, title="Frame", size=(100.0, 80.0)).frame.id
    widget = CVMethodGraphViewWidget()
    try:
        widget.set_graph_spec(graph)
        item = widget._comment_frame_items[frame_id]
        assert isinstance(item, _CommentFrameItem)
        assert item.boundingRect().size().toTuple() == (220.0, 140.0)
    finally:
        widget.close()

    hotspot = Path("screen_selector/cv/pipeline/method_graph_ui/method_graph_view.py").read_text(encoding="utf-8")
    leaf = Path("screen_selector/cv/pipeline/method_graph_ui/comment_frame_item.py").read_text(encoding="utf-8")
    assert "class _CommentFrameItem" not in hotspot
    assert "from .method_graph_view" not in leaf
    assert "QCoreApplication.translate(" in leaf
    assert "CVMethodGraphView" in leaf
    assert len(hotspot.splitlines()) <= 2_725


def test_node_presentation_extraction_preserves_private_leaf_boundary():
    hotspot = Path("screen_selector/cv/pipeline/method_graph_ui/method_graph_view.py").read_text(encoding="utf-8")
    leaf = Path("screen_selector/cv/pipeline/method_graph_ui/node_presentation.py").read_text(encoding="utf-8")
    helper_names = (
        "_estimated_node_total_height", "_node_port_display_text", "_node_param_bool",
        "_node_param_text", "_node_param_value", "_compact_number", "_node_preprocess_summary",
        "_node_subtitle_text", "_raw_port_info", "_build_display_port_entries",
        "_estimated_node_total_width",
    )
    assert all(f"def {name}" not in hotspot for name in helper_names)
    assert all(f"def {name}" in leaf for name in helper_names)
    assert "from .method_graph_view" not in leaf
    assert "class _NodeItem" not in leaf
    assert "QCoreApplication.translate(" in leaf
    assert "CVMethodGraphView" in leaf


def test_node_item_extraction_preserves_geometry_ports_paint_and_leaf_boundary():
    node = new_graph_node(
        "test_method", "Test", role=GraphNodeRole.METHOD, node_id="node-item",
        inputs=(GraphPortSpec("image", "image"),), outputs=(GraphPortSpec("result", "mask"),),
    )
    owner = SimpleNamespace(
        _snap_to_grid=True, _grid_size=20, _show_runtime_badges=True, _show_validation_badges=True,
        _show_node_previews=True,
    )
    item = _NodeItem(node, lambda *_args: None, owner)
    assert item.boundingRect().width() == item.width
    assert item.hit_test_port(item.port_anchor("image", is_output=False))["key"] == "image"
    preview = QImage(64, 32, QImage.Format.Format_ARGB32)
    preview.fill(QColor("#6688aa"))
    item.set_runtime_entry(
        {
            "kind": "mask",
            "runtime_badge": "OK",
            "output_payloads": [{"preview_qimg": preview}],
        }
    )
    item.set_validation_entry({"warnings": ["warning"]})
    assert item._has_runtime_preview()
    assert item.total_height > 100
    image = QImage(420, 240, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    try:
        item.paint(painter, QStyleOptionGraphicsItem())
    finally:
        painter.end()
    hotspot = Path("screen_selector/cv/pipeline/method_graph_ui/method_graph_view.py").read_text(encoding="utf-8")
    leaf = Path("screen_selector/cv/pipeline/method_graph_ui/node_item.py").read_text(encoding="utf-8")
    assert "class _NodeItem" not in hotspot and "class _NodeItem" in leaf
    assert "from .method_graph_view" not in leaf
    assert "QCoreApplication.translate(" in leaf
    assert "CVMethodGraphView" in leaf


def test_graph_named_ports_and_branch_gestures(qtbot, monkeypatch):
    from screen_selector.cv.programmable.contracts import publish_source
    from screen_selector.cv.pipeline.method_graph_ui.validation import analyze_graph_spec
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphOutputBinding

    params = publish_source({}, """INPUTS = {"a": "image", "b": "image"}
OUTPUTS = {"pixel": "image", "object": "mask"}
def process(inputs): return inputs""")
    graph = GraphSpec(
        nodes=[build_graph_node("source_image", node_id="src", position=(0, 0)),
               build_graph_node("python_code", node_id="py", position=(400, 0), params=params),
               build_graph_node("merge_image", node_id="avg", position=(800, 0)),
               build_graph_node("result_output", node_id="out", position=(1200, 0))],
        edges=[new_graph_edge("src", "image", "py", "a", edge_id="main"),
               new_graph_edge("src", "image", "avg", "images", edge_id="extra"),
               new_graph_edge("py", "pixel", "avg", "images", input_order=1),
               new_graph_edge("avg", "image", "out", "image")],
        output_binding=GraphOutputBinding(result_node_id="out"),
    )
    view = CVMethodGraphViewWidget()
    qtbot.addWidget(view)
    view.set_graph_spec(graph)
    view.set_validation_report(analyze_graph_spec(graph))
    src, py, avg = (view._node_items[k] for k in ("src", "py", "avg"))
    assert [p["display_text"] for p in py._display_input_ports()] == ["a", "b"]
    assert [p["key"] for p in py._display_output_ports()] == ["pixel", "object"]
    assert py._missing_required_inputs() == {"b"}
    assert py.port_anchor("removed", is_output=True) != py.port_anchor("pixel", is_output=True)
    assert "×N" in avg._display_input_ports()[0]["display_text"]
    origin = src._display_output_ports()[0]
    assert view._resolve_drag_target_port(py.mapToScene(py.boundingRect().center()), origin)[2] is None
    target = py.mapToScene(py.port_anchor("b", is_output=False))
    assert view._resolve_drag_target_port(target, origin)[2]["key"] == "b"

    def begin(item, key, output, modifier=Qt.KeyboardModifier.NoModifier):
        point = item.mapToScene(item.port_anchor(key, is_output=output))
        event = SimpleNamespace(button=lambda: Qt.MouseButton.LeftButton, modifiers=lambda: modifier,
                                position=lambda: QPointF(view.view.mapFromScene(point)),
                                globalPosition=QPointF, accept=lambda: None)
        assert view._begin_connection_drag_from_event(event)
        return view._drag_connection

    monkeypatch.setattr(view, "_show_drag_hover_tooltip", lambda *_: None)
    view._controller = SimpleNamespace(_choose_detach_edge_for_output=lambda *_: "extra")
    assert begin(src, "image", True)["mode"] == "new"
    assert begin(avg, "images", False)["mode"] == "new"
    assert begin(py, "a", False)["mode"] == "detach"
    drag = begin(src, "image", True, Qt.KeyboardModifier.ShiftModifier)
    assert drag["edge_id"] == "extra"
    assert drag["request_node_item"] is avg
    assert drag["request_port"]["key"] == "images"
    view._cancel_connection_drag()


def test_extract_contours_card_subtitle_reflects_connected_input_mode():
    node = build_graph_node("extract_contours", node_id="contours")
    source = build_graph_node("source_image", node_id="source")
    graph = GraphSpec(
        nodes=[source, node],
        edges=[new_graph_edge("source", "image", "contours", "image")],
    )

    assert "РАСШИРЕННЫЙ" in _node_subtitle_text(node, graph_spec=graph)


def test_extract_contours_settings_enable_image_parameters_only_in_advanced_mode():
    class _GraphParent(QWidget):
        def __init__(self, spec):
            super().__init__()
            self._spec = spec
            self._panel = None

        def get_graph_spec(self):
            return self._spec

    node = build_graph_node("extract_contours", node_id="contours")
    source = build_graph_node("source_image", node_id="source")
    mask_source = build_graph_node("canny", node_id="edges")
    standard_graph = GraphSpec(
        nodes=[mask_source, node],
        edges=[new_graph_edge("edges", "mask", "contours", "mask")],
    )
    advanced_graph = GraphSpec(
        nodes=[source, node],
        edges=[new_graph_edge("source", "image", "contours", "image")],
    )
    standard_parent = _GraphParent(standard_graph)
    standard_dialog = AdvancedMethodNodeSettingsDialog(node, standard_parent)
    advanced_parent = _GraphParent(advanced_graph)
    advanced_dialog = AdvancedMethodNodeSettingsDialog(node, advanced_parent)
    apply_requests = []
    advanced_dialog.applyRequested.connect(lambda: apply_requests.append(True))
    try:
        assert standard_dialog._param_widgets["threshold1"].isEnabled() is False
        assert standard_dialog._param_widgets["area_min"].isEnabled() is True
        assert advanced_dialog._param_widgets["threshold1"].isEnabled() is True
        assert advanced_dialog._param_widgets["area_min"].isEnabled() is True
        assert advanced_dialog._apply_button.text() == "Применить"
        result_before_apply = advanced_dialog.result()
        advanced_dialog._apply_button.click()
        assert apply_requests == [True]
        assert advanced_dialog.result() == result_before_apply
    finally:
        standard_dialog.close()
        standard_parent.close()
        advanced_dialog.close()
        advanced_parent.close()


def test_extract_contours_advanced_warning_has_persisted_do_not_show_checkbox(
    monkeypatch,
):
    saved = {}
    created = []

    class _FakeCheckBox:
        def __init__(self, text, _parent):
            self.text = text

        def isChecked(self):
            return True

    class _FakeMessageBox:
        class Icon:
            Warning = "warning"

        class ButtonRole:
            AcceptRole = "accept"

        class StandardButton:
            Cancel = "cancel"

        def __init__(self, _parent):
            created.append(self)
            self.enable_button = None
            self.clicked = None
            self.checkbox = None

        def setIcon(self, _icon):
            return None

        def setWindowTitle(self, _title):
            return None

        def setText(self, _text):
            return None

        def setInformativeText(self, text):
            self.informative_text = text

        def setCheckBox(self, checkbox):
            self.checkbox = checkbox

        def addButton(self, label, role=None):
            button = object()
            if role == self.ButtonRole.AcceptRole:
                self.enable_button = button
            return button

        def setDefaultButton(self, _button):
            return None

        def exec(self):
            self.clicked = self.enable_button

        def clickedButton(self):
            return self.clicked

    monkeypatch.setattr(connection_tools, "QCheckBox", _FakeCheckBox)
    monkeypatch.setattr(connection_tools, "QMessageBox", _FakeMessageBox)
    monkeypatch.setattr(
        connection_tools,
        "load_pipeline_setting_for_panel",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr(
        connection_tools,
        "save_pipeline_setting_for_panel",
        lambda *_args, **kwargs: saved.update(kwargs) or True,
    )
    spec = GraphSpec(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("extract_contours", node_id="contours"),
        ]
    )
    host = SimpleNamespace(
        _panel=object(),
        set_status_message=lambda _message: None,
    )

    accepted = connection_tools.MethodFlowConnectionMethods._confirm_extract_contours_image_mode(
        host,
        spec,
        target_node_id="contours",
        target_port_key="image",
    )

    assert accepted is True
    assert created[0].checkbox.text == "Больше не показывать"
    assert "Canny" in created[0].informative_text
    assert saved["value"] is True


def test_node_card_corner_chrome_and_resize_handle_do_not_overlap_ports():
    node = new_graph_node(
        "extract_contours",
        "Contours",
        role=GraphNodeRole.METHOD,
        node_id="corner-layout",
        inputs=(
            GraphPortSpec("mask", "mask"),
            GraphPortSpec("image", "image"),
        ),
        outputs=(
            GraphPortSpec("contours", "contours"),
            GraphPortSpec("mask", "mask"),
        ),
    )
    owner = SimpleNamespace(
        _show_runtime_badges=True,
        _show_validation_badges=True,
        _show_node_previews=False,
    )
    item = _NodeItem(node, lambda *_args: None, owner)
    item.set_runtime_entry(
        {
            "runtime_badge": "STEP",
            "output_payloads": [
                {"available": True, "kind": "contours"},
                {"available": True, "kind": "mask"},
                {"available": True, "kind": "image"},
            ],
        }
    )
    item.set_validation_entry({"notes": ["one", "two"]})

    header = item._header_chrome_rects()
    assert header["validation"].right() < header["title"].left()
    assert header["title"].right() < header["runtime"].left()
    assert header["runtime"].right() < header["settings"].left()

    handle = item.resize_handle_rect()
    assert handle.isValid()
    for is_output, ports in (
        (False, item._display_input_ports()),
        (True, item._display_output_ports()),
    ):
        for port in ports:
            center = item.port_anchor(str(port.get("key") or ""), is_output=is_output)
            port_rect = QRectF(
                center.x() - item.port_radius,
                center.y() - item.port_radius,
                item.port_radius * 2.0,
                item.port_radius * 2.0,
            )
            assert not handle.intersects(port_rect)


def test_node_item_keeps_full_runtime_preview_above_stored_height():
    node = new_graph_node(
        "test_method",
        "Test",
        role=GraphNodeRole.METHOD,
        node_id="preview-height",
        inputs=(GraphPortSpec("image", "image"),),
        outputs=(GraphPortSpec("result", "mask"),),
    )
    owner = SimpleNamespace(
        _snap_to_grid=True,
        _grid_size=20,
        _show_runtime_badges=True,
        _show_validation_badges=True,
        _show_node_previews=True,
    )
    item = _NodeItem(node, lambda *_args: None, owner)
    preview = QImage(320, 80, QImage.Format.Format_ARGB32)
    preview.fill(QColor("#6688aa"))
    item.set_runtime_entry({"output_payloads": [{"preview_qimg": preview}]})

    set_graph_node_layout_size(node, (item.width, 50.0))

    assert item.total_height == item._content_height()


def test_every_graph_card_exposes_linear_style_settings_button(qtbot):
    graph = GraphSpec(
        nodes=[
            new_graph_node(
                "source_image",
                "Source",
                role=GraphNodeRole.SOURCE,
                node_id="source-settings",
            )
        ]
    )
    widget = CVMethodGraphViewWidget()
    qtbot.addWidget(widget)
    widget.resize(720, 480)
    widget.set_graph_spec(graph)
    widget.show()
    qtbot.waitExposed(widget)
    item = widget._node_items["source-settings"]
    settings_rect = item.settings_button_rect()

    assert settings_rect.width() == 32.0
    assert settings_rect.height() == 22.0
    assert item.hit_test_settings_button(settings_rect.center())

    requested: list[str] = []
    widget.nodeSettingsRequested.connect(requested.append)
    viewport_pos = widget.view.mapFromScene(item.mapToScene(settings_rect.center()))
    QTest.mouseClick(widget.view.viewport(), Qt.MouseButton.LeftButton, pos=viewport_pos)

    assert requested == ["source-settings"]


def test_node_move_commit_emits_layout_change_without_semantic_change(qtbot):
    host = AdvancedCVMethodFlowHost()
    qtbot.addWidget(host)
    layout_events = []
    semantic_events = []
    host.layoutChanged.connect(lambda: layout_events.append(True))
    host.changed.connect(lambda: semantic_events.append(True))
    before = host.get_graph_spec().revision
    working = host.graph_view.get_graph_spec()
    node = working.nodes[0]
    node.position = (float(node.position[0]) + 80.0, float(node.position[1]) + 40.0)

    host.graph_view.nodeMoveCommitted.emit([node.id])

    after = host.get_graph_spec().revision
    assert layout_events == [True]
    assert semantic_events == []
    assert after.semantic == before.semantic
    assert after.layout == before.layout + 1


def test_edge_item_extraction_preserves_path_runtime_and_hotspot_boundary():
    detached_edge_ids = []
    source = SimpleNamespace(
        node=SimpleNamespace(enabled=True),
        _view_owner=SimpleNamespace(
            _show_edge_labels=True,
            _show_runtime_badges=True,
            connectionDetachRequested=SimpleNamespace(emit=detached_edge_ids.append),
        ),
        port_anchor=lambda key, *, is_output: QPointF(2.0, 3.0),
        mapToScene=lambda point: point + QPointF(10.0, 20.0),
    )
    target = SimpleNamespace(
        node=SimpleNamespace(enabled=True),
        port_anchor=lambda key, *, is_output: QPointF(4.0, 5.0),
        mapToScene=lambda point: point + QPointF(110.0, 60.0),
    )
    edge = new_graph_edge("source", "image", "target", "image", edge_id="edge-1")

    item = _EdgeItem(source, target, edge)
    assert item.path().pointAtPercent(0.0) == QPointF(12.0, 23.0)
    assert item.path().pointAtPercent(1.0) == QPointF(114.0, 65.0)

    item.set_runtime_entry(
        {"kind": "image", "summary": "frame <ok>", "state": "merged", "reason": "joined & ready"}
    )
    assert "frame &lt;ok&gt;" in item.toolTip()
    assert "joined &amp; ready" in item.toolTip()
    image = QImage(180, 100, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    try:
        item.setSelected(True)
        item.paint(painter, QStyleOptionGraphicsItem())
    finally:
        painter.end()
    assert item.pen().widthF() == 3.0
    assert item._delete_control_rect.isValid()
    assert item.boundingRect().contains(item._delete_control_rect)
    assert item.shape().contains(item._delete_control_rect.center())
    item._emit_detach_requested()
    assert detached_edge_ids == ["edge-1"]

    hotspot = Path(
        "screen_selector/cv/pipeline/method_graph_ui/method_graph_view.py"
    ).read_text(encoding="utf-8")
    assert "class _EdgeItem" not in hotspot
    assert "class _DragEdgeItem" not in hotspot
    assert len(hotspot.splitlines()) < 2_900


def test_drag_edge_item_preserves_preview_bezier_geometry():
    item = _DragEdgeItem()
    item.set_preview(
        QPointF(10.0, 20.0),
        QPointF(110.0, 60.0),
        start_is_output=True,
        color=QColor(1, 2, 3),
    )

    path = item.path()
    assert path.pointAtPercent(0.0) == QPointF(10.0, 20.0)
    assert path.pointAtPercent(1.0) == QPointF(110.0, 60.0)
    assert path.elementAt(1).x == 60.0
    assert path.elementAt(2).x == 60.0
    assert item.pen().style() == Qt.PenStyle.DashLine


def test_layout_only_scene_update_rebinds_items_and_preserves_selection(monkeypatch):
    from screen_selector.cv.pipeline.method_graph_ui.validation import (
        GraphNodeValidationReport, GraphValidationReport,
    )

    source = new_graph_node(
        "source_image", "Source", role=GraphNodeRole.SOURCE,
        position=(40.0, 60.0), node_id="source",
    )
    sink = new_graph_node(
        "result_output", "Result", role=GraphNodeRole.SINK,
        position=(420.0, 60.0), node_id="sink",
    )
    graph = GraphSpec(
        nodes=[source, sink],
        edges=[new_graph_edge("source", "image", "sink", "image", edge_id="edge")],
    )
    frame_id = add_comment_frame(
        graph, title="Initial", position=(20.0, 20.0), size=(720.0, 260.0),
    ).frame.id
    widget = CVMethodGraphViewWidget()
    try:
        widget.set_graph_spec(graph)
        widget.set_runtime_trace([{"id": "source", "kind": "image"}])
        widget.set_validation_report(
            GraphValidationReport(
                node_reports={
                    "source": GraphNodeValidationReport(
                        "source", "source_image", "Source", warnings=["layout warning"]
                    ),
                }
            )
        )
        widget.select_node("source")
        node_items = dict(widget._node_items)
        frame_item = widget._comment_frame_items[frame_id]
        edge_item = widget._edge_items[0]
        scene_count = len(widget.scene.items())
        selection_events = []
        widget.selectionChanged.connect(selection_events.append)
        rebuild_calls = []
        original_rebuild = widget._rebuild_scene

        def _record_rebuild():
            rebuild_calls.append(True)
            original_rebuild()

        monkeypatch.setattr(widget, "_rebuild_scene", _record_rebuild)
        updated = deepcopy(graph)
        updated.nodes[0].title = "Moved source"
        updated.nodes[0].position = (180.0, 120.0)
        updated.nodes[0].metadata["locked"] = True
        set_graph_node_layout_size(updated.nodes[0], (360.0, 140.0))
        update_comment_frame(
            updated,
            frame_id,
            title="Moved frame",
            position=(80.0, 40.0),
            size=(760.0, 300.0),
            metadata={"locked": True},
        )

        widget.set_graph_spec(updated)

        assert rebuild_calls == []
        assert widget.get_graph_spec() is updated
        assert widget._node_items == node_items
        assert widget._node_items["source"] is node_items["source"]
        assert widget._comment_frame_items[frame_id] is frame_item
        assert widget._edge_items[0] is edge_item
        assert widget._node_items["source"].node is updated.nodes[0]
        assert edge_item.edge is updated.edges[0]
        assert frame_item.frame.title == "Moved frame"
        assert widget.get_selected_node_id() == "source"
        assert selection_events == []
        assert len(widget.scene.items()) == scene_count
        assert widget._node_items["source"]._runtime_entry["kind"] == "image"
        assert widget._node_items["source"]._validation_entry["warnings"] == [
            "layout warning"
        ]
        movable = QGraphicsItem.GraphicsItemFlag.ItemIsMovable
        assert not bool(widget._node_items["source"].flags() & movable)
        assert not bool(frame_item.flags() & movable)

        semantic_edit = deepcopy(updated)
        semantic_edit.nodes[0].enabled = False
        widget.set_graph_spec(semantic_edit)
        assert len(rebuild_calls) == 1
        assert widget._node_items["source"] is not node_items["source"]

        identity_replacement = deepcopy(semantic_edit)
        identity_replacement.spec_id = "graph-replacement"
        widget.set_graph_spec(identity_replacement)
        assert len(rebuild_calls) == 2

        frame_set_change = deepcopy(identity_replacement)
        add_comment_frame(frame_set_change, title="New layout frame")
        widget.set_graph_spec(frame_set_change)
        assert len(rebuild_calls) == 3

        active_interaction = deepcopy(frame_set_change)
        active_interaction.nodes[0].position = (220.0, 140.0)
        widget._drag_connection = {"mode": "new"}
        widget.set_graph_spec(active_interaction)
        assert len(rebuild_calls) == 4
        assert widget._drag_connection is None

        failed_incremental = deepcopy(active_interaction)
        failed_incremental.nodes[0].position = (240.0, 160.0)
        failed_item = widget._node_items["source"]
        failed_item._refresh_tooltip = lambda: (_ for _ in ()).throw(
            RuntimeError("incremental repaint failed")
        )
        widget.set_graph_spec(failed_incremental)
        assert len(rebuild_calls) == 5
        assert widget.get_graph_spec() is failed_incremental
        assert widget._node_items["source"] is not failed_item
        assert widget._node_items["source"].node is failed_incremental.nodes[0]
    finally:
        widget.close()


@pytest.mark.parametrize("profile_name", tuple(_METHOD_GRAPH_UI_WORKLOADS))
def test_method_graph_ui_workload_layout_update_is_structurally_bounded(
    profile_name,
    monkeypatch,
):
    graph = _build_method_graph_ui_workload(profile_name)
    node_count, edge_count, frame_count, _columns = _METHOD_GRAPH_UI_WORKLOADS[profile_name]
    widget = CVMethodGraphViewWidget()
    try:
        widget.set_graph_spec(graph)
        widget.select_node("node-1")
        item_ids = {id(item) for item in widget.scene.items()}
        view_transform = widget.view.transform()
        rebuild_calls = []
        edge_refresh_calls = []
        monkeypatch.setattr(widget, "_rebuild_scene", lambda: rebuild_calls.append(True))
        original_refresh_edges = widget._refresh_edges

        def _record_edge_refresh():
            edge_refresh_calls.append(True)
            original_refresh_edges()

        monkeypatch.setattr(widget, "_refresh_edges", _record_edge_refresh)
        updated = deepcopy(graph)
        for node in updated.nodes:
            node.position = (node.position[0] + 1.0, node.position[1] + 0.5)
        widget.set_graph_spec(updated)

        assert len(widget.scene.items()) == node_count + edge_count + frame_count
        assert set(widget._node_items) == {f"node-{index}" for index in range(node_count)}
        assert {item.edge.id for item in widget._edge_items} == {f"edge-{index}" for index in range(edge_count)}
        assert set(widget._comment_frame_items) == {f"frame-{index}" for index in range(frame_count)}
        assert {id(item) for item in widget.scene.items()} == item_ids
        assert rebuild_calls == []
        assert edge_refresh_calls == [True]
        assert widget.get_selected_node_id() == "node-1"
        assert widget.view.transform() == view_transform
        assert widget._node_items[f"node-{_columns + 1}"].pos() == QPointF(*updated.nodes[_columns + 1].position)
    finally:
        widget.close()


def test_medium_graph_layout_updates_have_zero_scene_item_churn(monkeypatch):
    graph = _build_method_graph_ui_workload("medium")
    widget = CVMethodGraphViewWidget()
    try:
        widget.set_graph_spec(graph)
        widget.select_node("node-17")
        node_items = dict(widget._node_items)
        frame_items = dict(widget._comment_frame_items)
        edge_items = list(widget._edge_items)
        scene_count = len(widget.scene.items())
        view_transform = widget.view.transform()
        rebuild_calls = []
        edge_refresh_calls = []
        original_rebuild = widget._rebuild_scene
        original_refresh_edges = widget._refresh_edges

        def _record_rebuild():
            rebuild_calls.append(True)
            original_rebuild()

        def _record_edge_refresh():
            edge_refresh_calls.append(True)
            original_refresh_edges()

        monkeypatch.setattr(widget, "_rebuild_scene", _record_rebuild)
        monkeypatch.setattr(widget, "_refresh_edges", _record_edge_refresh)
        current = graph
        for _step in range(100):
            current = deepcopy(current)
            for node in current.nodes:
                node.position = (node.position[0] + 1.0, node.position[1] + 0.5)
            widget.set_graph_spec(current)

        assert rebuild_calls == []
        assert len(edge_refresh_calls) == 100
        assert len(widget.scene.items()) == scene_count
        assert widget._node_items == node_items
        assert widget._comment_frame_items == frame_items
        assert widget._edge_items == edge_items
        assert widget.get_selected_node_id() == "node-17"
        assert widget.view.transform() == view_transform
        current_nodes = {node.id: node for node in current.nodes}
        current_edges = {edge.id: edge for edge in current.edges}
        assert all(item.node is current_nodes[node_id] for node_id, item in widget._node_items.items())
        assert all(item.edge is current_edges[item.edge.id] for item in widget._edge_items)
    finally:
        widget.close()


def test_layout_only_scene_update_rebuilds_duplicate_render_ids(monkeypatch):
    first = new_graph_node("method", "First", node_id="duplicate")
    second = new_graph_node("method", "Second", node_id="duplicate")
    graph = GraphSpec(nodes=[first, second])
    widget = CVMethodGraphViewWidget()
    try:
        widget.set_graph_spec(graph)
        rebuild_calls = []
        original_rebuild = widget._rebuild_scene

        def _record_rebuild():
            rebuild_calls.append(True)
            original_rebuild()

        monkeypatch.setattr(widget, "_rebuild_scene", _record_rebuild)
        layout_update = deepcopy(graph)
        layout_update.nodes[0].position = (80.0, 40.0)
        widget.set_graph_spec(layout_update)

        assert rebuild_calls == [True]
        assert widget.get_graph_spec() is layout_update
    finally:
        widget.close()


def test_scene_pos_from_event_falls_back_to_origin_when_all_extractors_fail():
    widget = SimpleNamespace(
        view=SimpleNamespace(
            mapFromGlobal=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("bad mapFromGlobal")),
            mapToScene=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("bad mapToScene")),
        )
    )

    result = CVMethodGraphViewWidget._scene_pos_from_event(widget, _BrokenEvent())

    assert result == QPointF()


def test_cancel_connection_drag_clears_state_even_if_preview_item_removal_fails():
    updates = []
    widget = SimpleNamespace(
        _drag_connection={"mode": "new"},
        _drag_hover_tooltip="tip",
        _drag_edge_item=object(),
        scene=SimpleNamespace(
            removeItem=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("remove failed"))
        ),
        _clear_port_highlights=lambda: updates.append("clear_highlights"),
        view=SimpleNamespace(
            _default_drag_mode="rubber",
            setDragMode=lambda mode: updates.append(("drag_mode", mode)),
            viewport=lambda: SimpleNamespace(update=lambda: updates.append("viewport_update")),
        ),
    )

    CVMethodGraphViewWidget._cancel_connection_drag(widget)

    assert widget._drag_connection is None
    assert widget._drag_hover_tooltip == ""
    assert widget._drag_edge_item is None
    assert updates == ["clear_highlights", ("drag_mode", "rubber"), "viewport_update"]


def test_method_graph_plain_tooltip_escapes_dynamic_text():
    tooltip = plain_tooltip_html("node <draft&1>\nreason <raw>")

    assert tooltip.startswith("<qt>")
    assert "node &lt;draft&amp;1&gt;<br>reason &lt;raw&gt;" in tooltip
    assert "<draft&1>" not in tooltip


def test_preprocess_node_subtitle_summarizes_visible_settings():
    gamma = new_graph_node(
        "preprocess_gamma",
        title="Gamma",
        role=GraphNodeRole.METHOD,
        params={"gamma": 0.75},
    )
    clahe = new_graph_node(
        "preprocess_clahe",
        title="Local Contrast / CLAHE",
        role=GraphNodeRole.METHOD,
        params={"color_mode": "lab_l", "clip_limit": 2.0, "tile_grid": 8},
    )

    assert _node_subtitle_text(gamma) == "image -> image | gamma 0.75"
    assert _node_subtitle_text(clahe) == "image -> image | lab_l | clip 2 | grid 8"


def test_geometry_preprocess_node_subtitle_summarizes_visible_settings():
    resize = new_graph_node(
        "preprocess_resize",
        title="Resize / Scale",
        role=GraphNodeRole.METHOD,
        params={"mode": "scale", "scale": 2.0},
    )
    crop_pad = new_graph_node(
        "preprocess_crop_pad",
        title="Crop / Pad",
        role=GraphNodeRole.METHOD,
        params={"left": 4, "top": -2, "right": 0, "bottom": 1},
    )
    rotate = new_graph_node(
        "preprocess_rotate",
        title="Rotate",
        role=GraphNodeRole.METHOD,
        params={"angle": 12.5, "expand_canvas": True},
    )
    deskew = new_graph_node(
        "preprocess_deskew",
        title="Deskew / Straighten",
        role=GraphNodeRole.METHOD,
        params={"algorithm": "projection_profile", "max_angle": 7.0},
    )

    assert _node_subtitle_text(resize) == "image -> image | resize 2x"
    assert _node_subtitle_text(crop_pad) == "image -> image | L4 T-2 R0 B1"
    assert _node_subtitle_text(rotate) == "image -> image | 12.5 deg | expand"
    assert _node_subtitle_text(deskew) == "image -> image | deskew projection_profile | +/-7 deg"


def test_node_settings_numeric_normalization_handles_decimals_and_odd_rules():
    defs = get_step_definitions_from_registry()
    gamma = {param.name: param for param in defs["preprocess_gamma"].params}["gamma"]
    gaussian_kernel = {
        param.name: param for param in defs["preprocess_gaussian_blur"].params
    }["kernel"]

    assert normalize_param_value(gamma, 1.234) == 1.23
    assert normalize_param_value(gamma, 9.0) == 3.0
    assert normalize_param_value(gaussian_kernel, 4) == 5
    assert normalize_param_value(gaussian_kernel, 32) == 31


def test_scrub_numeric_value_supports_linear_fine_and_odd_int_rules():
    threshold = ParamDef("threshold1", "Threshold", "int", 50, 0, 255, 1)
    kernel = ParamDef("kernel", "Kernel", "int", 3, 1, 31, 2, value_rule="odd_int")

    assert scrub_scale_for_param(threshold) == "linear"
    assert (
        calculate_scrubbed_numeric_value(
            threshold,
            50,
            10,
            Qt.KeyboardModifier.NoModifier,
        )
        == 55
    )
    assert (
        calculate_scrubbed_numeric_value(
            threshold,
            50,
            20,
            Qt.KeyboardModifier.ShiftModifier,
        )
        == 51
    )
    assert (
        calculate_scrubbed_numeric_value(
            kernel,
            3,
            16,
            Qt.KeyboardModifier.NoModifier,
        )
        == 5
    )


def test_scrub_numeric_value_uses_log_scale_for_wide_area_ranges():
    area = ParamDef("min_area", "Min area", "int", 100, 1, 1_000_000, 1)
    zero_based_area = ParamDef(
        "area_min",
        "Area min",
        "int",
        0,
        0,
        1_000_000,
        1,
        scrub_scale="log",
        log_floor=1,
    )
    gamma = ParamDef(
        "gamma",
        "Gamma",
        "float",
        1.0,
        0.2,
        3.0,
        0.05,
        decimals=2,
        scrub_scale="log",
        log_floor=0.2,
    )

    assert scrub_scale_for_param(area) == "log"
    assert (
        calculate_scrubbed_numeric_value(
            area,
            100,
            120,
            Qt.KeyboardModifier.NoModifier,
        )
        == 200
    )
    assert (
        calculate_scrubbed_numeric_value(
            area,
            100,
            -120,
            Qt.KeyboardModifier.NoModifier,
        )
        == 50
    )
    assert scrub_scale_for_param(zero_based_area) == "log"
    assert (
        calculate_scrubbed_numeric_value(
            zero_based_area,
            0,
            120,
            Qt.KeyboardModifier.NoModifier,
        )
        == 2
    )
    assert scrub_scale_for_param(gamma) == "log"
    assert (
        calculate_scrubbed_numeric_value(
            gamma,
            1.0,
            120,
            Qt.KeyboardModifier.NoModifier,
        )
        == 2.0
    )


def test_scrub_numeric_value_keeps_wide_thresholds_linear():
    threshold = ParamDef("threshold", "Threshold", "int", 10, 1, 500, 1)

    assert scrub_scale_for_param(threshold) == "linear"
    assert (
        calculate_scrubbed_numeric_value(
            threshold,
            10,
            20,
            Qt.KeyboardModifier.NoModifier,
        )
        == 20
    )
