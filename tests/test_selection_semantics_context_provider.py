from types import SimpleNamespace

import numpy as np

from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType, ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.persistence.project_cv_store import load_result_manifest
from selection_semantics.selection_context import (
    ProjectPayloadSelectionContextAdapter,
    SelectionContextProvider,
    build_live_project_payload,
)
from screen_selector.cv.result_store.store import save_result


def test_project_payload_adapter_builds_selector_context_from_project_sections():
    payload = {
        "gui_elements": [
            {
                "id": "2",
                "element_type": "button",
                "bounding_box": {"x1": 20, "y1": 0, "width": 10, "height": 10},
                "ocr_text": "Войти",
                "image_series": [
                    {
                        "cv_run_id": "ocr-run-1",
                        "output_kind": "ocr",
                        "cv_metadata": {
                            "metrics": {
                                "ocr_text": "Войти в систему",
                                "labels": ["login-button"],
                                "ocr_data": [
                                    {"text": "Войти", "box": [1, 2, 20, 8], "conf": 91}
                                ],
                            }
                        },
                    }
                ],
                "properties": {"created_sequence": 2},
            },
            {
                "id": "1",
                "element_type": "selection_area",
                "bounding_box": {"x1": 0, "y1": 0, "width": 10, "height": 10},
                "properties": {"created_sequence": 1},
            },
        ],
        "image_features": [
            {
                "id": "feat_1",
                "kind": "region",
                "owner_element_id": "2",
                "geometry": {"bbox": {"x": 21, "y": 1, "w": 4, "h": 4}},
            }
        ],
        "edges": [
            {
                "id": "edge_1",
                "source": {"kind": "element", "id": "1"},
                "target": {"kind": "element", "id": "2"},
                "edge_type": "hierarchy",
            }
        ],
    }

    context = ProjectPayloadSelectionContextAdapter(payload).selector_context(
        selection_subject_kind="element",
        selection_subject_id="2",
    )

    assert context["source"] == "project_payload"
    assert context["element_order"] == ["1", "2"]
    assert context["current_element_id"] == "2"
    assert context["previous_element_id"] == "1"
    assert context["elements"][0]["element_type"] == "selection_area"
    assert context["elements"][1]["ocr_text"] == "Войти"
    assert context["elements"][1]["cv_annotations"][0]["text"] == "Войти в систему"
    assert context["elements"][1]["cv_annotations"][0]["labels"] == ["login-button"]
    assert context["features"][0]["owner_element_id"] == "2"
    assert context["edges"][0]["edge_type"] == "hierarchy"
    assert context["context_scope"]["include_full_map"] is True


def test_compact_context_keeps_selected_unowned_feature_and_relation():
    payload = {
        "gui_elements": [
            {
                "id": "1",
                "name": "Root",
                "bounding_box": {"x": 0, "y": 0, "width": 10, "height": 10},
            }
        ],
        "image_features": [
            {"id": "feat_unowned", "kind": "pixel", "owner_element_id": ""}
        ],
        "feature_matches": [],
        "edges": [
            {
                "id": "edge_feature",
                "source": {"kind": "feature", "id": "feat_unowned"},
                "target": {"kind": "element", "id": "1"},
                "edge_type": "association",
            }
        ],
    }

    context = ProjectPayloadSelectionContextAdapter(payload).selector_context(
        selection_subject_kind="feature",
        selection_subject_id="feat_unowned",
        include_full_map=False,
        recent_element_limit=1,
    )

    assert context["current_feature_id"] == "feat_unowned"
    assert [item["id"] for item in context["features"]] == ["feat_unowned"]
    assert [item["id"] for item in context["edges"]] == ["edge_feature"]


