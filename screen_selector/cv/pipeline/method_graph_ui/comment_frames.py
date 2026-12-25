from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple
import logging
import uuid

from PySide6.QtCore import QT_TRANSLATE_NOOP

from .models import GraphNodeSpec, GraphSpec
from .node_chrome_layout import NODE_RESIZE_FOOTER_HEIGHT

logger = logging.getLogger(__name__)


COMMENT_FRAMES_METADATA_KEY = "comment_frames"
DEFAULT_COMMENT_FRAME_TITLE = "Group"
DEFAULT_COMMENT_FRAME_COLOR = "#4f6fd7"
DEFAULT_COMMENT_FRAME_WIDTH = 360.0
DEFAULT_COMMENT_FRAME_HEIGHT = 220.0
DEFAULT_COMMENT_FRAME_PADDING = 30.0

COMMENT_FRAME_COLOR_PRESETS: tuple[tuple[str, str], ...] = (
    (QT_TRANSLATE_NOOP("CommentFrameDialog", "Синий"), "#4f6fd7"),
    (QT_TRANSLATE_NOOP("CommentFrameDialog", "Бирюзовый"), "#2e998c"),
    (QT_TRANSLATE_NOOP("CommentFrameDialog", "Янтарный"), "#b58434"),
    (QT_TRANSLATE_NOOP("CommentFrameDialog", "Розовый"), "#b85e85"),
    (QT_TRANSLATE_NOOP("CommentFrameDialog", "Фиолетовый"), "#7a67c7"),
    (QT_TRANSLATE_NOOP("CommentFrameDialog", "Стальной"), "#5e7f99"),
)


@dataclass
class CommentFrameSpec:
    id: str
    title: str = DEFAULT_COMMENT_FRAME_TITLE
    comment: str = ""
    position: Tuple[float, float] = (40.0, 40.0)
    size: Tuple[float, float] = (DEFAULT_COMMENT_FRAME_WIDTH, DEFAULT_COMMENT_FRAME_HEIGHT)
    color: str = DEFAULT_COMMENT_FRAME_COLOR
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class CommentFrameEditResult:
    ok: bool
    message: str = ""
    frame: CommentFrameSpec | None = None


def _normalize_color(color: Any) -> str:
    value = str(color or "").strip()
    if not value:
        return DEFAULT_COMMENT_FRAME_COLOR
    return value


def _estimated_node_total_height(node: GraphNodeSpec) -> float:
    inputs_count = len(getattr(node, "inputs", ()) or ())
    outputs_count = len(getattr(node, "outputs", ()) or ())
    count = max(inputs_count, outputs_count, 2)
    body_height = 26.0 + count * 18.0 + 12.0 + NODE_RESIZE_FOOTER_HEIGHT
    return 28.0 + body_height


def serialize_comment_frame(frame: CommentFrameSpec) -> Dict[str, Any]:
    return {
        "id": str(frame.id or ""),
        "title": str(frame.title or DEFAULT_COMMENT_FRAME_TITLE),
        "comment": str(frame.comment or ""),
        "position": [float(frame.position[0]), float(frame.position[1])],
        "size": [float(frame.size[0]), float(frame.size[1])],
        "color": _normalize_color(frame.color),
        "metadata": dict(frame.metadata or {}),
    }


def deserialize_comment_frame(data: Any) -> Optional[CommentFrameSpec]:
    if not isinstance(data, dict):
        return None
    x = 40.0
    y = 40.0
    width = DEFAULT_COMMENT_FRAME_WIDTH
    height = DEFAULT_COMMENT_FRAME_HEIGHT
    raw_position = data.get("position", [x, y])
    if isinstance(raw_position, (list, tuple)) and len(raw_position) >= 2:
        try:
            x = float(raw_position[0])
            y = float(raw_position[1])
        except Exception as exc:
            logger.debug("Method-flow comment frames: failed to normalize frame position", exc_info=exc)
            x = 40.0
            y = 40.0
    raw_size = data.get("size", [width, height])
    if isinstance(raw_size, (list, tuple)) and len(raw_size) >= 2:
        try:
            width = max(float(raw_size[0]), 220.0)
            height = max(float(raw_size[1]), 140.0)
        except Exception as exc:
            logger.debug("Method-flow comment frames: failed to normalize frame size", exc_info=exc)
            width = DEFAULT_COMMENT_FRAME_WIDTH
            height = DEFAULT_COMMENT_FRAME_HEIGHT
    return CommentFrameSpec(
        id=str(data.get("id") or uuid.uuid4()),
        title=str(data.get("title") or DEFAULT_COMMENT_FRAME_TITLE),
        comment=str(data.get("comment") or ""),
        position=(x, y),
        size=(width, height),
        color=_normalize_color(data.get("color")),
        metadata=dict(data.get("metadata", {}) or {}),
    )


def _replace_comment_frames(spec: GraphSpec, frames: Iterable[CommentFrameSpec]) -> None:
    metadata = dict(getattr(spec, "metadata", {}) or {})
    metadata[COMMENT_FRAMES_METADATA_KEY] = [
        serialize_comment_frame(frame)
        for frame in (frames or ())
    ]
    spec.metadata = metadata


def get_comment_frames(spec: GraphSpec | None) -> List[CommentFrameSpec]:
    if spec is None:
        return []
    metadata = dict(getattr(spec, "metadata", {}) or {})
    raw_frames = metadata.get(COMMENT_FRAMES_METADATA_KEY, [])
    return [
        frame
        for frame in (deserialize_comment_frame(item) for item in (raw_frames or []))
        if frame is not None
    ]


