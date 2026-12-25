import math
from dataclasses import dataclass
import numpy as np

from PySide6.QtCore import QPointF, QRectF

from screen_selector.selector.domain.selection_subject import SelectionSubjectKind

from screen_selector.selector.ui.canvas.rendering.edge_routing import (
    anchor_key,
    apply_anchor_offset,
    apply_parallel_offset,
    arc_points,
    end_anchor,
    ensure_min_edge_length,
    start_anchor,
)


@dataclass(frozen=True)
class EdgeLayoutResult:
    edge_paths: dict[str, list[QPointF]]


def _point_segment_distances_sq(point, start, end):
    delta = end - start
    denominator = np.sum(delta * delta, axis=-1)
    numerator = np.sum((point - start) * delta, axis=-1)
    fraction = np.divide(numerator, denominator, out=np.zeros_like(numerator), where=denominator != 0)
    distance = point - (start + delta * np.clip(fraction, 0.0, 1.0)[..., None])
    return np.sum(distance * distance, axis=-1)


def _segment_distances_sq(segment, others):
    """Batch the same endpoint-to-segment distances used by edge routing."""
    a, b = segment
    c, d = others[:, 0], others[:, 1]
    return np.minimum.reduce((
        _point_segment_distances_sq(a, c, d),
        _point_segment_distances_sq(b, c, d),
        _point_segment_distances_sq(c, a, b),
        _point_segment_distances_sq(d, a, b),
    ))


