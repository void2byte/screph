"""CVPanel controls for the single point-prompt candidate controller."""

from __future__ import annotations

import logging

import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication, QListWidgetItem

from screen_selector.cv.methods.core.registry import get_all_methods
from screen_selector.cv.panel.apply_handler import capture_apply_request
from screen_selector.cv.point_prompt_contracts import (
    PointPromptPolicyAction,
    evaluate_point_prompt_policy,
)
from screen_selector.cv.point_prompt_candidate import (
    PointPromptCandidateController,
    point_prompt_provider_readiness,
)
from screen_selector.cv.point_prompt_settings import (
    PointPromptScope,
    PointPromptSettings,
    point_prompt_settings_for_panel,
    save_point_prompt_settings_for_panel,
)
from screen_selector.cv.settings_access import cv_app_mode_for_panel
from screen_selector.cv.region_correction import RegionCorrectionError
from screen_selector.selector.application.selector_mode import selector_mode_profile
from ui_common.combobox import clear_standard_combo_items, set_combo_item_enabled
from ui_common.widget_events import watch_widget_events


logger = logging.getLogger(__name__)


def _point_prompt_inventory(panel):
    from screen_selector.cv.extension_policy import step_admission
    app_mode = cv_app_mode_for_panel(panel, context="PointPromptControls")
    if app_mode is None:
        return app_mode, ()
    # One policy for the pass and one descriptor per operation: this runs on
    # every Canvas selection, and a descriptor is rebuilt on each request.
    allows_step = step_admission(panel)
    methods = []
    for method in get_all_methods(cv_mode=app_mode):
        if not allows_step(method.step_type):
            continue
        descriptor = method.get_descriptor()
        if descriptor.supports_point_prompt and "mask" in descriptor.output_kinds():
            methods.append(method)
    return app_mode, tuple(methods)