def find_comment_frame(spec: GraphSpec | None, frame_id: str) -> CommentFrameSpec | None:
    target_id = str(frame_id or "").strip()
    if not target_id:
        return None
    for frame in get_comment_frames(spec):
        if str(frame.id or "") == target_id:
            return frame
    return None


def add_comment_frame(
    spec: GraphSpec,
    *,
    title: str | None = None,
    comment: str = "",
    position: tuple[float, float] = (40.0, 40.0),
    size: tuple[float, float] = (DEFAULT_COMMENT_FRAME_WIDTH, DEFAULT_COMMENT_FRAME_HEIGHT),
    color: str = DEFAULT_COMMENT_FRAME_COLOR,
) -> CommentFrameEditResult:
    frame = CommentFrameSpec(
        id=str(uuid.uuid4()),
        title=str(title or DEFAULT_COMMENT_FRAME_TITLE).strip() or DEFAULT_COMMENT_FRAME_TITLE,
        comment=str(comment or ""),
        position=(float(position[0]), float(position[1])),
        size=(max(float(size[0]), 220.0), max(float(size[1]), 140.0)),
        color=_normalize_color(color),
    )
    frames = list(get_comment_frames(spec))
    frames.append(frame)
    _replace_comment_frames(spec, frames)
    return CommentFrameEditResult(True, "Comment frame added.", frame=frame)


def update_comment_frame(
    spec: GraphSpec,
    frame_id: str,
    *,
    title: str | None = None,
    comment: str | None = None,
    position: tuple[float, float] | None = None,
    size: tuple[float, float] | None = None,
    color: str | None = None,
    metadata: dict | None = None,
) -> CommentFrameEditResult:
    target_id = str(frame_id or "").strip()
    if not target_id:
        return CommentFrameEditResult(False, "Comment frame id is required.")
    frames = list(get_comment_frames(spec))
    updated_frame: CommentFrameSpec | None = None
    updated_frames: list[CommentFrameSpec] = []
    for frame in frames:
        if str(frame.id or "") != target_id:
            updated_frames.append(frame)
            continue
        updated_frame = CommentFrameSpec(
            id=frame.id,
            title=(
                str(title or "").strip() or frame.title
                if title is not None
                else str(frame.title or DEFAULT_COMMENT_FRAME_TITLE)
            ),
            comment=str(frame.comment if comment is None else comment or ""),
            position=(
                (float(position[0]), float(position[1]))
                if position is not None
                else (float(frame.position[0]), float(frame.position[1]))
            ),
            size=(
                (
                    max(float(size[0]), 220.0),
                    max(float(size[1]), 140.0),
                )
                if size is not None
                else (max(float(frame.size[0]), 220.0), max(float(frame.size[1]), 140.0))
            ),
            color=_normalize_color(frame.color if color is None else color),
            metadata=(
                dict(frame.metadata or {})
                if metadata is None
                else dict(metadata or {})
            ),
        )
        updated_frames.append(updated_frame)
    if updated_frame is None:
        return CommentFrameEditResult(False, "Selected comment frame was not found.")
    _replace_comment_frames(spec, updated_frames)
    return CommentFrameEditResult(True, "Comment frame updated.", frame=updated_frame)


def remove_comment_frame(spec: GraphSpec, frame_id: str) -> CommentFrameEditResult:
    target_id = str(frame_id or "").strip()
    if not target_id:
        return CommentFrameEditResult(False, "Comment frame id is required.")
    removed: CommentFrameSpec | None = None
    kept_frames: list[CommentFrameSpec] = []
    for frame in get_comment_frames(spec):
        if removed is None and str(frame.id or "") == target_id:
            removed = frame
            continue
        kept_frames.append(frame)
    if removed is None:
        return CommentFrameEditResult(False, "Selected comment frame was not found.")
    _replace_comment_frames(spec, kept_frames)
    return CommentFrameEditResult(True, "Comment frame removed.", frame=removed)


def create_comment_frame_from_nodes(
    spec: GraphSpec,
    node_ids: Iterable[str],
    *,
    title: str | None = None,
    comment: str = "",
    padding: float = DEFAULT_COMMENT_FRAME_PADDING,
    color: str = DEFAULT_COMMENT_FRAME_COLOR,
) -> CommentFrameEditResult:
    target_ids = {
        str(item or "").strip()
        for item in (node_ids or ())
        if str(item or "").strip()
    }
    if not target_ids:
        return CommentFrameEditResult(False, "Select one or more nodes first.")
    selected_nodes = [
        node
        for node in (spec.nodes or [])
        if str(node.id or "") in target_ids
    ]
    if not selected_nodes:
        return CommentFrameEditResult(False, "Selected nodes were not found.")
    min_x = min(float(node.position[0]) for node in selected_nodes)
    min_y = min(float(node.position[1]) for node in selected_nodes)
    max_right = max(float(node.position[0]) + 240.0 for node in selected_nodes)
    max_bottom = max(float(node.position[1]) + _estimated_node_total_height(node) for node in selected_nodes)
    return add_comment_frame(
        spec,
        title=title or DEFAULT_COMMENT_FRAME_TITLE,
        comment=comment,
        position=(max(min_x - padding, 0.0), max(min_y - padding, 0.0)),
        size=(
            max((max_right - min_x) + padding * 2.0, 260.0),
            max((max_bottom - min_y) + padding * 2.0, 160.0),
        ),
        color=color,
    )
