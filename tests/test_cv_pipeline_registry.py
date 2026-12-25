import pytest

from screen_selector.cv.methods.core.registry import (
    get_all_methods,
    get_method_by_step_type,
    get_pipeline_compatible_methods,
)
from screen_selector.cv.methods.core.types import CVDataKind, CVNodeFamily
from screen_selector.cv.pipeline.registry import (
    PipelineStepDefinitionError,
    get_step_descriptors_from_registry,
    get_step_definitions,
    get_step_definitions_from_registry,
    merge_params_with_defaults,
)
from screen_selector.cv.pipeline.models import (
    PIPELINE_SCHEMA_VERSION,
    PipelineSpec,
    PipelineSpecDecodeError,
    PipelineSpecValidationError,
    StepSpec,
    _normalize_step_params_for_storage,
    canonicalize_pipeline_spec,
    deserialize_pipeline_spec,
    deserialize_pipeline_spec_strict,
    serialize_pipeline_spec,
)
from screen_selector.cv.pipeline.compatibility import (
    analyze_pipeline_spec,
    get_insertion_candidate_reports,
)
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_catalog
from screen_selector.cv.methods.composition import build_default_method_registry


def test_text_ocr_pipeline_definition_excludes_save_side_effect_setting():
    defs = get_step_definitions_from_registry()
    names = {param.name for param in defs["text_ocr"].params}
    assert "save_image_to_results" not in names
    assert "language" in names


def test_composition_owns_mode_specific_default_pipeline_steps():
    registry = build_default_method_registry()

    assert registry.default_pipeline_steps(cv_mode=AppMode.GENERAL) == (
        "canny",
        "extract_contours",
    )
    assert registry.default_pipeline_steps(cv_mode=AppMode.GUI_AUTOMATION) == (
        "canny",
        "extract_contours",
    )
    assert registry.default_pipeline_steps(cv_mode=AppMode.INDUSTRIAL) == (
        "threshold_mask",
        "find_contours",
    )
    assert registry.default_pipeline_steps(cv_mode=AppMode.UAV) == ()


def test_contour_methods_publish_only_their_primary_payload_by_default():
    for step_type in ("contours_detect", "extract_contours"):
        method = get_method_by_step_type(step_type)
        assert method is not None
        descriptor = method.get_descriptor()

        assert descriptor.output_kinds() == (CVDataKind.CONTOURS.value,)
        assert tuple(port.key for port in descriptor.outputs) == ("contours",)
        assert {
            str(param.name or "")
            for param in method.get_params_schema(None)
        }.isdisjoint({"output_mode", "result_mode"})


def test_gui_automation_registry_includes_general_image_and_pipeline_methods():
    registry = build_default_method_registry()
    general_names = {
        method.name
        for method in registry.get_all_methods(cv_mode=AppMode.GENERAL)
    }
    gui_names = {
        method.name
        for method in registry.get_all_methods(cv_mode=AppMode.GUI_AUTOMATION)
    }

    # Only the circular progress measurement is reserved for GUI automation.
    assert gui_names - general_names == {"GUI-Circular-Progress"}
    assert "Depth" in general_names - gui_names
    assert "_IndustrialMeasureCircle" in general_names - gui_names
    assert "_UavSegmentRegions" in general_names - gui_names
    assert "Point-Region-Grow" in gui_names
    assert {
        "SAM-Mobile",
        "SAM-Fast",
        "SAM-Efficient",
        "Edges",
        "Color-KMeans",
    }.issubset(gui_names)
    assert registry.get_method_by_step_type(
        "preprocess_grayscale",
        cv_mode=AppMode.GUI_AUTOMATION,
    ) is not None
    assert registry.get_method_by_step_type(
        "extract_contours",
        cv_mode=AppMode.GUI_AUTOMATION,
    ) is not None


def test_graph_catalog_cache_does_not_expose_mutable_authority():
    catalog = get_graph_node_catalog()

    with pytest.raises(TypeError):
        catalog["foreign"] = catalog["preprocess_gamma"]
    with pytest.raises(TypeError):
        catalog["preprocess_gamma"].default_params["gamma"] = 99.0


