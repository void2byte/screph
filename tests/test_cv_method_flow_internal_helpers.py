import pytest

from screen_selector.cv.pipeline.method_graph_ui.clipboard import clipboard_text_to_package
from screen_selector.cv.pipeline.method_graph_ui.clipboard import serialize_clipboard_package
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphSpecDecodeError,
    GraphNodeSpec,
    GraphSpec,
    deserialize_graph_spec,
    deserialize_graph_spec_strict,
    get_graph_node_layout_size,
    serialize_graph_spec,
    set_graph_node_layout_size,
)
from screen_selector.cv.pipeline.method_graph_ui.payload_inspector import _extract_table_from_payload


def test_clipboard_text_to_package_returns_none_for_invalid_json():
    assert clipboard_text_to_package("{not-json") is None


def test_extract_table_from_payload_falls_back_to_row_count_for_invalid_total_rows():
    table = _extract_table_from_payload(
        {
            "kind": "elements",
            "table": {
                "columns": ["id"],
                "rows": [{"id": 1}, {"id": 2}],
                "total_rows": "bad",
            },
        },
        default_key="payload",
    )

    assert table is not None
    assert table.total_rows == 2


def test_deserialize_graph_spec_rejects_unknown_legacy_format_version():
    with pytest.raises(GraphSpecDecodeError, match="legacy format version"):
        deserialize_graph_spec(
            {"version": "bad", "nodes": [], "edges": []}
        )


def test_graph_node_layout_size_handles_invalid_metadata_and_invalid_write():
    node = GraphNodeSpec(id="n1", node_type="noop", title="Node", metadata={"layout": {"size": ["bad", 10]}})

    assert get_graph_node_layout_size(node) is None

    set_graph_node_layout_size(node, ("bad", 10))

    assert get_graph_node_layout_size(node) is None


def test_deserialize_graph_spec_preserves_graphspec_shape():
    spec = deserialize_graph_spec({"version": 1, "nodes": [], "edges": [], "metadata": {"x": 1}})

    assert isinstance(spec, GraphSpec)
    assert spec.metadata["x"] == 1
    assert {
        item["message"]
        for item in spec.metadata["migration_warnings"]
        if isinstance(item, dict)
    } >= {"missing_cv_mode", "missing_execution_family", "missing_json_role"}


def test_strict_graph_spec_reader_rejects_wrong_role_and_bad_nodes():
    with pytest.raises(GraphSpecDecodeError):
        deserialize_graph_spec_strict({"json_role": "wrong", "nodes": [], "edges": []})

    with pytest.raises(GraphSpecDecodeError):
        deserialize_graph_spec_strict(
            {"json_role": "cv_pipeline_graph", "nodes": [{"id": "n1"}], "edges": []}
        )

    with pytest.raises(GraphSpecDecodeError, match="json_role"):
        deserialize_graph_spec(
            {"json_role": "wrong", "nodes": [{"id": "n1"}], "edges": []}
        )


def test_tolerant_graph_spec_reader_records_malformed_payload_diagnostics():
    with pytest.raises(GraphSpecDecodeError, match="object"):
        deserialize_graph_spec(["bad"])

    malformed = deserialize_graph_spec(
        {
            "json_role": "cv_pipeline_graph",
            "nodes": "bad",
            "edges": "bad",
        }
    )

    assert malformed.nodes == []
    warning_messages = {
        item["message"]
        for item in malformed.metadata["migration_warnings"]
        if isinstance(item, dict)
    }
    assert warning_messages == {
        "missing_cv_mode",
        "missing_execution_family",
        "missing_output_binding",
        "missing_producer",
        "missing_spec_id",
        "missing_spec_kind",
        "missing_revision",
        "nodes_not_list",
        "edges_not_list",
    }


def test_serialize_graph_spec_writes_result_json_contract():
    payload = serialize_graph_spec(GraphSpec(metadata={"validation_errors": [{"code": "x"}]}))

    assert payload["json_role"] == "cv_pipeline_graph"
    assert payload["schema_version_semver"] == "0.3.0"
    assert payload["producer"] == "Screph"
    assert payload["spec_id"]
    assert payload["spec_kind"] == "method_graph"
    assert payload["revision"] == {"semantic": 0, "layout": 0}
    assert payload["cv_mode"] == "general"
    assert payload["execution_family"] == "frame"
    assert payload["output_binding"] == {
        "result_node_id": "",
        "preview_node_id": "",
    }
    assert "cv_mode" not in payload["metadata"]
    assert "execution_family" not in payload["metadata"]
    assert payload["validation_errors"] == [{"code": "x"}]


def test_serialize_clipboard_package_writes_distinct_json_role():
    payload = serialize_clipboard_package(None)

    assert payload["json_role"] == "cv_method_flow_clipboard"
    assert payload["schema_version_semver"] == "0.1.0"
    assert payload["kind"] == "screph.method_flow.clipboard"
