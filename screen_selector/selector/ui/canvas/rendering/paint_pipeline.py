"""Ordered paint pipeline for the pane's borrowed projection and local aids."""

from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen

from .view_aid_registry import IMAGE_EDIT_LAYER


class CanvasPaintPipeline:
    def paint(self, view, event):
        """Main drawing logic taking scale into account (scrolling through QScrollArea)."""

        widget_painter = QPainter(view)
        try:
            widget_painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if view._raster_surface.inspection_active:
                # This evidence has its own geometry and no canonical annotations,
                # selection aids, CV overlays or interactive projection.
                widget_painter.scale(view.scale_factor, view.scale_factor)
                view.base_image_renderer.draw(
                    widget_painter,
                    view._raster_surface.paint_pixmap(),
                    scale=view.scale_factor,
                    interpolation_policy=view.interpolation_policy,
                )
                return
            # widget_painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

            has_base_pixmap = view._raster_surface.has_source
            if not has_base_pixmap:
                widget_painter.fillRect(view.rect(), Qt.GlobalColor.lightGray)
                widget_painter.setPen(Qt.GlobalColor.black)
                widget_painter.drawText(
                    view.rect(),
                    Qt.AlignmentFlag.AlignCenter,
                    QCoreApplication.translate("CanvasPaneWidget", "Нет изображения"),
                )

            # Scale the drawing; panning is done by QScrollArea, so translate is not used
            widget_painter.scale(view.scale_factor, view.scale_factor)

            highlighted_ids = set(getattr(view, "frame_markup_highlight_ids", ()))
            if view.source_node_highlight_id:
                highlighted_ids.add(view.source_node_highlight_id)

            grid_after_layer = "cv" if view._layer_visible("cv") else "base"
            reveal_path = view.frame_fill_reveal_path()
            # Only this part of the pane is repainted (scroll strips, overlays).
            dirty = QRectF(event.rect())
            exposed_rect = QRectF(
                dirty.x() / view.scale_factor,
                dirty.y() / view.scale_factor,
                dirty.width() / view.scale_factor,
                dirty.height() / view.scale_factor,
            )
            # An image shown cropped to its markup: the image layers stay
            # inside the rectangle; markup and view aids are not clipped.
            crop_rect = view.image_crop_rect()
            for layer_id in view.canvas_layer_states:
                if not view._layer_visible(layer_id):
                    continue
                widget_painter.save()
                if crop_rect is not None and layer_id in ("base", "cv"):
                    widget_painter.setClipRect(crop_rect)
                widget_painter.setOpacity(view._layer_opacity(layer_id))
                self.draw_layer(
                    view,
                    widget_painter,
                    layer_id,
                    has_base_pixmap=has_base_pixmap,
                    highlighted_ids=highlighted_ids,
                    reveal_path=reveal_path,
                    exposed_rect=exposed_rect,
                )
                widget_painter.restore()
                if layer_id == grid_after_layer:
                    widget_painter.save()
                    if crop_rect is not None:
                        widget_painter.setClipRect(crop_rect)
                    self.draw_pixel_grid(
                        view,
                        widget_painter,
                        event,
                        has_base_pixmap=has_base_pixmap,
                    )
                    widget_painter.restore()

            if has_base_pixmap:
                # A draft edit of the source image covers the layers, whatever
                # their visibility; markup and view aids stay above it.
                view._view_aids.draw_layer(
                    IMAGE_EDIT_LAYER,
                    widget_painter,
                    context=view._view_aid_draw_context(),
                )
            self.draw_view_aids(
                view,
                widget_painter,
                event,
                has_base_pixmap=has_base_pixmap,
            )
            view._selection_locator.draw(
                widget_painter,
                annotations_visible=view._layer_visible("annotations"),
                selected_element_id=view.selected_element_id,
                elements=view.elements_to_draw,
                scale_factor=view.scale_factor,
            )
        finally:
            widget_painter.end()

    def draw_layer(
        self,
        view,
        painter: QPainter,
        layer_id: str,
        *,
        has_base_pixmap: bool,
        highlighted_ids: set[str],
        reveal_path=None,
        exposed_rect: QRectF | None = None,
    ) -> None:
        if layer_id == "base":
            if not has_base_pixmap:
                return
            rendered_pixmap = view._raster_surface.paint_pixmap()
            resolved = view.base_image_renderer.draw(
                painter,
                rendered_pixmap,
                scale=view.scale_factor,
                interpolation_policy=view.interpolation_policy,
            )
            if resolved != view.resolved_interpolation:
                view.resolved_interpolation = resolved
            return
        if layer_id == "cv":
            view._view_aids.draw_layer(
                "cv",
                painter,
                context=view._view_aid_draw_context(),
            )
            return
        if layer_id == "annotations":
            viewport_rect = QRectF(view.visibleRegion().boundingRect())
            view.element_renderer.draw_elements(
                painter,
                view.elements_to_draw,
                view.selected_element_id,
                highlighted_ids,
                multi_selected_element_ids=view.multi_selected_element_ids,
                cv_context_annotations=view.cv_context_annotations,
                authoring_annotations=view.authoring_annotations,
                scale_factor=view.scale_factor,
                reveal_path=reveal_path,
                exposed_rect=exposed_rect,
                viewport_rect=viewport_rect,
                zoom_preview=view.zoom_preview_active,
            )
            view.edge_renderer.draw_edges(
                painter,
                view.edges_to_draw,
                view.elements_to_draw,
                view.features_to_draw,
                edge_paths=view.edge_paths_to_draw,
                scale_factor=view.scale_factor,
                viewport_rect=viewport_rect,
                zoom_preview=view.zoom_preview_active,
            )
            return
        if layer_id == "features":
            if view.features_to_draw:
                view.feature_renderer.draw_features(
                    painter,
                    view.features_to_draw,
                    view.selected_feature_id,
                    view.hover_feature_id,
                    multi_selected_feature_ids=view.multi_selected_feature_ids,
                    feature_statuses=view.feature_statuses_to_draw,
                    feature_semantics=view.feature_semantics_to_draw,
                    scale_factor=view.scale_factor,
                    reveal_path=reveal_path,
                )
                view.feature_renderer.draw_feature_matches(
                    painter,
                    view.feature_matches_to_draw,
                    view.features_to_draw,
                    selected_feature_id=view.selected_feature_id,
                    selected_match_id=view.selected_feature_match_id,
                    scale_factor=view.scale_factor,
                )
            return
        if layer_id == "agent":
            view._view_aids.draw_layer(
                "agent",
                painter,
                context=view._view_aid_draw_context(),
            )
            return
        if layer_id == "measurements":
            view.profile_line_renderer.draw(
                painter,
                view._measurements,
                view._selected_measurement_id,
                view.profile_line(),
                scale=view.scale_factor,
            )
            return
        raise ValueError(f"Unknown selector canvas layer: {layer_id!r}")

    def draw_view_aids(
        self,
        view,
        painter: QPainter,
        event,
        *,
        has_base_pixmap: bool,
    ) -> None:
        annotations_visible = view._layer_visible("annotations")
        if annotations_visible and view.temp_edge_points:
            start_pos, current_pos = view.temp_edge_points
            view.edge_renderer.draw_phantom_edge(
                painter, start_pos, current_pos, scale_factor=view.scale_factor
            )
        if view._layer_visible(view.resize_handles_layer) and view.resize_handles_to_draw:
            view.element_renderer.draw_resize_handles(
                painter,
                view.resize_handles_to_draw,
                scale_factor=view.scale_factor,
                handles_scale=view.resize_handles_scale,
            )
        if annotations_visible:
            view._view_aids.draw_layer(
                "view_aids",
                painter,
                context=view._view_aid_draw_context(),
                excluded_names=("object_marquee", "region_draft"),
            )
        if view._linked_cursor_canvas_point is not None:
            point = view._linked_cursor_canvas_point
            radius = 7.0 / view.scale_factor
            painter.save()
            painter.setPen(
                QPen(
                    QColor("#38bdf8"),
                    1.25 / view.scale_factor,
                )
            )
            painter.drawLine(
                QPointF(point.x() - radius, point.y()),
                QPointF(point.x() + radius, point.y()),
            )
            painter.drawLine(
                QPointF(point.x(), point.y() - radius),
                QPointF(point.x(), point.y() + radius),
            )
            painter.restore()

    def draw_pixel_grid(
        self,
        view,
        painter: QPainter,
        event,
        *,
        has_base_pixmap: bool,
    ) -> None:
        if (
            not has_base_pixmap
            or not view._layer_visible("base")
            or not view.pixel_grid_enabled
        ):
            return
        view.pixel_grid_renderer.draw(
            painter,
            image=view._visible_image_for_sampling(),
            scale=view.scale_factor,
            dirty_widget_rect=event.rect(),
            show_values=view.pixel_grid_values_enabled,
        )
