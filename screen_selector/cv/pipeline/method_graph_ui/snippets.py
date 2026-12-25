from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict

from .catalog import build_graph_node
from .clipboard import MethodFlowClipboardPackage
from .comment_frames import CommentFrameSpec
from .models import GraphEdgeSpec, GraphNodeSpec, new_graph_edge


@dataclass(frozen=True)
class MethodFlowSnippet:
    snippet_id: str
    title: str
    category: str = "general"
    description: str = ""
    keywords: tuple[str, ...] = ()
    export_policy: str = ""
    output_kind: str = ""


def _package_anchor(
    nodes: list[GraphNodeSpec],
    frames: list[CommentFrameSpec],
) -> tuple[float, float]:
    positions = [
        (float(node.position[0]), float(node.position[1]))
        for node in (nodes or [])
    ]
    positions.extend(
        (float(frame.position[0]), float(frame.position[1]))
        for frame in (frames or [])
    )
    if not positions:
        return 0.0, 0.0
    return (
        min(position[0] for position in positions),
        min(position[1] for position in positions),
    )


def _make_package(
    nodes: list[GraphNodeSpec],
    edges: list[GraphEdgeSpec],
    *,
    frames: list[CommentFrameSpec] | None = None,
) -> MethodFlowClipboardPackage:
    normalized_frames = list(frames or [])
    return MethodFlowClipboardPackage(
        nodes=list(nodes or []),
        edges=list(edges or []),
        frames=normalized_frames,
        anchor=_package_anchor(nodes, normalized_frames),
    )


def _make_frame(
    frame_id: str,
    *,
    title: str,
    comment: str,
    position: tuple[float, float],
    size: tuple[float, float],
    color: str,
) -> CommentFrameSpec:
    return CommentFrameSpec(
        id=str(frame_id or "").strip(),
        title=str(title or "Group"),
        comment=str(comment or ""),
        position=(float(position[0]), float(position[1])),
        size=(float(size[0]), float(size[1])),
        color=str(color or "#4f6fd7"),
        metadata={},
    )


def _snippet_preprocess_canny_contours() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0.0, 72.0))
    canny = build_graph_node("canny", position=(260.0, 72.0))
    result = build_graph_node("result_output", position=(520.0, 72.0))
    edges = [
        new_graph_edge(source.id, "image", canny.id, "image"),
        new_graph_edge(canny.id, "contours", result.id, "contours"),
    ]
    frame = _make_frame(
        "frame_preprocess_canny_contours",
        title="Preprocess / Contours",
        comment="Starter chain: input image -> Canny -> contours result.",
        position=(-28.0, 28.0),
        size=(790.0, 170.0),
        color="#4671d5",
    )
    return _make_package([source, canny, result], edges, frames=[frame])


def _snippet_preprocess_ocr_cleanup() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0.0, 72.0))
    grayscale = build_graph_node(
        "preprocess_grayscale",
        position=(250.0, 72.0),
        params={"keep_channels": True},
    )
    clahe = build_graph_node(
        "preprocess_clahe",
        position=(500.0, 72.0),
        params={"color_mode": "gray", "clip_limit": 2.0, "tile_grid": 8},
    )
    gamma = build_graph_node(
        "preprocess_gamma",
        position=(750.0, 72.0),
        params={"gamma": 1.0},
    )
    ocr = build_graph_node("text_ocr", position=(1000.0, 72.0))
    result = build_graph_node("result_output", position=(1250.0, 72.0))
    edges = [
        new_graph_edge(source.id, "image", grayscale.id, "image"),
        new_graph_edge(grayscale.id, "image", clahe.id, "image"),
        new_graph_edge(clahe.id, "image", gamma.id, "image"),
        new_graph_edge(gamma.id, "image", ocr.id, "image"),
        new_graph_edge(ocr.id, "text", result.id, "text"),
        new_graph_edge(ocr.id, "preview", result.id, "preview"),
    ]
    frame = _make_frame(
        "frame_preprocess_ocr_cleanup",
        title="OCR Cleanup",
        comment="Grayscale, local contrast, and gamma before OCR text output.",
        position=(-28.0, 28.0),
        size=(1530.0, 170.0),
        color="#5b8f46",
    )
    return _make_package([source, grayscale, clahe, gamma, ocr, result], edges, frames=[frame])


