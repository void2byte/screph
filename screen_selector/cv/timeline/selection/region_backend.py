from __future__ import annotations

from dataclasses import dataclass
from importlib.util import find_spec
from typing import Any

from .models import TimelineInterval, TimelineIntervalDraft


@dataclass(frozen=True, slots=True)
class TimelineSelectionRegionBackendCapabilities:
    backend_name: str
    supports_native_region_item: bool
    supports_resize_handles: bool
    supports_live_preview: bool


class TimelineSelectionRegionBackend:
    def __init__(
        self,
        capabilities: TimelineSelectionRegionBackendCapabilities,
    ) -> None:
        self._capabilities = capabilities

    @property
    def capabilities(self) -> TimelineSelectionRegionBackendCapabilities:
        return self._capabilities

    def create_draft(
        self,
        anchor_frame: int,
        current_frame: int,
    ) -> TimelineIntervalDraft:
        return TimelineIntervalDraft(
            anchor_frame=int(anchor_frame),
            current_frame=int(current_frame),
        )

    def create_interval(
        self,
        anchor_frame: int,
        current_frame: int,
    ) -> TimelineInterval:
        return self.create_draft(anchor_frame, current_frame).to_interval()

    def native_region_item_class(self) -> type[Any] | None:
        return None


class PyqtgraphSelectionRegionBackend(TimelineSelectionRegionBackend):
    def __init__(self) -> None:
        if find_spec("pyqtgraph") is None:
            raise RuntimeError("pyqtgraph is required for timeline selection backend")
        from pyqtgraph import LinearRegionItem

        self._linear_region_item_class = LinearRegionItem
        super().__init__(
            TimelineSelectionRegionBackendCapabilities(
                backend_name="pyqtgraph",
                supports_native_region_item=True,
                supports_resize_handles=True,
                supports_live_preview=True,
            )
        )

    def native_region_item_class(self) -> type[Any] | None:
        return self._linear_region_item_class


def build_timeline_selection_region_backend() -> TimelineSelectionRegionBackend:
    return PyqtgraphSelectionRegionBackend()
