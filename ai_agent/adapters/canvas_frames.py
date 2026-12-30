"""Agent attachment port over the canonical Canvas source owner."""

from __future__ import annotations

import uuid
from collections import OrderedDict
from copy import deepcopy
from dataclasses import replace

from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.application.canvas.source_snapshot import CanvasFrameSource

from ..chat.transient_images import AgentImageError, AgentTransientImage


class CanvasFrameAttachmentPort:
    def __init__(self, canvas):
        self.canvas = canvas
        self.source = CanvasFrameSource(canvas)
        self._references = OrderedDict()
        self._origins = {}

    def capture(self) -> AgentTransientImage:
        try:
            frame = self.source.freeze()
        except (ValueError, RuntimeError) as exc:
            raise AgentImageError(str(exc)) from exc
        image = AgentTransientImage(
            image_id=f"canvas-frame-{uuid.uuid4().hex}", width=frame.width,
            height=frame.height, rgba=frame.rgba, source=frame.provenance,
            label="Canvas source frame",
        )
        self._remember(image)
        while len(self._references) > 8:
            self._origins.pop(self._references.popitem(last=False)[0], None)
        return image

    def _remember(self, image: AgentTransientImage) -> None:
        self._references[image.image_id] = image.reference()
        self._origins[image.image_id] = {"revision": self.canvas.geometry_source_revision_token(),
                                         "properties": source_properties(self.canvas)}

    def reference(self, image_id: str) -> dict:
        """The frame shown on Canvas now, for what reads its pixels there."""
        reference = self.delivered(image_id)
        self.source.require_current(reference["source"])
        del reference["origin"]
        return reference

    def delivered(self, image_id: str) -> dict:
        """The frame the agent was given, whatever is shown now; ``origin`` ties new objects to it."""
        reference = self._references.get(image_id)
        if reference is None:
            raise AgentImageError("canvas.frame_source_unavailable")
        return {**deepcopy(reference), "origin": deepcopy(self._origins[image_id])}

    def require_current(self, image: AgentTransientImage) -> None:
        try:
            self.source.require_current(dict(image.source))
        except (ValueError, RuntimeError) as exc:
            raise AgentImageError(str(exc)) from exc

    def after_project_save(self, image: AgentTransientImage) -> AgentTransientImage:
        try:
            provenance = self.source.after_project_save(dict(image.source))
        except (ValueError, RuntimeError) as exc:
            raise AgentImageError(str(exc)) from exc
        updated = replace(image, source=provenance)
        self._remember(updated)
        return updated
