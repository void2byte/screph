from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, QPointF, QRectF, QElapsedTimer, QTimer

from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM
from screen_selector.selector.application.canvas.workspace.viewport_update import (
    canvas_viewport_update,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SelectionNavigationPlan:
    element_id: str
    start_center_canvas: QPointF
    target_center_canvas: QPointF
    start_scale: float
    final_scale: float
    overview_scale: float
    duration_ms: int
    zooms_out: bool


@dataclass
class _ActiveNavigation:
    view: object
    scroll_area: object
    plan: SelectionNavigationPlan
    on_finished: Callable[[], None] | None


class SelectionNavigationAnimator(QObject):
    """Animated viewport navigation for element selections from panels/trees.

    Coordinates in the plan are canvas/image coordinates.  Scrollbar positions
    are widget coordinates, so every animation frame recomputes them from the
    current interpolated scale.
    """

    MAX_DURATION_MS = 1250
    MIN_DURATION_MS = 420

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._advance)
        self._elapsed = QElapsedTimer()
        self._active: _ActiveNavigation | None = None

    def navigate_to_element(
        self,
        *,
        view: object,
        scroll_area: object,
        element_id: str,
        on_finished: Callable[[], None] | None = None,
    ) -> bool:
        """Start animated navigation when the selected element is not visible.

        Returns True only when an animation was started.
        """
        self.stop(emit_finished=False)
        element_key = str(element_id or "")
        if not element_key:
            logger.error("SelectionNavigationAnimator: empty element id.")
            return False
        if view is None:
            logger.error(
                "SelectionNavigationAnimator: cannot navigate to %s; "
                "canvas view is unavailable.",
                element_key,
            )
            return False
        if scroll_area is None:
            logger.error(
                "SelectionNavigationAnimator: cannot navigate to %s; "
                "scroll area is unavailable.",
                element_key,
            )
            return False

        target_widget_rect = self._target_widget_rect(view, element_key)
        if target_widget_rect is None:
            logger.error(
                "SelectionNavigationAnimator: cannot navigate to %s; "
                "target widget rect is unavailable.",
                element_key,
            )
            return False

        viewport_rect = self._viewport_widget_rect(view, scroll_area)
        if viewport_rect.contains(target_widget_rect):
            return False

        target_canvas_rect = self._element_canvas_rect(view, element_key)
        if target_canvas_rect is None:
            logger.error(
                "SelectionNavigationAnimator: cannot navigate to %s; "
                "target canvas rect is unavailable.",
                element_key,
            )
            return False

        viewport = scroll_area.viewport()
        start_scale = self._view_scale(view)
        start_center = self._current_center_canvas(
            view,
            scroll_area,
            start_scale=start_scale,
        )
        plan = self.build_plan(
            element_id=element_key,
            start_center_canvas=start_center,
            target_center_canvas=target_canvas_rect.center(),
            start_scale=start_scale,
            viewport_width=float(viewport.width()),
            viewport_height=float(viewport.height()),
        )
        if plan is None:
            return False

        self._active = _ActiveNavigation(
            view=view,
            scroll_area=scroll_area,
            plan=plan,
            on_finished=on_finished,
        )
        self._elapsed.restart()
        self._timer.start()
        self._apply_frame(0.0)
        logger.debug(
            "SelectionNavigationAnimator: started element=%s "
            "duration_ms=%s start_scale=%.3f overview_scale=%.3f",
            plan.element_id,
            plan.duration_ms,
            plan.start_scale,
            plan.overview_scale,
        )
        return True

    def stop(self, *, emit_finished: bool = False) -> None:
        active = self._active
        self._timer.stop()
        self._active = None
        if emit_finished and active is not None and active.on_finished is not None:
            active.on_finished()

    @classmethod
    def build_plan(
        cls,
        *,
        element_id: str,
        start_center_canvas: QPointF,
        target_center_canvas: QPointF,
        start_scale: float,
        viewport_width: float,
        viewport_height: float,
    ) -> SelectionNavigationPlan | None:
        scale = CANVAS_ZOOM.clamp(start_scale)
        viewport_w = max(1.0, float(viewport_width or 1.0))
        viewport_h = max(1.0, float(viewport_height or 1.0))
        dx_canvas = float(target_center_canvas.x() - start_center_canvas.x())
        dy_canvas = float(target_center_canvas.y() - start_center_canvas.y())
        distance_widget = math.hypot(dx_canvas * scale, dy_canvas * scale)
        if distance_widget < 1.0:
            return None

        viewport_span = max(viewport_w, viewport_h)
        zooms_out = distance_widget > viewport_span * 1.15 and scale > 0.35
        overview_scale = scale
        if zooms_out:
            scale_for_x = (
                viewport_w * 0.72 / abs(dx_canvas) if abs(dx_canvas) > 1.0 else scale
            )
            scale_for_y = (
                viewport_h * 0.72 / abs(dy_canvas) if abs(dy_canvas) > 1.0 else scale
            )
            path_scale = min(scale, scale_for_x, scale_for_y)
            overview_scale = max(
                CANVAS_ZOOM.minimum,
                min(scale * 0.46, path_scale),
            )
            if overview_scale >= scale * 0.92:
                zooms_out = False
                overview_scale = scale

        duration = int(
            max(
                cls.MIN_DURATION_MS,
                min(
                    cls.MAX_DURATION_MS,
                    380.0 + min(distance_widget, 4200.0) * 0.18,
                ),
            )
        )
        if zooms_out:
            duration = max(duration, 850)

        return SelectionNavigationPlan(
            element_id=str(element_id),
            start_center_canvas=QPointF(start_center_canvas),
            target_center_canvas=QPointF(target_center_canvas),
            start_scale=scale,
            final_scale=scale,
            overview_scale=overview_scale,
            duration_ms=duration,
            zooms_out=zooms_out,
        )

    @staticmethod
    def ease_in_out(progress: float) -> float:
        t = max(0.0, min(1.0, float(progress)))
        return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)

    @classmethod
    def scale_for_progress(
        cls,
        plan: SelectionNavigationPlan,
        progress: float,
    ) -> float:
        if not plan.zooms_out:
            return plan.final_scale
        t = max(0.0, min(1.0, float(progress)))
        if t < 0.35:
            local = cls.ease_in_out(t / 0.35)
            return cls._lerp(plan.start_scale, plan.overview_scale, local)
        if t <= 0.65:
            return plan.overview_scale
        local = cls.ease_in_out((t - 0.65) / 0.35)
        return cls._lerp(plan.overview_scale, plan.final_scale, local)

    def _advance(self) -> None:
        active = self._active
        if active is None:
            self._timer.stop()
            return
        elapsed = self._elapsed.elapsed() if self._elapsed.isValid() else 0
        progress = min(1.0, elapsed / float(max(1, active.plan.duration_ms)))
        self._apply_frame(progress)
        if progress >= 1.0:
            self.stop(emit_finished=True)

    def _apply_frame(self, progress: float) -> None:
        active = self._active
        if active is None:
            return
        plan = active.plan
        eased = self.ease_in_out(progress)
        center = QPointF(
            self._lerp(
                plan.start_center_canvas.x(),
                plan.target_center_canvas.x(),
                eased,
            ),
            self._lerp(
                plan.start_center_canvas.y(),
                plan.target_center_canvas.y(),
                eased,
            ),
        )
        scale = self.scale_for_progress(plan, progress)
        self._apply_viewport_center(
            active.view,
            active.scroll_area,
            center,
            scale,
        )

    @classmethod
    def _apply_viewport_center(
        cls,
        view: object,
        scroll_area: object,
        center_canvas: QPointF,
        scale: float,
    ) -> None:
        resolved_scale = CANVAS_ZOOM.clamp(scale)
        with canvas_viewport_update(view):
            view.set_scale_factor(resolved_scale)
            viewport = scroll_area.viewport()
            hbar = scroll_area.horizontalScrollBar()
            vbar = scroll_area.verticalScrollBar()
            hbar.setValue(
                int(
                    round(
                        float(center_canvas.x()) * resolved_scale
                        - viewport.width() / 2.0
                    )
                )
            )
            vbar.setValue(
                int(
                    round(
                        float(center_canvas.y()) * resolved_scale
                        - viewport.height() / 2.0
                    )
                )
            )

    @staticmethod
    def _lerp(start: float, end: float, progress: float) -> float:
        return float(start) + (float(end) - float(start)) * float(progress)

    @staticmethod
    def _view_scale(view: object) -> float:
        return CANVAS_ZOOM.clamp(view.scale_factor)

    @classmethod
    def _current_center_canvas(
        cls,
        view: object,
        scroll_area: object,
        *,
        start_scale: float,
    ) -> QPointF:
        center = cls._viewport_widget_rect(view, scroll_area).center()
        scale = CANVAS_ZOOM.clamp(start_scale)
        return QPointF(center.x() / scale, center.y() / scale)

    @staticmethod
    def _viewport_widget_rect(view: object, scroll_area: object) -> QRectF:
        # The view's own position: a small image is centred by the scroll
        # area, so the scroll values alone do not place it.
        viewport = scroll_area.viewport()
        origin = view.pos()
        return QRectF(
            -float(origin.x()),
            -float(origin.y()),
            float(viewport.width()),
            float(viewport.height()),
        )

    @staticmethod
    def _target_widget_rect(view: object, element_id: str) -> QRectF | None:
        rect_getter = getattr(
            view,
            "selection_locator_widget_rect_for_element",
            None,
        )
        if not callable(rect_getter):
            logger.error(
                "SelectionNavigationAnimator: canvas view has no "
                "locator geometry API."
            )
            return None
        return rect_getter(element_id, include_pulse_extent=True)

    @staticmethod
    def _element_canvas_rect(view: object, element_id: str) -> QRectF | None:
        elements = getattr(view, "elements_to_draw", None)
        if not isinstance(elements, dict):
            logger.error(
                "SelectionNavigationAnimator: canvas view has no "
                "elements_to_draw map."
            )
            return None
        element = elements.get(str(element_id or ""))
        if element is None:
            logger.error(
                "SelectionNavigationAnimator: element %s is not present "
                "in render data.",
                element_id,
            )
            return None
        try:
            rect = QRectF(
                float(element.x1),
                float(element.y1),
                float(element.width),
                float(element.height),
            ).normalized()
        except (TypeError, ValueError, AttributeError):
            logger.error(
                "SelectionNavigationAnimator: element %s has invalid " "geometry.",
                element_id,
                exc_info=True,
            )
            return None
        return rect
