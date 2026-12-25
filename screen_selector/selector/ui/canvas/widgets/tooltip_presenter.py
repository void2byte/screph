"""Badge hit testing and tooltip text for a prepared pane projection."""

from PySide6.QtCore import QPointF, QRectF

from screen_selector.selector.ui.canvas.dataset_nodes import dataset_nodes_for_scale


class CanvasTooltipPresenter:
    def _authoring_tooltip_at(self, view, widget_pos):
        if not view._layer_visible("annotations"):
            return ""
        from screen_selector.selector.ui.canvas.rendering.dataset_presentation import (
            dataset_presentation,
        )
        from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
            order_containing_frames,
        )
        from PySide6.QtCore import QCoreApplication

        element_id = view.element_renderer.dataset_badge_at(widget_pos)
        if not element_id:
            pos = view.map_widget_to_canvas(widget_pos)
            elements = dataset_nodes_for_scale(view.elements_to_draw, scale=view.scale_factor)
            for item in elements.values():
                if (
                    item.properties.get("canvas_dataset_node")
                    and not item.properties.get("canvas_dataset_anchor")
                    and QRectF(item.x1, item.y1, item.width, item.height).contains(pos)
                ):
                    return str(item.name)
            candidates = order_containing_frames(
                item
                for item in elements.values()
                if not item.properties.get("canvas_dataset_node")
                and item.geometry_v1.contains_point((pos.x(), pos.y()))
            )
            element_id = str(candidates[0].id) if candidates else ""
        item = view.elements_to_draw.get(element_id)
        if item is None:
            return ""
        info = dataset_presentation(item)
        details = [info.caption if info else str(item.name or item.id)]
        metadata = view.authoring_annotations.get(element_id, {})
        if metadata.get("foreign"):
            details.append(
                QCoreApplication.translate(
                    "CanvasAuthoring", "Другое изображение · доступен просмотр и связи"
                )
            )
        if metadata.get("cv_label"):
            details.append("CV · " + metadata["cv_label"])
            if metadata.get("saved"):
                details.append(
                    QCoreApplication.translate("CanvasAuthoring", "Результат сохранён")
                )
            if metadata.get("applied"):
                details.append(
                    QCoreApplication.translate("CanvasAuthoring", "Разметка применена")
                )
        return "\n".join(details)

    def _cv_context_tooltip_at(self, view, widget_pos) -> str:
        if not view._layer_visible("annotations") or not view.cv_context_annotations:
            return ""
        scale = view.scale_factor
        canvas_point = QPointF(
            float(widget_pos.x()) / scale,
            float(widget_pos.y()) / scale,
        )
        for element_id, tooltip in reversed(tuple(view.cv_context_annotations.items())):
            element = view.elements_to_draw.get(str(element_id))
            if element is None:
                continue
            badge_rect = view.element_renderer.cv_badge_rect(
                element,
                scale_factor=scale,
            )
            if badge_rect.contains(canvas_point):
                return str(tooltip or "")
        return ""
