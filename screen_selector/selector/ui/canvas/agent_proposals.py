"""Borders which agents offer stand on the main Canvas until the person has decided."""

from __future__ import annotations

from PySide6.QtCore import QObject, Slot

from .companion_target import region_outline, shows_frame
from .embedded.proposal import install_proposal, show_proposal


class AgentProposals(QObject):
    """Only on the frame they are offered for. An applied change is drawn as the object itself."""

    def __init__(self, window, agent_view) -> None:
        super().__init__(window)
        self._window, self._agent_view = window, agent_view
        self._shown: tuple = ((), ())
        install_proposal(window.canvas_controller.view)
        agent_view.anchors_changed.connect(self.refresh)
        window.canvas_controller.source_image_changed.connect(self.refresh)

    @Slot()
    def refresh(self) -> None:
        source, before, after = self._window.canvas_controller.image_source, [], []
        for line in self._agent_view.lines:
            place = line.place
            if place.phase == "proposed" and not place.stale and shows_frame(
                    source, place.target, line.frame, place.source_size):
                before += map(_points, place.before_regions)
                after += map(_points, place.regions)
        shown = tuple(before), tuple(after)
        if shown != self._shown:
            self._shown = shown
            show_proposal(self._window.canvas_controller.view, *shown)


def _points(region) -> tuple[tuple[float, float], ...]:
    return tuple((point.x(), point.y()) for polygon in region_outline(region).toSubpathPolygons() for point in polygon)


__all__ = ["AgentProposals"]
