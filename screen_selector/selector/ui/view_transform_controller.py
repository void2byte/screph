from PySide6.QtCore import QPointF


class ViewTransformController:
    def __init__(
        self, main_window, canvas_view, scroll_area, tools_panel, zoom_manager
    ):
        self.main_window = main_window
        self.canvas_view = canvas_view
        self.scroll_area = scroll_area
        self.tools_panel = tools_panel
        self.zoom_manager = zoom_manager

    def zoom_in(self):
        if not self.canvas_view:
            return
        new_scale = self.zoom_manager.zoom_in(self.canvas_view)
        self.main_window.update_status_bar(f"Масштаб: {new_scale:.2f}x")

    def zoom_out(self):
        if not self.canvas_view:
            return
        new_scale = self.zoom_manager.zoom_out(self.canvas_view)
        self.main_window.update_status_bar(f"Масштаб: {new_scale:.2f}x")

    def reset_zoom(self):
        if not self.canvas_view:
            return
        self.zoom_manager.reset_zoom(self.canvas_view)
        self.main_window.update_status_bar("Масштаб: 1.00x")

    def zoom_in_at(self, widget_pos: QPointF):
        if not self.canvas_view or not self.scroll_area:
            self.zoom_in()
            return
        new_scale = self.zoom_manager.zoom_in_at(
            self.canvas_view, self.scroll_area, widget_pos
        )
        self.main_window.update_status_bar(f"Масштаб: {new_scale:.2f}x")

    def zoom_out_at(self, widget_pos: QPointF):
        if not self.canvas_view or not self.scroll_area:
            self.zoom_out()
            return
        new_scale = self.zoom_manager.zoom_out_at(
            self.canvas_view, self.scroll_area, widget_pos
        )
        self.main_window.update_status_bar(f"Масштаб: {new_scale:.2f}x")

    def apply_zoom_with_anchor(self, new_scale: float, anchor_widget_pos: QPointF):
        if not self.canvas_view or not self.scroll_area:
            return
        applied_scale = self.zoom_manager.apply_zoom_with_anchor(
            self.canvas_view, self.scroll_area, new_scale, anchor_widget_pos
        )
        self.main_window.update_status_bar(f"Масштаб: {applied_scale:.2f}x")

    def update_pan_sliders(self):
        if not self.canvas_view or not self.tools_panel:
            return
        pixmap = getattr(self.canvas_view, "base_pixmap", None)
        scale = getattr(self.canvas_view, "scale_factor", 1.0)
        view_w = self.canvas_view.width()
        view_h = self.canvas_view.height()
        if not pixmap or pixmap.isNull():
            scaled_w = 0
            scaled_h = 0
        else:
            scaled_w = int(pixmap.width() * scale)
            scaled_h = int(pixmap.height() * scale)
        if scaled_w <= view_w:
            min_x = max_x = 0
        else:
            min_x = view_w - scaled_w
            max_x = 0
        if scaled_h <= view_h:
            min_y = max_y = 0
        else:
            min_y = view_h - scaled_h
            max_y = 0
        if hasattr(self.tools_panel, "set_pan_x_range"):
            self.tools_panel.set_pan_x_range(min_x, max_x)
        if hasattr(self.tools_panel, "set_pan_y_range"):
            self.tools_panel.set_pan_y_range(min_y, max_y)
        pan = getattr(self.canvas_view, "pan_offset", QPointF(0.0, 0.0))
        clamped_x = int(max(min(pan.x(), max_x), min_x))
        clamped_y = int(max(min(pan.y(), max_y), min_y))
        if hasattr(self.tools_panel, "set_pan_slider_values"):
            self.tools_panel.set_pan_slider_values(x=clamped_x, y=clamped_y)
        if pan.x() != clamped_x or pan.y() != clamped_y:
            self.canvas_view.set_pan_offset(QPointF(clamped_x, clamped_y))

    def sync_pan_sliders_with_view(self):
        if not self.tools_panel or not self.canvas_view:
            return
        pan = getattr(self.canvas_view, "pan_offset", QPointF(0.0, 0.0))
        if hasattr(self.tools_panel, "set_pan_slider_values"):
            self.tools_panel.set_pan_slider_values(x=int(pan.x()), y=int(pan.y()))

    def on_pan_x_changed(self, value: int):
        if not self.canvas_view:
            return
        current = getattr(self.canvas_view, "pan_offset", QPointF(0.0, 0.0))
        self.canvas_view.set_pan_offset(QPointF(float(value), current.y()))
        self.sync_pan_sliders_with_view()

    def on_pan_y_changed(self, value: int):
        if not self.canvas_view:
            return
        current = getattr(self.canvas_view, "pan_offset", QPointF(0.0, 0.0))
        self.canvas_view.set_pan_offset(QPointF(current.x(), float(value)))
        self.sync_pan_sliders_with_view()