class PointPromptPanelAdapter:
    """The only Qt/event/render adapter for PointPromptCandidateController."""

    def __init__(self, panel) -> None:
        if getattr(panel, "preview", None) is None:
            raise TypeError("Point-prompt panel adapter requires preview.")
        if getattr(panel, "metrics_label", None) is None:
            raise TypeError("Point-prompt panel adapter requires metrics_label.")
        app = QApplication.instance()
        if app is None:
            raise RuntimeError("Point-prompt panel adapter requires QApplication.")
        self.panel = panel
        self._controller: PointPromptCandidateController | None = None
        self._brush_points: list[tuple[float, float]] = []
        # Popup Hide is observed locally on the two combo views in tooltips.py.
        watch_widget_events(
            app, panel, QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease,
        )

    def bind_controller(self, controller: PointPromptCandidateController) -> None:
        if self._controller is not None:
            raise RuntimeError("Point-prompt panel adapter is already bound.")
        self._controller = controller

    def set_status(self, message: str) -> None:
        self.panel.metrics_label.setText(str(message or ""))

    def render_rgb_preview(self, rgb) -> None:
        contiguous = np.ascontiguousarray(rgb)
        if contiguous.ndim != 3 or contiguous.shape[2] != 3:
            raise ValueError("Point-prompt RGB preview must have three channels.")
        height, width = contiguous.shape[:2]
        image = QImage(
            contiguous.data,
            width,
            height,
            int(contiguous.strides[0]),
            QImage.Format.Format_RGB888,
        ).copy()
        self._set_preview_pixmap(image, smooth=False)

    def render_image_preview(self, image) -> None:
        if not isinstance(image, QImage) or image.isNull():
            raise TypeError("Point-prompt image preview requires a non-empty QImage.")
        self._set_preview_pixmap(image, smooth=True)

    def refresh_correction_ui(self) -> None:
        self.panel.refresh_point_prompt_correction_ui()

    def handle_key_event(self, event) -> bool:
        controller = self._require_controller()
        if (
            controller.correction_session is None
            or event.type() != QEvent.Type.KeyPress
        ):
            return False
        focus = QApplication.focusWidget()
        if focus is None or not (
            focus is self.panel or self.panel.isAncestorOf(focus)
        ):
            return False
        if not bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            return False
        key = int(event.key())
        if key not in {int(Qt.Key.Key_Z), int(Qt.Key.Key_Y)}:
            return False
        try:
            if key == int(Qt.Key.Key_Z) and not bool(
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            ):
                return controller.undo_correction()
            return controller.redo_correction()
        except (RegionCorrectionError, RuntimeError, TypeError, ValueError) as exc:
            self.set_status(str(exc))
            self.refresh_correction_ui()
            return True

    def handle_correction_event(self, obj, event) -> bool:
        controller = self._require_controller()
        preview = self.panel.preview
        if controller.correction_session is None or obj is not preview:
            return False
        event_type = event.type()
        if event_type not in {
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonRelease,
        }:
            return False
        if event_type == QEvent.Type.MouseButtonPress:
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            point = self._preview_mask_point(event)
            if point is None:
                return False
            preview.setFocus(Qt.FocusReason.MouseFocusReason)
            self._brush_points = [point]
            return True
        if not self._brush_points:
            return False
        point = self._preview_mask_point(event)
        if point is not None and point != self._brush_points[-1]:
            self._brush_points.append(point)
        if event_type == QEvent.Type.MouseMove:
            return True
        points = tuple(self._brush_points)
        self._brush_points.clear()
        try:
            controller.apply_correction_brush(
                points,
                radius=int(
                    self.panel.point_prompt_correction_brush_radius.value()
                ),
                operation=str(
                    self.panel.point_prompt_correction_operation_box.currentData()
                ),
            )
        except (RegionCorrectionError, RuntimeError, TypeError, ValueError) as exc:
            self.set_status(str(exc))
            self.refresh_correction_ui()
        return True

    def _set_preview_pixmap(self, image: QImage, *, smooth: bool) -> None:
        preview = self.panel.preview
        preview.setPixmap(
            QPixmap.fromImage(image).scaled(
                preview.width() or 400,
                preview.height() or 300,
                Qt.AspectRatioMode.KeepAspectRatio,
                (
                    Qt.TransformationMode.SmoothTransformation
                    if smooth
                    else Qt.TransformationMode.FastTransformation
                ),
            )
        )

    def _preview_mask_point(self, event) -> tuple[float, float] | None:
        controller = self._require_controller()
        session = controller.correction_session
        if session is None:
            return None
        preview = self.panel.preview
        pixmap = preview.pixmap()
        if pixmap is None or pixmap.isNull():
            return None
        position = event.position() if hasattr(event, "position") else event.pos()
        left = (preview.width() - pixmap.width()) / 2.0
        top = (preview.height() - pixmap.height()) / 2.0
        local_x = float(position.x()) - left
        local_y = float(position.y()) - top
        if not (
            0.0 <= local_x < pixmap.width()
            and 0.0 <= local_y < pixmap.height()
        ):
            return None
        mask = session.snapshot()
        return (
            local_x * mask.shape[1] / pixmap.width(),
            local_y * mask.shape[0] / pixmap.height(),
        )

    def _require_controller(self) -> PointPromptCandidateController:
        if self._controller is None:
            raise RuntimeError("Point-prompt panel adapter is not bound.")
        return self._controller