def test_merge_params_with_defaults_maps_legacy_contours_aliases():
    merged = merge_params_with_defaults(
        "contours_detect",
        {"area_min": 12, "area_max": 34, "circularity_min": 0.25},
    )
    assert merged["contour_area_min"] == 12
    assert merged["contour_area_max"] == 34
    assert merged["contour_circ_min"] == 0.25
    assert "area_min" not in merged
    assert "area_max" not in merged
    assert "circularity_min" not in merged


def test_merge_params_with_defaults_drops_removed_yolo_device_setting():
    merged = merge_params_with_defaults(
        "yolo_seg",
        {"confidence": 0.7, "device": "cuda", "pick_strategy": "largest"},
    )
    assert merged["confidence"] == 0.7
    assert merged["pick_strategy"] == "largest"
    assert "device" not in merged


def test_superpixels_pipeline_definition_comes_from_method_schema():
    defs = get_step_definitions_from_registry()
    names = {param.name for param in defs["superpixels"].params}
    assert "algorithm" in names
    assert "iterations" in names
    assert "pick" in names


def test_public_get_step_definitions_uses_registry_backed_schema():
    defs = get_step_definitions()
    names = {param.name for param in defs["grabcut"].params}
    assert "rect_margin_pct" in names
    assert "simple_cut" not in names
    assert "mobile_sam" in defs


def test_step_definitions_cover_all_registered_method_schemas():
    defs = get_step_definitions_from_registry()
    expected = {
        step_type
        for method in get_all_methods()
        if (step_type := str(getattr(method, "step_type", "") or "").strip())
        and method.get_step_definition() is not None
    }
    assert set(defs) == expected


def test_step_descriptors_cover_all_pipeline_methods():
    from screen_selector.cv.methods.core.registry import get_pipeline_methods

    descriptors = get_step_descriptors_from_registry()
    expected = {
        step_type
        for method in get_pipeline_methods()
        if (step_type := str(getattr(method, "step_type", "") or "").strip())
    }
    assert set(descriptors) == expected


def test_mobile_sam_pipeline_definition_drops_dead_confidence_setting():
    defs = get_step_definitions_from_registry()
    names = {param.name for param in defs["mobile_sam"].params}
    assert "confidence" not in names

    merged = merge_params_with_defaults("mobile_sam", {"confidence": 0.8, "open_k": 2})
    assert "confidence" not in merged
    assert merged["open_k"] == 2


def test_pipeline_import_keeps_optional_point_prompt_disconnected():
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(steps=[StepSpec(id="sam", type="mobile_sam", params={})])
    )

    assert not any(
        edge.source_node_id == "graph-source-point-prompt"
        and edge.source_port_key == "point"
        and edge.target_node_id == "sam"
        and edge.target_port_key == "point"
        for edge in graph.edges
    )


def test_pipeline_import_makes_masked_image_transition_explicit():
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[
                StepSpec(id="masker", type="adaptive_threshold", params={}),
                StepSpec(id="edges", type="canny", params={}),
            ]
        )
    )

    adapter = next(
        node for node in graph.nodes if node.node_type == "apply_mask_to_image"
    )
    assert adapter.metadata["origin"] == "linear_import_adapter"
    assert not any(
        "implicit masked ROI semantics" in "\n".join(
            str(note or "") for note in (node.metadata.get("import_notes", []) or [])
        )
        for node in graph.nodes
    )
    assert any(
        edge.source_port_key == "image"
        and edge.target_node_id == adapter.id
        and edge.target_port_key == "image"
        for edge in graph.edges
    )
    assert any(
        edge.source_node_id == "masker"
        and edge.source_port_key == "mask"
        and edge.target_node_id == adapter.id
        and edge.target_port_key == "mask"
        for edge in graph.edges
    )
    assert any(
        edge.source_node_id == adapter.id
        and edge.source_port_key == "image"
        and edge.target_node_id == "edges"
        and edge.target_port_key == "image"
        for edge in graph.edges
    )


