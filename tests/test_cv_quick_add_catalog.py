from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_catalog
from screen_selector.cv.pipeline.method_graph_ui.quick_add_dialog import _quick_add_match_score
from screen_selector.cv.pipeline.method_graph_ui.quick_add_dialog import _DISCOVERY_TRANSLATION_SOURCES
from screen_selector.cv.methods.core.registry import get_method_descriptor_by_step_type
from screen_selector.cv.methods.core.operation_discovery import _DISCOVERY


def test_preprocess_nodes_have_quick_add_metadata():
    catalog = get_graph_node_catalog()

    expected = {
        "preprocess_grayscale": ("Preprocess", "image -> image", "gray"),
        "preprocess_brightness_contrast": ("Preprocess", "image -> image", "brightness"),
        "preprocess_gamma": ("Preprocess", "image -> image", "gamma"),
        "preprocess_gaussian_blur": ("Preprocess", "image -> image", "gaussian"),
        "preprocess_median_blur": ("Preprocess", "image -> image", "speckle"),
        "preprocess_clahe": ("Preprocess", "image -> image", "local contrast"),
        "preprocess_resize": ("Preprocess", "image -> image", "resize"),
        "preprocess_crop_pad": ("Preprocess", "image -> image", "crop"),
        "preprocess_rotate": ("Preprocess", "image -> image", "rotate"),
        "preprocess_deskew": ("Preprocess", "image -> image", "deskew"),
    }

    for node_type, (category_label, badge, alias) in expected.items():
        descriptor = catalog[node_type]
        assert descriptor.category == "preprocess"
        assert descriptor.category_label == category_label
        assert descriptor.badge == badge
        assert alias in descriptor.search_aliases
        assert descriptor.quick_add_rank < 1000


def test_quick_add_alias_search_scores_preprocess_nodes():
    catalog = get_graph_node_catalog()

    assert _quick_add_match_score("local contrast", "preprocess_clahe", catalog["preprocess_clahe"])[0] < 999
    assert _quick_add_match_score("speckle", "preprocess_median_blur", catalog["preprocess_median_blur"])[0] < 999
    assert _quick_add_match_score("gray", "preprocess_grayscale", catalog["preprocess_grayscale"])[0] < 999
    assert _quick_add_match_score("upscale", "preprocess_resize", catalog["preprocess_resize"])[0] < 999
    assert _quick_add_match_score("padding", "preprocess_crop_pad", catalog["preprocess_crop_pad"])[0] < 999
    assert _quick_add_match_score("angle", "preprocess_rotate", catalog["preprocess_rotate"])[0] < 999
    assert _quick_add_match_score("deskew", "preprocess_deskew", catalog["preprocess_deskew"])[0] < 999
    assert _quick_add_match_score("type:preprocess_gamma", "preprocess_gamma", catalog["preprocess_gamma"])[0] == 0


def test_quick_add_search_rejects_unrelated_preprocess_aliases():
    catalog = get_graph_node_catalog()

    assert _quick_add_match_score("speckle", "preprocess_gamma", catalog["preprocess_gamma"])[0] == 999
    assert (
        _quick_add_match_score("local contrast", "preprocess_median_blur", catalog["preprocess_median_blur"])[0]
        == 999
    )
    assert _quick_add_match_score("upscale", "preprocess_rotate", catalog["preprocess_rotate"])[0] == 999
    assert _quick_add_match_score("deskew", "preprocess_rotate", catalog["preprocess_rotate"])[0] == 999


def test_task_search_is_projected_from_operation_descriptors():
    catalog = get_graph_node_catalog()
    cases = (
        ("VLM request", "ai_request"),
        ("модель общего назначения", "ai_request"),
        ("описать изображение", "ai_request"),
        ("что изменилось", "before_after_diff"),
        ("посчитать объекты", "connected_components"),
        ("найти иконку", "template_match"),
        ("прочитать текст", "text_ocr"),
        ("очистить маску", "morph"),
    )
    for query, step_type in cases:
        method = get_method_descriptor_by_step_type(step_type)
        graph = catalog[step_type]
        assert graph.discovery == method.discovery
        assert graph.discovery.purpose
        assert graph.discovery.result
        assert graph.discovery.limitation
        assert _quick_add_match_score(query, step_type, graph)[0] < 999

    assert _quick_add_match_score("template_match", "template_match", catalog["template_match"])[0] == -1
    assert _quick_add_match_score("type:template_match", "template_match", catalog["template_match"])[0] == 0
    assert _quick_add_match_score("что изменилось", "template_match", catalog["template_match"])[0] == 999
    assert _quick_add_match_score("", "template_match", catalog["template_match"])[0] == 100


def test_operation_discovery_sources_have_static_translation_anchors():
    sources = {
        text for item in _DISCOVERY.values()
        for text in (item.purpose, item.result, item.limitation) if text
    }
    assert sources == set(_DISCOVERY_TRANSLATION_SOURCES)


def test_temporal_catalog_exposes_typed_stream_nodes_with_state_badges():
    catalog = get_graph_node_catalog()

    assert catalog["source_frame_stream"].outputs[0].kind == "frame_stream"
    assert catalog["temporal_window"].outputs[0].kind == "frame_window"
    assert catalog["temporal_tracker"].outputs[0].kind == "track_series"
    assert catalog["temporal_track_association"].inputs[0].kind == "observation_series"
    assert catalog["temporal_event_builder"].outputs[0].kind == "event_series"
    assert all(
        catalog[node_type].category == "temporal"
        and catalog[node_type].runtime_note
        for node_type in (
            "source_frame_stream", "temporal_window", "temporal_motion_detector",
            "temporal_tracker", "temporal_stabilizer", "temporal_track_association",
            "temporal_event_builder", "temporal_reduce",
        )
    )
    assert {key for key, entry in catalog.items() if entry.category == "temporal" and entry.runtime_supported} == {
        "source_frame_stream", "temporal_motion_detector", "temporal_stabilizer", "temporal_tracker",
    }
