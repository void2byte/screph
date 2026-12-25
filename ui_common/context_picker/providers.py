"""Explicit read-only seams supplied by the owner of a registered surface."""

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol, Sequence
from weakref import ref

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QWidget

from .candidates import alive
from .contracts import MAX_SELECTION, Observation, Rect, TargetRef


MAX_CANDIDATES = 64  # under the pointer


@dataclass(frozen=True)
class OwnerCandidate:
    identity: str
    surface_id: str
    label: str
    rect: QRect
    target: TargetRef
    capture: Callable[[], Observation] = field(compare=False, repr=False)

    def __post_init__(self):
        if (not isinstance(self.target, TargetRef) or not callable(self.capture)
                or not isinstance(self.rect, QRect)):
            raise ValueError("Invalid context candidate")
        for value, limit in ((self.identity, 2048), (self.surface_id, 256), (self.label, 1024)):
            if type(value) is not str or not value or len(value) > limit:
                raise ValueError("Invalid context candidate identity")
        Rect(self.rect.x(), self.rect.y(), self.rect.width(), self.rect.height())
        object.__setattr__(self, "rect", QRect(self.rect))

    def snapshot(self) -> Observation:
        result = self.capture()
        if (not isinstance(result, Observation) or result.target != self.target
                or result.surface_id != self.surface_id or result.status != "ready"):
            raise ValueError("Context target changed during capture")
        return result


class ContextProvider(Protocol):
    def targets_at(self, global_pos: QPoint, surface_id: str,
                   widget: QWidget) -> tuple[OwnerCandidate, ...]: ...

    def current_targets(self, surface_id: str) -> tuple[OwnerCandidate, ...]: ...

    def named_target(self, reference: Mapping[str, Any], surface_id: str) -> OwnerCandidate | None:
        """The object which a menu names as the owner's tools do. None: another owner knows this kind."""


class ProviderRegistry:
    """One owner per window; no plugin discovery or application imports."""

    def __init__(self):
        self._providers = {}

    def register(self, window: QWidget, provider: ContextProvider):
        if not alive(window):
            raise ValueError("A live context surface is required")
        self._providers[id(window)] = (ref(window), provider)

    def has_provider(self, window: QWidget) -> bool:
        entry = self._providers.get(id(window))
        return bool(entry and entry[0]() is window and alive(window))

    def clear(self):
        self._providers.clear()

    @staticmethod
    def _checked(candidates, surface_id, limit=MAX_CANDIDATES):
        if type(candidates) is not tuple or len(candidates) > limit:
            raise ValueError("Too many context candidates")
        identities = set()
        for candidate in candidates:
            if (not isinstance(candidate, OwnerCandidate) or candidate.surface_id != surface_id
                    or candidate.identity in identities):
                raise ValueError("Invalid owner context candidate")
            identities.add(candidate.identity)
        return candidates

    def at(self, point: QPoint, surface_id: str, widget: QWidget):
        for weak_window, provider in self._providers.values():
            window = weak_window()
            if alive(window) and (window is widget or window.isAncestorOf(widget)):
                return self._checked(provider.targets_at(point, surface_id, widget), surface_id)
        return ()

    def current(self, window: QWidget, surface_id: str):
        entry = self._providers.get(id(window))
        if entry is None or entry[0]() is not window or not alive(window):
            return ()
        return self._checked(entry[1].current_targets(surface_id), surface_id, MAX_SELECTION)

    def named(self, window: QWidget, surface_id: str, references: Sequence[Mapping[str, Any]]):
        entry = self._providers.get(id(window))
        if entry is None or entry[0]() is not window or not alive(window):
            return ()
        candidates = tuple(entry[1].named_target(reference, surface_id) for reference in references)
        return self._checked(candidates, surface_id, MAX_SELECTION)

    def observation_actions(self, window, observation):
        entry = self._providers.get(id(window))
        if entry is None or entry[0]() is not window or not alive(window):
            return None
        factory = getattr(entry[1], "observation_actions", None)
        return factory(observation) if callable(factory) else None