def test_grabcut_watershed_and_mser_pipeline_definitions_use_expanded_method_schema():
    defs = get_step_definitions_from_registry()

    grabcut_names = {param.name for param in defs["grabcut"].params}
    assert "rect_margin_pct" in grabcut_names

    watershed_names = {param.name for param in defs["watershed"].params}
    assert "foreground_ratio" in watershed_names
    assert "invert" in watershed_names

    mser_names = {param.name for param in defs["mser"].params}
    assert "delta" in mser_names
    assert "max_variation" in mser_names


def test_canny_and_contours_pipeline_definitions_include_extended_canny_controls():
    defs = get_step_definitions_from_registry()

    canny_names = {param.name for param in defs["canny"].params}
    assert "aperture_size" in canny_names
    assert "l2gradient" in canny_names
    assert "simple_cut" not in canny_names

    contours_names = {param.name for param in defs["contours_detect"].params}
    assert "aperture_size" in contours_names
    assert "l2gradient" in contours_names
    assert "simple_cut" not in contours_names


def test_deserialize_pipeline_spec_canonicalizes_legacy_and_removed_params():
    spec = deserialize_pipeline_spec(
        {
            "steps": [
                {
                    "id": "yolo",
                    "type": "yolo_seg",
                    "params": {"confidence": 0.7, "device": "cuda"},
                },
                {
                    "id": "sam",
                    "type": "mobile_sam",
                    "params": {"confidence": 0.8, "open_k": 2},
                },
                {
                    "id": "contours",
                    "type": "contours_detect",
                    "params": {"area_min": 12, "circularity_min": 0.25},
                },
                {
                    "id": "edges",
                    "type": "canny",
                    "params": {"simple_cut": True},
                },
            ]
        }
    )
    params_by_type = {step.type: step.params for step in spec.steps}

    assert "device" not in params_by_type["yolo_seg"]
    assert "confidence" not in params_by_type["mobile_sam"]
    assert params_by_type["mobile_sam"]["open_k"] == 2
    assert params_by_type["contours_detect"]["contour_area_min"] == 12
    assert params_by_type["contours_detect"]["contour_circ_min"] == 0.25
    assert params_by_type["canny"]["output_mode"] == ["cutout"]
    assert "simple_cut" not in params_by_type["canny"]
    assert spec.metadata["schema_version_from"] == "legacy"
    assert spec.metadata["schema_version_to"] == PIPELINE_SCHEMA_VERSION
    warning_messages = {
        item["message"]
        for item in spec.metadata["migration_warnings"]
        if isinstance(item, dict)
    }
    assert "missing_json_role" in warning_messages
    removed_fields = {
        (item["step_type"], item["field"])
        for item in spec.metadata["legacy_fields_removed"]
        if isinstance(item, dict)
    }
    assert ("yolo_seg", "params.device") in removed_fields
    assert ("mobile_sam", "params.confidence") in removed_fields
    assert ("contours_detect", "params.area_min") in removed_fields
    assert ("contours_detect", "params.circularity_min") in removed_fields
    assert ("canny", "params.simple_cut") in removed_fields
    simple_cut_record = next(
        item
        for item in spec.metadata["legacy_fields_removed"]
        if item["step_type"] == "canny" and item["field"] == "params.simple_cut"
    )
    assert simple_cut_record["compat_policy"]["canonical"] == "output_mode=cutout"
    assert simple_cut_record["compat_policy"]["remove_after_schema_version"] == "0.2.0"
    contours_record = next(
        item
        for item in spec.metadata["legacy_fields_removed"]
        if item["step_type"] == "contours_detect"
        and item["field"] == "params.area_min"
    )
    assert contours_record["compat_policy"]["canonical"] == "contour_area_min"

    saved = serialize_pipeline_spec(spec)
    saved_params_by_type = {step["type"]: step["params"] for step in saved["steps"]}
    assert "simple_cut" not in saved_params_by_type["canny"]
    assert "area_min" not in saved_params_by_type["contours_detect"]
    assert saved["metadata"]["legacy_fields_removed"]


