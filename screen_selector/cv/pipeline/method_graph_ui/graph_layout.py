"""Deterministic graph placement and arrangement using measured card bounds."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import ceil, floor

from PySide6.QtCore import QRectF

from .lock_state import is_graph_node_locked
from .models import GraphSpec, get_graph_node_layout_size


def nearest_free_translation(
    moving: Sequence[QRectF],
    obstacles: Sequence[QRectF],
    *,
    gap: float = 20.0,
    minimum_translation: tuple[float, float] | None = None,
    grid: float = 0.0,
    axis: str | None = None,
) -> tuple[float, float]:
    """Find the shortest collision-free translation of a rigid selection.

    Each moving/obstacle pair forbids an open rectangle in translation space.
    Sweep its vertical boundaries, merging forbidden y intervals at each x.
    The nearest point lies on one of these boundaries (or the requested x=0).
    This finite search has no iterative pushes, arbitrary radius, or oscillation.
    The workspace grows right/down; only its top/left margins constrain movement.
    ``axis`` optionally fixes the other translation component at zero; callers
    must already satisfy the workspace boundary on that fixed component.
    """
    if not moving:
        return (0.0, 0.0)
    minimum_x, minimum_y = minimum_translation or (
        max(8.0 - rect.left() for rect in moving),
        max(8.0 - rect.top() for rect in moving),
    )

    def above(value: float) -> float:
        return ceil(value / grid) * grid if grid > 0 else value

    def below(value: float) -> float:
        return floor(value / grid) * grid if grid > 0 else value

    minimum_x, minimum_y = above(minimum_x), above(minimum_y)
    forbidden = [
        (other.left() - rect.right() - gap, other.right() - rect.left() + gap,
         other.top() - rect.bottom() - gap, other.bottom() - rect.top() + gap)
        for rect in moving for other in obstacles
    ]
    xs = {max(0.0, minimum_x), minimum_x}
    for left, right, _, _ in forbidden:
        xs.update((below(left), above(right)))
    if axis == "y":
        xs = {0.0}
    best = None
    for x in sorted(xs, key=lambda value: (value * value, value)):
        if x < minimum_x or (best is not None and x * x > best[0]):
            continue
        intervals = sorted((top, bottom) for left, right, top, bottom in forbidden if left < x < right)
        merged: list[tuple[float, float]] = []
        for top, bottom in intervals:
            if merged and top < merged[-1][1]:
                merged[-1] = (merged[-1][0], max(bottom, merged[-1][1]))
            else:
                merged.append((top, bottom))
        y = max(0.0, minimum_y)
        for top, bottom in merged:
            if top < y < bottom:
                upper, lower = below(top), above(bottom)
                y = upper if upper >= minimum_y and abs(upper) <= abs(lower) else lower
                break
        # Grid rounding can enter an adjacent interval; inspect the finite set
        # of rounded boundaries as well, never iteratively push the selection.
        ys = {y}
        if grid > 0:
            ys.update(value for top, bottom in merged for value in (below(top), above(bottom)))
        if axis == "x":
            ys = {0.0}
        for candidate_y in ys:
            if candidate_y < minimum_y or any(top < candidate_y < bottom for top, bottom in merged):
                continue
            candidate = (x * x + candidate_y * candidate_y, abs(candidate_y), x, candidate_y)
            if best is None or candidate < best:
                best = candidate
    assert best is not None  # The outermost boundary on the free axis has space.
    return (best[2], best[3])


def aligned_node_positions(
    rectangles: Mapping[str, QRectF], mode: str, *, gap: float = 20.0,
) -> dict[str, tuple[float, float]]:
    """Align real edges/centres and pack only on the perpendicular axis.

    Preserve the existing order and positions on that axis unless clearance
    requires advancing a card. A later rigid translation on that same axis can
    avoid unselected obstacles without destroying the requested alignment.
    """
    vertical = mode in {"left", "center_x"}
    centered = mode in {"center_x", "center_y"}
    starts = [rect.left() if vertical else rect.top() for rect in rectangles.values()]
    extents = [rect.width() if vertical else rect.height() for rect in rectangles.values()]
    target = (sum(start + size / 2 for start, size in zip(starts, extents)) / len(starts)
              if centered else min(starts))
    target = max(target, 8.0 + (max(extents) / 2 if centered else 0.0))
    ordered = sorted(rectangles, key=lambda key: (
        rectangles[key].top() if vertical else rectangles[key].left(), key,
    ))
    cursor = 8.0
    positions = {}
    for key in ordered:
        rect = rectangles[key]
        cross = max(cursor, rect.top() if vertical else rect.left())
        fixed = target - ((rect.width() if vertical else rect.height()) / 2 if centered else 0.0)
        positions[key] = (fixed, cross) if vertical else (cross, fixed)
        cursor = cross + (rect.height() if vertical else rect.width()) + gap
    return positions


def distributed_node_positions(
    rectangles: Mapping[str, QRectF], axis: str, *, gap: float = 20.0,
) -> dict[str, tuple[float, float]]:
    """Equal edge-to-edge gaps; expand the span if it cannot fit the cards."""
    horizontal = axis == "x"
    ordered = sorted(rectangles, key=lambda key: (
        rectangles[key].left() if horizontal else rectangles[key].top(), key,
    ))
    first = rectangles[ordered[0]]
    start = max(8.0, first.left() if horizontal else first.top())
    end = max(rect.right() if horizontal else rect.bottom() for rect in rectangles.values())
    sizes = [rectangles[key].width() if horizontal else rectangles[key].height() for key in ordered]
    spacing = max(gap, (end - start - sum(sizes)) / (len(ordered) - 1))
    positions = {}
    cursor = start
    for key, size in zip(ordered, sizes):
        rect = rectangles[key]
        positions[key] = (cursor, max(8.0, rect.top())) if horizontal else (max(8.0, rect.left()), cursor)
        cursor += size + spacing
    return positions


def auto_layout_graph(
    spec: GraphSpec,
    *,
    horizontal_spacing: float,
    vertical_spacing: float,
    measured_sizes: Mapping[str, tuple[float, float]] | None = None,
) -> dict[str, tuple[float, float]]:
    """Arrange a working copy in dependency order, with or without a rendered scene."""
    from .compiler import compile_graph_spec
    from .node_presentation import _estimated_node_total_height, _estimated_node_total_width

    plan = compile_graph_spec(spec)
    sizes = dict(measured_sizes or {})
    for node in spec.nodes:
        if node.id not in sizes:
            stored = get_graph_node_layout_size(node)
            sizes[node.id] = (
                _estimated_node_total_width(node),
                max(_estimated_node_total_height(node), stored[1] if stored else 0.0),
            )
    positions = dependency_layout(
        spec, plan.ordered_node_ids, sizes,
        {node.id for node in spec.nodes if is_graph_node_locked(node)},
        horizontal_spacing=horizontal_spacing, vertical_spacing=vertical_spacing,
    )
    for node in spec.nodes:
        if node.id in positions:
            node.position = positions[node.id]
    return positions


def dependency_layout(
    spec: GraphSpec,
    ordered_ids: Sequence[str],
    sizes: Mapping[str, tuple[float, float]],
    locked_ids: set[str],
    *,
    horizontal_spacing: float,
    vertical_spacing: float,
) -> dict[str, tuple[float, float]]:
    nodes = {node.id: node for node in spec.nodes}
    ordered = list(ordered_ids) + [node_id for node_id in nodes if node_id not in ordered_ids]
    incoming: dict[str, set[str]] = {}
    for edge in spec.edges:
        if edge.enabled:
            incoming.setdefault(edge.target_node_id, set()).add(edge.source_node_id)
    levels: dict[str, int] = {}
    columns: dict[int, list[str]] = {}
    for node_id in ordered:
        level = max((levels[parent] + 1 for parent in incoming.get(node_id, ()) if parent in levels), default=0)
        levels[node_id] = level
        columns.setdefault(level, []).append(node_id)
    occupied = [QRectF(*nodes[node_id].position, *sizes[node_id]) for node_id in locked_ids]
    positions = {}
    x = 40.0
    for level in sorted(columns):
        y = 40.0
        column_width = 0.0
        for node_id in columns[level]:
            width, height = sizes[node_id]
            column_width = max(column_width, width)
            if node_id in locked_ids:
                continue
            rect = QRectF(x, y, width, height)
            while collisions := [other for other in occupied if rect.adjusted(-20, -20, 20, 20).intersects(other)]:
                y = max(other.bottom() + 32 for other in collisions)
                rect.moveTop(y)
            positions[node_id] = (x, y)
            occupied.append(rect)
            y += max(vertical_spacing, height + 32.0)
        x += max(horizontal_spacing, column_width + 72.0)
    return positions
