"""Pure placement primitives for Canvas dataset captions.

Coordinates passed to this module are device coordinates.  Keeping the
collision policy independent of Qt makes dense scenes cheap to validate and
easy to test at large object counts.
"""

from __future__ import annotations

from dataclasses import dataclass
from heapq import nsmallest
from typing import Iterable


@dataclass(frozen=True, slots=True)
class LabelCandidate:
    key: str
    anchor: tuple[float, float, float, float]
    size: tuple[float, float]
    compact_size: tuple[float, float]
    priority: int = 0


@dataclass(frozen=True, slots=True)
class LabelPlacement:
    key: str
    rect: tuple[float, float, float, float]
    compact: bool
    priority: int
    visible: bool = True


def _overlap(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def _clamp(
    rect: tuple[float, float, float, float], viewport: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    x, y, w, h = rect
    vx, vy, vw, vh = viewport
    w = min(max(0.0, w), max(0.0, vw))
    h = min(max(0.0, h), max(0.0, vh))
    return (
        max(vx, min(x, vx + max(0.0, vw - w))),
        max(vy, min(y, vy + max(0.0, vh - h))),
        w,
        h,
    )


def place_labels(
    candidates: Iterable[LabelCandidate],
    viewport: tuple[float, float, float, float],
    *,
    gap: float = 3.0,
    max_visible: int = 128,
) -> tuple[LabelPlacement, ...]:
    """Place labels greedily by priority, compacting crowded candidates.

    Ordinary labels are capped so repaint cost stays bounded in huge scenes;
    positive-priority labels (active/hovered) are always attempted.
    """

    vx, vy, vw, vh = viewport
    placed: list[LabelPlacement] = []
    bins: dict[tuple[int, int], list[tuple[float, float, float, float]]] = {}
    cell_size = 64.0
    visible_count = 0

    def bin_keys(rect: tuple[float, float, float, float]):
        x, y, w, h = rect
        first_x = int((x - vx) // cell_size)
        first_y = int((y - vy) // cell_size)
        last_x = int((x + max(0.0, w) - vx) // cell_size)
        last_y = int((y + max(0.0, h) - vy) // cell_size)
        return (
            (ix, iy)
            for ix in range(first_x, last_x + 1)
            for iy in range(first_y, last_y + 1)
        )

    candidate_list = list(candidates)
    priority_candidates = sorted(
        (item for item in candidate_list if item.priority > 0),
        key=lambda item: (-item.priority, item.key),
    )
    ordinary_candidates = nsmallest(
        max(0, int(max_visible)),
        (item for item in candidate_list if item.priority <= 0),
        key=lambda item: item.key,
    )
    selected_candidates = priority_candidates + ordinary_candidates
    selected_keys = {item.key for item in selected_candidates}
    for candidate in sorted(
        selected_candidates, key=lambda item: (-item.priority, item.key)
    ):
        if candidate.priority <= 0 and visible_count >= max(0, int(max_visible)):
            placed.append(
                LabelPlacement(
                    candidate.key, (0.0, 0.0, 0.0, 0.0), True, candidate.priority, False
                )
            )
            continue
        ax, ay, aw, ah = candidate.anchor
        intersects_viewport = (
            ax < vx + vw and vx < ax + aw and ay < vy + vh and vy < ay + ah
        )
        if not intersects_viewport and candidate.priority <= 0:
            placed.append(
                LabelPlacement(
                    candidate.key, (0.0, 0.0, 0.0, 0.0), True, candidate.priority, False
                )
            )
            continue
        options = []
        for compact, (w, h) in (
            (False, candidate.size),
            (True, candidate.compact_size),
        ):
            options.extend(
                (
                    (ax, ay - h - gap, w, h),
                    (ax, ay + ah + gap, w, h),
                    (ax + aw + gap, ay, w, h),
                    (ax - w - gap, ay, w, h),
                )
            )
            if compact:
                break
        selected = None
        selected_compact = False
        for index, option in enumerate(options):
            compact = index >= 4
            candidate_rect = _clamp(option, viewport)
            nearby = {
                rect for key in bin_keys(candidate_rect) for rect in bins.get(key, ())
            }
            if not any(_overlap(candidate_rect, rect) for rect in nearby):
                selected, selected_compact = candidate_rect, compact
                break
        if selected is None:
            placed.append(
                LabelPlacement(
                    candidate.key, (0.0, 0.0, 0.0, 0.0), True, candidate.priority, False
                )
            )
            continue
        placement = LabelPlacement(
            candidate.key, selected, selected_compact, candidate.priority
        )
        placed.append(placement)
        visible_count += 1
        for key in bin_keys(selected):
            bins.setdefault(key, []).append(selected)
    for candidate in candidate_list:
        if candidate.key not in selected_keys:
            placed.append(
                LabelPlacement(
                    candidate.key, (0.0, 0.0, 0.0, 0.0), True, candidate.priority, False
                )
            )
    return tuple(placed)


__all__ = ["LabelCandidate", "LabelPlacement", "place_labels"]