def _snippet_preprocess_ocr_upscale_cleanup() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0.0, 72.0))
    resize = build_graph_node(
        "preprocess_resize",
        position=(250.0, 72.0),
        params={"mode": "scale", "scale": 2.0, "interpolation": "area_or_cubic"},
    )
    grayscale = build_graph_node(
        "preprocess_grayscale",
        position=(500.0, 72.0),
        params={"keep_channels": True},
    )
    clahe = build_graph_node(
        "preprocess_clahe",
        position=(750.0, 72.0),
        params={"color_mode": "gray", "clip_limit": 2.0, "tile_grid": 8},
    )
    gamma = build_graph_node(
        "preprocess_gamma",
        position=(1000.0, 72.0),
        params={"gamma": 1.0},
    )
    ocr = build_graph_node("text_ocr", position=(1250.0, 72.0))
    result = build_graph_node("result_output", position=(1500.0, 72.0))
    edges = [
        new_graph_edge(source.id, "image", resize.id, "image"),
        new_graph_edge(resize.id, "image", grayscale.id, "image"),
        new_graph_edge(grayscale.id, "image", clahe.id, "image"),
        new_graph_edge(clahe.id, "image", gamma.id, "image"),
        new_graph_edge(gamma.id, "image", ocr.id, "image"),
        new_graph_edge(ocr.id, "text", result.id, "text"),
        new_graph_edge(ocr.id, "preview", result.id, "preview"),
    ]
    frame = _make_frame(
        "frame_preprocess_ocr_upscale_cleanup",
        title="OCR Small Text Upscale",
        comment="Resize small text 2x, then grayscale, local contrast, and gamma before OCR.",
        position=(-28.0, 28.0),
        size=(1780.0, 170.0),
        color="#6c8f46",
    )
    return _make_package([source, resize, grayscale, clahe, gamma, ocr, result], edges, frames=[frame])


def _snippet_preprocess_stable_contours() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0.0, 72.0))
    grayscale = build_graph_node(
        "preprocess_grayscale",
        position=(250.0, 72.0),
        params={"keep_channels": True},
    )
    blur = build_graph_node(
        "preprocess_gaussian_blur",
        position=(500.0, 72.0),
        params={"kernel": 5, "sigma": 0.0},
    )
    canny = build_graph_node(
        "canny",
        position=(750.0, 72.0),
        params={"blur": 0},
    )
    result = build_graph_node("result_output", position=(1000.0, 72.0))
    edges = [
        new_graph_edge(source.id, "image", grayscale.id, "image"),
        new_graph_edge(grayscale.id, "image", blur.id, "image"),
        new_graph_edge(blur.id, "image", canny.id, "image"),
        new_graph_edge(canny.id, "contours", result.id, "contours"),
    ]
    frame = _make_frame(
        "frame_preprocess_stable_contours",
        title="Stable Contours",
        comment="Grayscale and Gaussian smoothing before Canny contour output.",
        position=(-28.0, 28.0),
        size=(1280.0, 170.0),
        color="#4671d5",
    )
    return _make_package([source, grayscale, blur, canny, result], edges, frames=[frame])


def _snippet_preprocess_speckle_cleanup() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0.0, 72.0))
    grayscale = build_graph_node(
        "preprocess_grayscale",
        position=(250.0, 72.0),
        params={"keep_channels": True},
    )
    median = build_graph_node(
        "preprocess_median_blur",
        position=(500.0, 72.0),
        params={"kernel": 3},
    )
    threshold = build_graph_node("adaptive_threshold", position=(750.0, 72.0))
    result = build_graph_node("result_output", position=(1000.0, 72.0))
    edges = [
        new_graph_edge(source.id, "image", grayscale.id, "image"),
        new_graph_edge(grayscale.id, "image", median.id, "image"),
        new_graph_edge(median.id, "image", threshold.id, "image"),
        new_graph_edge(threshold.id, "contours", result.id, "contours"),
    ]
    frame = _make_frame(
        "frame_preprocess_speckle_cleanup",
        title="Speckle Cleanup",
        comment="Grayscale and median denoise before adaptive threshold output.",
        position=(-28.0, 28.0),
        size=(1280.0, 170.0),
        color="#4da2a0",
    )
    return _make_package([source, grayscale, median, threshold, result], edges, frames=[frame])