def test_serialize_pipeline_spec_persists_canonical_params():
    raw = serialize_pipeline_spec(
        PipelineSpec(
            steps=[
                StepSpec(id="grab", type="grabcut", params={"iterations": 3}),
                StepSpec(id="sam", type="mobile_sam", params={"confidence": 0.8, "open_k": 1}),
                StepSpec(id="edges", type="canny", params={"simple_cut": True}),
            ]
        )
    )
    params_by_type = {step["type"]: step["params"] for step in raw["steps"]}

    assert raw["json_role"] == "cv_linear_pipeline_spec"
    assert raw["schema_version_semver"] == PIPELINE_SCHEMA_VERSION
    assert raw["producer"] == "Screph"
    assert raw["spec_id"]
    assert raw["spec_kind"] == "linear_pipeline"
    assert raw["revision"] == {"semantic": 0, "layout": 0}
    assert raw["cv_mode"] == "general"
    assert params_by_type["grabcut"]["iterations"] == 3
    assert params_by_type["grabcut"]["rect_margin_pct"] == 10.0
    assert "confidence" not in params_by_type["mobile_sam"]
    assert params_by_type["mobile_sam"]["open_k"] == 1
    assert params_by_type["canny"]["output_mode"] == ["cutout"]
    assert "simple_cut" not in params_by_type["canny"]


def test_strict_pipeline_spec_reader_rejects_wrong_role_and_bad_steps():
    with pytest.raises(PipelineSpecDecodeError):
        deserialize_pipeline_spec_strict({"json_role": "wrong", "steps": []})

    missing_mode = serialize_pipeline_spec(PipelineSpec())
    missing_mode.pop("cv_mode")
    with pytest.raises(PipelineSpecDecodeError, match="cv_mode is required"):
        deserialize_pipeline_spec_strict(missing_mode)

    malformed_step = serialize_pipeline_spec(PipelineSpec())
    malformed_step["steps"] = [{"id": "s1"}]
    with pytest.raises(PipelineSpecDecodeError):
        deserialize_pipeline_spec_strict(malformed_step)

    with pytest.raises(PipelineSpecDecodeError, match="json_role"):
        deserialize_pipeline_spec(
            {"json_role": "wrong", "steps": [{"id": "s1"}]}
        )

    tolerant = deserialize_pipeline_spec(
        {"steps": [{"id": "s1"}]}
    )
    assert tolerant.steps == []
    warning_messages = {
        item["message"]
        for item in tolerant.metadata["migration_warnings"]
        if isinstance(item, dict)
    }
    assert warning_messages == {
        "missing_cv_mode",
        "missing_spec_id",
        "missing_spec_kind",
        "missing_revision",
        "missing_json_role",
        "malformed_step",
    }


def test_pipeline_mode_round_trip_and_invalid_mode_rejection():
    payload = serialize_pipeline_spec(PipelineSpec(cv_mode=AppMode.INDUSTRIAL))
    loaded = deserialize_pipeline_spec_strict(payload)
    assert loaded.cv_mode is AppMode.INDUSTRIAL

    invalid_mode = serialize_pipeline_spec(PipelineSpec())
    invalid_mode["cv_mode"] = "factory-ish"
    with pytest.raises(PipelineSpecDecodeError, match="Unknown CV application mode"):
        deserialize_pipeline_spec_strict(invalid_mode)


def test_tolerant_pipeline_spec_reader_records_malformed_payload_diagnostics():
    with pytest.raises(PipelineSpecDecodeError, match="payload must be an object"):
        deserialize_pipeline_spec(["bad"])

    malformed = deserialize_pipeline_spec(
        {
            "json_role": "cv_linear_pipeline_spec",
            "steps": "bad",
        }
    )

    assert malformed.steps == []
    warning_messages = {
        item["message"]
        for item in malformed.metadata["migration_warnings"]
        if isinstance(item, dict)
    }
    assert warning_messages == {
        "missing_cv_mode",
        "missing_spec_id",
        "missing_spec_kind",
        "missing_revision",
        "steps_not_list",
    }


