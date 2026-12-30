"""Project a panel-owned deferred run into the exact active canvas pane."""

from __future__ import annotations

from PySide6.QtCore import QObject, QPointF, QRect, QTimer
from shiboken6 import isValid

from screen_selector.selector.ui.canvas.cv_compute_callout import CVComputeCallout


def element_region(main_window, pane, element_id: str) -> QRect | None:
    """The shown element in the coordinates of the pane's viewport, else ``None``."""
    view = pane.canvas_view
    element = view.elements_to_draw.get(element_id)
    layer = view.canvas_layer_states.get("annotations")
    if (
        (layer is not None and not layer.visible)
        or element is None
        or not main_window.canvas_controller.is_element_visible(element_id)
    ):
        return None
    rect = QRect(element.x1, element.y1, element.width, element.height)
    first = view.map_canvas_to_widget(QPointF(rect.topLeft())).toPoint()
    last = view.map_canvas_to_widget(QPointF(rect.bottomRight())).toPoint()
    viewport = pane.scroll_area.viewport()
    return QRect(view.mapTo(viewport, first), view.mapTo(viewport, last)).normalized()


class CanvasCVComputePrompt(QObject):
    LIFETIME_MS = 120_000

    def __init__(self, main_window, panel):
        super().__init__(panel)
        self.mw = main_window
        self.policy = panel.automatic_compute
        self.widget: CVComputeCallout | None = None
        self.policy.pending_changed.connect(self._pending_changed)
        self.expiry = QTimer(self)
        self.expiry.setSingleShot(True)
        self.expiry.setInterval(self.LIFETIME_MS)
        self.expiry.timeout.connect(self._expire)
        self.follow = QTimer(self)
        self.follow.setInterval(100)
        self.follow.timeout.connect(self._position)
        canvas = main_window.canvas_controller
        for name in (
            "selection_subject_changed",
            "source_image_changed",
            "element_geometry_committed",
        ):
            panel.bind_external_signal(getattr(canvas, name), self._clear_prompt)
        panel.bind_external_signal(
            canvas.element_geometry_edit_pending, self.policy.invalidate
        )
        router = getattr(panel, "roi_source_router", None)
        if router is not None:
            panel.bind_external_signal(router.input_changed, self._clear_prompt)

    def _clear_prompt(self, *_args):
        self.policy.clear_pending()

    def _pending_changed(self, pending) -> None:
        self.expiry.stop()
        self.follow.stop()
        if self.widget is not None:
            self.widget.hide()
        if pending is None or not pending.element_id:
            return
        pane = self.mw.canvas_workspace.active_pane()
        if pane.pane_id != pending.pane_id:
            return
        viewport = pane.scroll_area.viewport()
        if self.widget is None or self.widget.parentWidget() is not viewport:
            if self.widget is not None:
                self.widget.deleteLater()
            self.widget = CVComputeCallout(viewport)
            self.widget.destroyed.connect(
                lambda *_args, widget=self.widget: self._widget_destroyed(widget)
            )
            self.widget.run_requested.connect(self.policy.run_pending)
            self.widget.dismissed.connect(self.policy.clear_pending)
            self.destroyed.connect(self.widget.deleteLater)
        self.widget.set_reason(pending.reason)
        self._position()
        self.expiry.start()
        self.follow.start()

    def _widget_destroyed(self, widget):
        if not isValid(self):
            return
        if self.widget is widget:
            self.widget = None
            self.expiry.stop()
            self.follow.stop()

    def _position(self) -> None:
        if not self.policy.pending_is_current():
            self.policy.clear_pending()
            return
        pending = self.policy.pending
        pane = self.mw.canvas_workspace.active_pane()
        if pane.pane_id != pending.pane_id:
            self.policy.clear_pending()
            return
        region = element_region(self.mw, pane, pending.element_id)
        card = getattr(self.mw, "canvas_cv_settings", None)
        if region is None or (card is not None and card.offers_run(pending.element_id)):
            self.widget.hide()
            return
        self.widget.place_near(region, pane.scroll_area.viewport().rect())

    def _expire(self) -> None:
        if self.widget is not None and (
            self.widget.underMouse()
            or self.widget.hasFocus()
            or self.widget.run_button.hasFocus()
        ):
            self.expiry.start(15_000)
            return
        self.policy.clear_pending()