def _snippet_text_ocr_result() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0.0, 72.0))
    ocr = build_graph_node("text_ocr", position=(260.0, 72.0))
    result = build_graph_node("result_output", position=(520.0, 72.0))
    edges = [
        new_graph_edge(source.id, "image", ocr.id, "image"),
        new_graph_edge(ocr.id, "text", result.id, "text"),
        new_graph_edge(ocr.id, "preview", result.id, "preview"),
    ]
    frame = _make_frame(
        "frame_text_ocr_result",
        title="OCR",
        comment="Starter OCR chain: input image -> Text/OCR -> text result.",
        position=(-28.0, 28.0),
        size=(790.0, 170.0),
        color="#5b8f46",
    )
    return _make_package([source, ocr, result], edges, frames=[frame])


def _snippet_omniparser_elements() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0.0, 72.0))
    parser = build_graph_node("omniparser", position=(260.0, 72.0))
    result = build_graph_node("result_output", position=(520.0, 72.0))
    edges = [
        new_graph_edge(source.id, "image", parser.id, "image"),
        new_graph_edge(parser.id, "elements", result.id, "elements"),
    ]
    frame = _make_frame(
        "frame_omniparser_elements",
        title="Elements Parse",
        comment="Input image -> OmniParser -> structured elements result.",
        position=(-28.0, 28.0),
        size=(790.0, 170.0),
        color="#8a6ad6",
    )
    return _make_package([source, parser, result], edges, frames=[frame])


def _snippet_yolo_detection_result() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0.0, 72.0))
    yolo = build_graph_node("yolo_seg", position=(260.0, 72.0))
    result = build_graph_node("result_output", position=(520.0, 72.0))
    edges = [
        new_graph_edge(source.id, "image", yolo.id, "image"),
        new_graph_edge(yolo.id, "detections", result.id, "detections"),
    ]
    frame = _make_frame(
        "frame_yolo_detection_result",
        title="Detection",
        comment="Input image -> YOLO segmentation -> detections result.",
        position=(-28.0, 28.0),
        size=(790.0, 170.0),
        color="#bd8a34",
    )
    return _make_package([source, yolo, result], edges, frames=[frame])


def _snippet_prompt_segmentation_merge() -> MethodFlowClipboardPackage:
    image_source = build_graph_node("source_image", position=(0.0, 36.0))
    prompt_source = build_graph_node("source_point_prompt", position=(0.0, 190.0))
    sam = build_graph_node("mobile_sam", position=(270.0, 24.0))
    fallback = build_graph_node("adaptive_threshold", position=(270.0, 198.0))
    merge = build_graph_node("merge_mask", position=(560.0, 108.0))
    result = build_graph_node("result_output", position=(830.0, 108.0))
    edges = [
        new_graph_edge(image_source.id, "image", sam.id, "image"),
        new_graph_edge(prompt_source.id, "point", sam.id, "point"),
        new_graph_edge(image_source.id, "image", fallback.id, "image"),
        new_graph_edge(sam.id, "mask", merge.id, "mask_a"),
        new_graph_edge(fallback.id, "mask", merge.id, "mask_b"),
        new_graph_edge(merge.id, "mask", result.id, "mask"),
    ]
    frame = _make_frame(
        "frame_prompt_segmentation_merge",
        title="Prompt Segmentation + Merge",
        comment=(
            "Point-prompt SAM branch with a threshold fallback branch that merges "
            "into one mask result."
        ),
        position=(-28.0, 4.0),
        size=(1110.0, 330.0),
        color="#4da2a0",
    )
    return _make_package(
        [image_source, prompt_source, sam, fallback, merge, result],
        edges,
        frames=[frame],
    )


