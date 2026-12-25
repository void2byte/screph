"""Qt-free object-marquee selection for the Selector canvas."""

from __future__ import annotations

from dataclasses import dataclass
from math import floor
from time import perf_counter_ns
from typing import Iterable, Literal

from screen_selector.selector.domain.geometry import GeometryBounds, GeometryV1
from screen_selector.selector.domain.selection_subject import SelectionSubject


SelectionSetOperation = Literal["replace", "add", "subtract"]


@dataclass(frozen=True, slots=True)
class ObjectMarqueeContextToken:
    """Identity of the canvas material on which one marquee gesture started."""

    pane_id: str
    presentation_id: str
    presentation_revision: int
    material_revision: int
    applied_pipeline_revision: int
    source_token: str
    source_revision: int
    context_revision: int
    project_generation: int
    interaction_revision: int

    def __post_init__(self) -> None:
        for name in ("pane_id", "presentation_id", "source_token"):
            value = str(getattr(self, name) or "").strip()
            if not value:
                raise ValueError(f"Object marquee {name} must be non-empty.")
            object.__setattr__(self, name, value)
        for name in (
            "presentation_revision",
            "material_revision",
            "applied_pipeline_revision",
            "source_revision",
            "context_revision",
            "project_generation",
            "interaction_revision",
        ):
            value = int(getattr(self, name))
            if value < 0:
                raise ValueError(f"Object marquee {name} must be non-negative.")
            object.__setattr__(self, name, value)


@dataclass(frozen=True)
class SelectionBounds:
    left: float
    top: float
    right: float
    bottom: float

    @classmethod
    def from_points(
        cls,
        first: tuple[float, float],
        second: tuple[float, float],
    ) -> "SelectionBounds":
        return cls(
            min(float(first[0]), float(second[0])),
            min(float(first[1]), float(second[1])),
            max(float(first[0]), float(second[0])),
            max(float(first[1]), float(second[1])),
        )

    def as_rect(self) -> tuple[float, float, float, float]:
        return self.left, self.top, self.right, self.bottom

    def to_geometry(self, *, coordinate_space: str = "screenshot_raw_px") -> GeometryV1:
        return GeometryV1.rect(
            GeometryBounds(self.left, self.top, self.right, self.bottom),
            coordinate_space=coordinate_space,
        )


@dataclass(frozen=True)
class SelectionCandidate:
    subject: SelectionSubject
    bounds: SelectionBounds
    geometry: GeometryV1 | None = None

    def __post_init__(self) -> None:
        if self.geometry is None:
            object.__setattr__(self, "geometry", self.bounds.to_geometry())

    @property
    def precise_geometry(self) -> GeometryV1:
        geometry = self.geometry
        if geometry is None:  # Defensive for non-dataclass compatibility proxies.
            return self.bounds.to_geometry()
        return geometry


@dataclass(frozen=True)
class ObjectMarqueePreview:
    bounds: SelectionBounds
    operation: SelectionSetOperation
    matched: tuple[SelectionCandidate, ...]
    result: tuple[SelectionSubject, ...]
    active: bool
    source_count: int = 0
    candidate_count: int = 0
    exact_count: int = 0
    evaluation_duration_ns: int = 0


class _GestureCandidateIndex:
    """Small uniform grid built once for one pointer gesture."""

    def __init__(
        self,
        candidates: Iterable[SelectionCandidate],
        *,
        cell_size: float = 128.0,
    ) -> None:
        self._candidates = tuple(candidates)
        self._cell_size = max(16.0, float(cell_size))
        self._cells: dict[tuple[int, int], list[int]] = {}
        self._oversized: list[int] = []
        for index, candidate in enumerate(self._candidates):
            cell_range = self._cell_range(candidate.bounds)
            if self._cell_count(cell_range) > 256:
                self._oversized.append(index)
                continue
            for cell in self._cells_for_range(cell_range):
                self._cells.setdefault(cell, []).append(index)

    @property
    def size(self) -> int:
        return len(self._candidates)

    def query(self, bounds: SelectionBounds) -> tuple[SelectionCandidate, ...]:
        indexes: set[int] = set(self._oversized)
        cell_range = self._cell_range(bounds)
        if self._cell_count(cell_range) <= max(64, len(self._cells) * 2):
            cells = self._cells_for_range(cell_range)
        else:
            left, right, top, bottom = cell_range
            cells = (
                cell
                for cell in self._cells
                if left <= cell[0] <= right and top <= cell[1] <= bottom
            )
        for cell in cells:
            indexes.update(self._cells.get(cell, ()))
        return tuple(self._candidates[index] for index in sorted(indexes))

    def _cell_range(
        self,
        bounds: SelectionBounds,
    ) -> tuple[int, int, int, int]:
        return (
            floor(bounds.left / self._cell_size),
            floor(bounds.right / self._cell_size),
            floor(bounds.top / self._cell_size),
            floor(bounds.bottom / self._cell_size),
        )

    @staticmethod
    def _cell_count(cell_range: tuple[int, int, int, int]) -> int:
        left, right, top, bottom = cell_range
        return (right - left + 1) * (bottom - top + 1)

    @staticmethod
    def _cells_for_range(cell_range: tuple[int, int, int, int]):
        left, right, top, bottom = cell_range
        for cell_y in range(top, bottom + 1):
            for cell_x in range(left, right + 1):
                yield cell_x, cell_y


