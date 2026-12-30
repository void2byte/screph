"""Pure discovery over descriptors supplied by the active operation catalog.

Task words are search hints, not registrations, presets or readiness claims.
This module never imports method implementations or inspects installed runtimes.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterable


# Search-only vocabulary for existing operation IDs; it never adds candidates.
_TASK_ALIASES: dict[str, tuple[str, ...]] = {
    "python_code": ("питон", "скрипт python"),
    "graph_repeat": ("повторить", "повтор", "цикл", "repeat"),
    "roi_map": ("по каждому объекту", "для каждого объекта", "for each object"),
    "extract_contours": ("выделить контуры", "контуры по маске", "extract contours"),
    "find_contours": ("выделить контуры", "найти контуры"),
    "contours_detect": ("выделить контуры", "найти контуры"),
    "before_after_diff": ("сравнить снимки", "сравнить изображения", "разница кадров"),
    "collect_detections": ("объединить детекции", "собрать объекты", "merge detections"),
    "place_roi_masks": ("разместить маски", "вернуть маски объектов"),
    "canny": ("найти границы", "выделить контуры", "edge detection"),
    "adaptive_threshold": ("отделить фон", "бинаризация", "неравномерное освещение", "binarize"),
    "text_ocr": ("прочитать текст", "распознать текст", "извлечь текст", "read text", "recognize text"),
    "template_match": ("найти кнопку", "найти иконку", "поиск по образцу", "найти шаблон", "find icon", "find button"),
    "point_region_grow": ("выделить по точке", "волшебная палочка", "заливка области", "magic wand", "region growing"),
    "yolo_seg": ("найти объекты", "распознать объекты", "object detection"),
    "mobile_sam": ("маска по точке", "выделить объект", "point segmentation"),
    "omniparser": ("найти элементы интерфейса", "распознать интерфейс", "ui elements"),
    "shape_analyze": ("анализ формы", "найти фигуры", "геометрия объекта", "shape analysis"),
    "preprocess_grayscale": ("черно белое", "оттенки серого", "grayscale"),
    "preprocess_brightness_contrast": ("исправить яркость", "повысить контраст", "adjust brightness"),
    "preprocess_gamma": ("осветлить тени", "гамма коррекция", "gamma correction"),
    "preprocess_clahe": ("повысить локальный контраст", "улучшить контраст текста", "local contrast"),
    "preprocess_gaussian_blur": ("убрать шум", "подавить шум", "размыть изображение", "remove noise"),
    "preprocess_median_blur": ("убрать шум", "убрать точки", "соль перец", "remove speckles"),
    "preprocess_resize": ("увеличить изображение", "уменьшить изображение", "изменить размер", "resize image"),
    "preprocess_crop_pad": ("обрезать изображение", "добавить поля", "crop image"),
    "preprocess_rotate": ("повернуть изображение", "rotate image"),
    "preprocess_deskew": ("выровнять текст", "исправить наклон", "straighten text"),
}
_FILTER_NAMES = frozenset({"type", "category", "in", "out"})
NO_MATCH = 999


def normalize_search_text(value: object) -> str:
    """Normalize user text without rewriting persisted operation identifiers."""
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().replace("ё", "е").split())


def descriptor_category_label(descriptor: object) -> str:
    return str(
        getattr(descriptor, "category_label", "")
        or str(getattr(descriptor, "category", "") or "general").replace("_", " ").title()
    )


def descriptor_badge(descriptor: object) -> str:
    return str(getattr(descriptor, "badge", "") or "")


def operation_aliases(node_type: str, descriptor: object) -> tuple[str, ...]:
    """Keep catalog aliases and supplement them with task-oriented vocabulary."""
    declared = tuple(getattr(descriptor, "search_aliases", ()) or ())
    task_words = _TASK_ALIASES.get(str(node_type or "").strip(), ())
    if node_type.startswith("if_"):
        task_words = (*task_words, "ветвление", "выбор по условию", "branch")
    return tuple(dict.fromkeys(str(value).strip() for value in (*declared, *task_words) if value))


def _port_kind(port: object) -> str:
    kind = getattr(port, "kind", "")
    return normalize_search_text(getattr(kind, "value", kind))


def operation_keywords(node_type: str, descriptor: object) -> list[str]:
    chunks = [
        node_type,
        getattr(descriptor, "title", ""),
        getattr(descriptor, "category", ""),
        descriptor_category_label(descriptor),
        descriptor_badge(descriptor),
        getattr(descriptor, "runtime_note", ""),
        *operation_aliases(node_type, descriptor),
    ]
    discovery = getattr(descriptor, "discovery", None)
    if discovery is not None:
        chunks.extend(
            getattr(discovery, field, "")
            for field in ("purpose", "result", "limitation")
        )
    for direction in ("inputs", "outputs"):
        for port in tuple(getattr(descriptor, direction, ()) or ()):
            chunks.extend((
                _port_kind(port),
                getattr(port, "key", ""),
                getattr(port, "label", ""),
                getattr(port, "description", ""),
            ))
    return [text for value in chunks if (text := normalize_search_text(value))]


def _parse_query(query: str) -> tuple[list[str], list[tuple[str, str]], bool]:
    """AND all filters/words; accept both ``out:mask`` and ``out: mask``.

    Unknown prefixes stay literal search terms. An empty recognized filter
    matches nothing instead of silently dropping the user's constraint.
    """
    tokens = normalize_search_text(query).split()
    words: list[str] = []
    filters: list[tuple[str, str]] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        key, colon, value = token.partition(":")
        if colon and key in _FILTER_NAMES:
            if not value and index + 1 < len(tokens):
                following = tokens[index + 1]
                next_key, next_colon, _ = following.partition(":")
                if not (next_colon and next_key in _FILTER_NAMES):
                    index += 1
                    value = following
            if not value:
                return words, filters, False
            filters.append((key, value))
        else:
            words.append(token)
        index += 1
    return words, filters, True


def operation_match_score(query: str, node_type: str, descriptor: object) -> tuple[int, str]:
    """Rank lexical matches; kind filters use declared ports, never badges.

    A matching optional port may not produce data on every run. Matching a
    kind is not proof that an edge, configuration or runtime is executable.
    """
    if not normalize_search_text(query):
        return 100, ""
    words, filters, valid = _parse_query(query)
    if not valid:
        return NO_MATCH, ""
    normalized_type = normalize_search_text(node_type)
    title = normalize_search_text(getattr(descriptor, "title", ""))
    category = normalize_search_text(getattr(descriptor, "category", ""))
    category_label = normalize_search_text(descriptor_category_label(descriptor))
    # Allocate the most constrained filters first. Each occurrence needs a distinct port.
    remaining = {
        key: list(getattr(descriptor, direction, ()) or ())
        for key, direction in (("in", "inputs"), ("out", "outputs"))
    }
    for key, value in sorted(filters, key=lambda pair: not pair[1].endswith("+")):
        if key == "type":
            matched = value in normalized_type
        elif key == "category":
            matched = value in category or value in category_label
        else:
            multiple = key == "in" and value.endswith("+")
            kind = value[:-1] if multiple else value
            ports = remaining[key]
            index = next((i for i, port in enumerate(ports) if _port_kind(port) == kind
                          and (not multiple or getattr(port, "multi_input", False))), None)
            matched = index is not None
            if matched:
                ports.pop(index)
        if not matched:
            return NO_MATCH, ""
    if not words:
        type_values = [value for key, value in filters if key == "type"]
        if type_values:
            return (0 if all(value == normalized_type for value in type_values) else 3), "step type"
        return 100, "port/category filter"

    keywords = operation_keywords(node_type, descriptor)
    if not all(any(word in keyword for keyword in keywords) for word in words):
        return NO_MATCH, ""
    text = " ".join(words)
    aliases = [normalize_search_text(value) for value in operation_aliases(node_type, descriptor)]
    if text == normalized_type:
        return -1, "step type"
    if text == title:
        return 0, "title"
    if title.startswith(text):
        return 1, "title prefix"
    if text in aliases:
        return 2, "alias"
    if any(alias.startswith(text) for alias in aliases):
        return 3, "alias prefix"
    if text in title:
        return 4, "title contains"
    if any(text in alias for alias in aliases):
        return 5, "alias contains"
    if text in {category, category_label}:
        return 6, "category"
    if text in normalized_type:
        return 8, "step type"
    return 10, "keywords"


def matches_collection(
    node_type: str,
    collection: str,
    *,
    favorites: Iterable[str] = (),
    recent: Iterable[str] = (),
    preferred: Iterable[str] = (),
) -> bool:
    """Filter existing candidates only; do not grant availability or readiness."""
    if not collection:
        return True
    groups = {"favorites": favorites, "recent": recent, "preferred": preferred}
    return node_type in groups.get(collection, ())