def test_project_payload_adapter_marks_active_and_foreign_markup_types():
    payload = {
        "gui_elements": [
            {
                "id": "uav_vehicle",
                "element_type": "generic",
                "type_namespace": "screph.uav",
                "type_catalog_id": "uav",
                "type_id": "VEHICLE",
                "bounding_box": {"x1": 0, "y1": 0, "width": 10, "height": 10},
            },
            {
                "id": "industrial_part",
                "element_type": "generic",
                "type_namespace": "screph.industrial",
                "type_catalog_id": "industrial",
                "type_id": "PART",
                "bounding_box": {"x1": 20, "y1": 0, "width": 10, "height": 10},
            },
        ],
        "image_features": [],
        "edges": [],
    }

    context = ProjectPayloadSelectionContextAdapter(
        payload,
        active_markup_catalog="uav",
    ).selector_context()

    assert context["markup_type_catalog"]["catalog_id"] == "uav"
    by_id = {item["id"]: item for item in context["elements"]}
    assert by_id["uav_vehicle"]["type_scope"] == "active"
    assert by_id["uav_vehicle"]["type_display"] == "VEHICLE"
    assert by_id["industrial_part"]["type_scope"] == "foreign"
    assert by_id["industrial_part"]["type_display"] == "industrial:PART"


def test_project_payload_adapter_compacts_selector_context_for_llm_prompt():
    payload = {
        "gui_elements": [
            {
                "id": str(index),
                "bounding_box": {"x1": index, "y1": 0, "width": 5, "height": 5},
                "properties": {"created_sequence": index},
            }
            for index in range(1, 9)
        ],
        "image_features": [
            {
                "id": f"feat_{index}",
                "owner_element_id": str(index),
                "geometry": {"bbox": {"x": index, "y": 1, "w": 2, "h": 2}},
            }
            for index in range(1, 9)
        ],
        "feature_matches": [
            {"id": "match_8", "feature_id": "feat_8", "bbox": {"x": 8, "y": 1}},
            {"id": "match_1", "feature_id": "feat_1", "bbox": {"x": 1, "y": 1}},
        ],
        "edges": [
            {
                "id": "edge_recent",
                "source": {"kind": "element", "id": "7"},
                "target": {"kind": "element", "id": "8"},
                "edge_type": "hierarchy",
            },
            {
                "id": "edge_old",
                "source": {"kind": "element", "id": "1"},
                "target": {"kind": "element", "id": "2"},
                "edge_type": "association",
            },
        ],
    }

    context = ProjectPayloadSelectionContextAdapter(payload).selector_context(
        selection_subject_kind="element",
        selection_subject_id="8",
        include_full_map=False,
        recent_element_limit=3,
    )

    assert context["element_order"] == ["1", "2", "3", "4", "5", "6", "7", "8"]
    assert [item["id"] for item in context["elements"]] == ["6", "7", "8"]
    assert [item["id"] for item in context["features"]] == ["feat_6", "feat_7", "feat_8"]
    assert [item["id"] for item in context["feature_matches"]] == ["match_8"]
    assert [item["id"] for item in context["edges"]] == ["edge_recent"]
    assert context["context_scope"]["include_full_map"] is False
    assert context["context_scope"]["truncated"] is True
    assert context["context_scope"]["full_counts"]["elements"] == 8


def test_context_uses_cached_payload_but_apply_parent_uses_live_owner():
    payload = {
        "gui_elements": [
            {"id": "1", "bounding_box": {"x1": 0, "y1": 0, "width": 5, "height": 5}},
            {"id": "2", "bounding_box": {"x1": 8, "y1": 0, "width": 5, "height": 5}},
        ],
        "image_features": [],
        "edges": [],
    }
    canvas = SimpleNamespace(
        data_manager=SimpleNamespace(current_semantic_project_payload=payload),
        elements_map={
            "0": ScreenElement(0, 0, 5, 5, id="0"),
            "2": ScreenElement(8, 0, 13, 5, id="2"),
        },
        selection_subject=SelectionSubject.element("2"),
        mode="select",
        feature_operation_history=[
            {
                "operation": "delete_feature",
                "subject_kind": "feature",
                "subject_id": "removed_feature",
                "ok": True,
                "status": "ok",
                "removed_relation_ids": [],
                "removed_match_ids": [],
                "error": "",
                "recorded_at": "2026-07-02T12:00:00+00:00",
            }
        ],
    )
    provider = SelectionContextProvider(
        main_window=SimpleNamespace(canvas_controller=canvas)
    )

    context = provider.selector_context()

    assert context["source"] == "data_manager_project_payload"
    assert context["previous_element_id"] == "1"
    assert provider.previous_element_id("2") == "0"
    assert context["context_scope"]["include_full_map"] is False


