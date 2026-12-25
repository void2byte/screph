from PySide6.QtCore import Qt
import numpy as np
import pytest

from screen_selector.selector.domain.models import ImageAnnotationEntry
from screen_selector.selector.ui.info_panel.series_cards import (
    build_output_tiles_for_entry,
)
from screen_selector.selector.ui.info_panel.views.image_series_widget import _OutputTile


def _asset(kind: str, path: str, ref: str) -> dict:
    return {
        "kind": kind,
        "role": "standard_output",
        "path": path,
        "artifact_ref": ref,
        "ref": ref,
    }


def test_loaded_custom_text_output_uses_authorized_result_payload_plain_text(qtbot):
    text = "<b>saved result</b>\nsecond line"
    entry = ImageAnnotationEntry(
        image_path="",
        annotation="cv_result",
        cv_run_id="custom-text",
        output_kind="text",
        cv_metadata={
            "declared_output_kinds": ["text"],
            "primary_output_kind": "text",
            "primary_output_source": "structured_result",
            "structured_results": [
                {
                    "kind": "returned_data",
                    "storage": "artifact",
                    "artifact_ref": "results/returned_data.json",
                }
            ],
            "result_payloads": {"text": text},
        },
    )

    tiles = build_output_tiles_for_entry(entry, lambda value: str(value or ""))

    assert tiles == [
        {
            "kind": "text",
            "label": "Text",
            "text": text,
            "cv_run_id": "custom-text",
            "is_primary": True,
        }
    ]
    tile = _OutputTile(tiles[0], {"cv_run_id": "custom-text"})
    qtbot.addWidget(tile)
    assert tile._preview_label.textFormat() == Qt.TextFormat.PlainText
    assert tile._preview_label.text() == text
    assert tile._preview_label.wordWrap() is True
    assert tile._preview_label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse

    empty_tile = _OutputTile(
        {"kind": "text", "label": "Text", "text": ""},
        {"cv_run_id": "custom-empty-text"},
    )
    qtbot.addWidget(empty_tile)
    assert empty_tile._preview_label.text()


def test_custom_declared_image_and_mask_ignore_legacy_binary_selection():
    entry = ImageAnnotationEntry(
        image_path="mask.png",
        annotation="cv_result",
        cv_run_id="custom-image-mask",
        output_kind="image",
        cv_metadata={
            "declared_output_kinds": ["image", "mask"],
            "selected_output_modes": ["binary"],
            "primary_output_kind": "image",
            "primary_output_artifact_ref": "outputs/image.png",
            "assets": [
                _asset("mask", "mask.png", "outputs/mask.png"),
                _asset("image", "image.png", "outputs/image.png"),
                {
                    "kind": "returned_data",
                    "role": "structured_result",
                    "artifact_ref": "results/returned_data.json",
                },
            ],
        },
    )

    tiles = build_output_tiles_for_entry(entry, lambda value: f"resolved/{value}")

    assert [tile["kind"] for tile in tiles] == ["mask", "image"]
    assert [tile["label"] for tile in tiles] == ["Mask", "Image"]
    assert tiles[1]["is_primary"] is True


@pytest.mark.parametrize("value, displayed", [(None, "null"), (False, "false"), (0, "0")])
def test_values_result_card_preserves_explicit_presence_and_plain_table(qtbot, value, displayed):
    from screen_selector.cv.programmable.values import CVValuePayload
    entry = ImageAnnotationEntry(image_path="source.png", cv_run_id="values-run", output_kind="values", cv_metadata={
        "declared_output_kinds": ["values"], "primary_output_kind": "values",
        "result_payloads": {"values": CVValuePayload(value).to_data()},
    })
    outputs = build_output_tiles_for_entry(entry, lambda path: path)
    assert len(outputs) == 1
    assert "image_path" not in outputs[0]
    assert outputs[0]["structured_payload"]["table"]["rows"] == [{"key": "value", "value": displayed}]
    tile = _OutputTile(outputs[0], {})
    qtbot.addWidget(tile)
    assert tile._payload_browser.table.item(0, 1).text() == displayed
    assert tile._preview_label.pixmap().isNull()
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.panel.apply_handler import _build_structured_result_label
    assert displayed in _build_structured_result_label(None, "PythonCode", CVFrame(values=CVValuePayload(value)))


