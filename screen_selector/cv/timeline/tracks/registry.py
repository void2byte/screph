from __future__ import annotations

from collections.abc import Callable

from .base import TimelineTrackProvider
from .models import TimelineTrackContext, TimelineTrackSlice


class TimelineTrackRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, TimelineTrackProvider] = {}

    def register(self, provider: TimelineTrackProvider) -> None:
        self._providers[provider.descriptor.track_id] = provider

    def unregister(self, track_id: str) -> None:
        self._providers.pop(track_id, None)

    def build_slices(
        self,
        context: TimelineTrackContext,
        *,
        provider_filter: Callable[[str], bool] | None = None,
    ) -> list[TimelineTrackSlice]:
        providers = sorted(
            self._providers.values(),
            key=lambda provider: (
                provider.descriptor.order,
                provider.descriptor.track_id,
            ),
        )
        slices: list[TimelineTrackSlice] = []
        for provider in providers:
            if provider_filter is not None and not provider_filter(provider.descriptor.track_id):
                continue
            multi_builder = getattr(provider, "build_slices", None)
            if callable(multi_builder):
                built = tuple(multi_builder(context) or ())
                if not all(isinstance(item, TimelineTrackSlice) for item in built):
                    raise TypeError(
                        f"Timeline provider {provider.descriptor.track_id!r} returned "
                        "a non-TimelineTrackSlice from build_slices()."
                    )
                slices.extend(built)
            else:
                slices.append(provider.build_slice(context))
        return slices