def test_merge_params_with_defaults_maps_simple_cut_to_cutout_output_mode():
    merged = merge_params_with_defaults(
        "grabcut",
        {"simple_cut": True, "iterations": 4},
    )
    assert merged["iterations"] == 4
    assert merged["output_mode"] == ["cutout"]
    assert "simple_cut" not in merged

    merged_binary = merge_params_with_defaults(
        "grabcut",
        {"simple_cut": True, "output_mode": "binary"},
    )
    assert merged_binary["output_mode"] == ["binary"]
    assert "simple_cut" not in merged_binary


def test_canonical_pipeline_params_win_over_aliases_regardless_of_key_order():
    first = merge_params_with_defaults(
        "contours_detect",
        {"contour_area_min": 99, "area_min": 12},
    )
    second = merge_params_with_defaults(
        "contours_detect",
        {"area_min": 12, "contour_area_min": 99},
    )
    explicit_output = merge_params_with_defaults(
        "canny",
        {"simple_cut": True, "output_mode": ["binary"]},
    )

    assert first["contour_area_min"] == 99
    assert second["contour_area_min"] == 99
    assert explicit_output["output_mode"] == ["binary"]


def test_storage_normalization_surfaces_registry_failures(monkeypatch):
    import screen_selector.cv.pipeline.registry as registry_module

    def broken_normalize(step_type, params, *, cv_mode=AppMode.GENERAL):
        raise RuntimeError(f"broken normalize for {step_type}")

    monkeypatch.setattr(registry_module, "normalize_step_params", broken_normalize)

    try:
        _normalize_step_params_for_storage("canny", {"threshold1": 10})
    except RuntimeError as exc:
        assert "broken normalize" in str(exc)
    else:
        raise AssertionError("expected normalization failure to propagate")


def test_normalize_step_params_rejects_unknown_step_type():
    with pytest.raises(PipelineStepDefinitionError, match="not registered"):
        merge_params_with_defaults(
            "missing_step_type",
            {"threshold": 10},
            cv_mode=AppMode.GENERAL,
        )


def test_canonicalize_pipeline_spec_surfaces_registry_failures(monkeypatch):
    import screen_selector.cv.pipeline.registry as registry_module

    def broken_normalize(step_type, params, *, cv_mode=AppMode.GENERAL):
        raise RuntimeError(f"broken normalize for {step_type}")

    monkeypatch.setattr(registry_module, "normalize_step_params", broken_normalize)

    try:
        canonicalize_pipeline_spec(
            PipelineSpec(steps=[StepSpec(id="edges", type="canny", params={"threshold1": 10})])
        )
    except RuntimeError as exc:
        assert "broken normalize" in str(exc)
    else:
        raise AssertionError("expected canonicalize failure to propagate")


def test_canonicalize_pipeline_spec_rejects_unknown_general_step():
    with pytest.raises(PipelineSpecValidationError, match="not registered"):
        canonicalize_pipeline_spec(
            PipelineSpec(
                cv_mode=AppMode.GENERAL,
                steps=[StepSpec(id="missing", type="missing_step_type", params={})],
            )
        )


def test_step_descriptors_surface_registry_failures(monkeypatch):
    import screen_selector.cv.methods.core.registry as methods_registry

    def broken_get_pipeline_methods(*, cv_mode=AppMode.GENERAL):
        raise RuntimeError("broken pipeline descriptor registry")

    monkeypatch.setattr(methods_registry, "get_pipeline_methods", broken_get_pipeline_methods)

    try:
        get_step_descriptors_from_registry()
    except RuntimeError as exc:
        assert "broken pipeline descriptor registry" in str(exc)
    else:
        raise AssertionError("expected descriptor failure to propagate")


