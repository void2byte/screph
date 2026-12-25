"""Pure discovery contracts; no Qt, method registration or model loading."""
from __future__ import annotations

import importlib.util
from enum import Enum
from pathlib import Path
from types import SimpleNamespace

import pytest


_SOURCE = Path(__file__).resolve().parents[1] / "screen_selector/cv/pipeline/method_graph_ui/operation_search.py"
_SPEC = importlib.util.spec_from_file_location("cv_operation_search_under_test", _SOURCE)
assert _SPEC is not None and _SPEC.loader is not None
search = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(search)


def port(kind="image", *, key="input", label="Input", description="", optional=False):
    return SimpleNamespace(kind=kind, key=key, label=label, description=description, optional=optional)


def descriptor(**overrides):
    values = dict(
        title="Canny", category="edges", category_label="Edges",
        search_aliases=(), badge="image -> mask", runtime_note="",
        inputs=(port(),), outputs=(port("mask", key="mask"),),
    )
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(("query", "score"), [
    ("canny", -1), (" CANNY ", -1), ("Ｃａｎｎｙ", -1),
    ("type:canny", 0), ("type: canny", 0),
])
def test_exact_operation_id(query, score):
    assert search.operation_match_score(query, "canny", descriptor())[0] == score


@pytest.mark.parametrize(("query", "node_type", "title"), [
    ("найти кнопку", "template_match", "Template Match"),
    ("find icon", "template_match", "Template Match"),
    ("прочитать текст", "text_ocr", "Text / OCR"),
    ("recognize text", "text_ocr", "Text / OCR"),
    ("найти объекты", "yolo_seg", "YOLO"),
    ("маска по точке", "mobile_sam", "MobileSAM"),
    ("найти элементы интерфейса", "omniparser", "OmniParser"),
    ("волшебная палочка", "point_region_grow", "Point Region Grow"),
    ("убрать шум", "preprocess_gaussian_blur", "Gaussian Blur"),
    ("убрать шум", "preprocess_median_blur", "Median Blur"),
    ("чёрно белое", "preprocess_grayscale", "Grayscale"),
    ("исправить наклон", "preprocess_deskew", "Deskew"),
])
def test_task_words_do_not_require_technical_names(query, node_type, title):
    assert search.operation_match_score(query, node_type, descriptor(title=title))[0] < search.NO_MATCH


def test_task_aliases_do_not_leak_to_other_operations():
    assert search.operation_match_score("найти кнопку", "canny", descriptor())[0] == search.NO_MATCH


def test_declared_aliases_remain_searchable():
    item = descriptor(title="Other", search_aliases=("domain-specific helper",))
    assert search.operation_match_score("domain-specific helper", "custom_op", item) == (2, "alias")


@pytest.mark.parametrize("query", [
    "in:image out:mask", "out:mask in:image", "out: mask in: image",
    "type:canny in:image out:mask", "canny out:mask category:edges",
    "category:edges out:mask найти границы", "IN:IMAGE OUT:MASK",
])
def test_combined_filters(query):
    assert search.operation_match_score(query, "canny", descriptor())[0] < search.NO_MATCH


@pytest.mark.parametrize("query", [
    "out:text", "in:mask", "out:mas", "type:unknown", "category:color",
    "canny out:text", "out:mask out:text", "out:", "out: in:image",
    "type:", "in:", "category:", "no-such-prefix:mask", "canny nonexistentword",
])
def test_filters_and_words_are_not_silently_dropped(query):
    assert search.operation_match_score(query, "canny", descriptor())[0] == search.NO_MATCH


def test_declared_kinds_not_labels_badges_or_runtime_notes():
    item = descriptor(
        badge="image -> text", runtime_note="May need a text runtime",
        outputs=(port("mask", key="text", label="text", description="text"),),
    )
    assert search.operation_match_score("out:text", "canny", item)[0] == search.NO_MATCH
    assert search.operation_match_score("out:mask", "canny", item)[0] < search.NO_MATCH


def test_optional_and_enum_ports_are_discoverable_not_promised():
    class Kind(Enum):
        MASK = "mask"
    item = descriptor(outputs=(port(Kind.MASK, optional=True),), runtime_supported=False)
    assert search.operation_match_score("out:mask", "canny", item)[0] < search.NO_MATCH
    assert item.runtime_supported is False
    assert item.outputs[0].optional is True


def test_multiple_output_filters_require_all_kinds():
    item = descriptor(outputs=(port("mask"), port("contours", optional=True)))
    assert search.operation_match_score("out:mask out:contours", "canny", item)[0] < search.NO_MATCH


def test_free_text_includes_port_labels_and_descriptions():
    item = descriptor(inputs=(port(label="Исходное изображение", description="Обрезанный кадр"),))
    assert search.operation_match_score("исходное кадр", "canny", item)[0] < search.NO_MATCH


def test_empty_query_preserves_existing_default_ranking():
    assert search.operation_match_score(" \t\n", "canny", descriptor()) == (100, "")


def test_search_does_not_mutate_metadata():
    item = descriptor(search_aliases=("special",))
    before = vars(item).copy()
    search.operation_match_score("out:mask найти границы", "canny", item)
    assert vars(item) == before


@pytest.mark.parametrize(("collection", "expected"), [
    ("", True), ("favorites", True), ("recent", False), ("preferred", True), ("unknown", False),
])
def test_collection_filters_use_host_lists(collection, expected):
    assert search.matches_collection(
        "canny", collection, favorites={"canny"}, recent={"text_ocr": 0}, preferred=("canny",),
    ) is expected


def test_empty_collection_does_not_invent_recommendations():
    assert not search.matches_collection("canny", "preferred")


def test_catalog_only_minimal_descriptor_still_works():
    assert search.operation_match_score("type:custom", "custom", SimpleNamespace())[0] == 0
    assert search.operation_match_score("out:mask", "custom", SimpleNamespace())[0] == search.NO_MATCH
