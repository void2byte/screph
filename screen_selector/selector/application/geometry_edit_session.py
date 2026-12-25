"""Draft geometry editing without publishing intermediate revisions."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Iterable

from screen_selector.selector.domain.models import ScreenElement


@dataclass(frozen=True, slots=True)
class ElementGeometrySnapshot:
    x1: int
    y1: int
    x2: int
    y2: int
    geometry_type: str
    geometry_data: object
    geometry_closed: bool | None
    geometry_revision: int
    geometry_revision_present: bool = True

    @classmethod
    def capture(cls, element: ScreenElement) -> "ElementGeometrySnapshot":
        return cls(
            x1=int(element.x1),
            y1=int(element.y1),
            x2=int(element.x2),
            y2=int(element.y2),
            geometry_type=str(getattr(element, "geometry_type", "rect") or "rect"),
            geometry_data=copy.deepcopy(getattr(element, "geometry_data", None)),
            geometry_closed=getattr(element, "_geometry_closed", None),
            geometry_revision=int(element.geometry_revision),
            geometry_revision_present=(
                not isinstance(getattr(element, "properties", None), Mapping)
                or "geometry_revision" in element.properties
            ),
        )

    def restore(self, element: ScreenElement) -> None:
        element.x1 = self.x1
        element.y1 = self.y1
        element.x2 = self.x2
        element.y2 = self.y2
        setattr(element, "geometry_type", self.geometry_type)
        if self.geometry_data is None:
            if hasattr(element, "geometry_data"):
                delattr(element, "geometry_data")
        else:
            setattr(element, "geometry_data", copy.deepcopy(self.geometry_data))
        element._geometry_closed = self.geometry_closed
        element.geometry_revision = self.geometry_revision
        if not self.geometry_revision_present:
            element.properties.pop("geometry_revision", None)

    def apply_translation(
        self,
        element: ScreenElement,
        dx: float,
        dy: float,
    ) -> None:
        """Apply one drag delta from the immutable gesture boundary."""

        offset_x = float(dx)
        offset_y = float(dy)
        if self.geometry_type in {"polygon", "path"} and self.geometry_data:
            translated_points = [
                (float(x) + offset_x, float(y) + offset_y)
                for x, y in self.geometry_data
            ]
            element.geometry_type = self.geometry_type
            element.geometry_data = translated_points
            xs = [point[0] for point in translated_points]
            ys = [point[1] for point in translated_points]
            element.x1 = int(min(xs))
            element.y1 = int(min(ys))
            element.x2 = int(max(xs))
            element.y2 = int(max(ys))
            element._geometry_closed = self.geometry_closed
        else:
            element.x1 = int(self.x1 + offset_x)
            element.y1 = int(self.y1 + offset_y)
            element.x2 = element.x1 + (self.x2 - self.x1)
            element.y2 = element.y1 + (self.y2 - self.y1)
            element.geometry_type = self.geometry_type
        element.geometry_revision = self.geometry_revision

    def differs_from(self, element: ScreenElement) -> bool:
        current = self.capture(element)
        return (
            self.x1,
            self.y1,
            self.x2,
            self.y2,
            self.geometry_type,
            self.geometry_data,
            self.geometry_closed,
        ) != (
            current.x1,
            current.y1,
            current.x2,
            current.y2,
            current.geometry_type,
            current.geometry_data,
            current.geometry_closed,
        )


@dataclass(slots=True)
class GeometryEditSession:
    primary_element_id: str
    original_context: object
    snapshots: dict[str, ElementGeometrySnapshot] = field(default_factory=dict)
    context_impacts: dict[str, bool] = field(default_factory=dict)
    draft_changed: bool = False


@dataclass(frozen=True, slots=True)
class GeometryCommitResult:
    primary_element_id: str
    changed_element_ids: tuple[str, ...]
    original_context: object


class GeometryEditSessionManager:
    def __init__(self) -> None:
        self._session: GeometryEditSession | None = None

    @property
    def session(self) -> GeometryEditSession | None:
        return self._session

    @property
    def has_pending_changes(self) -> bool:
        return bool(self._session is not None and self._session.draft_changed)

    def begin(
        self,
        element: ScreenElement,
        *,
        original_context: object,
        related_elements: Iterable[ScreenElement] = (),
    ) -> GeometryEditSession:
        if self._session is not None:
            if self._session.primary_element_id != str(element.id):
                raise RuntimeError("another_geometry_edit_session_is_pending")
            self.register_elements(related_elements)
            return self._session
        session = GeometryEditSession(
            primary_element_id=str(element.id),
            original_context=original_context,
        )
        self._session = session
        self.register_elements((element, *tuple(related_elements)))
        return session

    def register_elements(self, elements: Iterable[ScreenElement]) -> None:
        if self._session is None:
            return
        for element in elements:
            element_id = str(getattr(element, "id", "") or "")
            if element_id and element_id not in self._session.snapshots:
                self._session.snapshots[element_id] = ElementGeometrySnapshot.capture(
                    element
                )

    def mark_draft_changed(self) -> bool:
        if self._session is None:
            return False
        self._session.draft_changed = True
        return True

    def refresh_draft_changed(self, elements: dict[str, ScreenElement]) -> bool:
        """Recompute whether the session differs from its committed boundary."""
        if self._session is None:
            return False
        self._session.draft_changed = any(
            element is not None and snapshot.differs_from(element)
            for element_id, snapshot in self._session.snapshots.items()
            if (element := elements.get(element_id)) is not None
        )
        if not self._session.draft_changed:
            self._session.context_impacts.clear()
        return self._session.draft_changed

    def set_context_impacts(self, impacts: object) -> bool:
        """Freeze refresh choices while the edited element is still selected.

        Selection changes are one of the events that finalize a geometry edit.
        By that point the global selection may already point at the next element,
        so querying the CV panel during finalization can describe the wrong ROI.
        """
        if self._session is None:
            return False
        source = dict(impacts or {}) if isinstance(impacts, dict) else {}
        self._session.context_impacts = {
            str(target): bool(affected) for target, affected in source.items()
        }
        return True

    def rollback(self, elements: dict[str, ScreenElement]) -> tuple[str, ...]:
        session = self._session
        self._session = None
        if session is None:
            return ()
        restored: list[str] = []
        for element_id, snapshot in session.snapshots.items():
            element = elements.get(element_id)
            if element is None:
                continue
            snapshot.restore(element)
            restored.append(element_id)
        return tuple(restored)

    def commit(self, elements: dict[str, ScreenElement]) -> GeometryCommitResult | None:
        session = self._session
        self._session = None
        if session is None:
            return None
        changed: list[str] = []
        for element_id, snapshot in session.snapshots.items():
            element = elements.get(element_id)
            if element is None or not snapshot.differs_from(element):
                continue
            element.geometry_revision = snapshot.geometry_revision + 1
            changed.append(element_id)
        return GeometryCommitResult(
            primary_element_id=session.primary_element_id,
            changed_element_ids=tuple(changed),
            original_context=session.original_context,
        )

    def clear(self) -> None:
        self._session = None