def _snippet_mask_coverage_choice() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0, 100))
    edges_method = build_graph_node("canny", position=(300, 10))
    condition = build_graph_node("condition_mask", position=(600, 0), params={"threshold": 1.0})
    alternate = build_graph_node("adaptive_threshold", position=(300, 290))
    choice = build_graph_node("if_mask", position=(950, 150))
    result = build_graph_node("result_output", position=(1280, 150))
    edges = [
        new_graph_edge(source.id, "image", edges_method.id, "image"),
        new_graph_edge(source.id, "image", alternate.id, "image"),
        new_graph_edge(edges_method.id, "mask", condition.id, "mask"),
        new_graph_edge(condition.id, "condition", choice.id, "condition"),
        new_graph_edge(edges_method.id, "mask", choice.id, "true_mask"),
        new_graph_edge(alternate.id, "mask", choice.id, "false_mask"),
        new_graph_edge(choice.id, "mask", result.id, "mask"),
        new_graph_edge(condition.id, "values", result.id, "values"),
    ]
    return _make_package([source, edges_method, condition, alternate, choice, result], edges)


def _snippet_filter_yolo_objects() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0, 80))
    yolo = build_graph_node("yolo_seg", position=(280, 80))
    selected = build_graph_node("filter_detections", position=(570, 80),
                                params={"min_score": 0.5, "sort_by": "score", "max_objects": 10})
    result = build_graph_node("result_output", position=(880, 80))
    return _make_package([source, yolo, selected, result], [
        new_graph_edge(source.id, "image", yolo.id, "image"),
        new_graph_edge(yolo.id, "detections", selected.id, "detections"),
        new_graph_edge(selected.id, "detections", result.id, "detections"),
    ])


def _snippet_mask_intersection() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0, 150))
    canny = build_graph_node("canny", position=(400, 20))
    threshold = build_graph_node("adaptive_threshold", position=(400, 310))
    combine = build_graph_node("mask_combine", position=(800, 150), params={"operation": "intersection"})
    result = build_graph_node("result_output", position=(1200, 150))
    return _make_package([source, canny, threshold, combine, result], [
        new_graph_edge(source.id, "image", canny.id, "image"),
        new_graph_edge(source.id, "image", threshold.id, "image"),
        new_graph_edge(canny.id, "mask", combine.id, "mask_a"),
        new_graph_edge(threshold.id, "mask", combine.id, "mask_b"),
        new_graph_edge(combine.id, "mask", result.id, "mask"),
    ])


def _snippet_image_blend_compare() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0, 150))
    gamma = build_graph_node("preprocess_gamma", position=(400, 280), params={"gamma": 2.0})
    blend = build_graph_node("image_blend", position=(800, 150), params={"percent_b": 50.0})
    result = build_graph_node("result_output", position=(1200, 150))
    return _make_package([source, gamma, blend, result], [
        new_graph_edge(source.id, "image", gamma.id, "image"),
        new_graph_edge(source.id, "image", blend.id, "image_a"),
        new_graph_edge(gamma.id, "image", blend.id, "image_b"),
        new_graph_edge(blend.id, "image", result.id, "image"),
    ])


def _snippet_nested_correction() -> MethodFlowClipboardPackage:
    return _snippet_composition("graph_subgraph")


def _snippet_bounded_repeat() -> MethodFlowClipboardPackage:
    return _snippet_composition("graph_repeat")


def _snippet_roi_objects() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0, 80))
    detect = build_graph_node("yolo_seg", position=(380, 80))
    select = build_graph_node("filter_detections", params={"top_k": 10}, position=(780, 80))
    each = build_graph_node("roi_map", position=(1180, 80))
    result = build_graph_node("result_output", position=(1580, 80))
    return _make_package([source, detect, select, each, result], [
        new_graph_edge(source.id, "image", detect.id, "image"),
        new_graph_edge(detect.id, "detections", select.id, "detections"),
        new_graph_edge(source.id, "image", each.id, "image"),
        new_graph_edge(select.id, "detections", each.id, "detections"),
        new_graph_edge(each.id, "values", result.id, "values")])


def _snippet_composition(node_type) -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0, 80))
    operation = build_graph_node(node_type, position=(390, 80))
    if node_type == "graph_repeat":
        operation.params["max_iterations"] = 3
    result = build_graph_node("result_output", position=(840, 80))
    return _make_package([source, operation, result], [new_graph_edge(source.id, "image", operation.id, "image"),
        new_graph_edge(operation.id, "image", result.id, "image")])


