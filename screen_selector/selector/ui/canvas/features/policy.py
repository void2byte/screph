from __future__ import annotations
from ui_common import notifications

import logging
from PySide6.QtWidgets import QWidget
from screen_selector.selector.application.mode_feature_profiles import (
    feature_profile_for_owner,
)
from screen_selector.selector.application.selector_mode import SelectorCapability
from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.ui.canvas.settings_access import (
    geometry_settings_for_controller,
)
from PySide6.QtCore import QCoreApplication

logger = logging.getLogger(__name__)

_UNSET = object()


class FeaturePolicy:
    def __init__(self, context):
        self.context = context

    def _feature_mutation_allowed(
        self, feature: ImagePrimitiveFeature, operation: str
    ) -> bool:
        if operation in {"move_feature", "resize_feature"}:
            from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
                require_geometry_source,
            )

            if not require_geometry_source(self.context.canvas_controller, (feature,)):
                return False
        profile = feature_profile_for_owner(
            self.context.main_window_logic, context=f"FeatureController.{operation}"
        )
        if profile.allows(SelectorCapability.FEATURE_EDIT):
            return True
        self._report_capability_block(
            profile, SelectorCapability.FEATURE_EDIT, operation
        )
        return False

    def _feature_kind_allowed(
        self, feature_kind: FeatureKind | str, operation: str
    ) -> bool:
        kind = (
            feature_kind.value
            if isinstance(feature_kind, FeatureKind)
            else str(feature_kind or "").strip()
        )
        profile = feature_profile_for_owner(
            self.context.main_window_logic, context=f"FeatureController.{operation}"
        )
        if profile.allows(
            SelectorCapability.FEATURE_AUTHOR
        ) and profile.allows_feature_kind(kind):
            return True
        self._report_capability_block(
            profile, SelectorCapability.FEATURE_AUTHOR, operation, feature_kind=kind
        )
        return False

    def _report_capability_block(
        self,
        profile,
        capability: SelectorCapability,
        operation: str,
        *,
        feature_kind: str = "",
    ) -> None:
        message = QCoreApplication.translate(
            "FeatureController",
            "Операция с признаком '{operation}' недоступна в режиме '{mode}'.",
        ).format(operation=operation, mode=profile.mode.value)
        logger.error(
            "FeatureController: feature operation blocked by selector capability operation=%s capability=%s feature_kind=%s selector_mode=%s",
            operation,
            capability.value,
            feature_kind,
            profile.mode.value,
        )
        status_updater = getattr(
            self.context.main_window_logic, "update_status_bar", None
        )
        if callable(status_updater):
            status_updater(message)
        else:
            logger.error(
                "FeatureController: status reporting API is unavailable; message=%s",
                message,
            )

    def _ensure_source_image_for_operation(self, operation: str) -> bool:
        if self.context._has_source_image():
            return True
        message = QCoreApplication.translate(
            "FeatureController",
            "Нужен реальный источник изображения; текущий холст работает в geometry-only режиме.",
        )
        logger.warning(
            "FeatureController: operation requires real source image operation=%s",
            operation,
        )
        if isinstance(self.context.view, QWidget):
            try:
                notifications.warning(
                    self.context.view,
                    QCoreApplication.translate("FeatureController", "Нет изображения"),
                    message,
                )
            except Exception:
                logger.debug(
                    "FeatureController: failed to show source image warning dialog",
                    exc_info=True,
                )
        return False

    def _get_min_feature_size(self) -> tuple[int, int]:
        try:
            return geometry_settings_for_controller(
                self.context.canvas_controller
            ).get_min_size()
        except Exception:
            return (2, 2)

    def _get_handle_size(self) -> float:
        try:
            return float(
                geometry_settings_for_controller(
                    self.context.canvas_controller
                ).get_handle_size()
            )
        except Exception:
            return 8.0
