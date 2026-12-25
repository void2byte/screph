from types import SimpleNamespace

from screen_selector.selector.domain.models import ImageAnnotationEntry
from screen_selector.selector.application.image_series_annotation_targets import (
    ANNOTATION_STATE_AUTO,
)
from screen_selector.selector.ui.info_panel.series_cards import (
    build_image_series_cards,
    build_output_tiles_for_entry,
)
from screen_selector.selector.persistence.project_cv_store import (
    CvMetadataView,
    remove_output_from_cv_metadata,
    select_primary_output_in_cv_metadata,
)


def _output_asset(kind: str, path: str, ref: str, role: str = "standard_output"):
    return {
        "kind": kind,
        "role": role,
        "path": path,
        "artifact_ref": ref,
        "ref": ref,
    }


def test_info_panel_groups_cv_run_outputs_by_selected_modes():
    entry = ImageAnnotationEntry(
        image_path="cutout.png",
        annotation="cv_result; mode=Edges",
        timestamp="2026-03-30T10:11:12",
        cv_run_id="run_001",
        output_kind="cutout",
        cv_metadata={
            "selected_output_modes": ["binary", "cutout"],
            "primary_output_kind": "cutout",
            "primary_output_artifact_ref": "outputs/cutout.png",
            "assets": [
                _output_asset("mask", "mask.png", "outputs/mask.png"),
                _output_asset("grayscale", "grayscale.png", "outputs/grayscale.png"),
                _output_asset("cutout", "cutout.png", "outputs/cutout.png"),
            ],
        },
    )
    cards = build_image_series_cards(
        SimpleNamespace(image_series=[entry]).image_series,
        lambda path: str(path or ""),
    )

    assert len(cards) == 1
    outputs = cards[0]["outputs"]
    assert [item["kind"] for item in outputs] == ["mask", "cutout"]
    assert outputs[1]["is_primary"] is True
    assert cards[0]["annotation_state"] == ANNOTATION_STATE_AUTO
    assert cards[0]["annotation_needs_review"] is True


def test_info_panel_falls_back_to_available_outputs_when_selection_missing():
    entry = ImageAnnotationEntry(
        image_path="grayscale.png",
        annotation="cv_result; mode=Edges",
        cv_run_id="run_002",
        output_kind="grayscale",
        cv_metadata={
            "config_snapshot": {
                "single_method_params": {"threshold1": 10},
            },
            "primary_output_kind": "grayscale",
            "primary_output_artifact_ref": "outputs/grayscale.png",
            "assets": [
                _output_asset("mask", "mask.png", "outputs/mask.png"),
                _output_asset("grayscale", "grayscale.png", "outputs/grayscale.png"),
            ],
        },
    )
    tiles = build_output_tiles_for_entry(entry, lambda path: str(path or ""))

    assert [tile["kind"] for tile in tiles] == ["mask", "grayscale"]


def test_cv_metadata_view_normalizes_primary_output_aliases_for_tiles():
    metadata = {
        "run_id": "run_alias",
        "primary_output_kind": "cutout",
        "primary_output_artifact_ref": "outputs/cutout.png",
        "assets": [_output_asset("cutout", "cutout.png", "outputs/cutout.png")],
    }
    entry = ImageAnnotationEntry(
        image_path="cutout.png",
        annotation="cv_result",
        cv_run_id="run_alias",
        output_kind="cutout",
        artifact_ref="outputs/cutout.png",
        cv_metadata=metadata,
    )

    view = CvMetadataView.from_mapping(metadata)
    tiles = build_output_tiles_for_entry(entry, lambda path: str(path or ""))

    assert view.run_id == "run_alias"
    assert view.primary_output_kind == "cutout"
    assert view.primary_output_artifact_ref == "outputs/cutout.png"
    assert view.has_outputs is True
    assert tiles[0]["kind"] == "cutout"
    assert tiles[0]["artifact_ref"] == "outputs/cutout.png"
    assert tiles[0]["is_primary"] is True


def test_cv_metadata_mutations_preserve_artifact_ref_aliases():
    metadata = {
        "selected_output_modes": ["binary", "cutout"],
        "primary_output_kind": "cutout",
        "primary_output_artifact_ref": "outputs/cutout.png",
        "assets": [
            _output_asset("mask", "mask.png", "outputs/mask.png"),
            _output_asset("cutout", "cutout.png", "outputs/cutout.png"),
            _output_asset("debug", "debug.json", "outputs/debug.json", "extra_output"),
        ],
    }

    selected_payload, selection = select_primary_output_in_cv_metadata(
        metadata,
        "mask",
    )
    assert selection["primary_output_artifact_ref"] == "outputs/mask.png"
    assert selected_payload["primary_output_artifact_ref"] == "outputs/mask.png"
    assert "primary_artifact_ref" not in selected_payload

    removed_payload, mutation = remove_output_from_cv_metadata(
        selected_payload,
        "mask",
    )

    assert mutation["removed_artifact_ref"] == "outputs/mask.png"
    assert mutation["primary_output_kind"] == "cutout"
    assert mutation["primary_output_artifact_ref"] == "outputs/cutout.png"
    assert removed_payload["primary_output_artifact_ref"] == "outputs/cutout.png"
    assert "primary_artifact_ref" not in removed_payload
    assert "standard_outputs" not in removed_payload
    assert "extra_outputs" not in removed_payload


def test_info_panel_regular_image_series_prefers_assets_envelope():
    entry = ImageAnnotationEntry(
        image_path="legacy-view.png",
        annotation="regular view",
        artifact_ref="legacy/ref.png",
        assets=[
            {
                "kind": "element_view",
                "role": "image_series",
                "path": "project_artifacts/elements/element_1/views/view.png",
                "ref": "elements/element_1/views/view.png",
                "sha256": "abc123",
            }
        ],
    )

    cards = build_image_series_cards([entry], lambda path: f"resolved::{path}")

    assert cards[0]["entry_ref"]["image_path"].endswith("/view.png")
    assert cards[0]["entry_ref"]["artifact_ref"] == "elements/element_1/views/view.png"
    assert cards[0]["outputs"][0]["kind"] == "element_view"
    assert cards[0]["outputs"][0]["label"] == "View"
    assert cards[0]["outputs"][0]["image_path"].endswith("/view.png")
    assert cards[0]["outputs"][0]["artifact_ref"] == "elements/element_1/views/view.png"
    assert cards[0]["annotation_needs_review"] is False