_SNIPPETS: Dict[str, MethodFlowSnippet] = {
    "nested_correction": MethodFlowSnippet("nested_correction", "Коррекция вложенной схемой", category="control",
        description="Гамма-коррекция как вложенная схема с вынесенным параметром. Откройте тело схемы для редактирования. Модели не нужны.",
        keywords=("подграф", "версия", "повторное использование", "subgraph", "reuse"), export_policy="graph_only", output_kind="image"),
    "bounded_repeat": MethodFlowSnippet("bounded_repeat", "Три повтора обработки", category="control",
        description="Три последовательных вызова схемы коррекции. Лимит повторов и времени настраивается; условие остановки доступно после добавления выхода values.",
        keywords=("цикл", "повтор", "repeat", "loop"), export_policy="graph_only", output_kind="image"),
    "roi_objects": MethodFlowSnippet("roi_objects", "YOLO → обработка каждого объекта", category="ai",
        description="YOLO → десять объектов → границы и их доля внутри каждой области. Нужна локальная модель YOLO; результат содержит ID, область, статус и выходы каждого объекта.",
        keywords=("roi", "map", "collect", "crop", "объекты", "области"), export_policy="graph_only", output_kind="values"),
    "mask_intersection": MethodFlowSnippet(
        "mask_intersection", "Пересечение двух масок", category="control",
        description="Canny и адаптивный порог → пересечение масок. Можно выбрать объединение, вычитание A минус B или XOR. Модели не нужны.",
        keywords=("маски", "пересечение", "вычитание", "intersection", "mask", "xor"),
        export_policy="graph_only", output_kind="mask",
    ),
    "image_blend_compare": MethodFlowSnippet(
        "image_blend_compare", "Смешивание с обработанным изображением", category="control",
        description="Исходное изображение A смешивается с гамма-коррекцией B. Настройте долю B от 0 до 100 %. Модели не нужны.",
        keywords=("смешивание", "изображения", "гамма", "blend", "alpha", "image"),
        export_policy="graph_only", output_kind="image",
    ),
    "filter_yolo_objects": MethodFlowSnippet(
        "filter_yolo_objects", "YOLO → отбор объектов", category="ai",
        description="YOLO → фильтр уверенности → десять самых уверенных объектов. Классы и площадь рамки настраиваются в фильтре. Нужна локальная модель сегментации.",
        keywords=("yolo", "filter", "objects", "confidence", "фильтр", "объекты", "классы"),
        export_policy="linear_chain", output_kind="detections",
    ),
    "mask_coverage_choice": MethodFlowSnippet(
        "mask_coverage_choice", "Выбор маски по площади",
        category="control",
        description="Canny → площадь маски → выбор: Canny или адаптивный порог. Вторая ветвь выполняется только при недостаточной площади; значение площади доступно в результате.",
        keywords=("условие", "площадь", "маска", "ветка", "condition", "coverage", "if"),
        export_policy="graph_only", output_kind="mask",
    ),
    "preprocess_canny_contours": MethodFlowSnippet(
        "preprocess_canny_contours",
        "Preprocess -> Canny -> Contours",
        category="starter",
        description="Input image -> Canny -> result output with contours.",
        keywords=("starter", "preprocess", "canny", "contours"),
        export_policy="linear_chain",
        output_kind="contours",
    ),
    "preprocess_ocr_cleanup": MethodFlowSnippet(
        "preprocess_ocr_cleanup",
        "OCR Cleanup",
        category="preprocess",
        description="Grayscale -> Local Contrast / CLAHE -> Gamma -> Text/OCR with preview fallback.",
        keywords=("preprocess", "ocr", "cleanup", "contrast", "clahe", "gamma", "text"),
        export_policy="linear_chain",
        output_kind="text",
    ),
    "preprocess_stable_contours": MethodFlowSnippet(
        "preprocess_stable_contours",
        "Stable Contours",
        category="preprocess",
        description="Grayscale -> Gaussian Blur -> Canny contours.",
        keywords=("preprocess", "stable", "contours", "canny", "edges", "blur", "denoise"),
        export_policy="linear_chain",
        output_kind="contours",
    ),
    "preprocess_speckle_cleanup": MethodFlowSnippet(
        "preprocess_speckle_cleanup",
        "Speckle Cleanup",
        category="preprocess",
        description="Grayscale -> Median Blur -> Adaptive Threshold contours.",
        keywords=("preprocess", "speckle", "median", "threshold", "adaptive", "noise", "dots"),
        export_policy="linear_chain",
        output_kind="contours",
    ),
    "preprocess_ocr_upscale_cleanup": MethodFlowSnippet(
        "preprocess_ocr_upscale_cleanup",
        "OCR Small Text Upscale",
        category="preprocess_geometry",
        description="Resize small text 2x before OCR cleanup. Changes geometry; output is remapped.",
        keywords=("preprocess", "geometry", "ocr", "upscale", "resize", "small", "text"),
        export_policy="linear_chain",
        output_kind="text",
    ),
    "text_ocr_result": MethodFlowSnippet(
        "text_ocr_result",
        "OCR -> Text Result",
        category="text",
        description="Input image -> Text/OCR -> result output with OCR text and preview fallback.",
        keywords=("ocr", "text", "result", "recognition"),
        export_policy="linear_chain",
        output_kind="text",
    ),
    "omniparser_elements": MethodFlowSnippet(
        "omniparser_elements",
        "OmniParser -> Elements",
        category="ai",
        description="Input image -> OmniParser -> structured elements result.",
        keywords=("omniparser", "elements", "ui", "parser"),
        export_policy="linear_chain",
        output_kind="elements",
    ),
    "yolo_detection_result": MethodFlowSnippet(
        "yolo_detection_result",
        "YOLO -> Detections",
        category="ai",
        description="Input image -> YOLO segmentation -> detections result.",
        keywords=("yolo", "detections", "objects", "segmentation"),
        export_policy="linear_chain",
        output_kind="detections",
    ),
    "prompt_segmentation_merge": MethodFlowSnippet(
        "prompt_segmentation_merge",
        "Prompt Segmentation + Merge",
        category="prompt",
        description=(
            "Input image + point prompt -> SAM branch + threshold fallback -> merged mask result."
        ),
        keywords=("prompt", "sam", "merge", "mask", "fallback"),
        export_policy="graph_only",
        output_kind="mask",
    ),
}

