import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF

from screen_selector.selector.ui.canvas.views.edge_routing import (
    anchor_key,
    apply_anchor_offset,
    apply_parallel_offset,
    arc_points,
    end_anchor,
    ensure_min_edge_length,
    segment_distance_sq,
    start_anchor,
)


@dataclass(frozen=True)
class EdgeLayoutResult:
    edge_paths: dict[str, list[QPointF]]


class EdgeLayoutEngine:
    def __init__(self):
        self._last_key = None
        self._last_result: EdgeLayoutResult | None = None
        self._amp_cache: dict[str, float] = {}

    def compute(
        self,
        edges: list,
        elements_map: dict,
        style,
        scale_factor: float,
    ) -> EdgeLayoutResult:
        key = self._make_cache_key(edges, elements_map, style, scale_factor)
        if key == self._last_key and self._last_result is not None:
            return self._last_result

        base_min_len = float(getattr(style, "edge_min_length", 14.0))
        base_parallel_offset = float(getattr(style, "edge_parallel_offset", 8.0))
        base_endpoint_offset = float(getattr(style, "edge_endpoint_offset", 6.0))
        base_repulsion_distance = float(getattr(style, "edge_repulsion_distance", 18.0))
        base_repulsion_strength = float(getattr(style, "edge_repulsion_strength", 10.0))

        min_len = base_min_len if style.fixed_thickness else base_min_len * float(scale_factor)
        parallel_step = base_parallel_offset if style.fixed_thickness else base_parallel_offset * float(scale_factor)
        endpoint_step = base_endpoint_offset if style.fixed_thickness else base_endpoint_offset * float(scale_factor)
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
                tuple(sorted([edge.source_element_id, edge.target_element_id])), []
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
            src = elements_map.get(edge.source_element_id)
            dst = elements_map.get(edge.target_element_id)
            if not src or not dst:
                continue
            src_rect = QRectF(float(src.x1), float(src.y1), float(src.width), float(src.height))
            dst_rect = QRectF(float(dst.x1), float(dst.y1), float(dst.width), float(dst.height))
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

        for i, seg in enumerate(initial_segments):
            candidates = self._query_candidates(seg, grid, cell_size=repulsion_distance)
            if not candidates:
                continue
            p1, p2 = seg
            mid_i = mids[i]
            n_i = normals[i]
            for j in candidates:
                if j == i:
                    continue
                q1, q2 = initial_segments[j]
                d_sq = segment_distance_sq(p1, p2, q1, q2)
                if d_sq >= repulsion_distance_sq:
                    continue
                dist = math.sqrt(d_sq)
                influence = (repulsion_distance - dist) / repulsion_distance
                strength = repulsion_strength * influence
                mid_j = mids[j]
                vx = mid_i.x() - mid_j.x()
                vy = mid_i.y() - mid_j.y()
                dot = n_i.x() * vx + n_i.y() * vy
                sign = 1.0 if dot >= 0.0 else -1.0
                amplitudes[i] += strength * sign
                neighbor_counts[i] += 1

        edge_paths: dict[str, list[QPointF]] = {}
        for idx, edge_id in enumerate(edge_ids):
            p1, p2 = initial_segments[idx]
            if neighbor_counts[idx] == 0:
                edge_paths[edge_id] = [p1, p2]
                continue
            amplitude = amplitudes[idx]
            sign = None
            if bend_stability:
                sign = self._get_or_set_edge_sign(edge_by_id, edge_id)
            if amplitude == 0.0:
                base = repulsion_strength * 0.5
                amplitude = base * (sign if sign is not None else self._stable_sign(edge_id))
            cap = repulsion_strength * 2.0
            if amplitude > cap:
                amplitude = cap
            elif amplitude < -cap:
                amplitude = -cap
            amplitude = self._smooth_edge_amplitude(edge_id, amplitude, repulsion_smoothing)
            edge_paths[edge_id] = arc_points(p1, p2, amplitude)

        result = EdgeLayoutResult(edge_paths=edge_paths)
        self._last_key = key
        self._last_result = result
        return result

    def _stable_sign(self, edge_id: str) -> float:
        return 1.0 if sum(ord(c) for c in str(edge_id)) % 2 == 0 else -1.0

    def _make_cache_key(self, edges: list, elements_map: dict, style, scale_factor: float):
        relevant_element_ids = set()
        edge_sig = []
        for e in edges:
            edge_id = getattr(e, "id", None)
            if not edge_id:
                continue
            src = getattr(e, "source_element_id", "")
            dst = getattr(e, "target_element_id", "")
            et = getattr(e, "edge_type", "")
            et_val = et.value if hasattr(et, "value") else str(et)
            edge_sig.append((edge_id, src, dst, et_val))
            relevant_element_ids.add(src)
            relevant_element_ids.add(dst)
        edge_sig.sort()

        elem_sig = []
        for eid in sorted(relevant_element_ids):
            el = elements_map.get(eid)
            if not el:
                continue
            elem_sig.append(
                (
                    eid,
                    round(float(el.x1), 2),
                    round(float(el.y1), 2),
                    round(float(el.width), 2),
                    round(float(el.height), 2),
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
            round(float(scale_factor), 3),
        )

        return (tuple(edge_sig), tuple(elem_sig), style_sig)

    def _build_segment_grid(self, segments: list[tuple[QPointF, QPointF]], cell_size: float):
        grid: dict[tuple[int, int], list[int]] = {}
        if cell_size <= 0.0:
            return grid
        inv = 1.0 / cell_size
        for idx, (p1, p2) in enumerate(segments):
            min_x = min(p1.x(), p2.x())
            max_x = max(p1.x(), p2.x())
            min_y = min(p1.y(), p2.y())
            max_y = max(p1.y(), p2.y())
            x0 = int(math.floor(min_x * inv))
            x1 = int(math.floor(max_x * inv))
            y0 = int(math.floor(min_y * inv))
            y1 = int(math.floor(max_y * inv))
            for gx in range(x0, x1 + 1):
                for gy in range(y0, y1 + 1):
                    grid.setdefault((gx, gy), []).append(idx)
        return grid

    def _query_candidates(self, segment: tuple[QPointF, QPointF], grid: dict, cell_size: float) -> set[int]:
        if cell_size <= 0.0:
            return set()
        inv = 1.0 / cell_size
        p1, p2 = segment
        min_x = min(p1.x(), p2.x())
        max_x = max(p1.x(), p2.x())
        min_y = min(p1.y(), p2.y())
        max_y = max(p1.y(), p2.y())
        x0 = int(math.floor(min_x * inv))
        x1 = int(math.floor(max_x * inv))
        y0 = int(math.floor(min_y * inv))
        y1 = int(math.floor(max_y * inv))
        out: set[int] = set()
        for gx in range(x0 - 1, x1 + 2):
            for gy in range(y0 - 1, y1 + 2):
                for idx in grid.get((gx, gy), []):
                    out.add(idx)
        return out

    def _get_or_set_edge_sign(self, edge_by_id: dict, edge_id: str) -> float | None:
        e = edge_by_id.get(edge_id)
        if not e:
            return None
        props = getattr(e, "properties", None)
        if isinstance(props, dict):
            val = props.get("bend_sign", None)
            if val in (1, -1, 1.0, -1.0):
                return 1.0 if float(val) > 0 else -1.0
            s = self._stable_sign(edge_id)
            props["bend_sign"] = 1 if s > 0 else -1
            return s
        s = self._stable_sign(edge_id)
        try:
            e.properties = {"bend_sign": 1 if s > 0 else -1}
        except Exception:
            pass
        return s

    def _smooth_edge_amplitude(self, edge_id: str, target: float, alpha: float) -> float:
        a = max(0.0, min(1.0, float(alpha)))
        if a == 0.0:
            self._amp_cache[edge_id] = float(target)
            return target
        prev = self._amp_cache.get(edge_id, float(target))
        smoothed = prev * (1.0 - a) + float(target) * a
        self._amp_cache[edge_id] = float(smoothed)
        return smoothed
