from __future__ import annotations

import pytest

from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.clipboard import (
    MethodFlowClipboardPackage,
)
from screen_selector.cv.pipeline.method_graph_ui.user_snippets import (
    load_user_method_flow_snippets,
    save_user_method_flow_snippet,
)


def test_user_method_flow_snippet_save_and_load_roundtrip(tmp_path):
    package = MethodFlowClipboardPackage(
        nodes=[build_graph_node("canny", position=(10.0, 20.0))],
        edges=[],
        anchor=(10.0, 20.0),
    )

    record = save_user_method_flow_snippet(
        snippets_dir=tmp_path,
        snippet_id="My OCR Chain!",
        title="My OCR Chain",
        description="Saved from agent.",
        keywords=("ocr", "assistant"),
        package=package,
    )

    assert record.snippet.snippet_id == "my_ocr_chain"
    assert record.path.exists()

    loaded = load_user_method_flow_snippets(tmp_path)

    assert set(loaded) == {"my_ocr_chain"}
    loaded_record = loaded["my_ocr_chain"]
    assert loaded_record.snippet.title == "My OCR Chain"
    assert loaded_record.snippet.keywords == ("ocr", "assistant")
    assert loaded_record.package.nodes[0].node_type == "canny"
    assert loaded_record.package.anchor == (10.0, 20.0)


def test_user_method_flow_snippet_save_requires_overwrite(tmp_path):
    package = MethodFlowClipboardPackage(
        nodes=[build_graph_node("canny")],
        edges=[],
    )
    save_user_method_flow_snippet(
        snippets_dir=tmp_path,
        snippet_id="duplicate",
        title="Duplicate",
        package=package,
    )

    with pytest.raises(FileExistsError):
        save_user_method_flow_snippet(
            snippets_dir=tmp_path,
            snippet_id="duplicate",
            title="Duplicate",
            package=package,
        )


def test_user_method_flow_snippet_keeps_long_id_in_metadata_but_bounds_filename(tmp_path):
    package = MethodFlowClipboardPackage(
        nodes=[build_graph_node("canny")],
        edges=[],
    )
    long_id = "descriptive-snippet-" + "x" * 300

    record = save_user_method_flow_snippet(
        snippets_dir=tmp_path,
        snippet_id=long_id,
        title="Long snippet",
        package=package,
    )

    normalized_id = long_id[:80]
    assert len(record.path.name) <= 48
    assert record.snippet.snippet_id == normalized_id
    assert load_user_method_flow_snippets(tmp_path)[normalized_id].path == record.path