class ObjectMarqueeSession:
    """Calculate preview and one final SelectionSet value for a drag."""

    def __init__(
        self,
        *,
        start: tuple[float, float],
        candidates: Iterable[SelectionCandidate],
        context_token: ObjectMarqueeContextToken,
        existing_selection: Iterable[SelectionSubject] = (),
        operation: SelectionSetOperation = "replace",
        activation_distance: float = 4.0,
    ) -> None:
        if operation not in {"replace", "add", "subtract"}:
            raise ValueError(f"Unsupported SelectionSet operation: {operation}")
        self.start = float(start[0]), float(start[1])
        self.context_token = context_token
        self.operation = operation
        self.activation_distance = max(0.0, float(activation_distance))
        self._existing = _ordered_subjects(existing_selection)
        candidate_snapshot = tuple(candidates)
        self._candidate_revision = _candidate_revision(candidate_snapshot)
        # Candidate scope is defined by the active Canvas projection.  Geometry
        # source_revision is provenance, not visibility: persisted elements can
        # legitimately carry a stable image hash while newly created elements
        # carry the current runtime token.
        self._index = _GestureCandidateIndex(candidate_snapshot)
        self._preview = self.update(self.start)

    @property
    def preview(self) -> ObjectMarqueePreview:
        return self._preview

    def matches_current_state(
        self,
        *,
        context_token: ObjectMarqueeContextToken,
        candidates: Iterable[SelectionCandidate],
        existing_selection: Iterable[SelectionSubject],
    ) -> bool:
        """Reject commit when the gesture snapshot no longer describes Canvas."""

        return (
            context_token == self.context_token
            and _candidate_revision(candidates) == self._candidate_revision
            and _ordered_subjects(existing_selection) == self._existing
        )

    def update(self, current: tuple[float, float]) -> ObjectMarqueePreview:
        started_ns = perf_counter_ns()
        current_point = float(current[0]), float(current[1])
        bounds = SelectionBounds.from_points(self.start, current_point)
        active = max(
            abs(current_point[0] - self.start[0]),
            abs(current_point[1] - self.start[1]),
        ) >= self.activation_distance
        matched = ()
        candidates = ()
        if active:
            candidates = self._index.query(bounds)
            marquee_cache: dict[tuple[str, str], GeometryV1] = {}
            matched = tuple(
                candidate
                for candidate in candidates
                if _candidate_matches(
                    bounds,
                    candidate,
                    marquee_cache=marquee_cache,
                )
            )
        result = _apply_operation(
            self._existing,
            (candidate.subject for candidate in matched),
            self.operation,
        )
        self._preview = ObjectMarqueePreview(
            bounds=bounds,
            operation=self.operation,
            matched=matched,
            result=result,
            active=active,
            source_count=self._index.size,
            candidate_count=len(candidates),
            exact_count=len(candidates),
            evaluation_duration_ns=perf_counter_ns() - started_ns,
        )
        return self._preview


def _apply_operation(
    existing: Iterable[SelectionSubject],
    matched: Iterable[SelectionSubject],
    operation: SelectionSetOperation,
) -> tuple[SelectionSubject, ...]:
    before = _ordered_subjects(existing)
    found = _ordered_subjects(matched)
    if operation == "replace":
        return found
    if operation == "add":
        return _ordered_subjects((*before, *found))
    removed = set(found)
    return tuple(subject for subject in before if subject not in removed)


def _candidate_matches(
    bounds: SelectionBounds,
    candidate: SelectionCandidate,
    *,
    marquee_cache: dict[tuple[str, str], GeometryV1] | None = None,
) -> bool:
    geometry = candidate.precise_geometry
    context_key = geometry.coordinate_space, geometry.source_revision
    marquee = (
        marquee_cache.get(context_key) if marquee_cache is not None else None
    )
    if marquee is None:
        marquee = GeometryV1.rect(
            GeometryBounds(bounds.left, bounds.top, bounds.right, bounds.bottom),
            coordinate_space=geometry.coordinate_space,
            source_revision=geometry.source_revision,
        )
        if marquee_cache is not None:
            marquee_cache[context_key] = marquee
    return marquee.contains_geometry(geometry)


def _ordered_subjects(
    subjects: Iterable[SelectionSubject],
) -> tuple[SelectionSubject, ...]:
    result: list[SelectionSubject] = []
    seen: set[SelectionSubject] = set()
    for subject in subjects:
        if subject in seen:
            continue
        seen.add(subject)
        result.append(subject)
    return tuple(result)


def _candidate_revision(
    candidates: Iterable[SelectionCandidate],
) -> tuple[tuple[SelectionSubject, int], ...]:
    return tuple(
        (candidate.subject, candidate.precise_geometry.deterministic_revision)
        for candidate in candidates
    )


__all__ = [
    "ObjectMarqueeContextToken",
    "ObjectMarqueePreview",
    "ObjectMarqueeSession",
    "SelectionBounds",
    "SelectionCandidate",
]
