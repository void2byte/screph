"""Agent attachment port over the canonical Canvas source owner."""

from __future__ import annotations

import uuid
from collections import OrderedDict
from copy import deepcopy
from dataclasses import replace

from screen_selector.selector.application.canvas.source_snapshot import CanvasFrameSource

from ..chat.transient_images import AgentImageError, AgentTransientImage


class CanvasFrameAttachmentPort:
    def __init__(self, canvas):
        self.source = CanvasFrameSource(canvas)
        self._references = OrderedDict()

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
        self._references[image.image_id] = image.reference()
        while len(self._references) > 8:
            self._references.popitem(last=False)
        return image

    def reference(self, image_id: str) -> dict:
        reference = self._references.get(image_id)
        if reference is None:
            raise AgentImageError("canvas.frame_source_unavailable")
        self.source.require_current(reference["source"])
        return deepcopy(reference)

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
        self._references[image.image_id] = updated.reference()
        return updated