def test_selection_context_provider_enriches_cv_run_metrics_from_manifest(monkeypatch):
    import selection_semantics.project_visual_context_adapter as visual_adapter

    def fake_manifest_metadata(**kwargs):
        assert kwargs["run_id"] == "ocr-run-1"
        return {
            "run_id": "ocr-run-1",
            "method_key": "text_ocr",
            "runtime": "cv_panel",
            "metrics": {
                "ocr_text": "Проектный OCR",
                "labels": ["manifest-label"],
                "ocr_data": [
                    {"text": "Проектный", "box": [3, 4, 25, 9], "conf": 87}
                ],
            },
        }

    monkeypatch.setattr(
        visual_adapter,
        "_build_cv_metadata_from_manifest_run",
        fake_manifest_metadata,
    )
    payload = {
        "gui_elements": [
            {
                "id": "2",
                "element_type": "button",
                "bounding_box": {"x1": 8, "y1": 10, "width": 20, "height": 8},
                "image_series": [
                    {"cv_run_id": "ocr-run-1", "output_kind": "ocr"}
                ],
            }
        ],
        "image_features": [],
        "edges": [],
    }
    data_manager = SimpleNamespace(
        current_semantic_project_payload=payload,
        current_project_dir="C:/project/demo",
        current_artifact_root_rel="demo_artifacts",
        current_manifest_index=object(),
    )
    canvas = SimpleNamespace(
        data_manager=data_manager,
        selection_subject=SelectionSubject.element("2"),
        mode="select",
    )
    provider = SelectionContextProvider(
        main_window=SimpleNamespace(canvas_controller=canvas)
    )

    context = provider.selector_context()
    vision_payload = provider.selection_vision_context(context).to_semantic_visual_context()

    assert context["elements"][0]["cv_annotations"][0]["text"] == "Проектный OCR"
    assert context["elements"][0]["cv_annotations"][0]["labels"] == ["manifest-label"]
    assert "Проектный OCR" in vision_payload["visual_summary"]["text"]
    assert "manifest-label" in vision_payload["visual_summary"]["detected_labels"]


def test_selection_context_provider_prefers_real_cv_manifest_result_payloads(
    tmp_path,
):
    artifact_root = tmp_path / "project_artifacts"
    source_image = np.zeros((16, 24, 3), dtype=np.uint8)
    mask = np.zeros((16, 24), dtype=np.uint8)
    mask[4:10, 5:18] = 255
    saved = save_result(
        "semantic_context_session",
        {"x": 5, "y": 4, "w": 13, "h": 6, "source_image_id": "canvas"},
        {"type": "text_ocr", "mode_key": "text_ocr"},
        mask,
        [],
        {
            "text": "stale metrics text",
            "detections": [
                {
                    "label": "stale-metrics-label",
                    "bbox": [5, 4, 18, 10],
                    "confidence": 0.1,
                }
            ],
            "elements": [{"label": "stale-element"}],
        },
        result_payloads={
            "text": "Сохранить отчет",
            "detections": [
                {
                    "label": "save-report-button",
                    "bbox": [5, 4, 18, 10],
                    "confidence": 0.93,
                }
            ],
            "elements": [],
        },
        source_image=source_image,
        session_dir=artifact_root,
    )
    manifest_rel_path = str(saved.manifest_path.relative_to(tmp_path))
    manifest_index = load_result_manifest(str(tmp_path), manifest_rel_path)
    run_id = manifest_index.manifest.cv_runs[0].run_id
    payload = {
        "gui_elements": [
            {
                "id": "2",
                "element_type": "button",
                "bounding_box": {"x1": 5, "y1": 4, "width": 13, "height": 6},
                "image_series": [{"cv_run_id": run_id, "output_kind": "ocr"}],
            }
        ],
        "image_features": [],
        "edges": [],
    }
    data_manager = SimpleNamespace(
        current_semantic_project_payload=payload,
        current_project_dir=str(tmp_path),
        current_artifact_root_rel="project_artifacts",
        current_manifest_index=manifest_index,
    )
    canvas = SimpleNamespace(
        data_manager=data_manager,
        selection_subject=SelectionSubject.element("2"),
        mode="select",
    )
    provider = SelectionContextProvider(
        main_window=SimpleNamespace(canvas_controller=canvas)
    )

    context = provider.selector_context()
    vision_payload = provider.selection_vision_context(context).to_semantic_visual_context()

    assert context["visual_context_diagnostics"] == []
    assert context["elements"][0]["cv_annotations"][0]["text"] == "Сохранить отчет"
    assert context["elements"][0]["cv_annotations"][0]["labels"] == [
        "save-report-button"
    ]
    assert "Сохранить отчет" in vision_payload["visual_summary"]["text"]
    assert "save-report-button" in vision_payload["visual_summary"]["detected_labels"]
    assert any(
        item.get("kind") == "cv_detection"
        and item.get("label") == "save-report-button"
        for item in vision_payload["visual_summary"]["bbox_descriptions"]
    )