def initialize_point_prompt_controls(panel) -> None:
    app_mode, methods = _point_prompt_inventory(panel)
    panel.point_prompt_method_box.clear()
    for method in methods:
        panel.point_prompt_method_box.addItem(
            str(method.display_name or method.name),
            method.name,
        )
    panel.point_prompt_scope_box.clear()
    for scope, label in (
        (
            PointPromptScope.ACTIVE_ROI,
            QCoreApplication.translate("CVPanel", "Активная область обработки"),
        ),
        (
            PointPromptScope.ACTIVE_OBJECT,
            QCoreApplication.translate("CVPanel", "Активный объект"),
        ),
        (
            PointPromptScope.FULL_SOURCE,
            QCoreApplication.translate("CVPanel", "Всё исходное изображение"),
        ),
    ):
        panel.point_prompt_scope_box.addItem(label, scope.value)

    settings = point_prompt_settings_for_panel(panel)
    panel.point_prompt_enabled_chk.setChecked(settings.enabled)
    panel.point_prompt_auto_chk.setChecked(settings.auto_method)
    method_index = panel.point_prompt_method_box.findData(settings.method_id)
    if method_index >= 0:
        panel.point_prompt_method_box.setCurrentIndex(method_index)
    scope_index = panel.point_prompt_scope_box.findData(settings.scope.value)
    if scope_index < 0:
        raise ValueError("Configured point-prompt scope is not present in the UI.")
    panel.point_prompt_scope_box.setCurrentIndex(scope_index)
    panel.point_prompt_correction_operation_box.clear()
    panel.point_prompt_correction_operation_box.addItem(
        QCoreApplication.translate("CVPanel", "Add"),
        "add",
    )
    panel.point_prompt_correction_operation_box.addItem(
        QCoreApplication.translate("CVPanel", "Subtract"),
        "subtract",
    )

    def refresh_policy(*_args, inventory=None) -> None:
        # ``inventory`` is the one the catalog has just been built from.
        app_mode, methods = inventory or _point_prompt_inventory(panel)
        selected_id = str(panel.point_prompt_method_box.currentData() or "").strip()
        selected = next(
            (method for method in methods if method.name == selected_id),
            None,
        )
        if bool(panel.point_prompt_auto_chk.isChecked()):
            selected = next(
                (
                    method
                    for method in methods
                    if point_prompt_provider_readiness(method, panel=panel).ready
                ),
                None,
            )
        readiness = point_prompt_provider_readiness(selected, panel=panel)
        descriptor = selected.get_descriptor() if selected is not None else None
        if app_mode is None:
            allowed = False
            message = "The effective CV mode is unavailable."
        else:
            descriptor_state = getattr(
                getattr(panel, "roi_source_router", None),
                "descriptor",
                None,
            )
            token = getattr(descriptor_state, "token", None)
            exact_source = bool(
                getattr(descriptor_state, "available", False)
                and token is not None
                and str(getattr(token, "mapping_ref", "") or "") == "identity"
            )
            policy = evaluate_point_prompt_policy(
                profile=selector_mode_profile(app_mode.value),
                action=PointPromptPolicyAction.CANDIDATE,
                provider_available=selected is not None,
                provider_ready=readiness.ready,
                provider_supports_point=bool(
                    descriptor is not None and descriptor.supports_point_prompt
                ),
                provider_outputs=(
                    descriptor.output_kinds() if descriptor is not None else ()
                ),
                exact_source=exact_source,
            )
            allowed = policy.allowed
            message = (
                ""
                if allowed
                else str(
                    readiness.message
                    or getattr(policy.issue, "message", "")
                )
            )
        panel.point_prompt_enabled_chk.setEnabled(allowed)
        panel.point_prompt_enabled_chk.setToolTip(message)

    def refresh_catalog(*_args) -> None:
        inventory = _point_prompt_inventory(panel)
        app_mode, methods = inventory
        preferred_id = str(
            panel.point_prompt_method_box.currentData()
            or point_prompt_settings_for_panel(panel).method_id
            or ""
        ).strip()
        panel.point_prompt_method_box.blockSignals(True)
        try:
            # PySide keeps wrappers of items taken through model().item() after a plain clear().
            clear_standard_combo_items(panel.point_prompt_method_box)
            for method in methods:
                panel.point_prompt_method_box.addItem(
                    str(method.display_name or method.name),
                    method.name,
                )
            preferred_index = panel.point_prompt_method_box.findData(preferred_id)
            if preferred_index < 0 and preferred_id:
                panel.point_prompt_method_box.addItem(
                    QCoreApplication.translate(
                        "CVPointPrompt", "Недоступная операция: {method}"
                    ).format(method=preferred_id),
                    preferred_id,
                )
                preferred_index = panel.point_prompt_method_box.count() - 1
                set_combo_item_enabled(panel.point_prompt_method_box, preferred_index, False)
            if preferred_index >= 0:
                panel.point_prompt_method_box.setCurrentIndex(preferred_index)
        finally:
            panel.point_prompt_method_box.blockSignals(False)
        panel._point_prompt_catalog_mode = (
            str(getattr(app_mode, "value", app_mode) or "")
        )
        refresh_policy(inventory=inventory)

    def persist() -> None:
        method_id = str(panel.point_prompt_method_box.currentData() or "").strip()
        if not method_id:
            raise RuntimeError("No point-prompt mask provider is available.")
        save_point_prompt_settings_for_panel(
            panel,
            PointPromptSettings(
                enabled=bool(panel.point_prompt_enabled_chk.isChecked()),
                auto_method=bool(panel.point_prompt_auto_chk.isChecked()),
                method_id=method_id,
                scope=PointPromptScope(
                    str(panel.point_prompt_scope_box.currentData() or "")
                ),
            ),
        )

    def persist_safely(*_args) -> None:
        try:
            persist()
        except (RuntimeError, TypeError, ValueError) as exc:
            logger.error("Point-prompt settings update rejected: %s", exc)
            panel.point_prompt_enabled_chk.setChecked(False)
            label = getattr(panel, "metrics_label", None)
            if label is not None:
                label.setText(str(exc))
        finally:
            refresh_policy()

    panel.point_prompt_enabled_chk.toggled.connect(persist_safely)
    panel.point_prompt_auto_chk.toggled.connect(persist_safely)
    panel.point_prompt_method_box.currentIndexChanged.connect(persist_safely)
    panel.point_prompt_scope_box.currentIndexChanged.connect(persist_safely)
    panel.point_prompt_panel_adapter = PointPromptPanelAdapter(panel)
    panel.point_prompt_candidate_controller = PointPromptCandidateController(
        panel,
        ui_adapter=panel.point_prompt_panel_adapter,
        apply_request_capture=capture_apply_request,
    )
    panel.point_prompt_panel_adapter.bind_controller(
        panel.point_prompt_candidate_controller
    )
    controller = panel.point_prompt_candidate_controller

    def run_correction_action(action) -> None:
        try:
            action()
        except Exception as exc:
            logger.exception("Point-prompt correction action failed")
            label = getattr(panel, "metrics_label", None)
            if label is not None:
                label.setText(str(exc))
        finally:
            refresh_correction_ui()

    def checked_component_ids() -> tuple[str, ...]:
        return tuple(
            str(item.data(Qt.ItemDataRole.UserRole) or "")
            for index in range(panel.point_prompt_vector_components.count())
            for item in (panel.point_prompt_vector_components.item(index),)
            if item.checkState() == Qt.CheckState.Checked
        )

    def refresh_correction_ui(*_args) -> None:
        if bool(getattr(panel, "_refreshing_point_prompt_correction_ui", False)):
            return
        panel._refreshing_point_prompt_correction_ui = True
        try:
            candidate_ready = controller.current_candidate is not None
            session = controller.correction_session
            correction_active = session is not None
            plan = controller.vectorization_plan
            published = controller.published_correction is not None
            applied = bool(controller._applied_vector_candidate_ids)
            correction_allowed = controller.mode_review_action_allowed(
                PointPromptPolicyAction.CORRECTION
            )
            vector_allowed = controller.mode_review_action_allowed(
                PointPromptPolicyAction.VECTOR_APPLY
            )
            panel.point_prompt_start_correction_btn.setEnabled(
                candidate_ready
                and correction_allowed
                and not correction_active
                and not published
            )
            for widget in (
                panel.point_prompt_correction_operation_box,
                panel.point_prompt_correction_brush_radius,
                panel.point_prompt_remove_islands_threshold,
                panel.point_prompt_remove_islands_btn,
                panel.point_prompt_fill_holes_btn,
                panel.point_prompt_min_component_threshold,
                panel.point_prompt_min_component_btn,
                panel.point_prompt_simplify_epsilon,
                panel.point_prompt_simplify_btn,
            ):
                widget.setEnabled(correction_active and correction_allowed)
            panel.point_prompt_cancel_correction_btn.setEnabled(correction_active)
            panel.point_prompt_vector_preview_btn.setEnabled(
                correction_active and vector_allowed
            )
            panel.point_prompt_correction_undo_btn.setEnabled(
                bool(correction_active and session.can_undo)
            )
            panel.point_prompt_correction_redo_btn.setEnabled(
                bool(correction_active and session.can_redo)
            )
            panel.point_prompt_publish_correction_btn.setEnabled(
                bool(correction_active and correction_allowed and plan is not None)
            )

            component_ids = tuple(
                component.candidate_id for component in plan.candidates
            ) if plan is not None else ()
            existing_ids = tuple(
                str(
                    panel.point_prompt_vector_components.item(index).data(
                        Qt.ItemDataRole.UserRole
                    )
                    or ""
                )
                for index in range(panel.point_prompt_vector_components.count())
            )
            if existing_ids != component_ids:
                panel.point_prompt_vector_components.clear()
                for component_index, component in enumerate(
                    plan.candidates if plan is not None else (),
                    start=1,
                ):
                    item = QListWidgetItem(
                        QCoreApplication.translate(
                            "CVPanel", "Component {0} · {1} px"
                        ).format(
                            component_index,
                            component.pixel_area,
                        )
                    )
                    item.setData(
                        Qt.ItemDataRole.UserRole,
                        component.candidate_id,
                    )
                    item.setFlags(
                        item.flags()
                        | Qt.ItemFlag.ItemIsUserCheckable
                        | Qt.ItemFlag.ItemIsSelectable
                    )
                    item.setCheckState(Qt.CheckState.Checked)
                    panel.point_prompt_vector_components.addItem(item)
            panel.point_prompt_vector_components.setEnabled(
                bool(plan is not None and not applied)
            )
            panel.point_prompt_apply_selected_btn.setEnabled(
                bool(
                    published
                    and vector_allowed
                    and checked_component_ids()
                    and not applied
                )
            )
        finally:
            panel._refreshing_point_prompt_correction_ui = False

    panel.refresh_point_prompt_correction_ui = refresh_correction_ui
    panel.refresh_point_prompt_policy = refresh_policy
    panel.refresh_point_prompt_catalog = refresh_catalog
    panel.point_prompt_start_correction_btn.clicked.connect(
        lambda: run_correction_action(controller.begin_mode_review_correction)
    )
    panel.point_prompt_correction_undo_btn.clicked.connect(
        lambda: run_correction_action(controller.undo_correction)
    )
    panel.point_prompt_correction_redo_btn.clicked.connect(
        lambda: run_correction_action(controller.redo_correction)
    )
    panel.point_prompt_cancel_correction_btn.clicked.connect(
        lambda: run_correction_action(controller.cancel_correction)
    )
    panel.point_prompt_remove_islands_btn.clicked.connect(
        lambda: run_correction_action(
            lambda: controller.remove_correction_islands(
                max_pixels=panel.point_prompt_remove_islands_threshold.value()
            )
        )
    )
    panel.point_prompt_fill_holes_btn.clicked.connect(
        lambda: run_correction_action(controller.fill_correction_holes)
    )
    panel.point_prompt_min_component_btn.clicked.connect(
        lambda: run_correction_action(
            lambda: controller.enforce_correction_min_component(
                min_pixels=panel.point_prompt_min_component_threshold.value()
            )
        )
    )
    panel.point_prompt_simplify_btn.clicked.connect(
        lambda: run_correction_action(
            lambda: controller.simplify_correction(
                epsilon=panel.point_prompt_simplify_epsilon.value()
            )
        )
    )
    panel.point_prompt_vector_preview_btn.clicked.connect(
        lambda: run_correction_action(
            lambda: controller.prepare_vectorization_preview(
                simplify_epsilon=panel.point_prompt_simplify_epsilon.value()
            )
        )
    )
    panel.point_prompt_publish_correction_btn.clicked.connect(
        lambda: run_correction_action(controller.publish_mode_review_correction)
    )
    panel.point_prompt_apply_selected_btn.clicked.connect(
        lambda: run_correction_action(
            lambda: controller.apply_selected_vector_candidates(
                checked_component_ids()
            )
        )
    )
    panel.point_prompt_vector_components.itemChanged.connect(refresh_correction_ui)
    router = getattr(panel, "roi_source_router", None)
    input_changed = getattr(router, "input_changed", None)
    if input_changed is not None and not bool(
        getattr(panel, "_point_prompt_policy_router_connected", False)
    ):
        input_changed.connect(refresh_policy)
        panel._point_prompt_policy_router_connected = True
    refresh_catalog()
    refresh_correction_ui()


__all__ = ["PointPromptPanelAdapter", "initialize_point_prompt_controls"]