def test_mixed_card_retains_raster_geometry_and_current_coordinate_contract(qtbot):
    mapping = {"space": "cv_output_px", "image_size_px": {"w": 40, "h": 20}}
    points = [[1, 2], [8, 3]]
    entry = ImageAnnotationEntry(image_path="source.png", cv_run_id="mixed-run", cv_metadata={
        "declared_output_kinds": ["image", "elements", "contours"],
        "assets": [_asset("image", "result.png", "result.png")],
        "result_payloads": {"elements": [{"geometry_type": "polyline", "points": points, "closed": False}],
                            "contours": [points], "spatial_mapping": mapping},
    })
    outputs = build_output_tiles_for_entry(entry, lambda path: path)
    assert [output["kind"] for output in outputs] == ["image", "elements", "contours"]
    for output in outputs[1:]:
        assert output["coordinate_contract"] == mapping
        assert "image_path" not in output
        tile = _OutputTile(output, {})
        qtbot.addWidget(tile)
        assert tile._payload_browser.table.rowCount() == 1
        assert "cv_output_px" in tile._preview_label.toolTip()
        if output["kind"] == "contours":
            assert not tile._preview_label.pixmap().isNull()
            assert "Координаты" in tile._geometry_note.text()
    row = outputs[1]["structured_payload"]["table"]["rows"][0]
    assert row["geometry_type"] == '"polyline"'
    assert row["points"] == "[[1, 2], [8, 3]]"
    assert outputs[2]["structured_payload"]["table"]["rows"][0]["points"] == "[[1, 2], [8, 3]]"


def test_declared_missing_payload_never_uses_source_thumbnail():
    entry = ImageAnnotationEntry(image_path="source.png", cv_metadata={"declared_output_kinds": ["values"]})
    output = build_output_tiles_for_entry(entry, lambda path: path)[0]
    assert output["structured_payload"]["summary"] == "values: empty"
    assert "image_path" not in output


def test_shared_values_projector_bounds_arrays_and_renders_scalar_contents():
    from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import _describe_payload
    from screen_selector.cv.programmable.values import CVValuePayload
    payload = _describe_payload("values", CVValuePayload(np.arange(1000).reshape(20, 50)))
    assert payload["debug"]["shape"] == [20, 50]
    assert payload["table"]["total_rows"] == 1000
    assert len(payload["table"]["rows"]) == 200
    assert payload["table"]["rows"][0] == {"key": "0", "value": "0"}
    assert payload["preview_qimg"] is None


def test_nonvisual_node_preview_never_substitutes_input(monkeypatch):
    from PySide6.QtGui import QImage
    from screen_selector.cv.pipeline.method_graph_ui import payload_inspector
    image = QImage(5, 4, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.red)
    entry = {"input_payloads": [{"preview_qimg": image}], "output_payloads": [{"kind": "values", "available": True}]}
    monkeypatch.setattr(payload_inspector, "get_node_trace_map", lambda panel: {"node": entry})
    assert payload_inspector.get_node_payload_preview_qimg(object(), "node") is None


def test_geometry_table_retains_declared_bbox_format_and_zero_confidence():
    from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import _describe_payload
    bbox = {"x": 0, "y": 1, "width": 3, "height": 2}
    payload = _describe_payload("detections", [{"bbox": bbox, "bbox_format": "xywh", "confidence": 0}])
    row = payload["table"]["rows"][0]
    assert row["confidence"] == "0"
    assert row["bbox_format"] == "xywh"
    assert "width: 3" in row["bbox"]
