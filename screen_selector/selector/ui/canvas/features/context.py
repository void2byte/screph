from __future__ import annotations
import logging
from PySide6.QtCore import QPointF
from PySide6.QtGui import QCursor
from screen_selector.selector.application.annotation_requirement_policy import (
    ACTION_FEATURE_CREATED,
    TARGET_KIND_FEATURE,
    request_voice_annotation_on_canvas,
)
from screen_selector.selector.application.feature_lifecycle_result import (
    FeatureLifecycleResult,
)

logger = logging.getLogger(__name__)

_UNSET = object()


class FeatureContext:
    def __init__(
        self,
        *,
        view,
        canvas_controller,
        features_cache,
        main_window_logic,
        events,
        select_feature,
    ):
        self.view = view
        self.canvas_controller = canvas_controller
        self.features_cache = features_cache
        self.main_window_logic = main_window_logic
        self.events = events
        self.select_feature = select_feature

    def _notify_changed(self) -> None:
        if hasattr(self.canvas_controller, "features_changed_signal"):
            self.canvas_controller.features_changed_signal.emit()
        if self.canvas_controller.data_manager:
            self.canvas_controller.data_manager.trigger_auto_save()
        mark_dirty = getattr(
            self.canvas_controller, "mark_canonical_markup_dirty", None
        )
        if not callable(mark_dirty):
            raise RuntimeError(
                "CanvasController.mark_canonical_markup_dirty is required."
            )
        if (
            getattr(
                getattr(self.canvas_controller, "main_window_logic", None),
                "project_undo_service",
                None,
            )
            is None
        ):
            mark_dirty()

    def _mark_selection_area_membership_stale(
        self, feature_id: str, *, reason: str
    ) -> bool:
        service = getattr(self.canvas_controller, "selection_area_service", None)
        if service is None:
            logger.error(
                "FeatureController: selection area service is unavailable for stale preview marking feature=%s reason=%s.",
                feature_id,
                reason,
            )
            return False
        if not hasattr(service, "mark_membership_stale_for_feature"):
            logger.error(
                "FeatureController: selection area service lacks stale-preview API feature=%s reason=%s.",
                feature_id,
                reason,
            )
            return False
        try:
            service.mark_membership_stale_for_feature(feature_id, reason=reason)
            return True
        except Exception:
            logger.exception(
                "FeatureController: failed to mark Selection Area preview stale for feature %s",
                feature_id,
            )
            return False

    def _has_source_image(self) -> bool:
        checker = getattr(self.canvas_controller, "has_source_image", None)
        if callable(checker):
            try:
                return bool(checker())
            except Exception:
                logger.debug(
                    "FeatureController: has_source_image check failed", exc_info=True
                )
        pixmap = self._canonical_pixmap()
        return bool(pixmap is not None and (not pixmap.isNull()))

    def _canonical_pixmap(self):
        getter = getattr(self.view, "canonical_pixmap", None)
        if callable(getter):
            return getter()
        return getattr(self.view, "base_pixmap", None)

    def _request_voice_annotation(
        self,
        target_id: str,
        *,
        target_kind: str = TARGET_KIND_FEATURE,
        action: str = ACTION_FEATURE_CREATED,
        has_existing_annotation: bool = False,
    ) -> None:
        requested = request_voice_annotation_on_canvas(
            self.canvas_controller,
            target_id=target_id,
            target_kind=target_kind,
            action=action,
            has_existing_annotation=has_existing_annotation,
            logger=logger,
        )
        if requested:
            logger.debug(
                "FeatureController: Voice annotation launch requested for %s %s",
                target_kind,
                target_id,
            )

    def _record_feature_lifecycle_result(self, result: FeatureLifecycleResult) -> None:
        recorder = getattr(
            self.canvas_controller, "record_feature_operation_result", None
        )
        if not callable(recorder):
            logger.error(
                "FeatureController: feature operation history API is unavailable."
            )
            return
        recorder(result)

    def _event_global_pos(self, event, canvas_pos: QPointF):
        try:
            if hasattr(event, "globalPosition"):
                return event.globalPosition().toPoint()
        except Exception:
            pass
        try:
            widget_pos = self.view.map_canvas_to_widget(canvas_pos)
            return self.view.mapToGlobal(widget_pos.toPoint())
        except Exception:
            return QCursor.pos()
