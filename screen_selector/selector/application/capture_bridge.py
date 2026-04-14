from PySide6.QtGui import QPixmap


class CaptureBridge:
    def __init__(self, main_window):
        self.mw = main_window

    def on_screen_frame_captured(self, pixmap: QPixmap):
        if self.mw.canvas_controller:
            self.mw.canvas_controller.set_base_image(pixmap)

    def on_screen_frame_selected(self, frame_number: int):
        widget = self.mw.screen_capture_widget
        view = self.mw.canvas_view
        if widget and view:
            pixmap = widget.get_frame(frame_number)
            if pixmap and view:
                view.set_base_pixmap(pixmap)
                view.update()