def test_preprocess_methods_are_pipeline_image_to_image_nodes():
    from screen_selector.cv.methods.core.registry import get_method_by_step_type

    expected = {
        "preprocess_grayscale",
        "preprocess_brightness_contrast",
        "preprocess_gamma",
        "preprocess_gaussian_blur",
        "preprocess_median_blur",
        "preprocess_clahe",
        "preprocess_resize",
        "preprocess_crop_pad",
        "preprocess_rotate",
        "preprocess_deskew",
    }
    geometry_changing = {
        "preprocess_resize",
        "preprocess_crop_pad",
        "preprocess_rotate",
        "preprocess_deskew",
    }
    defs = get_step_definitions_from_registry()
    descriptors = get_step_descriptors_from_registry()

    assert expected.issubset(defs)
    assert expected.issubset(descriptors)

    for step_type in expected:
        method = get_method_by_step_type(step_type)
        assert method is not None
        assert method.category == "preprocess"
        descriptor = method.get_descriptor()
        assert descriptor.family == CVNodeFamily.IMAGE_TO_IMAGE
        assert descriptor.supports_pipeline is True
        assert descriptor.supports_ui is False
        assert descriptor.changes_geometry is (step_type in geometry_changing)
        assert defs[step_type].changes_geometry is (step_type in geometry_changing)
        assert descriptor.input_kinds() == (CVDataKind.IMAGE.value,)
        assert CVDataKind.IMAGE.value in descriptor.output_kinds()
        assert CVDataKind.MASK.value not in descriptor.output_kinds()


def test_industrial_registry_includes_compatible_image_methods_and_excludes_ui_parser():
    from screen_selector.cv.methods.core.registry import get_pipeline_methods

    industrial_types = {
        method.step_type
        for method in get_pipeline_methods(cv_mode=AppMode.INDUSTRIAL)
    }

    assert {
        "roi_extract",
        "threshold_mask",
        "find_contours",
        "measure_contour",
        "check_tolerance",
        "emit_result",
    }.issubset(industrial_types)
    assert "preprocess_clahe" in industrial_types
    assert "apply_mask_to_image" in industrial_types
    assert "mobile_sam" in industrial_types
    assert "yolo_seg" in industrial_types
    assert "text_ocr" in industrial_types
    assert "omniparser" not in industrial_types


def test_ground_robotics_projects_shared_methods_without_becoming_selectable():
    from screen_selector.cv.methods.core.registry import get_pipeline_methods

    robotics_types = {
        method.step_type
        for method in get_pipeline_methods(cv_mode=AppMode.GROUND_ROBOTICS)
    }

    assert {
        "preprocess_grayscale",
        "preprocess_clahe",
        "preprocess_resize",
        "apply_mask_to_image",
        "morph",
        "extract_contours",
    }.issubset(robotics_types)
    assert "text_ocr" in robotics_types
    assert "yolo_seg" in robotics_types
    from screen_selector.program_mode import program_mode_profile
    assert not program_mode_profile("ground_robotics").selectable
    assert "threshold_mask" not in robotics_types
    assert "detect_objects" not in robotics_types
    assert "export_geojson" not in robotics_types


def test_uav_registry_hides_dev_export_steps_by_default(monkeypatch):
    from screen_selector.cv.methods.core.registry import get_pipeline_methods
    from screen_selector.cv.uav.steps import UAV_TERMINAL_EXPORT_STEP_TYPES

    monkeypatch.delenv("SCREPH_UAV_ENABLE_DEV_EXPORT_STEPS", raising=False)

    uav_defs = get_step_definitions_from_registry(cv_mode=AppMode.UAV)
    uav_types = {
        method.step_type
        for method in get_pipeline_methods(cv_mode=AppMode.UAV)
    }

    assert {
        "detect_objects",
        "track_objects",
        "map_to_markup",
        "project_to_ground",
        "emit_result",
    }.issubset(uav_types)
    for step_type in UAV_TERMINAL_EXPORT_STEP_TYPES:
        assert step_type not in uav_defs
        assert step_type not in uav_types
        assert get_method_by_step_type(step_type, cv_mode=AppMode.UAV) is None