def test_selection_context_provider_exposes_cv_manifest_diagnostics():
    payload = {
        "gui_elements": [
            {
                "id": "2",
                "element_type": "button",
                "bounding_box": {"x1": 8, "y1": 10, "width": 20, "height": 8},
                "image_series": [
                    {"cv_run_id": "missing-run", "output_kind": "ocr"}
                ],
            }
        ],
        "image_features": [],
        "edges": [],
    }
    data_manager = SimpleNamespace(current_semantic_project_payload=payload)
    canvas = SimpleNamespace(
        data_manager=data_manager,
        selection_subject=SelectionSubject.element("2"),
        mode="select",
    )
    provider = SelectionContextProvider(
        main_window=SimpleNamespace(canvas_controller=canvas)
    )

    context = provider.selector_context()
    vision_payload = provider.selection_vision_context(context).to_semantic_visual_context()

    assert context["visual_context_diagnostics"][0]["code"] == (
        "selection_semantics.cv_manifest_context_missing"
    )
    assert vision_payload["diagnostics"][0]["severity"] == "error"
    assert vision_payload["diagnostics"][0]["code"] == (
        "selection_semantics.cv_manifest_context_missing"
    )


def test_selection_context_provider_exposes_ref_only_vision_context_from_project_map():
    payload = {
        "gui_elements": [
            {
                "id": "1",
                "element_type": "container",
                "description_human": "форма входа",
                "bounding_box": {"x1": 0, "y1": 0, "width": 50, "height": 40},
            },
            {
                "id": "2",
                "element_type": "button",
                "description_human": "кнопка войти",
                "bounding_box": {"x1": 8, "y1": 10, "width": 20, "height": 8},
                "ocr_text": "Войти",
                "image_series": [
                    {
                        "cv_run_id": "omni-run-1",
                        "output_kind": "omniparser",
                        "cv_metadata": {
                            "metrics": {
                                "elements": [
                                    {
                                        "label": "Submit",
                                        "class": "button",
                                        "bbox": [8, 10, 28, 18],
                                        "confidence": 0.92,
                                    }
                                ],
                                "labels": ["submit-button"],
                            }
                        },
                    }
                ],
            },
        ],
        "image_features": [
            {
                "id": "feat_2",
                "kind": "region",
                "owner_element_id": "2",
                "geometry": {"bbox": {"x": 9, "y": 11, "w": 10, "h": 4}},
            }
        ],
        "edges": [
            {
                "id": "edge_1",
                "source": {"kind": "element", "id": "1"},
                "target": {"kind": "element", "id": "2"},
                "edge_type": "hierarchy",
            }
        ],
    }
    canvas = SimpleNamespace(
        data_manager=SimpleNamespace(current_semantic_project_payload=payload),
        selection_subject=SelectionSubject.element("2"),
        mode="select",
    )
    provider = SelectionContextProvider(
        main_window=SimpleNamespace(canvas_controller=canvas)
    )

    context = provider.selection_vision_context()
    payload = context.to_semantic_visual_context()

    assert context.primary_ref == "selector-context://element/2"
    assert payload["visual_summary"]["target"] == {"kind": "element", "id": "2"}
    assert payload["visual_summary"]["elements"][-1]["element_type"] == "button"
    assert payload["visual_summary"]["elements"][-1]["ocr_text"] == "Войти"
    assert payload["visual_summary"]["features"][0]["id"] == "feat_2"
    assert payload["visual_summary"]["edges"][0]["edge_type"] == "hierarchy"
    assert "кнопка войти" in payload["visual_summary"]["text"]
    assert "Войти" in payload["visual_summary"]["text"]
    assert "submit-button" in payload["visual_summary"]["detected_labels"]
    assert any(
        item.get("kind") == "cv_detection"
        for item in payload["visual_summary"]["bbox_descriptions"]
    )


