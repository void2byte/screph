from types import SimpleNamespace

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QLabel

from screen_selector.cv.pipeline.method_graph_ui.payload_inspector import (
    NodePayloadPreviewPair,
)
from screen_selector.cv.pipeline.method_graph_ui.host_widget_parts.inspector_tools import MethodFlowInspectorMethods
from screen_selector.cv.pipeline.method_graph_ui.host_widget_parts.recommendations import MethodFlowRecommendationMethods

_APP = QApplication.instance() or QApplication([])


def test_trigger_recommended_action_ignores_invalid_runtime_step_metadata():
    calls = []
    host = SimpleNamespace(
        _recommended_actions=[SimpleNamespace(kind="runtime_set_step", metadata={"step_index": "bad"})],
        _set_runtime_step_index=lambda index: calls.append(index),
    )

    MethodFlowRecommendationMethods._trigger_recommended_action(host, 0)

    assert calls == []


def test_set_preview_label_qimage_falls_back_to_text_when_pixmap_render_fails(monkeypatch):
    label = QLabel()
    host = SimpleNamespace(tr=lambda text: text)

    class _BrokenPixmap:
        def scaled(self, *_args, **_kwargs):
            raise RuntimeError("scale failed")

    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.host_widget_parts.inspector_tools.QPixmap.fromImage",
        lambda _qimg: _BrokenPixmap(),
    )

    MethodFlowInspectorMethods._set_preview_label_qimage(host, label, object(), empty_text="fallback")

    assert label.text()


def test_apply_current_selection_image_pair_preview_uses_existing_preview_columns(monkeypatch):
    calls = []
    input_qimg = QImage(8, 8, QImage.Format.Format_RGB32)
    output_qimg = QImage(8, 8, QImage.Format.Format_RGB32)
    pair = NodePayloadPreviewPair(
        node_id="gamma",
        input_port_key="image",
        output_port_key="image",
        input_summary="image in",
        output_summary="image out",
        input_qimg=input_qimg,
        output_qimg=output_qimg,
        same_geometry=True,
    )
    host = SimpleNamespace(
        _panel=object(),
        _pinned_selection=None,
        current_preview_title=QLabel("current"),
        pinned_preview_title=QLabel("pinned"),
        selection_preview=QLabel(),
        pinned_preview=QLabel(),
        _current_selection_descriptor=lambda: {"kind": "node", "id": "gamma"},
        _resolve_selection_descriptor=lambda _descriptor: (
            "node",
            SimpleNamespace(id="gamma"),
        ),
        _set_preview_label_qimage=lambda label, qimg, *, empty_text: calls.append(
            (label, qimg, empty_text)
        ),
    )
    host._current_selection_image_pair_preview = lambda: MethodFlowInspectorMethods._current_selection_image_pair_preview(host)
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.host_widget_parts.inspector_tools.get_node_image_payload_preview_pair",
        lambda _panel, _node_id: pair,
    )

    applied = MethodFlowInspectorMethods._apply_current_selection_image_pair_preview(host)

    assert applied is True
    assert host.current_preview_title.text().startswith("Входы:")
    assert host.pinned_preview_title.text().startswith("Выходы:")
    assert calls == [
        (host.selection_preview, input_qimg, "Нет предпросмотра для текущего инспектора"),
        (host.pinned_preview, output_qimg, "Нет предпросмотра для текущего инспектора"),
    ]


def test_apply_current_selection_image_pair_preview_keeps_pinned_preview_when_pinned(monkeypatch):
    host = SimpleNamespace(
        _pinned_selection={"kind": "node", "id": "other"},
        _current_selection_descriptor=lambda: {"kind": "node", "id": "gamma"},
        _resolve_selection_descriptor=lambda _descriptor: (
            "node",
            SimpleNamespace(id="gamma"),
        ),
    )
    host._current_selection_image_pair_preview = lambda: MethodFlowInspectorMethods._current_selection_image_pair_preview(host)
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.host_widget_parts.inspector_tools.get_node_image_payload_preview_pair",
        lambda _panel, _node_id: (_ for _ in ()).throw(AssertionError("should not query pair")),
    )

    assert MethodFlowInspectorMethods._apply_current_selection_image_pair_preview(host) is False
