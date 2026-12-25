"""Subject menu responsibility: labels."""

from __future__ import annotations
from .component import MenuComponent
from screen_selector.selector.domain.models import Edge, EdgeType, ScreenElement


class LabelsMenuActions(MenuComponent):
    def __init__(self, context):
        super().__init__(context)

    def _element_menu_label(self, element_id: str) -> str:
        element = getattr(self.context.selection_manager, "elements", {}).get(
            str(element_id or "")
        )
        if not isinstance(element, ScreenElement):
            return str(element_id or "")
        return str(element.name or element.display_id or element.id)

    def _edge_menu_label(self, edge: Edge) -> str:
        source = self.context._format_edge_endpoint(edge.source)
        target = self.context._format_edge_endpoint(edge.target)
        edge_type = (
            edge.edge_type.value
            if isinstance(edge.edge_type, EdgeType)
            else str(edge.edge_type)
        )
        return f"{source} -> {target} ({edge_type})"
