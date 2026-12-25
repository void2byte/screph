"""Evaluate a canvas presentation dependency graph without publishing UI state."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame,
    CanvasPresentationResolveRequest,
    CanvasPresentationSpec,
    CanvasPresentationStatus,
)


class CanvasPresentationGraphError(RuntimeError):
    """Raised when a presentation graph cannot be evaluated safely."""


@dataclass(frozen=True, slots=True)
class CanvasPresentationCacheEntry:
    """One resolved frame that may be committed to the runtime cache."""

    request: CanvasPresentationResolveRequest
    spec: CanvasPresentationSpec
    frame: CanvasPresentationFrame


@dataclass(frozen=True, slots=True)
class CanvasPresentationEvaluation:
    """A complete topologically ordered evaluation ready for one commit."""

    target_presentation_id: str
    order: tuple[str, ...]
    frames: Mapping[str, CanvasPresentationFrame]
    cache_entries: tuple[CanvasPresentationCacheEntry, ...]
    request_revision: int

    @property
    def target_frame(self) -> CanvasPresentationFrame:
        return self.frames[self.target_presentation_id]


class CanvasPresentationGraphEvaluator:
    """Resolve a descriptor DAG while keeping controller/UI state untouched.

    Cache reads are allowed during evaluation. Cache writes, controller frame
    replacement, pane updates and Qt signals are deliberately deferred to the
    controller's commit phase.
    """

    def __init__(self, *, resolver, cache) -> None:
        self._resolver = resolver
        self._cache = cache

    def evaluate(
        self,
        presentation_id: str,
        *,
        specs: Mapping[str, CanvasPresentationSpec],
        request_revision: int,
    ) -> CanvasPresentationEvaluation:
        target = str(presentation_id or "")
        if target not in specs:
            raise KeyError(target)

        frames: dict[str, CanvasPresentationFrame] = {}
        order: list[str] = []
        cache_entries: list[CanvasPresentationCacheEntry] = []
        visiting: set[str] = set()
        next_request_revision = int(request_revision)

        def visit(current_id: str) -> CanvasPresentationFrame:
            nonlocal next_request_revision
            existing = frames.get(current_id)
            if existing is not None:
                return existing
            if current_id in visiting:
                raise CanvasPresentationGraphError(
                    "Canvas presentation dependency cycle detected during evaluation"
                )
            spec = specs.get(current_id)
            if spec is None:
                raise CanvasPresentationGraphError(
                    f"Missing upstream presentation during evaluation: {current_id}"
                )

            visiting.add(current_id)
            try:
                frame = self._cache.get(spec)
                if frame is None:
                    if spec.status is CanvasPresentationStatus.READY:
                        for upstream_id in spec.upstream_presentation_ids:
                            visit(str(upstream_id))
                    next_request_revision += 1
                    request = CanvasPresentationResolveRequest(
                        presentation_id=spec.presentation_id,
                        source_revision=spec.source_revision,
                        context_revision=spec.context_revision,
                        content_revision=spec.content_revision,
                        descriptor_hash=spec.descriptor_hash,
                        request_revision=next_request_revision,
                    )
                    frame = self._resolver.resolve(
                        spec,
                        frame_lookup=frames.get,
                    )
                    cache_entries.append(
                        CanvasPresentationCacheEntry(request, spec, frame)
                    )
            finally:
                visiting.discard(current_id)

            if frame.presentation_id != spec.presentation_id:
                raise CanvasPresentationGraphError(
                    "Presentation resolver returned a frame for another descriptor"
                )
            frames[current_id] = frame
            order.append(current_id)
            return frame

        visit(target)
        return CanvasPresentationEvaluation(
            target_presentation_id=target,
            order=tuple(order),
            frames=MappingProxyType(dict(frames)),
            cache_entries=tuple(cache_entries),
            request_revision=next_request_revision,
        )