def test_selection_context_provider_can_request_full_project_map_from_settings():
    payload = {
        "gui_elements": [
            {"id": str(index), "bounding_box": {"x1": index, "y1": 0, "width": 5, "height": 5}}
            for index in range(1, 9)
        ],
        "image_features": [],
        "edges": [],
    }
    settings_manager = SimpleNamespace(
        get_setting=lambda key, default=None, expected_type=None: {
            "selection_semantics.context.include_full_map": True,
            "selection_semantics.context.recent_element_limit": 2,
        }.get(key, default)
    )
    canvas = SimpleNamespace(
        data_manager=SimpleNamespace(current_semantic_project_payload=payload),
        selection_subject=SelectionSubject.element("8"),
        mode="select",
    )
    provider = SelectionContextProvider(
        main_window=SimpleNamespace(
            canvas_controller=canvas,
            settings_manager=settings_manager,
        )
    )

    context = provider.selector_context()

    assert context["context_scope"]["include_full_map"] is True
    assert [item["id"] for item in context["elements"]] == [
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
        "7",
        "8",
    ]


def test_selection_context_provider_builds_live_project_payload_from_canvas():
    canvas = SimpleNamespace(
        elements_map={
            "1": ScreenElement(0, 0, 10, 10, id="1"),
            "2": ScreenElement(20, 0, 30, 10, id="2"),
        },
        features_map={},
        feature_matches_map={},
        edges_map={
            "edge_1": Edge(
                source=EdgeEndpoint.element("1"),
                target=EdgeEndpoint.element("2"),
                id="edge_1",
                edge_type=EdgeType.HIERARCHY,
            )
        },
        selection_subject=SelectionSubject.element("2"),
        mode="select",
        feature_operation_history=[
            {
                "operation": "delete_feature",
                "subject_kind": "feature",
                "subject_id": "removed_feature",
                "ok": True,
                "status": "ok",
                "removed_relation_ids": [],
                "removed_match_ids": [],
                "error": "",
                "recorded_at": "2026-07-02T12:00:00+00:00",
            }
        ],
    )
    provider = SelectionContextProvider(
        main_window=SimpleNamespace(canvas_controller=canvas)
    )

    payload = build_live_project_payload(canvas)
    context = provider.selector_context()

    assert payload["gui_elements"][1]["id"] == "2"
    assert context["source"] == "live_project_payload"
    assert context["project_payload_sections"]["gui_elements"] == 2
    assert context["project_payload_sections"]["edges"] == 1
    assert context["project_payload_sections"]["feature_operation_history"] == 1
    assert context["feature_operation_history"][0]["subject_id"] == (
        "removed_feature"
    )
    assert context["previous_element_id"] == "1"
    assert provider.resolve_target("edge_1") == ("edge", "edge_1")
