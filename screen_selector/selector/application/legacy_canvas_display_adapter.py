"""Explicit compatibility boundary for pre-presentation canvas display images."""

from __future__ import annotations


class LegacyCanvasDisplayAdapter:
    """Publish one global display raster for isolated legacy hosts and tests.

    The production selector owns display rasters through pane presentations and
    must never instantiate this adapter against the same projection hub.
    """

    def __init__(self, *, projection_hub=None, canvas_view=None) -> None:
        if projection_hub is None and canvas_view is None:
            raise ValueError("projection_hub or canvas_view is required")
        self._projection_hub = projection_hub
        self._canvas_view = canvas_view
        if projection_hub is not None:
            projection_hub.claim_legacy_display_owner(self)

    def publish(
        self,
        image: object | None,
        *,
        active: bool,
        source_revision: int | None = None,
    ) -> bool:
        if self._projection_hub is not None:
            return bool(
                self._projection_hub._publish_legacy_display_image(
                    self,
                    image,
                    active=active,
                    source_revision=source_revision,
                )
            )
        setter = getattr(self._canvas_view, "set_display_image", None)
        if not callable(setter):
            return False
        setter(image, active=active)
        return True