class EdgeLayoutEngine:
    def __init__(self):
        self._last_key = None
        self._last_result: EdgeLayoutResult | None = None
        self._last_compute_cache_hit = False
        self._amp_cache: dict[str, float] = {}

    @property
    def last_compute_cache_hit(self) -> bool:
        return self._last_compute_cache_hit

    def compute(
        self,
        edges: list,
        elements_map: dict,
        features_map: dict,
        style,
        scale_factor: float,
    ) -> EdgeLayoutResult:
        key = self._make_cache_key(
            edges, elements_map, features_map, style, scale_factor
        )
        if key == self._last_key and self._last_result is not None:
            self._last_compute_cache_hit = True
            return self._last_result
        self._last_compute_cache_hit = False

        base_min_len = float(getattr(style, "edge_min_length", 14.0))
        base_parallel_offset = float(getattr(style, "edge_parallel_offset", 8.0))
        base_endpoint_offset = float(getattr(style, "edge_endpoint_offset", 6.0))
        base_repulsion_distance = float(getattr(style, "edge_repulsion_distance", 18.0))
        base_repulsion_strength = float(getattr(style, "edge_repulsion_strength", 10.0))

        min_len = (
            base_min_len
            if style.fixed_thickness
            else base_min_len * float(scale_factor)
        )
        parallel_step = (
            base_parallel_offset
            if style.fixed_thickness
            else base_parallel_offset * float(scale_factor)
        )
        endpoint_step = (
            base_endpoint_offset
            if style.fixed_thickness
            else base_endpoint_offset * float(scale_factor)
        )
        repulsion_distance = (
            base_repulsion_distance
            if style.fixed_thickness
            else base_repulsion_distance * float(scale_factor)
        )
        repulsion_strength = (
            base_repulsion_strength
            if style.fixed_thickness
            else base_repulsion_strength * float(scale_factor)
        )
        bend_stability = bool(getattr(style, "edge_bend_stability", True))
        repulsion_smoothing = float(getattr(style, "edge_repulsion_smoothing", 0.0))
        edge_by_id = {
            getattr(e, "id", None): e for e in edges if getattr(e, "id", None)
        }

        edge_groups: dict[tuple[str, str], list] = {}
        for edge in edges:
            edge_groups.setdefault(
                tuple(sorted([edge.source.ref, edge.target.ref])), []
            ).append(edge)

        edge_parallel_offsets: dict[str, float] = {}
        for group in edge_groups.values():
            count = len(group)
            if count <= 1:
                continue
            for idx, edge in enumerate(group):
                edge_id = getattr(edge, "id", None)
                if not edge_id:
                    continue
                offset = (idx - (count - 1) / 2.0) * parallel_step
                edge_parallel_offsets[edge_id] = offset

        start_groups: dict[tuple[float, float], list] = {}
        end_groups: dict[tuple[float, float], list] = {}
        rects_by_edge_id: dict[str, tuple[QRectF, QRectF]] = {}
        for edge in edges:
            edge_id = getattr(edge, "id", None)
            if not edge_id:
                continue
            src_rect = _endpoint_rect(edge.source, elements_map, features_map)
            dst_rect = _endpoint_rect(edge.target, elements_map, features_map)
            if src_rect is None or dst_rect is None:
                continue
            rects_by_edge_id[edge_id] = (src_rect, dst_rect)
            start_groups.setdefault(anchor_key(start_anchor(src_rect)), []).append(edge)
            end_groups.setdefault(anchor_key(end_anchor(dst_rect)), []).append(edge)

        start_offsets: dict[str, tuple[int, int]] = {}
        end_offsets: dict[str, tuple[int, int]] = {}
        for group in start_groups.values():
            for idx, edge in enumerate(group):
                edge_id = getattr(edge, "id", None)
                if edge_id:
                    start_offsets[edge_id] = (idx, len(group))
        for group in end_groups.values():
            for idx, edge in enumerate(group):
                edge_id = getattr(edge, "id", None)
                if edge_id:
                    end_offsets[edge_id] = (idx, len(group))

        initial_segments: list[tuple[QPointF, QPointF]] = []
        edge_ids: list[str] = []
        mids: list[QPointF] = []
        normals: list[QPointF] = []

        for edge in edges:
            edge_id = getattr(edge, "id", None)
            if not edge_id:
                continue
            rect_pair = rects_by_edge_id.get(edge_id)
            if not rect_pair:
                continue
            src_rect, dst_rect = rect_pair
            p1 = start_anchor(src_rect)
            p2 = end_anchor(dst_rect)
            p1, p2 = ensure_min_edge_length(p1, p2, min_len=min_len)

            offset = edge_parallel_offsets.get(edge_id, 0.0)
            if offset != 0.0:
                p1, p2 = apply_parallel_offset(p1, p2, offset)

            if edge_id in start_offsets:
                sidx, scount = start_offsets[edge_id]
                p1 = apply_anchor_offset(p1, sidx, scount, endpoint_step)
            if edge_id in end_offsets:
                tidx, tcount = end_offsets[edge_id]
                p2 = apply_anchor_offset(p2, tidx, tcount, endpoint_step)

            initial_segments.append((p1, p2))
            edge_ids.append(edge_id)
            mids.append(QPointF((p1.x() + p2.x()) / 2.0, (p1.y() + p2.y()) / 2.0))
            dx = p2.x() - p1.x()
            dy = p2.y() - p1.y()
            length = math.hypot(dx, dy)
            if length == 0.0:
                normals.append(QPointF(0.0, -1.0))
            else:
                normals.append(QPointF(-dy / length, dx / length))

        grid = self._build_segment_grid(initial_segments, cell_size=repulsion_distance)
        repulsion_distance_sq = repulsion_distance * repulsion_distance

        amplitudes = [0.0 for _ in initial_segments]
        neighbor_counts = [0 for _ in initial_segments]
        coordinates = np.array([[(p.x(), p.y()) for p in segment] for segment in initial_segments])
        mid_coordinates = np.array([(p.x(), p.y()) for p in mids])

        for i, seg in enumerate(initial_segments):
            candidates = self._query_candidates(seg, grid, cell_size=repulsion_distance)
            candidates.discard(i)
            if not candidates:
                continue
            indices = np.fromiter(sorted(candidates), dtype=np.intp)
            distances = _segment_distances_sq(coordinates[i], coordinates[indices])
            nearby = distances < repulsion_distance_sq
            indices = indices[nearby]
            strengths = repulsion_strength * (repulsion_distance - np.sqrt(distances[nearby])) / repulsion_distance
            offsets = mid_coordinates[i] - mid_coordinates[indices]
            normal = normals[i]
            dots = offsets[:, 0] * normal.x() + offsets[:, 1] * normal.y()
            amplitudes[i] = float(np.sum(np.where(dots >= 0.0, strengths, -strengths)))
            neighbor_counts[i] = len(indices)

        edge_paths: dict[str, list[QPointF]] = {}
        for idx, edge_id in enumerate(edge_ids):
            p1, p2 = initial_segments[idx]
            if neighbor_counts[idx] == 0:
                edge_paths[edge_id] = [p1, p2]
                continue
            amplitude = amplitudes[idx]
            sign = None
            if bend_stability:
                sign = self._edge_sign(edge_by_id, edge_id)
            if amplitude == 0.0:
                base = repulsion_strength * 0.5
                amplitude = base * (
                    sign if sign is not None else self._stable_sign(edge_id)
                )
            cap = repulsion_strength * 2.0
            if amplitude > cap:
                amplitude = cap
            elif amplitude < -cap:
                amplitude = -cap
            amplitude = self._smooth_edge_amplitude(
                edge_id, amplitude, repulsion_smoothing
            )
            edge_paths[edge_id] = arc_points(p1, p2, amplitude)

        result = EdgeLayoutResult(edge_paths=edge_paths)
        self._last_key = key
        self._last_result = result
        return result

    def _stable_sign(self, edge_id: str) -> float:
        return 1.0 if sum(ord(c) for c in str(edge_id)) % 2 == 0 else -1.0

    def _make_cache_key(
        self,
        edges: list,
        elements_map: dict,
        features_map: dict,
        style,
        scale_factor: float,
    ):
        relevant_endpoints = set()
        edge_sig = []
        for e in edges:
            edge_id = getattr(e, "id", None)
            if not edge_id:
                continue
            src = e.source.ref
            dst = e.target.ref
            et = getattr(e, "edge_type", "")
            et_val = et.value if hasattr(et, "value") else str(et)
            edge_sig.append((edge_id, src, dst, et_val))
            relevant_endpoints.add(src)
            relevant_endpoints.add(dst)
        edge_sig.sort()

        elem_sig = []
        for kind, endpoint_id in sorted(relevant_endpoints):
            rect = _endpoint_rect_from_ref(
                kind, endpoint_id, elements_map, features_map
            )
            if rect is None:
                continue
            elem_sig.append(
                (
                    kind,
                    endpoint_id,
                    round(float(rect.x()), 2),
                    round(float(rect.y()), 2),
                    round(float(rect.width()), 2),
                    round(float(rect.height()), 2),
                )
            )

        style_sig = (
            bool(getattr(style, "fixed_thickness", True)),
            round(float(getattr(style, "edge_min_length", 14.0)), 2),
            round(float(getattr(style, "edge_parallel_offset", 8.0)), 2),
            round(float(getattr(style, "edge_endpoint_offset", 6.0)), 2),
            round(float(getattr(style, "edge_repulsion_distance", 18.0)), 2),
            round(float(getattr(style, "edge_repulsion_strength", 10.0)), 2),
            bool(getattr(style, "edge_bend_stability", True)),
            round(float(getattr(style, "edge_repulsion_smoothing", 0.0)), 3),
            None if style.fixed_thickness else round(float(scale_factor), 3),
        )

        return (tuple(edge_sig), tuple(elem_sig), style_sig)

    def _build_segment_grid(
        self, segments: list[tuple[QPointF, QPointF]], cell_size: float
    ):
        grid: dict[tuple[int, int], list[int]] = {}
        if cell_size <= 0.0:
            return grid
        for idx, segment in enumerate(segments):
            for cell in self._segment_cells(segment, cell_size):
                grid.setdefault(cell, []).append(idx)
        return grid

    def _query_candidates(
        self, segment: tuple[QPointF, QPointF], grid: dict, cell_size: float
    ) -> set[int]:
        if cell_size <= 0.0:
            return set()
        cells = set()
        for gx, gy in self._segment_cells(segment, cell_size):
            cells.update((gx + dx, gy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1))
        out: set[int] = set()
        for cell in cells:
            out.update(grid.get(cell, ()))
        return out

    @staticmethod
    def _segment_cells(segment, cell_size):
        """Traverse cells along the segment, rather than its rectangular area."""
        start, end = segment
        x, y = math.floor(start.x() / cell_size), math.floor(start.y() / cell_size)
        end_x, end_y = math.floor(end.x() / cell_size), math.floor(end.y() / cell_size)
        dx, dy = end.x() - start.x(), end.y() - start.y()
        step_x, step_y = (1 if dx > 0 else -1), (1 if dy > 0 else -1)
        delta_x = cell_size / abs(dx) if dx else math.inf
        delta_y = cell_size / abs(dy) if dy else math.inf
        next_x = ((x + (dx > 0)) * cell_size - start.x()) / dx if dx else math.inf
        next_y = ((y + (dy > 0)) * cell_size - start.y()) / dy if dy else math.inf
        yield x, y
        while x != end_x or y != end_y:
            if y == end_y or (x != end_x and next_x < next_y):
                x += step_x
                next_x += delta_x
            elif x == end_x or next_y < next_x:
                y += step_y
                next_y += delta_y
            else:
                x += step_x
                y += step_y
                next_x += delta_x
                next_y += delta_y
            yield x, y

    def _edge_sign(self, edge_by_id: dict, edge_id: str) -> float:
        value = edge_by_id[edge_id].properties.get("bend_sign")
        if value in (1, -1):
            return float(value)
        # Routing is a borrowed UI projection, never a canonical edge mutation.
        return self._stable_sign(edge_id)

    def _smooth_edge_amplitude(
        self, edge_id: str, target: float, alpha: float
    ) -> float:
        a = max(0.0, min(1.0, float(alpha)))
        if a == 0.0:
            self._amp_cache[edge_id] = float(target)
            return target
        prev = self._amp_cache.get(edge_id, float(target))
        smoothed = prev * (1.0 - a) + float(target) * a
        self._amp_cache[edge_id] = float(smoothed)
        return smoothed


