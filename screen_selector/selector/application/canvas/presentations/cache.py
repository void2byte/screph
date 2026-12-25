"""Bounded runtime-only LRU cache for resolved presentation frames."""

from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager

from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame,
    CanvasPresentationResolveRequest,
    CanvasPresentationSpec,
)


class CanvasPresentationCache:
    def __init__(
        self, *, max_entries: int = 32, max_bytes: int = 256 * 1024 * 1024
    ) -> None:
        self.max_entries = max(1, int(max_entries))
        self.max_bytes = max(1, int(max_bytes))
        self._items: OrderedDict[
            tuple[int, str], tuple[CanvasPresentationFrame, int]
        ] = OrderedDict()
        self._bytes = 0
        self._leases: dict[tuple[int, str], int] = {}

    @staticmethod
    def key(spec: CanvasPresentationSpec) -> tuple[int, str]:
        return spec.source_revision, spec.descriptor_hash

    def get(self, spec: CanvasPresentationSpec) -> CanvasPresentationFrame | None:
        key = self.key(spec)
        value = self._items.pop(key, None)
        if value is None:
            return None
        self._items[key] = value
        return value[0]

    def put(
        self,
        request: CanvasPresentationResolveRequest,
        spec: CanvasPresentationSpec,
        frame: CanvasPresentationFrame,
    ) -> bool:
        if (
            request.presentation_id != spec.presentation_id
            or request.source_revision != spec.source_revision
            or request.context_revision != spec.context_revision
            or request.content_revision != spec.content_revision
            or request.descriptor_hash != spec.descriptor_hash
            or frame.presentation_id != spec.presentation_id
            or frame.source_revision != spec.source_revision
            or frame.context_revision != spec.context_revision
            or frame.content_revision != spec.content_revision
        ):
            return False
        key = self.key(spec)
        old = self._items.pop(key, None)
        if old:
            self._bytes -= old[1]
        size = self._estimate(frame)
        self._items[key] = (frame, size)
        self._bytes += size
        self._trim()
        return key in self._items

    def clear_source(self, source_revision: int) -> None:
        self._remove_matching(lambda key, _frame: key[0] == int(source_revision))

    def clear_presentation(self, presentation_id: str) -> None:
        self._remove_matching(
            lambda _key, frame: frame.presentation_id == presentation_id
        )

    def clear(self) -> None:
        self._items.clear()
        self._bytes = 0
        self._leases.clear()

    @contextmanager
    def lease(self, spec: CanvasPresentationSpec):
        """Keep a resolved frame resident while a background consumer uses it."""
        key = self.key(spec)
        frame = self.get(spec)
        if frame is None:
            yield None
            return
        self._leases[key] = self._leases.get(key, 0) + 1
        try:
            yield frame
        finally:
            remaining = self._leases.get(key, 0) - 1
            if remaining > 0:
                self._leases[key] = remaining
            else:
                self._leases.pop(key, None)
            self._trim()

    def _trim(self) -> None:
        while self._items and (
            len(self._items) > self.max_entries or self._bytes > self.max_bytes
        ):
            evictable = next(
                (key for key in self._items if not self._leases.get(key)),
                None,
            )
            if evictable is None:
                return
            _frame, size = self._items.pop(evictable)
            self._bytes -= size

    def _remove_matching(self, predicate) -> None:
        for key, (frame, size) in tuple(self._items.items()):
            if predicate(key, frame):
                self._items.pop(key)
                self._leases.pop(key, None)
                self._bytes -= size

    @staticmethod
    def _estimate(frame: CanvasPresentationFrame) -> int:
        total = 0
        seen: set[int] = set()
        for payload in (
            frame.material_payload,
            frame.display_payload,
            frame.material_display_payload,
            *frame.display_layers,
        ):
            if payload is None or id(payload) in seen:
                continue
            seen.add(id(payload))
            size_in_bytes = getattr(payload, "sizeInBytes", None)
            if callable(size_in_bytes):
                total += int(size_in_bytes())
            else:
                total += int(getattr(payload, "nbytes", 0) or 0)
        return max(1, total)
