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


def _snippet_text_ocr_result() -> MethodFlowClipboardPackage:
    source = build_graph_node("source_image", position=(0.0, 72.0))
    ocr = build_graph_node("text_ocr", position=(260.0, 72.0))
    result = build_graph_node("result_output", position=(520.0, 72.0))
    edges = [
        new_graph_edge(source.id, "image", ocr.id, "image"),
        new_graph_edge(ocr.id, "text", result.id, "text"),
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


_SNIPPETS: Dict[str, MethodFlowSnippet] = {
    "preprocess_canny_contours": MethodFlowSnippet(
        "preprocess_canny_contours",
        "Preprocess -> Canny -> Contours",
        category="starter",
        description="Input image -> Canny -> result output with contours.",
        keywords=("starter", "preprocess", "canny", "contours"),
    ),
    "text_ocr_result": MethodFlowSnippet(
        "text_ocr_result",
        "OCR -> Text Result",
        category="text",
        description="Input image -> Text/OCR -> result output with OCR text.",
        keywords=("ocr", "text", "result", "recognition"),
    ),
    "omniparser_elements": MethodFlowSnippet(
        "omniparser_elements",
        "OmniParser -> Elements",
        category="ai",
        description="Input image -> OmniParser -> structured elements result.",
        keywords=("omniparser", "elements", "ui", "parser"),
    ),
    "yolo_detection_result": MethodFlowSnippet(
        "yolo_detection_result",
        "YOLO -> Detections",
        category="ai",
        description="Input image -> YOLO segmentation -> detections result.",
        keywords=("yolo", "detections", "objects", "segmentation"),
    ),
    "prompt_segmentation_merge": MethodFlowSnippet(
        "prompt_segmentation_merge",
        "Prompt Segmentation + Merge",
        category="prompt",
        description=(
            "Input image + point prompt -> SAM branch + threshold fallback -> merged mask result."
        ),
        keywords=("prompt", "sam", "merge", "mask", "fallback"),
    ),
}

_SNIPPET_BUILDERS: Dict[str, Callable[[], MethodFlowClipboardPackage]] = {
    "preprocess_canny_contours": _snippet_preprocess_canny_contours,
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