def _endpoint_rect(endpoint, elements_map: dict, features_map: dict) -> QRectF | None:
    return _endpoint_rect_from_ref(
        str(getattr(endpoint.kind, "value", endpoint.kind)),
        endpoint.id,
        elements_map,
        features_map,
    )


def _endpoint_rect_from_ref(
    kind: str,
    endpoint_id: str,
    elements_map: dict,
    features_map: dict,
) -> QRectF | None:
    if kind in {SelectionSubjectKind.ELEMENT.value, "dataset_model"}:
        element = elements_map.get(
            "dataset:" + endpoint_id if kind == "dataset_model" else endpoint_id
        )
        if element is None:
            return None
        return QRectF(
            float(element.x1),
            float(element.y1),
            float(element.width),
            float(element.height),
        )
    if kind != SelectionSubjectKind.FEATURE.value:
        return None
    feature = features_map.get(endpoint_id)
    if feature is None:
        return None
    geometry = getattr(feature, "geometry", None)
    if geometry is not None:
        return QRectF(
            float(geometry.x),
            float(geometry.y),
            max(1.0, float(geometry.w)),
            max(1.0, float(geometry.h)),
        )
    point = getattr(feature, "point", None) or getattr(feature, "target_point", None)
    if point is None:
        return None
    return QRectF(float(point.x) - 1.0, float(point.y) - 1.0, 2.0, 2.0)