def test_uav_dev_export_steps_require_explicit_env_flag(monkeypatch):
    from screen_selector.cv.uav.steps import UAV_TERMINAL_EXPORT_STEP_TYPES

    monkeypatch.setenv("SCREPH_UAV_ENABLE_DEV_EXPORT_STEPS", "1")

    uav_defs = get_step_definitions_from_registry(cv_mode=AppMode.UAV)

    for step_type in UAV_TERMINAL_EXPORT_STEP_TYPES:
        assert step_type in uav_defs
        assert get_method_by_step_type(step_type, cv_mode=AppMode.UAV) is not None


def test_industrial_pipeline_import_uses_industrial_graph_descriptors():
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            cv_mode=AppMode.INDUSTRIAL,
            steps=[StepSpec(id="threshold", type="threshold_mask", params={})],
        )
    )

    node = next(item for item in graph.nodes if item.id == "threshold")
    catalog = get_graph_node_catalog(AppMode.INDUSTRIAL)

    assert graph.cv_mode is AppMode.INDUSTRIAL
    assert "cv_mode" not in graph.metadata
    assert node.params["method"] == "otsu"
    assert {port.key for port in node.inputs} == {"image"}
    assert {"mask", "preview"}.issubset({port.key for port in node.outputs})
    assert "threshold_mask" in catalog
    assert "mobile_sam" in catalog


def test_industrial_pipeline_rejects_general_only_step_during_normalization():
    with pytest.raises(PipelineSpecValidationError, match="not registered"):
        canonicalize_pipeline_spec(
            PipelineSpec(
                cv_mode=AppMode.INDUSTRIAL,
                steps=[
                    StepSpec(
                        id="ocr",
                        type="omniparser",
                        params={},
                    )
                ],
            )
        )

    assert get_method_by_step_type(
        "omniparser",
        cv_mode=AppMode.INDUSTRIAL,
    ) is None


def test_pipeline_compatibility_uses_spec_cv_mode_for_step_descriptors():
    industrial_spec = PipelineSpec(
        cv_mode=AppMode.INDUSTRIAL,
        steps=[StepSpec(id="threshold", type="threshold_mask", params={})],
    )
    general_spec = PipelineSpec(
        cv_mode=AppMode.GENERAL,
        steps=[StepSpec(id="threshold", type="threshold_mask", params={})],
    )

    industrial_report = analyze_pipeline_spec(industrial_spec)["threshold"]
    general_report = analyze_pipeline_spec(general_spec)["threshold"]

    assert industrial_report.compatible is True
    assert "mask" in industrial_report.outputs
    assert general_report.compatible is True
    assert "mask" in general_report.outputs


def test_pipeline_insertion_candidates_are_mode_scoped():
    candidates = get_insertion_candidate_reports(
        PipelineSpec(cv_mode=AppMode.INDUSTRIAL),
        0,
    )

    assert "threshold_mask" in candidates
    assert "emit_result" in candidates
    assert "text_ocr" in candidates
    assert "yolo_seg" in candidates
    assert "omniparser" not in candidates


def test_pipeline_compatible_methods_are_mode_scoped():
    industrial = {
        method.step_type
        for method in get_pipeline_compatible_methods(
            "threshold_mask",
            cv_mode=AppMode.INDUSTRIAL,
        )
    }
    general = {
        method.step_type
        for method in get_pipeline_compatible_methods(
            "threshold_mask",
            cv_mode=AppMode.GENERAL,
        )
    }

    assert "find_contours" in industrial
    assert "text_ocr" in industrial
    assert "text_ocr" in general
    assert "find_contours" in general