_SNIPPET_BUILDERS: Dict[str, Callable[[], MethodFlowClipboardPackage]] = {
    "nested_correction": _snippet_nested_correction,
    "bounded_repeat": _snippet_bounded_repeat,
    "roi_objects": _snippet_roi_objects,
    "mask_intersection": _snippet_mask_intersection,
    "image_blend_compare": _snippet_image_blend_compare,
    "filter_yolo_objects": _snippet_filter_yolo_objects,
    "mask_coverage_choice": _snippet_mask_coverage_choice,
    "preprocess_canny_contours": _snippet_preprocess_canny_contours,
    "preprocess_ocr_cleanup": _snippet_preprocess_ocr_cleanup,
    "preprocess_stable_contours": _snippet_preprocess_stable_contours,
    "preprocess_speckle_cleanup": _snippet_preprocess_speckle_cleanup,
    "preprocess_ocr_upscale_cleanup": _snippet_preprocess_ocr_upscale_cleanup,
    "text_ocr_result": _snippet_text_ocr_result,
    "omniparser_elements": _snippet_omniparser_elements,
    "yolo_detection_result": _snippet_yolo_detection_result,
    "prompt_segmentation_merge": _snippet_prompt_segmentation_merge,
}


def get_method_flow_snippets() -> Dict[str, MethodFlowSnippet]:
    return dict(_SNIPPETS)


def get_method_flow_snippet(snippet_id: str) -> MethodFlowSnippet | None:
    return _SNIPPETS.get(str(snippet_id or "").strip())


def build_method_flow_snippet_package(snippet_id: str) -> MethodFlowClipboardPackage | None:
    builder = _SNIPPET_BUILDERS.get(str(snippet_id or "").strip())
    if builder is None:
        return None
    return builder()