def test_common_pipeline_canonicalizer_does_not_own_industrial_spatial_precondition():
    without_context = canonicalize_pipeline_spec(
        PipelineSpec(
            cv_mode=AppMode.INDUSTRIAL,
            steps=[
                StepSpec(
                    id="measure",
                    type="measure_contour",
                    params={"units": "mm", "selection_policy": "largest"},
                )
            ],
        )
    )
    with_legacy_metadata = canonicalize_pipeline_spec(
        PipelineSpec(
            cv_mode=AppMode.INDUSTRIAL,
            metadata={"industrial": {"spatial": {"mm_per_pixel": 0.25}}},
            steps=[
                StepSpec(
                    id="measure",
                    type="measure_contour",
                    params={"units": "mm", "selection_policy": "largest"},
                )
            ],
        )
    )

    assert without_context.steps[0].params["units"] == "mm"
    assert without_context.steps[0].params == with_legacy_metadata.steps[0].params


def test_preprocess_param_ui_metadata_is_exposed_to_graph_settings_schema():
    defs = get_step_definitions_from_registry()

    gamma = {param.name: param for param in defs["preprocess_gamma"].params}
    assert gamma["gamma"].decimals == 2
    assert gamma["gamma"].suffix == "x"
    assert "OpenCV exponent" in gamma["gamma"].help

    gaussian = {param.name: param for param in defs["preprocess_gaussian_blur"].params}
    assert gaussian["kernel"].value_rule == "odd_int"
    assert gaussian["kernel"].suffix == " px"
    assert gaussian["sigma"].decimals == 1
    assert gaussian["sigma"].special_value_text == "Auto"

    median = {param.name: param for param in defs["preprocess_median_blur"].params}
    assert median["kernel"].value_rule == "odd_int"

    clahe = {param.name: param for param in defs["preprocess_clahe"].params}
    assert clahe["clip_limit"].decimals == 1
    assert clahe["tile_grid"].suffix == " tiles"

    resize = {param.name: param for param in defs["preprocess_resize"].params}
    assert resize["scale"].decimals == 2
    assert resize["scale"].suffix == "x"
    assert resize["width"].special_value_text == "Auto"

    crop_pad = {param.name: param for param in defs["preprocess_crop_pad"].params}
    assert crop_pad["left"].min_value == -4096
    assert crop_pad["left"].suffix == " px"

    rotate = {param.name: param for param in defs["preprocess_rotate"].params}
    assert rotate["angle"].decimals == 1
    assert rotate["angle"].suffix == " deg"

    deskew = {param.name: param for param in defs["preprocess_deskew"].params}
    assert deskew["algorithm"].default == "projection_profile"
    assert deskew["max_angle"].decimals == 1
    assert deskew["max_angle"].suffix == " deg"
    assert deskew["min_confidence"].decimals == 2
    assert deskew["min_angle_to_apply"].suffix == " deg"
    assert deskew["border_mode"].default == "constant"
    assert deskew["border_value"].default == 255


def test_gui_feature_methods_are_registered_with_typed_descriptors():
    expected = {
        "template_match",
        "point_region_grow",
        "shape_analyze",
        "line_rect_layout",
        "feature_match",
        "before_after_diff",
        "align_to_reference",
        "target_track_klt",
        "ui_layout_parser_local",
        "visual_reid",
    }
    defs = get_step_definitions_from_registry()
    descriptors = get_step_descriptors_from_registry()

    assert expected.issubset(defs)
    assert expected.issubset(descriptors)

    assert descriptors["template_match"].family == CVNodeFamily.IMAGE_TO_DETECTIONS
    assert descriptors["before_after_diff"].family == CVNodeFamily.IMAGE_TO_DETECTIONS
    assert descriptors["shape_analyze"].family == CVNodeFamily.IMAGE_TO_ELEMENTS
    assert descriptors["ui_layout_parser_local"].family == CVNodeFamily.IMAGE_TO_ELEMENTS
    assert descriptors["align_to_reference"].family == CVNodeFamily.IMAGE_TO_IMAGE
    assert defs["align_to_reference"].changes_geometry is True

    point_method = get_method_by_step_type("point_region_grow")
    assert point_method is not None
    point_descriptor = point_method.get_descriptor()
    assert point_descriptor.supports_point_prompt is True
    assert CVDataKind.ELEMENTS.value in point_descriptor.output_kinds()
